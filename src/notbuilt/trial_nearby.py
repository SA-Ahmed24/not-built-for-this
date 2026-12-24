"""Trial, not part of the pipeline: does the model beat a planner once it may use nearby counts?

overload.py hides whole areas, which asks "can it work where nobody has counted?". Most uncounted
streets do have counts around them, so here we hide single segments and leave the rest visible.
The rule was fixed before looking: the new model replaces the simple plan only if its hit rate
beats the best no-AI plan and the 95% range of the difference stays above zero.
"""

import json

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import KFold
from threadpoolctl import threadpool_limits

from notbuilt.config import PROCESSED, REPORTS, SEED
from notbuilt.model import INNER_FOLDS, N_FOLDS, THREADS, TREES, load_inputs
from notbuilt.overload import (
    LIMITS,
    NEARBY_M,
    TWIN_M,
    chance_over,
    long_street_rule,
    nearest_same_street,
)  # fmt: skip

NEAREST = 5  # how many surrounding counts to average
RESAMPLES = 500
# Distances (m) used to make the test streets look like the uncounted ones.
SAME_STREET_BINS = [0, 150, 300, 500, 1000, np.inf]
ANY_COUNT_BINS = [0, 75, 125, np.inf]
PLANS = ["neighbour_rule", "neighbour_then_long_streets", "current_two_lists", "new_model"]


def add_nearby(X, names, known):
    """Add what the counts in `known` say about each street. Counts under TWIN_M are ignored,
    which also stops a street from seeing its own count."""
    usual = known["log_volume"].groupby(known["road_class"]).transform("median")
    busier = (known["log_volume"] - usual).to_numpy()  # compared with its own road class
    xy, there = X[["x", "y"]].to_numpy(), known[["x", "y"]].to_numpy()
    same, same_m = nearest_same_street(names, xy, known["name"], there, busier)
    distance, which = cKDTree(there).query(xy, k=2 * NEAREST)
    allowed = distance >= TWIN_M
    use = allowed & (allowed.cumsum(axis=1) <= NEAREST)
    around = (busier[which] * use).sum(axis=1) / use.sum(axis=1)
    return X.assign(same_street=same, same_street_m=same_m, around=around)


def predict_chance(X, table, train, test, nearby):
    """Chance of being over for `test`, using only counts in `train`."""

    def inputs(rows, known):
        x = X.iloc[rows]
        return add_nearby(x, table["name"].iloc[rows], table.iloc[known]) if nearby else x

    def group(rows, x):  # misses are smaller where there is a count nearby, so keep them apart
        near = x["same_street_m"].le(NEARBY_M).to_numpy() if nearby else np.zeros(len(rows), bool)
        return table["official_class"].iloc[rows].to_numpy() + np.where(near, " near", "")

    y = table["log_volume"].to_numpy()
    misses = []
    for a, b in KFold(INNER_FOLDS, shuffle=True, random_state=SEED).split(train):
        seen, hidden = train[a], train[b]
        model = HistGradientBoostingRegressor(**TREES).fit(inputs(seen, seen), y[seen])
        x = inputs(hidden, seen)
        misses.append(pd.DataFrame({"miss": y[hidden] - model.predict(x), "g": group(hidden, x)}))
    misses = pd.concat(misses)

    model = HistGradientBoostingRegressor(**TREES).fit(inputs(train, train), y[train])
    x = inputs(test, train)
    estimate, g, limit = model.predict(x), group(test, x), table["limit"].to_numpy()[test]
    chance = np.full(len(test), np.nan)
    for name in np.unique(g[~np.isnan(limit)]):
        rows = g == name
        chance[rows] = chance_over(estimate[rows], limit[rows], misses["miss"][misses["g"] == name])
    return chance


def distance_cell(kind, same_m, any_m):
    """Streets of one class with similar distances to the nearest counts share a label."""
    same = np.digitize(np.nan_to_num(same_m, nan=np.inf), SAME_STREET_BINS)
    parts = zip(kind, same, np.digitize(any_m, ANY_COUNT_BINS), strict=True)
    return pd.Series([f"{k} {s} {a}" for k, s, a in parts])


def nearest_any(xy, there):
    distance = cKDTree(there).query(xy, k=NEAREST)[0]
    return np.where(distance < TWIN_M, np.inf, distance).min(axis=1)


def hit_rate(scored, plan, share):
    """Hit rate when a plan may pick this share of (weighted) streets."""
    s = scored.sort_values(plan, ascending=False, kind="stable")
    weight = s["weight"].to_numpy() / s["weight"].sum()
    taken = np.clip(share - (weight.cumsum() - weight), 0, weight)
    return float((taken * s["over"]).sum() / taken.sum())


def bootstrap(scored, shares):
    """Hit rates in RESAMPLES copies of the test, redrawn by street name.

    Blocks of one street rise and fall together, so drawing single blocks would look too certain.
    """
    rng = np.random.default_rng(SEED)
    streets = list(scored.groupby("name").indices.values())
    draws = []
    for _ in range(RESAMPLES):
        rows = np.concatenate([streets[i] for i in rng.integers(0, len(streets), len(streets))])
        copy = scored.iloc[rng.permutation(rows)]
        draws.append([[hit_rate(copy, plan, s) for s in shares] for plan in PLANS])
    return np.array(draws)


def main():
    roads, X_all, counted, X = load_inputs()
    table = counted.assign(
        x=X["x"], y=X["y"], log_volume=np.log(counted["daily_volume"]),
        limit=counted["official_class"].map(LIMITS),
    )  # fmt: skip
    table["load"] = table["daily_volume"] / table["limit"]
    table["over"] = table["load"] > 1
    for train, test in KFold(N_FOLDS, shuffle=True, random_state=SEED).split(X):
        table.loc[test, "new_model"] = predict_chance(X, table, train, test, nearby=True)
        table.loc[test, "current_model"] = predict_chance(X, table, train, test, nearby=False)
        known = table.iloc[train].dropna(subset=["limit"])
        xy = table.loc[test, ["x", "y"]].to_numpy()
        load, metres = nearest_same_street(
            table.loc[test, "name"], xy, known["name"], known[["x", "y"]], known["load"]
        )
        table.loc[test, "same_m"] = metres
        table.loc[test, "nearby_load"] = np.where(metres <= NEARBY_M, load, np.nan)
        table.loc[test, "any_m"] = nearest_any(xy, table.iloc[train][["x", "y"]])
    table["long"] = long_street_rule(X)
    scored = table.dropna(subset=["limit"]).reset_index(drop=True)

    # Uncounted streets sit further from a count, so weight the test streets to match them.
    uncounted = ~roads["segment_id"].isin(counted["segment_id"])
    todo = roads[roads["official_class"].isin(LIMITS) & uncounted]
    xy = X_all.loc[todo.index, ["x", "y"]].to_numpy()
    _, same_m = nearest_same_street(
        todo["name"], xy, scored["name"], scored[["x", "y"]], scored["load"]
    )
    target = distance_cell(todo["official_class"], same_m, nearest_any(xy, X[["x", "y"]]))
    cells = distance_cell(scored["official_class"], scored["same_m"], scored["any_m"])
    ratio = target.value_counts(normalize=True) / cells.value_counts(normalize=True)
    scored["weight"] = cells.map(ratio).fillna(0)

    # Each plan as one score. Beside an over count always comes first, heaviest first.
    beside, alone = scored["nearby_load"] > 1, scored["nearby_load"].isna()
    scored["neighbour_rule"] = scored["nearby_load"].fillna(0)
    second = {"neighbour_then_long_streets": "long", "current_two_lists": "current_model"}
    for plan, rest in second.items():
        scored[plan] = np.where(beside, 1e6 + scored["nearby_load"], scored[rest].where(alone, -1))

    lists = pd.read_parquet(PROCESSED / "overload.parquet")["status"].eq("check_first").sum()
    both = lists + len(json.loads((REPORTS / "overload.json").read_text())["next_to_an_over_count"])
    picks = [100, 200, int(lists), int(both)]
    shares = [n / len(todo) for n in picks]
    draws = bootstrap(scored, shares)
    new = PLANS.index("new_model")

    def spread(values):
        """The middle 95% of the resampled results."""
        return [round(float(v), 3) for v in np.quantile(values, [0.025, 0.975])]

    bins = pd.cut(scored["new_model"], [0, 0.05, 0.1, 0.2, 0.3, 0.5, 1], include_lowest=True)
    report = {
        "tested": len(scored),
        "base_rate": round(float(np.average(scored["over"], weights=scored["weight"])), 3),
        "hit_rate": {
            f"{n}_picks": {p: round(hit_rate(scored, p, s), 3) for p in PLANS}
            for n, s in zip(picks, shares, strict=True)
        },
        "range_95": {
            f"{n}_picks": {p: spread(draws[:, i, k]) for i, p in enumerate(PLANS)}
            for k, n in enumerate(picks)
        },
        "new_model_minus_plan_95": {
            f"{n}_picks": {
                p: spread(draws[:, new, k] - draws[:, i, k]) for i, p in enumerate(PLANS[:new])
            }
            for k, n in enumerate(picks)
        },
        "new_model_calibration": [
            {
                "streets": len(g),
                "said": round(float(np.average(g["new_model"], weights=g["weight"])), 3),
                "happened": round(float(np.average(g["over"], weights=g["weight"])), 3),
            }
            for _, g in scored.groupby(bins, observed=True)
        ],
    }
    (REPORTS / "trial_nearby.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    with threadpool_limits(THREADS):
        main()
