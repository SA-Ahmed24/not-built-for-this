import numpy as np
import pandas as pd
import pytest

from notbuilt import overload


def test_chance_is_the_share_of_past_misses_that_reach_the_limit():
    # Past counts were 0.5, 1, 1.5, 3 and 4 times the estimate. From 1,000, only 3x and 4x pass 2,500.
    errors = np.log([4, 0.5, 1, 3, 1.5])
    assert overload.chance_over(np.log([1000]), 2500, errors) == pytest.approx([0.4])
    low, high = overload.chance_over(np.log([10, 1e6]), 2500, errors)
    assert (low, high) == (0, 1)


def test_nearby_count_uses_the_same_street_but_never_its_twin():
    counted = (["A", "A", "B"], np.array([[0, 0], [400, 0], [0, 1]]), np.array([0.5, 2.0, 9.0]))
    xy = np.array([[300, 0], [2000, 0], [0, 0], [0, 0]])
    found, metres = overload.nearest_same_street(["A", "A", "C", "Unnamed"], xy, *counted)
    assert found[0] == 2.0 and metres[:2].tolist() == [100, 1600]  # not B's count, though closer
    assert np.isnan(found[2:]).all()  # no count on C, and Unnamed is not one street
    # A counted street must never be scored with its own count, or its other side's.
    own, _ = overload.nearest_same_street(*counted[:2], *counted)
    assert own[:2].tolist() == [2.0, 0.5] and np.isnan(own[2])
    twin, _ = overload.nearest_same_street(["A"], np.array([[380, 0]]), *counted)
    assert twin[0] == 0.5


def test_hits_count_the_over_streets_among_the_top_picks(monkeypatch):
    monkeypatch.setattr(overload, "TOP", (2,))
    scored = pd.DataFrame({"over": [True, False, True, True], "model": [0.9, 0.8, 0.1, 0.2]})
    assert overload.hits(scored, "model")["top_2"] == {
        "over": 1, "hit_rate": 0.5, "share_found": 0.333,
    }  # fmt: skip


def test_status_follows_the_contract():
    streets = pd.DataFrame(
        {
            "limit": 2500,
            "counted_volume": [2501, 2500, 9000] + [np.nan] * 3,
            "year": pd.array([2025, 2016, 2014, None, None, None], dtype="Int64"),
            "chance_over": [np.nan] * 3 + [0.1, 0.4, 0.9],
            "nearby_load": [np.nan] * 5 + [0.3],
        }
    )
    # One street was counted in 2025, so the list holds one. The 0.9 has a count nearby.
    assert overload.add_status(streets)["status"].tolist() == [
        "over", "within", "old_count", "not_counted", "check_first", "not_counted",
    ]  # fmt: skip


def test_odd_cases_follow_the_two_rules():
    roads = pd.DataFrame(
        {
            "name": ["Big St", "Big St", "Quiet Ave"],
            "official_class": ["Major Arterial", "Local", "Local"],
            "length_m": [900, 30, 200],
        }
    )
    table = pd.DataFrame({"name": ["Big St", "Quiet Ave", "Quiet Ave"], "count_days": [3, 1, 3]})
    reasons = overload.odd_reason(table, roads)
    assert "main road" in reasons[0] and "one day" in reasons[1] and reasons[2] == ""


def test_hidden_streets_cannot_influence_their_own_score(monkeypatch):
    """Changing the counts in one fold must not change the chances given in that fold."""
    monkeypatch.setitem(overload.TREES, "max_iter", 10)  # quick
    rng = np.random.default_rng(0)
    n = 400
    X = pd.DataFrame(rng.uniform(0, 12_000, (n, 2)), columns=["x", "y"])
    X["best_class_touching"], X["street_km"] = 3, 1.0
    kinds = rng.choice(["Local", "Collector", "Pending"], n)
    counted = pd.DataFrame(
        {
            "official_class": kinds,
            "name": [f"Street {i}" for i in rng.integers(0, 350, n)],
            "daily_volume": rng.uniform(500, 12_000, n),
        }
    )
    before = overload.score_hidden_streets(X, counted)
    assert len(before) == (kinds != "Pending").sum()  # the guideline does not cover Pending
    first = overload.make_folds(X, counted["name"].to_numpy())[0][1]
    changed = counted.copy()
    changed.loc[first, "daily_volume"] *= 5
    after = overload.score_hidden_streets(X, changed)
    same = before["fold"] == 0
    columns = ["model", "classifier"]
    pd.testing.assert_frame_equal(before.loc[same, columns], after.loc[same, columns])
    assert not before.loc[~same, "model"].equals(after.loc[~same, "model"])
