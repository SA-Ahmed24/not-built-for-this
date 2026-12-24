import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, box

from notbuilt import model
from notbuilt.config import CRS_METRES, PROCESSED
from notbuilt.exam import locked_quarter


@pytest.fixture
def city(monkeypatch):
    """500 counted roads on a 6 km square. Traffic depends on the road class plus noise."""
    monkeypatch.setattr(model, "TREES", {"max_iter": 30, "max_leaf_nodes": 4})  # quick
    monkeypatch.setattr(model, "BLOCK_M", 1000)  # enough squares to hide areas in a small city
    rng = np.random.default_rng(0)
    known = pd.DataFrame(rng.uniform(0, 6000, (500, 2)), columns=["x", "y"])
    known["road_class"] = known["official_class"] = rng.choice(["Local", "Collector"], 500)
    known["name"] = [f"Street {i}" for i in rng.integers(0, 150, 500)]
    known["segment_id"] = np.arange(500)
    known["log_volume"] = 7 + (known["road_class"] == "Collector") + rng.normal(0, 0.4, 500)
    known["volume"] = np.exp(known["log_volume"])
    corner = pd.Series(known["log_volume"] + 0.1).where(known.index % 3 == 0)  # a third have one
    known["corner_newest"], known["corner_year"] = corner, corner.notna() * 2020.0
    known["corner_ends"] = 1
    corners = known[corner.notna()].assign(log_volume=corner)
    X = known[["x", "y"]].assign(class_rank=(known["road_class"] == "Local") * 1)
    return X, known, corners


def test_area_folds_keep_squares_and_streets_apart(city):
    X, known, _ = city
    names, squares = known["name"].to_numpy(), model.block_ids(X["x"], X["y"])
    folds = model.area_folds(X, names, 3)
    assert sorted(np.concatenate([test for _, test in folds])) == list(range(500))
    for train, test in folds:
        assert not set(squares[train]) & set(squares[test])
        assert not set(names[train]) & set(names[test])


def test_no_locked_road_is_ever_scored(city, monkeypatch):
    X, known, _ = city
    locked = np.arange(0, 500, 4)
    monkeypatch.setattr(model, "locked_quarter", lambda ids: np.isin(ids, locked))
    for folds in model.exam_folds(X, known).values():
        used = np.concatenate([rows for fold in folds for rows in fold])
        assert not set(known["segment_id"].iloc[used]) & set(locked)
        tested = np.concatenate([test for _, test in folds])
        assert len(tested) == len(set(tested)) == 375  # every other road, once


@pytest.mark.skipif(not (PROCESSED / "exam.parquet").exists(), reason="needs the city data")
def test_no_locked_road_is_in_the_exam_file():
    scored = pd.read_parquet(PROCESSED / "exam.parquet")
    assert not locked_quarter(scored["segment_id"]).any()


def test_hidden_counts_cannot_reach_their_own_estimate(city):
    """Changing the counts in one fold must not change anything predicted for that fold."""
    X, known, corners = city
    rows = np.arange(500)
    folds = [(rows[150:], rows[:150]), (rows[:150], rows[150:])]
    before = model.predict_hidden(X, known, corners, folds)
    changed = known.copy()
    changed.loc[:149, "log_volume"] += 5
    changed.loc[:149, "volume"] *= np.exp(5)
    after = model.predict_hidden(X, changed, corners, folds)
    columns = ["estimate", "class_median", "neighbour_load", "evidence"]
    pd.testing.assert_frame_equal(before.loc[:149, columns], after.loc[:149, columns])
    assert not before.loc[150:, "estimate"].equals(after.loc[150:, "estimate"])


def test_only_quiet_streets_without_a_near_street_count_are_blended():
    inputs = pd.DataFrame(
        {
            "corner_year": [2020, 2020, 2020, 2011, 2020],
            "street_same_m": [np.nan, 900, 100, 900, 900],
        }
    )
    roads = pd.DataFrame(
        {"official_class": ["Local"] * 4 + ["Major Arterial"], "corner_newest": 8.0}
    )
    # The trees say 7 and the intersection says 8. Moved 30%: no count on the street, or only a
    # far one. Not moved: a near one, an old intersection count, a main road.
    assert model.blend(np.full(5, 7.0), inputs, roads).tolist() == pytest.approx(
        [7.3, 7.3, 7, 7, 7]
    )
    # Without intersection counts there is nothing to blend.
    unseen = inputs.drop(columns="corner_year")
    assert model.blend(np.full(5, 7.0), unseen, roads).tolist() == [7] * 5


def street_table(names, xy):
    return pd.DataFrame(xy, columns=["x", "y"]).assign(name=names)


def test_nearby_count_uses_the_same_street_but_never_its_twin():
    known = street_table(["A", "A", "B"], [[0, 0], [400, 0], [0, 1]])
    streets = street_table(["A", "A", "C", "Unnamed"], [[300, 0], [2000, 0], [0, 0], [0, 0]])
    closest, metres, average = model.same_street(streets, known, [0.5, 2.0, 9.0])
    assert closest[0] == 2.0 and metres[:2].tolist() == [100, 1600]  # not B's count, though closer
    assert 1.25 < average[0] < 2.0  # both counts on A, the closer one trusted more
    assert np.isnan(closest[2:]).all()  # no count on C, and Unnamed is not one street
    # A counted street must never be scored with its own count, or its other side's.
    own, _, _ = model.same_street(known, known, [0.5, 2.0, 9.0])
    assert own[:2].tolist() == [2.0, 0.5] and np.isnan(own[2])
    twin, _, _ = model.same_street(street_table(["A"], [[380, 0]]), known, [0.5, 2, 9])
    assert twin[0] == 0.5


def test_evidence_prefers_a_recent_intersection_count():
    inputs = pd.DataFrame(
        {"corner_year": [2020, 2011, 2011, np.nan], "street_same_m": [100, 100, np.nan, 900]}
    )
    assert model.evidence(inputs).tolist() == [
        "intersection count", "count on the same street", "road only", "road only",
    ]  # fmt: skip


def hidden_rows(ratios, evidence="road only"):
    """Hidden roads whose true count is `ratio` times an estimate of 1,000."""
    n = len(ratios)
    table = pd.DataFrame({"segment_id": range(n), "road_class": "Local", "evidence": evidence})
    return table.assign(estimate=np.log(1000.0), log_volume=np.log(1000 * np.asarray(ratios)))


def test_range_factor_uses_the_right_rank():
    # 9 errors: rank ceil(10 * 0.8) = 8, so the 8th smallest, whether too high or too low.
    rows = hidden_rows([1.1, 1 / 1.2, 1.3, 1 / 1.4, 1.5, 1 / 1.6, 1.7, 1 / 2, 9])
    # Nine roads are too few for a range of their own, so every kind shares the class's.
    assert list(model.range_factors(rows).values()) == pytest.approx([2.0] * 3)
    sure = hidden_rows([1.2] * 60, "intersection count")
    factors = model.range_factors(pd.concat([rows, sure]))
    assert factors["Local", "intersection count"] == pytest.approx(1.2)


def test_score_on_known_errors():
    rows = hidden_rows([1, 1 / 1.4, 1 / 3])
    result = model.score(rows)
    assert result["median_abs_pct_error"] == pytest.approx(40)
    assert result["within_factor_2"] == pytest.approx(0.667)


def test_counted_roads_show_the_estimate_made_while_hidden(monkeypatch):
    monkeypatch.setattr(model, "MEDIUM_MIN_COUNTS", 2)
    hidden = hidden_rows([1.5, 1.5])
    everywhere = pd.DataFrame({"segment_id": [0, 1, 2], "road_class": "Local"})
    everywhere = everywhere.assign(estimate=np.log(7.0), evidence="road only")
    table = model.make_predictions(everywhere, everywhere, hidden)
    assert table["predicted_volume"].tolist() == pytest.approx([1000, 1000, 7])
    assert table["observed_volume"].tolist()[:2] == pytest.approx([1500, 1500])
    assert table["confidence"].tolist() == ["counted", "counted", "medium"]
    assert table["high"][2] == pytest.approx(10.5)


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
