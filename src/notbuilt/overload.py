"""Which quiet streets carry more cars than the city's guideline, and which should be counted next?

Counted streets are simply compared with the guideline. For the others, model.py gives an estimate
and this file turns it into a chance of being over, using how wrong the model was before.
"""

import json

import numpy as np
import pandas as pd

from notbuilt.config import LIMITS, PROCESSED, RECENT_YEAR, REPORTS
from notbuilt.exam import (
    CHANCE_BINS,
    FACTOR_OF_2,
    RESAMPLES,
    SEED,
    compare,
    match_weights,
    recount_agreement,
    said_and_happened,
    verdicts,
)  # fmt: skip
from notbuilt.model import PREDICT_YEAR, load_inputs, nearby_facts

NEWEST_YEAR = 2022  # for the headline: counts taken after the pandemic closures
# 458 is one year of city counting. Both were fixed before looking at any result.
PICKS = (458, 1114)
# A side street with more than this many times the cars of every main road at its corner was
# probably mislabelled in the count. Downtown streets that really are busier, by the city's own
# street counts, reach 2.5. The next one up, 3.6, is wrong by its street count (Eccleston Dr).
MAX_TIMES_MAIN_ROAD = 3
HIGH_CHANCE = 0.20  # above this, a chance needs real evidence before the page may show it
# The locked quarter was opened twice. This is what it said the first time, kept for the record.
FIRST_OPENING = {
    "458_picks": {
        "model": 0.6, "without_intersections": 0.581, "neighbour_rule": 0.488,
        "counts_only_rule": 0.538,
    },
    "1114_picks": {
        "model": 0.479, "without_intersections": 0.422, "neighbour_rule": 0.427,
        "counts_only_rule": 0.455,
    },
}  # fmt: skip
WHY_TWICE = (
    "A data bug, not tuning. At diagonal intersections some side streets were given the traffic of "
    "the main road. We dropped the intersections where the sides are unclear, using the shape of "
    "the roads only, changed nothing else in the method, and scored the locked streets again."
)
PLANS = ["model", "without_intersections", "neighbour_rule", "counts_only_rule"]


def chance_over(log_volume, limit, misses):
    """The share of the model's past misses that would push this estimate over the limit.

    Example: the estimate is 1,250 and the limit 2,500. If 8% of streets the model had not seen
    carried more than double their estimate, the chance is 8%.
    """
    needed = np.log(limit) - np.asarray(log_volume)
    return 1 - np.searchsorted(np.sort(misses), needed, side="right") / len(misses)


def chances(streets, past, column="estimate", evidence="evidence"):
    """Chance of being over for each street, from the misses on `past` streets of the same class
    with the same kind of evidence. An intersection count makes the misses much smaller."""
    miss = (past["log_volume"] - past[column]).groupby([past["official_class"], past[evidence]])
    result = pd.Series(np.nan, streets.index)
    for key, rows in streets.groupby(["official_class", evidence]):
        result[rows.index] = chance_over(rows[column], LIMITS[key[0]], miss.get_group(key))
    return result


def mark(rows, past, uncounted, corner_load):
    """Turn hidden streets into a marked exam: chance given, what happened, and simple rules.

    `past` holds the misses used for the chances. A group never uses its own streets' misses.
    """
    rows = rows[rows["official_class"].isin(LIMITS)].copy()
    rows["over"] = rows["log_volume"] > np.log(rows["official_class"].map(LIMITS))
    for frame in (rows, past):  # the older model could not see intersections
        near = frame["neighbour_load"].notna()
        frame["old_evidence"] = np.where(near, "count on the same street", "road only")
    parts = []
    for _, group in rows.groupby("fold"):
        known = past[~past["segment_id"].isin(group["segment_id"])]
        old = chances(group, known, "without_intersections", "old_evidence")
        parts.append(group.assign(model=chances(group, known), without_intersections=old))
    rows = pd.concat(parts).sort_index()
    # Two rules without AI: how full is the street next door, and the same but trusting an
    # intersection count of the street itself first.
    rows["neighbour_rule"] = rows["neighbour_load"].fillna(0)
    own = rows["segment_id"].map(corner_load)
    rows["counts_only_rule"] = own.fillna(rows["neighbour_rule"])
    return rows.assign(weight=match_weights(rows, uncounted))


def main_road_cars(corners, roads):
    """The busiest main road at the corners each street touches, in cars seen during the count."""
    arterial = roads.loc[roads["official_class"].str.endswith("Arterial"), "segment_id"]
    busiest = corners[corners["segment_id"].isin(arterial)].groupby("node")["cars"].max()
    beside = corners.assign(main=corners["node"].map(busiest), ratio=lambda c: c["cars"] / c["main"])
    return beside.groupby("segment_id")["ratio"].max()


def believable(streets, times_main_road):
    """Whether an intersection estimate may be shown. Two signs of a mix-up at the corner:

    it is above the highest street count the city ever took on that class of street, or the side
    street seems to carry far more cars than every main road it meets there.
    """
    highest = streets.groupby("official_class")["volume"].transform("max")
    too_high = streets["intersection_volume"] > highest
    ratio = streets["segment_id"].map(times_main_road)
    return ~(too_high | (ratio > MAX_TIMES_MAIN_ROAD))


def odd_reason(table, roads):
    """Why a count should not be a headline, or empty text. Two stated rules, nothing by hand."""
    main_road = roads["official_class"].str.endswith("Arterial")
    main_length = roads["length_m"].where(main_road, 0).groupby(roads["name"]).sum()
    share = table["name"].map(main_length / roads.groupby("name")["length_m"].sum())
    one_day = np.where(table["count_days"] < 2, "counted for one day only", "")
    return np.where(share > 0.5, "a smaller piece of a street that is mostly a main road", one_day)


def headline_facts(streets, roads):
    """Counts over the guideline by period, and the streets furthest over it."""
    facts = {}
    for name in LIMITS:
        for year in (NEWEST_YEAR, RECENT_YEAR):
            rows = streets[(streets["official_class"] == name) & (streets["year"] >= year)]
            over = rows[rows["volume"] > rows["limit"]]
            facts[f"{name}_since_{year}"] = {
                "counted": len(rows), "over": len(over), "street_names": over["name"].nunique(),
            }  # fmt: skip
    over = streets[(streets["volume"] > streets["limit"]) & (streets["year"] >= RECENT_YEAR)]
    over = over.assign(odd=odd_reason(over, roads)).rename(columns={"volume": "counted_volume"})
    over = over.sort_values("counted_volume", ascending=False)
    columns = ["segment_id", "name", "counted_volume", "year", "count_days"]
    top = over[(over["odd"] == "") & (over["year"] >= NEWEST_YEAR)].drop_duplicates("name")
    facts[f"most_over_since_{NEWEST_YEAR}"] = {
        name: rows[columns].head(10).to_dict("records")
        for name, rows in top.groupby("official_class")
    }
    facts["odd_cases"] = over.loc[over["odd"] != "", [*columns, "odd"]].to_dict("records")
    return facts


def add_status(streets):
    """Label each street. `check_first` is as many streets as the city counts in one year."""
    year, volume = streets["year"].fillna(0), streets["volume"]
    streets["status"] = np.where(volume > streets["limit"], "over", "within")
    streets.loc[year < RECENT_YEAR, "status"] = "old_count"
    streets.loc[volume.isna(), "status"] = "not_counted"
    first = streets["chance_over"].nlargest(int((year == PREDICT_YEAR).sum())).index
    streets.loc[first, "status"] = "check_first"
    return streets


def found_in_top_100(rows, plan):
    return int(rows.nlargest(100, plan)["over"].sum())


def rule_lead(rows):
    """95% range for how many more the counts-only rule finds in its top 100 than the model does.
    Redrawn by street name, as in exam.compare."""
    rng = np.random.default_rng(SEED)
    names = list(rows.groupby("name").indices.values())
    leads = []
    for _ in range(RESAMPLES):
        redrawn = [names[i] for i in rng.integers(0, len(names), len(names))]
        copy = rows.iloc[rng.permutation(np.concatenate(redrawn))]
        leads.append(found_in_top_100(copy, "counts_only_rule") - found_in_top_100(copy, "model"))
    return [round(float(x)) for x in np.quantile(leads, [0.025, 0.975])]


def area_sentence(hits, lead):
    """Say plainly how the model compares with just reading the intersection counts."""
    rule, model = hits["counts_only_rule"], hits["model"]
    if rule == model:
        result = "They tie."
    else:
        result = f"The {'simple rule' if rule > model else 'model'} did better here"
        # A range that reaches zero means the lead could be luck.
        result += ", though its lead could be small." if lead[0] <= 0 <= lead[1] else "."
    return (
        f"Where there are no street counts nearby, intersection counts lift the model from "
        f"{hits['without_intersections']} to {model} of its top 100. Just reading those "
        f"counts, with no AI, finds {rule}. {result} "
        "This was measured on the streets used to build the method."
    )


NOTES = [
    "trial is the locked quarter, scored after the method was final, and once more after a data bug "
    + "was fixed (see locked_quarter_openings). trial_folds is the other three quarters, where the "
    + "method was chosen, so it may flatter the model a little.",
    "The city chose which streets to count, so results on uncounted streets may be lower.",
    "Accuracy alone would mislead: calling every street within the guideline is right 93% of the "
    + "time and finds nothing. That is why each figure stands next to its base rate.",
    "An intersection count is cars entering plus leaving by that street for 8 or 14 hours, scaled "
    + "to a day. It is an estimate from a real count, not a street count.",
    "Some intersection counts are newer than the street count they were tested against. That is "
    + "fair for filling gaps, but it is not a forecast.",
    "In the test with no street counts nearby, street counts are hidden and intersection counts are not, "
    + "because in real use we have them there. without_intersections shows an area with neither.",
    "The road file does not say which Local streets are residential. Some of the busiest serve "
    + "shops, hospitals or industry, and our two odd-case rules do not catch those.",
]


def main():
    roads, streets, _, known, _, _ = load_inputs()
    predictions = pd.read_parquet(PROCESSED / "predictions.parquet")
    counts = pd.read_parquet(PROCESSED / "counts.parquet")
    streets = streets.merge(predictions, on="segment_id")
    streets = streets.merge(
        counts[["segment_id", "daily_volume", "year", "count_days"]], on="segment_id", how="left"
    )
    streets = streets.rename(columns={"daily_volume": "volume"})
    streets = streets.astype({"year": "Int64", "count_days": "Int64"})
    streets["log_volume"], streets["estimate"] = (
        np.log(streets["volume"]),
        np.log(streets["predicted_volume"]),
    )
    streets["limit"] = streets["official_class"].map(LIMITS)
    streets = streets[streets["limit"].notna()].copy()
    recent = streets["corner_year"] >= RECENT_YEAR
    streets["intersection_volume"] = np.exp(streets["corner_newest"]).where(recent)
    streets["intersection_year"] = streets["corner_year"].where(recent).astype("Int64")

    todo = streets["volume"].isna()
    # On counted streets the estimate was made with the count hidden, so these misses are fair.
    uncounted = pd.concat([streets[todo], nearby_facts(streets[todo], known)], axis=1)
    streets["chance_over"] = uncounted["chance_over"] = chances(uncounted, streets[~todo])
    # No chance is shown, and nobody is sent to count, on the word of an estimate we do not believe.
    corners = pd.read_parquet(PROCESSED / "intersections.parquet")
    shown = believable(streets, main_road_cars(corners, roads))
    streets["chance_over"] = streets["chance_over"].where(shown)
    streets = add_status(streets)
    # This only decides what is shown. The method and its tests still use every estimate.
    load = (streets["intersection_volume"] / streets["limit"]).set_axis(streets["segment_id"])
    corner_log = np.log(streets["intersection_volume"]).set_axis(streets["segment_id"])
    hidden = streets[~shown]
    streets.loc[~shown, ["intersection_volume", "intersection_year"]] = pd.NA
    columns = ["segment_id", "limit", "volume", "year", "status", "chance_over"]
    columns += ["intersection_volume", "intersection_year"]
    table = streets[columns].rename(columns={"volume": "counted_volume"}).astype({"limit": int})
    table.to_parquet(PROCESSED / "overload.parquet", index=False)

    exam = pd.read_parquet(PROCESSED / "exam.parquet")
    past = exam[(exam["test"] == "hidden_street") & exam["official_class"].isin(LIMITS)].copy()
    folds, area, locked = (
        mark(exam[exam["test"] == name], past, uncounted, load)
        for name in ("hidden_street", "hidden_area", "locked")
    )
    marked = {"locked": locked, "folds": folds}
    trials = {name: compare(rows, PLANS, PICKS, len(uncounted)) for name, rows in marked.items()}
    trial = trials["locked"]
    corner = locked[locked["segment_id"].map(load).notna()]
    corner_miss = corner["log_volume"] - corner["segment_id"].map(corner_log)
    area_hits = {p: found_in_top_100(area, p) for p in PLANS}
    area_lead = rule_lead(area)
    unsure = (uncounted["chance_over"] > HIGH_CHANCE) & (uncounted["evidence"] == "road only")
    first = streets[streets["status"] == "check_first"]
    facts = headline_facts(streets, roads)
    new, picks = facts[f"Local_since_{NEWEST_YEAR}"], trial["458_picks"]
    lead = picks["model_lead_95"]["neighbour_rule"]
    report = {
        "headline": (
            f"Of {new['counted']:,} Local street segments the city counted since {NEWEST_YEAR}, "
            f"{new['over']} carry more than {LIMITS['Local']:,} vehicles a day, the city's "
            f"guideline for a Local street. They are on {new['street_names']} streets."
        ),
        "test_sentence": (
            f"On counted streets locked away until the end, {100 * picks['model']:.0f} of 100 "
            f"picks were over the guideline, against {100 * trial['random']:.0f} at random and "
            f"{100 * picks['neighbour_rule']:.0f} when looking next to streets already over. "
            + ("" if lead[0] > 0 else "That lead is too close to call: the test is small.")
        ),
        "check_first": {
            "streets": len(first),
            "rule": f"Highest chances, as many as were last counted in {PREDICT_YEAR}.",
            "lowest_chance": round(float(first["chance_over"].min()), 3),
            "expected_share_over": round(float(first["chance_over"].mean()), 3),
            "with_intersection_count": int(first["intersection_volume"].notna().sum()),
        },
        "verdict": {  # the rule was fixed first: a win needs the whole 95% range above zero
            rival: "win" if low > 0 else "loss" if high < 0 else "draw"
            for rival, (low, high) in picks["model_lead_95"].items()
        },
        "trial": trial,
        "trial_folds": trials["folds"],
        "verdicts": {name: verdicts(rows) for name, rows in marked.items()},
        "calibration": {
            name: {
                "by_chance": said_and_happened(rows, pd.cut(rows["model"], CHANCE_BINS)),
                "by_evidence": said_and_happened(rows, rows["evidence"]),
                "by_evidence_when_chance_is_high": said_and_happened(
                    rows[rows["model"] > HIGH_CHANCE], rows["evidence"]
                ),
            }
            for name, rows in marked.items()
        },
        "locked_quarter_openings": {
            "why_twice": WHY_TWICE,
            "first": FIRST_OPENING,
            "second": {k: {p: trial[k][p] for p in PLANS} for k in FIRST_OPENING},
        },
        "no_street_counts_nearby": {
            "random_in_100": round(100 * float(area["over"].mean()), 1),
            "over_in_top_100": area_hits,
            "counts_only_lead_95": area_lead,
            "sentence": area_sentence(area_hits, area_lead),
        },
        "intersection_estimates_not_shown": {
            "rule": (
                "Above the highest street count the city ever took on that class of street, or more "
                f"than {MAX_TIMES_MAIN_ROAD} times the cars of every main road at the same corner."
            ),
            "highest_street_count": {
                name: round(float(v))
                for name, v in streets.groupby("official_class")["volume"].max().items()
            },
            "streets": len(hidden),
            "without_a_street_count": int(hidden["volume"].isna().sum()),
            "on_check_first": int((hidden["status"] == "check_first").sum()),
        },
        "ceiling": {
            "city_recounts_within_6_months": recount_agreement(roads, LIMITS),
            "intersection_estimates_locked": {
                name: {
                    "streets": len(m),
                    "within_factor_2": round(float((m.abs() <= FACTOR_OF_2).mean()), 3),
                }
                for name, m in corner_miss.groupby(corner["official_class"])
            },
        },
        "facts": facts,
        "next_to_an_over_count": uncounted.loc[
            uncounted["neighbour_load"] > 1, "segment_id"
        ].tolist(),
        "high_chance_but_no_count_within_500_m": uncounted.loc[unsure, "segment_id"].tolist(),
        "notes": NOTES,
    }
    (REPORTS / "overload.json").write_text(json.dumps(report, indent=1))
    print(
        json.dumps({k: v for k, v in report.items() if not k.startswith(("facts", "next", "high"))})
    )


if __name__ == "__main__":
    main()
