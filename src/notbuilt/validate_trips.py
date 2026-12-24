"""Check who-goes-where against real trips and the census, and write reports/trips.json.

Rides: for each home ward, how much do our drivers' destination wards overlap with where
real weekday-morning ride-hail trips go? Scored on odd-numbered wards, because the even
ones helped choose the trip distance (though we had seen the odd-ward scores by then).
Census: how long do car drivers say they commute?

Rides are short hops and station trips as well as commutes, and the census times include
parking and walking to the car. Neither is the truth, and they disagree.
"""

import json

import numpy as np
import openpyxl
import pandas as pd
from scipy.optimize import nnls

from notbuilt import config
from notbuilt.network import load_city
from notbuilt.prepare import census_value
from notbuilt.simulate import DECAY_PER_MINUTE, gravity_trips, travel_minutes

OLD_DECAY = 0.08  # what we used before looking at any real trips
ODD_WARDS = np.arange(25) % 2 == 0  # wards 1, 3, 5... (row 0 is ward 1)
DURATION = "Total - Commuting duration"
BINS = ["Less than 15 minutes", "15 to 29 minutes", "30 to 44 minutes", "45 to 59 minutes",
        "60 minutes and over"]  # fmt: skip
BIN_MINUTES = np.array([9, 22, 37, 52, 72])  # a typical time inside each bin
MODE = "Total - Main mode of commuting"
MODES = ["Car, truck or van - as a driver", "Car, truck or van - as a passenger",
         "Public transit", "Walked", "Bicycle", "Other method"]  # fmt: skip


def by_ward(values, ward):
    """Add up a home-by-destination table into a 25 by 25 ward table."""
    table = np.zeros((25, 25))
    np.add.at(table, (ward[:, None], ward[None, :]), values)
    return table


def overlap(ours, real, rows):
    """Share of trips that go to the same ward in both tables, averaged over home wards."""
    a = ours / ours.sum(axis=1, keepdims=True)
    b = real / real.sum(axis=1, keepdims=True)
    return float(np.average(np.minimum(a, b).sum(axis=1)[rows], weights=ours.sum(axis=1)[rows]))


def census_driver_minutes(path):
    """Average commute of car drivers, estimated from 158 neighbourhoods.

    The census gives times for all commuters together. Areas with more drivers have different
    times, so a least-squares fit can pull the driver part out. It is a rough estimate.
    """
    book = openpyxl.load_workbook(path, read_only=True)
    rows = list(book["hd2021_census_profile"].iter_rows(values_only=True))

    def table(section, labels):
        heading = next(str(r[0]) for r in rows if str(r[0]).startswith(section))
        return np.array([census_value(rows, heading, label) for label in labels], float).T

    times, modes = table(DURATION, BINS), table(MODE, MODES)
    people = modes.sum(axis=1)
    weight = np.sqrt(people)
    mean = times @ BIN_MINUTES / times.sum(axis=1)
    return float(nnls(modes / people[:, None] * weight[:, None], mean * weight)[0][0])


def main():
    city = load_city()
    places = city["places"]
    rides = pd.read_parquet(config.PROCESSED / "rides.parquet")
    real, real_minutes = np.zeros((25, 25)), np.zeros((25, 25))
    at = (rides.from_ward - 1, rides.to_ward - 1)
    real[at], real_minutes[at] = rides.trips, rides.minutes

    minutes = travel_minutes(city["net"], places)
    home = places["hood"] >= 0
    inside = np.ix_(home, home)
    ward = places["ward"][home] - 1
    ours_minutes = np.where(np.isfinite(minutes[inside]), minutes[inside], 0)

    # How slow real morning traffic is compared with our assumed speeds.
    drivers = np.repeat(places["drivers"][home][:, None], home.sum(), axis=1)
    pair = by_ward(drivers * ours_minutes, ward) / by_ward(drivers, ward)
    apart = ~np.eye(25, dtype=bool) & (real > 200)
    ratio, weight = real_minutes[apart] / pair[apart], real[apart]
    order = np.argsort(ratio)
    middle = np.searchsorted(np.cumsum(weight[order]), weight.sum() / 2)
    slowdown = float(ratio[order][middle])

    results = {}
    for name, decay in (("before", OLD_DECAY), ("after", DECAY_PER_MINUTE)):
        trips = gravity_trips(minutes, places, decay)[inside]
        results[name] = {
            "decay_per_minute": decay,
            "ride_overlap_odd_wards": round(overlap(by_ward(trips, ward), real, ODD_WARDS), 3),
            "ride_overlap_even_wards": round(overlap(by_ward(trips, ward), real, ~ODD_WARDS), 3),
            "mean_in_city_drive_minutes": round(
                float((trips * ours_minutes).sum() / trips.sum() * slowdown), 1
            ),
        }
    before, after = results["before"], results["after"]
    # To judge the overlap: what if our drivers ignored distance and spread out like all rides do?
    everywhere = np.outer(by_ward(trips, ward).sum(axis=1), real.sum(axis=0))
    no_distance = overlap(everywhere, real, ODD_WARDS)
    census = census_driver_minutes(config.RAW / "census_profiles.xlsx")
    report = {
        "line": (
            f"By destination ward, our simulated drivers now overlap real weekday morning "
            f"ride-hail trips by {after['ride_overlap_odd_wards']:.0%}, up from "
            f"{before['ride_overlap_odd_wards']:.0%}, on wards that did not set the distance (we had "
            f"seen their scores). A guess that ignores distance gets {no_distance:.0%}. Our trips "
            f"average {after['mean_in_city_drive_minutes']:.0f} minutes inside the city; census "
            f"drivers report about {census:.0f}, so ours may now be somewhat short."
        ),
        "ride_overlap_if_distance_is_ignored": round(no_distance, 3),
        "census_driver_commute_minutes": round(census, 1),
        "real_ride_minutes_over_our_minutes": round(slowdown, 2),
        "rides": "City of Toronto ride-hail trips, weekdays 6 to 10 am, September to November 2025",
        **results,
    }
    config.REPORTS.mkdir(exist_ok=True)
    (config.REPORTS / "trips.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
