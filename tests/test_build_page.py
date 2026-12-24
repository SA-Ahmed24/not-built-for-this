"""Checks on what the website is given, using the real pipeline outputs."""

import json

import pandas as pd
import pytest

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
    for row in page["beside"] + page["next"]["model"]:
        assert data["v"][row] == 0
