"""Checks on what the website is given, using the real pipeline outputs."""

import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import shapely

from notbuilt import build_page, config

NEEDED = ["roads.parquet", "counts.parquet", "hoods.parquet", "overload.parquet", "audience.parquet"]
pytestmark = pytest.mark.skipif(
    not all((config.PROCESSED / name).exists() for name in NEEDED), reason="run the pipeline first"
)


@pytest.fixture(scope="module")
def site():
    return build_page.build()


@pytest.fixture(scope="module")
def ids():
    """segment_id for each map row (the map keeps the order of roads.parquet)."""
    return pd.read_parquet(config.PROCESSED / "roads.parquet", columns=["segment_id"]).segment_id


def test_links_and_apostrophes():
    assert build_page.slugify("St Mark's Rd") == "st-marks-rd"


def test_every_name_in_the_search_index_is_on_the_map(site, ids):
    data = site["map"]
    roads = pd.read_parquet(config.PROCESSED / "roads.parquet", columns=["name"])
    assert len(data["g"]) == len(ids)
    for street, (name, _, _, row) in enumerate(data["streets"]):
        assert data["n"][row] == street
        assert roads.name.iloc[row] == name
    assert set(data["n"]) == set(range(len(data["streets"])))
    links = [slug for _, slug, _, _ in data["streets"]]
    assert len(links) == len(set(links))


def test_verdicts_agree_with_overload(site, ids):
    data = site["map"]
    over = pd.read_parquet(config.PROCESSED / "overload.parquet").set_index("segment_id")
    shown = pd.Series([data["statuses"][s] for s in data["s"]], index=ids)
    assert (shown.loc[over.index] == over.status).all()
    assert (shown.drop(over.index) == "none").all()
    volume = pd.Series(data["v"], index=ids)
    assert (volume[shown == "over"] > over["limit"].loc[shown[shown == "over"].index]).all()
    assert (volume[shown == "within"] <= over["limit"].loc[shown[shown == "within"].index]).all()


def test_no_missing_values(site):
    # allow_nan=False fails on NaN; "null" would show up as an empty card.
    for part in site.values():
        assert "null" not in json.dumps(part, allow_nan=False)


def test_lists_only_point_at_fair_rows(site):
    data, page = site["map"], site["page"]
    for group in page["spots"].values():
        for row, _, _ in group["spots"]:
            assert "Arterial" in data["classes"][data["c"][row]]
            assert data["v"][row] > 0
    for row in page["shading"]["rows"]:
        assert "Arterial" in data["classes"][data["c"][row]]
        assert str(row) in site["who"]["rows"]  # who.json holds reliable rows only
    for row in page["next"]:
        assert data["v"][row] == 0


def test_neighbourhood_belongs_to_the_stretch_not_the_street(site, ids):
    """Huron St runs from University into the Annex, so one name per street is wrong."""
    data = site["map"]
    street = next(i for i, s in enumerate(data["streets"]) if s[0] == "Huron St")
    roads = gpd.read_parquet(config.PROCESSED / "roads.parquet")
    hoods = gpd.read_parquet(config.PROCESSED / "hoods.parquet").to_crs(roads.crs)
    seen = set()
    for row in np.flatnonzero(np.array(data["n"]) == street):
        middle = roads.geometry.iloc[row].interpolate(0.5, normalized=True)
        inside = hoods.name[hoods.contains(middle)]
        assert data["hoods"][data["h"][row]] == inside.iloc[0]
        seen.add(inside.iloc[0])
    assert len(seen) > 1


def test_intersection_estimates_only_where_there_is_no_street_count(site):
    found = site["page"]["intersection"]
    assert found
    for row, (volume, year) in found.items():
        assert site["map"]["v"][int(row)] == 0
        assert volume > 0
        assert 1990 < year < 2100


def test_counted_but_unusable_is_not_called_never_counted(site, ids):
    rows = site["page"]["unusable"]
    assert 219 in set(ids.iloc[rows])  # Donlea Dr: counted on a weekend only
    assert all(site["map"]["v"][row] == 0 for row in rows)


def test_outline_has_the_streets_on_land_and_the_harbour_as_water(site):
    def points(packed):
        return np.asarray(packed).reshape(-1, 2).cumsum(axis=0) / build_page.COORD_SCALE

    land = shapely.union_all([shapely.Polygon(points(ring)) for ring in site["map"]["land"]])
    middles = [points(line)[len(line) // 4] for line in site["map"]["g"]]
    # The rest are bridges over the harbour's edge and roads along the city limits.
    assert shapely.contains_xy(land, middles).mean() > 0.99
    assert not shapely.contains_xy(land, -79.378, 43.633)  # middle of the Inner Harbour
    assert shapely.contains_xy(land, -79.3785, 43.6205)  # Centre Island
