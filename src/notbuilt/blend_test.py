"""Optional step: does the blend in model.py help? Writes reports/blend_test.json.

The blend moves some estimates part of the way to the street's own intersection count. One random
split of the streets could flatter it by luck, so we try 10 splits and compare the model with and
without the blend on the same streets. The locked quarter takes no part.
"""

import json

import numpy as np
import pandas as pd
from sklearn.model_selection import KFold
from threadpoolctl import threadpool_limits

from notbuilt.config import LIMITS, RECENT_YEAR, REPORTS
from notbuilt.exam import CHANCE_BINS, FACTOR_OF_2, RESAMPLES, average, hit_rate, locked_quarter
from notbuilt.model import (
    N_FOLDS,
    OWN_COUNT_SHARE,
    THREADS,
    area_folds,
    evidence,
    load_inputs,
    nearby_facts,
    predict_hidden,
    same_street,
)  # fmt: skip
from notbuilt.overload import HIGH_CHANCE, PICKS, found_in_top_100, mark

SPLITS = range(100, 110)  # random seeds, none of them used to build the method
REDRAW_SEED = 7
WIN_RULE = (
    "Written before the first test. Hidden areas: more streets over in the top 100, with the whole "
    "95% range above zero. Hidden streets: the low end of the range is above -2 points for the hit "
    "rate at 458 picks, and above -0.5 points for the share within a factor of 2. Chances, in both "
    "tests: the average gap between chance said and share that happened grows by at most 0.5 "
    "points, and for chances above 20% by at most 2 points."
)
PLANS = {"version_2": "without_blend", "blend": "model", "no_ai_rule": "counts_only_rule"}
COLUMNS = ["name", "log_volume", "estimate", "trees_only", "over", "weight", *PLANS.values()]


def marked_splits():
    """{(test, seed): hidden streets with the chance from each plan and what really happened}."""
    _, streets, _, known, X, corners = load_inputs()
    uncounted = streets[~streets["segment_id"].isin(known["segment_id"])]
    uncounted = uncounted[uncounted["official_class"].isin(LIMITS)]
    rest = ~locked_quarter(known["segment_id"])
    known, X = known[rest].reset_index(drop=True), X[rest].reset_index(drop=True)

    # mark() weights the test streets to look like the uncounted ones, so it needs their facts.
    near = same_street(uncounted, known, known["log_volume"])[1]
    kind = evidence(uncounted[["corner_year"]].assign(street_same_m=near))
    uncounted = pd.concat([uncounted.assign(evidence=kind), nearby_facts(uncounted, known)], axis=1)
    recent = np.exp(streets["corner_newest"]).where(streets["corner_year"] >= RECENT_YEAR)
    load = (recent / streets["official_class"].map(LIMITS)).set_axis(streets["segment_id"])

    marked = {}
    for seed in SPLITS:
        single = list(KFold(N_FOLDS, shuffle=True, random_state=seed).split(X))
        areas = area_folds(X, known["name"].to_numpy(), seed=seed)
        rows = {"street": predict_hidden(X, known, corners, single)}
        rows["area"] = predict_hidden(X, known, corners, areas)
        # mark() also wants a model without intersections. We don't compare it here.
        rows = {t: r.assign(without_intersections=r["trees_only"]) for t, r in rows.items()}
        past = rows["street"][rows["street"]["official_class"].isin(LIMITS)]
        for test, r in rows.items():
            r = mark(r, past.copy(), uncounted, load).reset_index(drop=True)
            marked[test, seed] = r[COLUMNS]  # fewer columns make the many redraws quicker
    return marked, PICKS[0] / len(uncounted)


def scores(area, street, share):
    """What one split says: {(measure, plan): value}."""
    result = {}
    for name, plan in PLANS.items():
        result["top_100", name] = found_in_top_100(area, plan)
        result["hits", name] = 100 * hit_rate(street, plan, share)
    for name, column in {"version_2": "trees_only", "blend": "estimate"}.items():
        miss = (street["log_volume"] - street[column]).abs()
        result["within", name] = 100 * (miss <= FACTOR_OF_2).mean()
    return pd.Series(result)


def ranges(marked, share):
    """The average over the splits, and the same for RESAMPLES redraws of the street names.

    The splits hold the same streets, so they are not 10 separate samples. That is why every split
    gets the same redrawn names, and only then do we average.
    """
    rows_of = {key: rows.groupby("name").indices for key, rows in marked.items()}
    names = marked["street", SPLITS[0]]["name"].unique()
    rng = np.random.default_rng(REDRAW_SEED)

    def redraw(key, chosen, number):
        rows = np.concatenate([rows_of[key][name] for name in chosen])
        return marked[key].iloc[np.random.default_rng((number, key[1])).permutation(rows)]

    draws = []
    for number in range(RESAMPLES):
        chosen = rng.choice(names, len(names))
        parts = [[redraw((t, s), chosen, number) for t in ("area", "street")] for s in SPLITS]
        draws.append(sum(scores(*part, share) for part in parts) / len(SPLITS))
    parts = [(marked["area", s], marked["street", s]) for s in SPLITS]
    return sum(scores(*part, share) for part in parts) / len(SPLITS), pd.DataFrame(draws)


def measure(point, draws, name):
    """One block of the report: each plan, and the blend's lead over the others with its range."""
    block = {plan: round(float(v), 2) for plan, v in point[name].items()}
    for rival in [plan for plan in block if plan != "blend"]:
        lead = draws[name]["blend"] - draws[name][rival]
        block[f"blend_minus_{rival}"] = {
            "difference": round(float(point[name]["blend"] - point[name][rival]), 2),
            "range_95": lead.quantile([0.025, 0.975]).round(2).tolist(),
        }
    return block


def honesty(splits, plan):
    """How far the chances are from what happened, in points, averaged over the splits."""
    gaps, high = [], []
    for rows in splits:
        groups = [g for _, g in rows.groupby(pd.cut(rows[plan], CHANCE_BINS), observed=True)]
        groups = [g for g in groups if g["weight"].sum() > 0]
        gap = [abs(average(g, plan) - average(g, "over")) for g in groups]
        gaps.append(np.average(gap, weights=[g["weight"].sum() for g in groups]))
        sure = rows[rows[plan] > HIGH_CHANCE]
        high.append([average(sure, plan), average(sure, "over")])
    said, happened = 100 * np.mean(high, axis=0)
    return {
        "average_gap": round(100 * float(np.mean(gaps)), 2),
        "above_20_said": round(float(said), 1),
        "above_20_happened": round(float(happened), 1),
    }


def passes(top_100, hits, within, chances):
    """The win rule, see WIN_RULE."""

    def low(block):
        return block["blend_minus_version_2"]["range_95"][0]

    def honest(old, new):
        off = [abs(c["above_20_said"] - c["above_20_happened"]) for c in (old, new)]
        return new["average_gap"] - old["average_gap"] <= 0.5 and off[1] - off[0] <= 2

    better = low(top_100) > 0 and low(hits) > -2 and low(within) > -0.5
    return better and all(honest(c["version_2"], c["blend"]) for c in chances.values())


def main():
    marked, share = marked_splits()
    point, draws = ranges(marked, share)
    top_100, hits, within = (measure(point, draws, m) for m in ("top_100", "hits", "within"))
    chances = {}
    for test in ("area", "street"):
        splits = [marked[test, seed] for seed in SPLITS]
        plans = {"version_2": "without_blend", "blend": "model"}
        chances[f"hidden_{test}s"] = {name: honesty(splits, p) for name, p in plans.items()}
    path = REPORTS / "blend_test.json"
    report = {
        "about": (
            f"Version 2 against the same model moved {OWN_COUNT_SHARE:.0%} of the way to the "
            "intersection count, on streets with their own intersection count and no street count "
            "on the same street within 500 m."
        ),
        "label": (
            "Measured on the streets used to build the method; the weight was picked after seeing "
            "results."
        ),
        "how": (
            f"{len(SPLITS)} random splits each for hidden 3 km areas and hidden streets, averaged. "
            f"Locked streets left out. Ranges are 95%, from {RESAMPLES} redraws of street names. "
            "Made by src/notbuilt/blend_test.py."
        ),
        "win_rule": WIN_RULE,
        "passes": passes(top_100, hits, within, chances),
        "hidden_areas_over_in_top_100": top_100,
        "hidden_streets_percent_over_at_458_picks": hits,
        "hidden_streets_percent_within_factor_2": within,
        "chances_percent": chances,
        # An earlier version of the blend. Its code is gone, so we carry its result over.
        "first_variant": json.loads(path.read_text())["first_variant"],
    }
    path.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    with threadpool_limits(THREADS):
        main()
