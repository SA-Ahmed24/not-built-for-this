import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, box

from notbuilt import model
from notbuilt.config import CRS_METRES


@pytest.fixture
def city(monkeypatch):
    """600 counted roads on a 12 km square, with traffic that depends on one input plus noise."""
    monkeypatch.setattr(model, "SETTINGS", [{"max_iter": 40, "max_leaf_nodes": 4}])  # quick
    rng = np.random.default_rng(0)
    X = pd.DataFrame(rng.uniform(0, 12_000, (600, 2)), columns=["x", "y"])
    X["class_rank"] = rng.integers(3, 6, 600)
    y = 10 - X["class_rank"].to_numpy() + rng.normal(0, 0.3, 600)
    names = np.array([f"Street {i}" for i in rng.integers(0, 80, 600)])
    return X, y, np.where(X["class_rank"] == 5, "Local", "Collector"), names


def test_folds_keep_blocks_and_streets_apart(city):
    X, _, _, names = city
    blocks = model.block_ids(X["x"], X["y"])
    for kind, groups in [
        ("street", [names]),
        ("blocks", [blocks]),
        ("blocks_and_street", [blocks, names]),
    ]:
        folds = model.make_folds(kind, X, names)
        assert sorted(np.concatenate([test for _, test in folds])) == list(range(600))
        for train, test in folds:
            for group in groups:
                assert not set(group[train]) & set(group[test])


def test_held_out_answers_cannot_reach_the_model(city):
    """Changing the counts in one fold must not change that fold's own predictions or range."""
    X, y, classes, names = city
    before, _ = model.validate("blocks", X, y, classes, names)
    changed = np.where(before["fold"] == 0, y + 5, y)
    after, _ = model.validate("blocks", X, changed, classes, names)
    first = before["fold"] == 0
    columns = ["model", "linear", "class_median", "factor"]
    pd.testing.assert_frame_equal(before.loc[first, columns], after.loc[first, columns])


def test_range_covers_about_80_percent(city):
    held_out, _ = model.validate("blocks", *city)
    assert 0.74 < model.coverage(held_out)["actual"] < 0.86


def test_range_factor_uses_the_right_rank():
    # 9 errors: rank ceil(10 * 0.8) = 8, so the 8th smallest, whatever the sign.
    errors = np.log([1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 2.0, 9.0]) * [1, -1, 1, -1, 1, -1, 1, -1, 1]
    assert model.range_factors(errors, ["Local"] * 9)["Local"] == pytest.approx(2.0)


def test_score_on_known_errors():
    actual = pd.Series(np.log([100.0, 1000.0, 1000.0]))
    guess = pd.Series(np.log([100.0, 1400.0, 3000.0]))
    result = model.score(actual, guess, pd.Series(["Local"] * 3))
    assert result["median_abs_pct_error"] == pytest.approx(40)
    assert result["within_factor_1.5"] == result["within_factor_2"] == pytest.approx(0.667)


def test_confidence_needs_a_narrow_range_and_enough_counts():
    factors = {"Expressway": 1.5, "Major Arterial": 1.6, "Local": 2.6}
    n_counts = {"Expressway": 35, "Major Arterial": 3000, "Local": 6000}
    labels = {c: model.confidence_label(c, factors, n_counts) for c in factors}
    assert labels == {"Expressway": "low", "Major Arterial": "medium", "Local": "low"}


def test_features_describe_the_road_ends():
    """A-B is an arterial. B-C is a local street that meets it. C is a dead end."""
    roads = gpd.GeoDataFrame(
        {
            "segment_id": [10, 20],
            "name": ["Main St", "Side St"],
            "road_class": ["Major Arterial", "Local"],
            "from_node": [1, 2],
            "to_node": [2, 3],
            "oneway": [0, -1],
            "length_m": [100.0, 50.0],
        },
        geometry=[LineString([(0, 0), (100, 0)]), LineString([(100, 0), (100, 50)])],
        crs=CRS_METRES,
    )
    hoods = gpd.GeoDataFrame(
        {"population": [500], "jobs": [100]}, geometry=[box(-500, -500, 500, 500)], crs=CRS_METRES
    )
    flows = pd.DataFrame({"segment_id": [20, 10], "flow_nav": [0, 99], "flow_varied": [0, 9]})
    f = model.build_features(roads, hoods, flows)
    assert list(f["best_class_touching"]) == [5, 2]  # each road sees the other one's class
    assert list(f["roads_at_ends_min"]) == [0, 0] and list(f["roads_at_ends_max"]) == [1, 1]
    assert list(f["is_oneway"]) == [0, 1]
    assert f["people_per_km2"].tolist() == [500, 500]
    assert np.allclose(f["log_flow_nav"], np.log1p([99, 0]))  # matched by id, not by position
