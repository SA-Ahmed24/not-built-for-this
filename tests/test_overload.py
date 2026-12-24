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


def street_table(names, xy, volume=1000.0):
    table = pd.DataFrame(xy, columns=["x", "y"]).assign(name=names, volume=volume)
    return table.assign(official_class="Local", road_class="Local", limit=2500)


def test_nearby_count_uses_the_same_street_but_never_its_twin():
    known = street_table(["A", "A", "B"], [[0, 0], [400, 0], [0, 1]])
    streets = street_table(["A", "A", "C", "Unnamed"], [[300, 0], [2000, 0], [0, 0], [0, 0]])
    found, metres = overload.nearest_same_street(streets, known, [0.5, 2.0, 9.0])
    assert found[0] == 2.0 and metres[:2].tolist() == [100, 1600]  # not B's count, though closer
    assert np.isnan(found[2:]).all()  # no count on C, and Unnamed is not one street
    # A counted street must never be scored with its own count, or its other side's.
    own, _ = overload.nearest_same_street(known, known, [0.5, 2.0, 9.0])
    assert own[:2].tolist() == [2.0, 0.5] and np.isnan(own[2])
    twin, _ = overload.nearest_same_street(street_table(["A"], [[380, 0]]), known, [0.5, 2, 9])
    assert twin[0] == 0.5


def test_hit_rate_follows_the_weights():
    scored = pd.DataFrame(
        {"over": [True, False, True], "model": [0.9, 0.5, 0.1], "weight": [1, 2, 1]}
    )
    # Half of the weight is the first street (over) plus half of the second (not over).
    assert overload.hit_rate(scored, "model", 0.5) == pytest.approx(0.5)


def test_status_follows_the_contract():
    streets = pd.DataFrame(
        {
            "limit": 2500,
            "volume": [2501, 2500, 9000] + [np.nan] * 3,
            "year": pd.array([2025, 2016, 2014, None, None, None], dtype="Int64"),
            "chance_over": [np.nan] * 3 + [0.1, 0.4, 0.9],
        }
    )
    # One street was counted in 2025, so the list holds one. It takes the highest chance.
    assert overload.add_status(streets)["status"].tolist() == [
        "over", "within", "old_count", "not_counted", "not_counted", "check_first",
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


def test_hidden_streets_cannot_influence_their_own_chance(monkeypatch):
    """Changing the counts in one fold must not change the chances given in that fold."""
    monkeypatch.setitem(overload.TREES, "max_iter", 10)  # quick
    rng = np.random.default_rng(0)
    names = [f"Street {i}" for i in rng.integers(0, 60, 400)]
    known = street_table(names, rng.uniform(0, 3000, (400, 2)), rng.uniform(500, 6000, 400))
    known["official_class"] = rng.choice(["Local", "Collector", "Pending"], 400)
    known["limit"] = known["official_class"].map(overload.LIMITS)
    known["log_volume"] = np.log(known["volume"])
    X = known[["x", "y"]].assign(best_class_touching=3, street_km=1.0)
    rows = np.arange(400)
    folds = [(rows[100:], rows[:100]), (rows[:100], rows[100:])]
    before = overload.score_hidden(X, known, folds)
    assert set(before["official_class"]) == {"Local", "Collector"}  # no guideline for Pending
    changed = known.copy()
    changed.loc[:99, ["volume", "log_volume"]] = known[["volume", "log_volume"]] * 1.2
    after = overload.score_hidden(X, changed, folds)
    pd.testing.assert_series_equal(before.loc[:99, "model"], after.loc[:99, "model"])
    assert not before.loc[100:, "model"].equals(after.loc[100:, "model"])
