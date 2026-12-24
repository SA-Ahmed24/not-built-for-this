import pandas as pd
import pytest

from sameroads.prepare import build_counts, census_value, move_jobs, road_class


def test_road_class_maps_ramps_and_drops_non_roads():
    assert road_class("Major Arterial Ramp") == "Ramp"
    assert road_class("Pending") == "Local"
    assert road_class("Laneway") is None
    assert road_class("Trail") is None


# The same label sits under two headings, as in the real census sheet.
SHEET = [
    ("Total - Ages of everyone", 100, 200),
    ("  65 years and over", 10, 20),
    ("Total - Ages of immigrants", 50, 60),
    ("  65 years and over", 1, 2),
]


def test_census_value_picks_the_row_under_the_right_heading():
    value = census_value(SHEET, "Total - Ages of immigrants", "65 years and over")
    assert list(value) == [1, 2]


def test_census_value_fails_loudly_when_the_row_is_missing():
    with pytest.raises(LookupError):
        census_value(SHEET, "Total - Something else", "65 years and over")


def test_moving_jobs_to_split_areas_keeps_the_total():
    jobs_old = pd.Series({1: 900.0, 2: 500.0})
    parent = pd.Series([1, 1, 2])  # old area 1 was split in two
    jobs = move_jobs(jobs_old, parent, weight=pd.Series([10.0, 20.0, 7.0]))
    assert list(jobs) == [300.0, 600.0, 500.0]
    assert jobs.sum() == jobs_old.sum()


def test_build_counts_drops_only_implausible_values():
    roads = pd.DataFrame(
        {"segment_id": [1, 2, 3, 4], "road_class": ["Local", "Local", "Major Arterial", "Local"]}
    )
    midblock = pd.DataFrame(
        {
            "centreline_id": [1, 2, 3, 4, 99],
            "avg_weekday_daily_vol": [57000.0, 40.0, 200.0, 800.0, 800.0],
            "latest_count_date_start": "2014-05-01",
            "latest_count_duration": 72,
            "latest_count_type": "ATR_VOLUME",
        }
    )
    counts = build_counts(midblock, roads)
    # a quiet street (40) stays; the impossible local, the dead arterial and unknown road go
    assert list(counts["segment_id"]) == [2, 4]
    assert list(counts["count_days"]) == [3, 3]
