"""How we mark our own homework: which streets are hidden, and how the answers are scored.

model.py makes the predictions and overload.py uses them. Everything about testing lives here.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from notbuilt.config import RAW, REPORTS, SEED

LOCKED_STREETS = Path(__file__).with_name("locked_streets.txt")
# Distances (m) to a count, used to make the test streets look like the uncounted ones.
SAME_STREET_BINS = [150, 300, 500, 1000, np.inf]
ANY_COUNT_BINS = [75, 125]
CHANCE_BINS = [-0.001, 0.05, 0.10, 0.20, 0.35, 0.50, 0.65, 1]
RESAMPLES = 500
RECOUNT_DAYS = (7, 183)  # two counts this far apart should describe the same traffic
FACTOR_OF_2 = np.log(2)


def locked_quarter(segment_ids):
    """True for the counted roads kept for the final exam of version 2.

    That exam is over, and these rows still take no part in any test or choice. They were
    drawn at random once (seed 7, a quarter of the counted roads) and are listed by id, because the
    city's file changes: drawing again after a new download would lock streets we had tuned on.
    """
    return np.isin(segment_ids, np.loadtxt(LOCKED_STREETS, dtype=int))


def locked_test():
    """What version 2 scored on the locked quarter. Nothing scores those roads any more."""
    return json.loads((REPORTS / "locked_test.json").read_text())


def match_weights(scored, uncounted):
    """Uncounted streets have less evidence, so weight the test streets to look like them."""

    def cell(s):
        same = np.digitize(s["same_m"].fillna(np.inf), SAME_STREET_BINS).astype(str)
        near = np.digitize(s["any_m"], ANY_COUNT_BINS).astype(str)
        return s["official_class"] + " " + same + " " + near + " " + s["evidence"]

    share = cell(uncounted).value_counts(normalize=True)
    return cell(scored).map(share / cell(scored).value_counts(normalize=True)).fillna(0)


def average(scored, column):
    """Weighted average of a column, as a plain number."""
    return round(float(np.average(scored[column], weights=scored["weight"])), 3)


def hit_rate(scored, plan, share):
    """Hit rate when a plan may pick this share of the (weighted) streets."""
    s = scored.sort_values(plan, ascending=False, kind="stable")
    weight = s["weight"].to_numpy() / s["weight"].sum()
    taken = np.clip(share - (weight.cumsum() - weight), 0, weight)
    return float((taken * s["over"]).sum() / taken.sum())


def compare(scored, plans, picks, n_uncounted):
    """Hit rate of each plan at equal picks, with 95% ranges. plans[0] is the one on trial.

    The ranges come from redrawing the test by street name many times: blocks of one street rise
    and fall together, so redrawing single blocks would look too certain.
    """
    rng = np.random.default_rng(SEED)
    streets = list(scored.groupby("name").indices.values())
    copies = []
    for _ in range(RESAMPLES):
        rows = np.concatenate([streets[i] for i in rng.integers(0, len(streets), len(streets))])
        copies.append(scored.iloc[rng.permutation(rows)])

    def range_95(values):
        return np.quantile(values, [0.025, 0.975]).round(3).tolist()

    result = {"random": average(scored, "over"), "streets": len(scored)}
    for n in picks:
        share = n / n_uncounted
        draws = {p: np.array([hit_rate(c, p, share) for c in copies]) for p in plans}
        result[f"{n}_picks"] = {p: round(hit_rate(scored, p, share), 3) for p in plans} | {
            "model_range_95": range_95(draws[plans[0]]),
            "model_lead_95": {p: range_95(draws[plans[0]] - draws[p]) for p in plans[1:]},
        }
    return result


def said_and_happened(scored, groups):
    """When it says 30%, is it about 30%? Compare the chance given with what happened."""
    return [
        {
            "group": str(name),
            "streets": len(g),
            "said": average(g, "model"),
            "happened": average(g, "over"),
        }
        for name, g in scored.groupby(groups, observed=True)
        if g["weight"].sum() > 0
    ]


def verdicts(scored):
    """What a visitor would call right or wrong, each next to the figure for doing nothing."""
    clear = scored[scored["model"] < 0.05]
    corner = scored[scored["evidence"] == "intersection count"]
    called = corner["model"] >= 0.5
    return {
        "clear_no": {  # chance under 5%
            "share_of_streets": round(clear["weight"].sum() / scored["weight"].sum(), 3),
            "right": round(1 - average(clear, "over"), 3),
            "right_if_every_street_was_called_within": round(1 - average(scored, "over"), 3),
        },
        "streets_with_intersection_count": {
            "streets": len(corner),
            "really_over": int(corner["over"].sum()),
            "share_over": round(float(corner["over"].mean()), 3),
            "called_over": int(called.sum()),
            "precision": round(float(corner["over"][called].mean()), 3),
            "recall": round(float(called[corner["over"]].mean()), 3),
        },
    }


def recount_agreement(roads, limits):
    """How well the city agrees with itself: pairs of counts of one street within six months.

    No method can be expected to beat this, because each street here is marked with one count.
    """
    columns = ["centreline_id", "count_date_start", "avg_weekday_daily_vol"]
    h = pd.read_csv(RAW / "midblock_history.csv", usecols=columns).dropna()
    h = h[h["avg_weekday_daily_vol"] > 0]
    h["day"] = pd.to_datetime(h["count_date_start"])
    h = h.merge(
        roads[["segment_id", "official_class"]], left_on="centreline_id", right_on="segment_id"
    )
    h = h.sort_values(["segment_id", "day"])
    before = h.groupby("segment_id")[["day", "avg_weekday_daily_vol"]].shift()
    h["first"], h["again"] = before["avg_weekday_daily_vol"], h["avg_weekday_daily_vol"]
    h = h[(h["day"] - before["day"]).dt.days.between(*RECOUNT_DAYS)]
    result = {}
    for name, limit in limits.items():
        pairs = h[h["official_class"] == name]
        was_over = pairs[pairs["first"] > limit]
        result[name] = {
            "pairs": len(pairs),
            "within_factor_2": round(
                float((np.log(pairs["again"] / pairs["first"]).abs() <= FACTOR_OF_2).mean()), 3
            ),
            "found_over": len(was_over),
            "over_again": round(float((was_over["again"] > limit).mean()), 3),
        }
    return result
