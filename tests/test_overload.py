import numpy as np
import pandas as pd
import pytest

from notbuilt import exam, overload


def test_chance_is_the_share_of_past_misses_that_reach_the_limit():
    # Past counts were 0.5, 1, 1.5, 3 and 4 times the estimate. From 1,000, only 3x and 4x pass 2,500.
    errors = np.log([4, 0.5, 1, 3, 1.5])
    assert overload.chance_over(np.log([1000]), 2500, errors) == pytest.approx([0.4])
    low, high = overload.chance_over(np.log([10, 1e6]), 2500, errors)
    assert (low, high) == (0, 1)


def test_chance_uses_misses_from_streets_with_the_same_evidence():
    past = pd.DataFrame({"official_class": "Local", "estimate": np.log(1000.0)}, index=range(4))
    past["evidence"] = ["road only", "road only", "intersection count", "intersection count"]
    past["log_volume"] = np.log([500, 4000, 900, 1100])
    streets = past.iloc[[0, 2]].assign(estimate=np.log(2000.0))
    assert overload.chances(streets, past).tolist() == [0.5, 0.0]


def test_hit_rate_follows_the_weights():
    scored = pd.DataFrame(
        {"over": [True, False, True], "model": [0.9, 0.5, 0.1], "weight": [1, 2, 1]}
    )
    # Half of the weight is the first street (over) plus half of the second (not over).
    assert exam.hit_rate(scored, "model", 0.5) == pytest.approx(0.5)


def test_locked_streets_stay_locked_when_the_city_file_changes():
    ids = np.loadtxt(exam.LOCKED_STREETS, dtype=int)
    assert len(ids) == len(set(ids)) == 3492
    # Another order, one locked street gone and a new street added.
    rows = np.array([-1, *ids[:0:-1]])
    assert exam.locked_quarter(rows).tolist() == [False] + [True] * 3491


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


def test_an_estimate_above_every_street_count_of_its_class_is_not_shown():
    streets = pd.DataFrame(
        {
            "official_class": ["Local"] * 3 + ["Collector"],
            "volume": [9000.0, None, None, 20000.0],
            "intersection_volume": [None, 8000.0, 37600.0, 15000.0],
        }
    )
    streets["segment_id"] = [1, 2, 3, 4]
    nothing_odd = pd.Series({2: 0.5})
    assert overload.believable(streets, nothing_odd).tolist() == [True, True, False, True]
    assert overload.believable(streets, pd.Series({2: 8.7})).tolist() == [True, False, False, True]


def test_a_side_street_is_compared_with_the_busiest_main_road_at_its_corner():
    roads = pd.DataFrame({
        "segment_id": [1, 2, 3, 4],
        "official_class": ["Local", "Minor Arterial", "Minor Arterial", "Local"],
    })
    corners = pd.DataFrame({"segment_id": [1, 2, 3, 4], "node": [9, 9, 9, 5], "cars": [6763, 777, 90, 50]})
    times = overload.main_road_cars(corners, roads)
    assert times[1] == pytest.approx(6763 / 777)
    assert np.isnan(times[4])  # no main road at this corner, so nothing to compare with


@pytest.mark.parametrize(
    ("rule", "lead", "words"),
    [
        (71, [3, 18], "The simple rule did better here."),
        (71, [0, 18], "The simple rule did better here, though its lead could be small."),
        (50, [-20, -2], "The model did better here."),
        (61, [-8, 8], "They tie."),
    ],
)
def test_the_area_sentence_names_whoever_really_did_better(rule, lead, words):
    hits = {"model": 61, "without_intersections": 23, "counts_only_rule": rule}
    assert words in overload.area_sentence(hits, lead)
