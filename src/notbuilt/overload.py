"""Which quiet streets carry more cars than the city's guideline, and which should be counted next?

Counted streets are simply compared with the guideline. For the others we turn the volume model's
estimate into a chance of being over, then test that chance on streets the model never saw.
"""

import json

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from sklearn.ensemble import HistGradientBoostingClassifier
from threadpoolctl import threadpool_limits

from notbuilt.config import PROCESSED, REPORTS
from notbuilt.model import PREDICT_YEAR, THREADS, TREES, fit, load_inputs, make_folds

# Vehicles a day, from the city's Road Classification System (link in CONTRACT.md).
LIMITS = {"Local": 2500, "Collector": 8000}
RECENT_YEAR = 2015  # counts before this are shown as old: the street may have changed since
NEWEST_YEAR = 2022  # for the headline: counts taken after the pandemic closures

# A planner's rule: a count on the same street this close probably describes this block too.
NEARBY_M = 500
# Counts closer than this are ignored: the other side of a divided road is the same road, and
# would make the rule look better than it is. It also stops a street seeing its own count.
TWIN_M = 40
MAIN_ROAD_RANK = 3  # Minor Arterial or bigger, in the order of config.ROAD_CLASSES
TOP = (50, 100, 200)
CHANCE_BINS = [0, 0.05, 0.10, 0.20, 0.30, 1]


def chance_over(log_volume, limit, errors):
    """The share of the model's past misses that would push this estimate over the limit.

    Example: the estimate is 1,250 and the limit 2,500. If 8% of streets the model had not seen
    carried more than double their estimate, the chance is 8%.
    """
    needed = np.log(limit) - np.asarray(log_volume)
    errors = np.sort(errors)
    return 1 - np.searchsorted(errors, needed, side="right") / len(errors)


def nearest_same_street(names, xy, counted_names, counted_xy, counted_value):
    """Value at the closest count on the same street, and its distance (NaN if there is none)."""
    value, metres = np.full(len(names), np.nan), np.full(len(names), np.nan)
    counted_xy, counted_value = np.asarray(counted_xy), np.asarray(counted_value)
    counted = pd.Series(range(len(counted_names))).groupby(np.asarray(counted_names)).indices
    for name, rows in pd.Series(range(len(names))).groupby(np.asarray(names)).indices.items():
        there = counted.get(name, [])
        if name == "Unnamed" or len(there) == 0:
            continue
        # Look at a few, because the closest may be the street itself or its other side.
        distance, which = cKDTree(counted_xy[there]).query(
            xy[rows], k=range(1, min(5, len(there)) + 1)
        )
        distance = np.where(distance < TWIN_M, np.inf, distance)
        best = distance.argmin(axis=1)
        each = np.arange(len(rows))
        ok = np.isfinite(distance[each, best])
        value[rows[ok]] = counted_value[there[which[each, best]]][ok]
        metres[rows[ok]] = distance[each, best][ok]
    return value, metres


def long_street_rule(X):
    """A planner's rule without AI: streets touching a main road first, longest street first."""
    return (X["best_class_touching"] <= MAIN_ROAD_RANK) * 1000 + X["street_km"]


def score_hidden_streets(X, counted):
    """Score every counted Local and Collector segment using models that never saw its street.

    Two ways to get a chance: `model` uses the volume model's error spread, `classifier` learns
    over / not over directly. The other columns are rules a planner could use without AI.
    """
    limit = counted["official_class"].map(LIMITS).to_numpy()
    kind, names = counted["official_class"].to_numpy(), counted["name"].to_numpy()
    in_scope = ~np.isnan(limit)
    log_volume = np.log(counted["daily_volume"].to_numpy())
    load = counted["daily_volume"].to_numpy() / limit

    out = pd.DataFrame({"over": load > 1, "class": kind, "name": names})
    for number, (train, test) in enumerate(make_folds(X, names)):
        volume_model, errors = fit(X.iloc[train], log_volume[train], names[train])
        for name, class_limit in LIMITS.items():
            rows = test[kind[test] == name]
            estimate = volume_model.predict(X.iloc[rows])
            past = errors[kind[train] == name]
            out.loc[rows, "model"] = chance_over(estimate, class_limit, past)
        test, train = test[in_scope[test]], train[in_scope[train]]
        classifier = HistGradientBoostingClassifier(**TREES).fit(X.iloc[train], load[train] > 1)
        out.loc[test, "classifier"] = classifier.predict_proba(X.iloc[test])[:, 1]
        out.loc[test, "fold"] = number

    out["long_street_rule"] = long_street_rule(X)
    out = out[in_scope].reset_index(drop=True)
    # The other rule: how loaded (volume / limit) is the nearest other count on the same street?
    xy = X.loc[in_scope, ["x", "y"]].to_numpy()
    nearest, metres = nearest_same_street(out["name"], xy, out["name"], xy, load[in_scope])
    out["nearby_load"] = np.where(metres <= NEARBY_M, nearest, np.nan)
    return out


def hits(scored, column):
    """If the city counted our top picks, how many would be over? And what share of all is that?"""
    ranked = scored.sort_values(column, ascending=False, kind="stable")["over"]
    found = {n: int(ranked.head(n).sum()) for n in TOP}
    return {
        f"top_{n}": {
            "over": k,
            "hit_rate": round(k / n, 3),
            "share_found": round(k / ranked.sum(), 3),
        }
        for n, k in found.items()
    }


def calibration(scored, column):
    """When it says 30%, is it about 30%? Compare the chance given with what happened."""
    bins = pd.cut(scored[column], CHANCE_BINS, include_lowest=True)
    table = scored.groupby(bins, observed=True).agg(
        streets=("over", "size"), said=(column, "mean"), happened=("over", "mean")
    )
    return table.round(3).to_dict("records")


def test_both_lists(scored, n_alone):
    """What a planner would do: streets beside an over count, then our picks where none is near.

    `n_alone` is how many picks to take among streets with no count nearby. The last two entries
    spend the same number of counts using only the model, or the no-AI rule for the second half.
    """
    beside = scored[scored["nearby_load"] > 1]
    alone = scored[scored["nearby_load"].isna()]
    picks = {
        "beside_an_over_count": beside,
        "model_where_none_is_near": alone.nlargest(n_alone, "model"),
        "long_streets_where_none_is_near": alone.nlargest(n_alone, "long_street_rule"),
        "model_only_same_total": scored.nlargest(len(beside) + n_alone, "model"),
    }
    result = {
        name: {
            "streets": len(p),
            "over": int(p["over"].sum()),
            "hit_rate": round(p["over"].mean(), 3),
        }
        for name, p in picks.items()
    }
    found = result["beside_an_over_count"]["over"] + result["model_where_none_is_near"]["over"]
    return result | {
        "both_lists_share_of_streets": round((len(beside) + n_alone) / len(scored), 3),
        "both_lists_share_of_over_found": round(found / scored["over"].sum(), 3),
        "base_rate_where_none_is_near": round(alone["over"].mean(), 3),
    }


def test_report(scored):
    """Everything needed to judge the list, in one block."""
    groups = {
        "all": scored,
        "Local": scored[scored["class"] == "Local"],
        "Collector": scored[scored["class"] == "Collector"],
        "no_count_nearby": scored[scored["nearby_load"].isna()],
    }
    methods = ["model", "classifier", "long_street_rule", "nearby_load"]
    miss = {m: ((scored[m] - scored["over"]) ** 2).mean() for m in ("model", "classifier")}
    miss["always_say_base_rate"] = scored["over"].var(ddof=0)
    near = scored.dropna(subset=["nearby_load"])
    return {
        "groups": {
            name: {"streets": len(g), "base_rate": round(g["over"].mean(), 3)}
            | {m: hits(g, m) for m in methods if g[m].notna().any()}
            for name, g in groups.items()
        },
        "calibration": {m: calibration(scored, m) for m in ("model", "classifier")},
        "mean_squared_miss_of_chance": {m: round(v, 4) for m, v in miss.items()},
        "model_hits_in_top_20_of_each_map_group": [
            int(g.nlargest(20, "model")["over"].sum()) for _, g in scored.groupby("fold")
        ],
        "over_if_nearby_count_is_over": round(near[near["nearby_load"] > 1]["over"].mean(), 3),
        "over_if_nearby_count_is_within": round(near[near["nearby_load"] <= 1]["over"].mean(), 3),
        "streets_with_nearby_count_over": int((near["nearby_load"] > 1).sum()),
    }


def odd_reason(table, roads):
    """Why a count should not be a headline, or empty text. Two stated rules, nothing by hand."""
    main_road = roads["official_class"].str.endswith("Arterial")
    main_length = roads["length_m"].where(main_road, 0).groupby(roads["name"]).sum()
    share = table["name"].map(main_length / roads.groupby("name")["length_m"].sum())
    one_day = np.where(table["count_days"] < 2, "counted for one day only", "")
    return np.where(share > 0.5, "a smaller piece of a street that is mostly a main road", one_day)


def headline_facts(streets, roads):
    """Counts over the guideline by period, and the streets furthest over it."""
    seen = streets.dropna(subset=["counted_volume"])
    over = seen[seen["counted_volume"] > seen["limit"]]
    by_period = {
        f"{name}_since_{year}": {
            "counted": int(((seen["official_class"] == name) & (seen["year"] >= year)).sum()),
            "over": len(rows := over[(over["official_class"] == name) & (over["year"] >= year)]),
            "street_names": rows["name"].nunique(),
        }
        for name in LIMITS
        for year in (NEWEST_YEAR, RECENT_YEAR)
    }
    over = over[over["year"] >= RECENT_YEAR].assign(odd=lambda t: odd_reason(t, roads))
    over = over.sort_values("counted_volume", ascending=False)
    columns = ["segment_id", "name", "counted_volume", "year", "count_days"]

    def most_over(name):
        rows = over[(over["official_class"] == name) & (over["odd"] == "")]
        rows = rows[rows["year"] >= NEWEST_YEAR].drop_duplicates("name")
        return rows[columns].head(10).to_dict("records")

    return by_period | {
        "most_over_since_2022": {name: most_over(name) for name in LIMITS},
        "odd_cases": over.loc[over["odd"] != "", [*columns, "odd"]].to_dict("records"),
    }


def build_streets(roads, X_all, counted, predictions):
    """One row per Local or Collector segment, with its count or its chance of being over."""
    streets = roads.loc[
        roads["official_class"].isin(LIMITS), ["segment_id", "name", "official_class"]
    ]
    xy = X_all.loc[streets.index, ["x", "y"]].to_numpy()
    streets = streets.assign(limit=streets["official_class"].map(LIMITS))
    facts = counted[["segment_id", "daily_volume", "year", "count_days"]]
    streets = streets.merge(facts, on="segment_id", how="left").merge(predictions, on="segment_id")
    streets = streets.rename(columns={"daily_volume": "counted_volume"})
    streets = streets.astype({"year": "Int64", "count_days": "Int64"})

    has_count = streets["counted_volume"].notna()
    # On counted streets predicted_volume came from a model that had not seen them, so the gap to
    # the count is a fair sample of how wrong the model is on streets nobody has counted.
    error = np.log(streets["counted_volume"] / streets["predicted_volume"])
    for name, limit in LIMITS.items():
        this = streets["official_class"] == name
        estimate = np.log(streets.loc[this & ~has_count, "predicted_volume"])
        chance = chance_over(estimate, limit, error[this & has_count])
        streets.loc[this & ~has_count, "chance_over"] = chance

    load = (streets["counted_volume"] / streets["limit"]).to_numpy()
    c, u = has_count.to_numpy(), ~has_count.to_numpy()
    names = streets["name"].to_numpy()
    nearest, metres = nearest_same_street(names[u], xy[u], names[c], xy[c], load[c])
    streets.loc[u, "nearby_load"] = np.where(metres <= NEARBY_M, nearest, np.nan)
    return streets


def add_status(streets):
    """Label each street. `check_first` is as many streets as the city counts in one year.

    The list is limited to streets with no count nearby: where there is one, it beats the model.
    """
    year, volume = streets["year"].fillna(0), streets["counted_volume"]
    streets["status"] = np.where(volume > streets["limit"], "over", "within")
    streets.loc[year < RECENT_YEAR, "status"] = "old_count"
    streets.loc[volume.isna(), "status"] = "not_counted"
    a_year_of_counting = int((year == PREDICT_YEAR).sum())
    unknown = streets[volume.isna() & streets["nearby_load"].isna()]
    first = unknown.nlargest(a_year_of_counting, "chance_over").index
    streets.loc[first, "status"] = "check_first"
    return streets


NOTES = [
    "A street beside an over count is the best lead. That is a rule anyone can use without AI.",
    "Where no count is near, the model does no better than listing long streets that touch a main "
    + "road. What it adds is a chance for every street.",
    "We also let the model use nearby counts (trial_nearby.py). It then finds about as many over "
    + "streets as the neighbour rule, not clearly more, so we kept the simpler plan.",
    "High chances are too high: see calibration. Quote the hit rate of the list, not one chance.",
    "We kept the volume model over the classifier: hits are too close to separate, its chances "
    + "are nearer the truth, and it needs no second model.",
    "The city chose which streets to count, so hit rates on uncounted streets may be lower.",
    "The road file does not say which Local streets are residential. Some of the busiest serve "
    + "shops, hospitals or industry, and our two odd-case rules do not catch those.",
]


def main():
    roads, X_all, counted, X = load_inputs()
    predictions = pd.read_parquet(PROCESSED / "predictions.parquet")
    predictions = predictions[["segment_id", "predicted_volume"]]
    streets = add_status(build_streets(roads, X_all, counted, predictions))
    columns = ["segment_id", "limit", "counted_volume", "year", "status", "chance_over"]
    streets[columns].to_parquet(PROCESSED / "overload.parquet", index=False)

    scored = score_hidden_streets(X, counted)
    first = streets[streets["status"] == "check_first"]
    beside = streets[streets["counted_volume"].isna() & (streets["nearby_load"] > 1)]
    beside = beside.sort_values("nearby_load", ascending=False)
    # How good are the lists? Take the same share of the hidden streets with no count nearby.
    listed = len(first) / (streets["counted_volume"].isna() & streets["nearby_load"].isna()).sum()
    both = test_both_lists(scored, n_alone=round(listed * scored["nearby_load"].isna().sum()))

    facts, test = headline_facts(streets, roads), test_report(scored)
    new = facts[f"Local_since_{NEWEST_YEAR}"]
    everyone = test["groups"]["all"]
    report = {
        "headline": (
            f"Of {new['counted']:,} Local street segments the city counted since {NEWEST_YEAR}, "
            f"{new['over']} carry more than {LIMITS['Local']:,} vehicles a day, the city's "
            f"guideline for a Local street. They are on {new['street_names']} streets."
        ),
        "test_sentence": (
            f"On counted streets hidden from the model, {everyone['model']['top_100']['over']} of "
            f"its top 100 picks were over the guideline, against "
            f"{100 * everyone['base_rate']:.0f} in 100 picked at random."
        ),
        "facts": facts,
        "test": test,
        "check_first": {
            "rule": (
                f"The {len(first)} highest chances among streets with no count on the same street "
                f"within {NEARBY_M} m. {len(first)} is how many Local and Collector segments have "
                f"{PREDICT_YEAR} as their latest count, so it is about one year of counting."
            ),
            "lowest_chance_on_list": round(first["chance_over"].min(), 3),
        },
        "test_of_both_lists": both,
        "next_to_an_over_count": beside["segment_id"].tolist(),
        "notes": NOTES,
        "status_counts": streets["status"].value_counts().to_dict(),
    }
    (REPORTS / "overload.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report | {"next_to_an_over_count": len(beside)}, indent=1))


if __name__ == "__main__":
    with threadpool_limits(THREADS):
        main()
