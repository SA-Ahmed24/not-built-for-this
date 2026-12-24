"""Which quiet streets carry more cars than the city's guideline, and which should be counted next?

Counted streets are simply compared with the guideline. For the others, a model learns from the
road and from nearby counts, and gives a chance of being over.
"""

import json

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import KFold
from threadpoolctl import threadpool_limits

from notbuilt.config import PROCESSED, REPORTS, SEED
from notbuilt.model import (
    INNER_FOLDS,
    N_FOLDS,
    PREDICT_YEAR,
    THREADS,
    TREES,
    load_inputs,
    make_folds,
)  # fmt: skip

# Vehicles a day, from the city's Road Classification System (link in CONTRACT.md).
LIMITS = {"Local": 2500, "Collector": 8000}
RECENT_YEAR = 2015  # counts before this are shown as old: the street may have changed since
NEWEST_YEAR = 2022  # for the headline: counts taken after the pandemic closures

NEARBY_M = 500  # a count on the same street this close probably describes this block too
# Counts closer than this are ignored: the other side of a divided road is the same road, and
# would make the test look better than it is. It also stops a street seeing its own count.
TWIN_M = 40
NEAREST = 5  # how many surrounding counts to average
MAIN_ROAD_RANK = 3  # Minor Arterial or bigger, in the order of config.ROAD_CLASSES

# Distances (m) to a count, used to make the test streets look like the uncounted ones.
SAME_STREET_BINS = [150, 300, 500, 1000, np.inf]
ANY_COUNT_BINS = [75, 125]
HIGH_CHANCE = 0.20
CHANCE_BINS = [-0.001, 0.05, 0.10, 0.20, 0.30, 0.50, 1]
# Fixed before looking: one year of city counting, and the length of the two lists we had then.
TRIAL_PICKS = (458, 1114)
RESAMPLES = 500


def nearest_same_street(streets, known, value):
    """`value` at the closest count on the same street, and its distance (NaN if there is none)."""
    found, metres = np.full(len(streets), np.nan), np.full(len(streets), np.nan)
    xy, there, value = (
        streets[["x", "y"]].to_numpy(),
        known[["x", "y"]].to_numpy(),
        np.asarray(value),
    )
    counted = known.groupby("name").indices
    for name, rows in streets.groupby("name").indices.items():
        if name == "Unnamed" or name not in counted:
            continue
        # Look at a few, because the closest may be the street itself or its other side.
        k = range(1, min(NEAREST, len(counted[name])) + 1)
        distance, which = cKDTree(there[counted[name]]).query(xy[rows], k=k)
        distance = np.where(distance < TWIN_M, np.inf, distance)
        best = distance.argmin(axis=1)[:, None]
        metres[rows] = np.take_along_axis(distance, best, axis=1)[:, 0]
        found[rows] = value[counted[name]][np.take_along_axis(which, best, axis=1)[:, 0]]
    none = ~np.isfinite(metres)
    found[none], metres[none] = np.nan, np.nan
    return found, metres


def add_nearby(X, streets, known):
    """Add what the counts in `known` say about each street to its road facts."""
    usual = known["log_volume"].groupby(known["road_class"]).transform("median")
    busier = (known["log_volume"] - usual).to_numpy()  # compared with its own road class
    same, same_m = nearest_same_street(streets, known, busier)
    distance, which = cKDTree(known[["x", "y"]]).query(streets[["x", "y"]], k=2 * NEAREST)
    allowed = distance >= TWIN_M
    use = allowed & (allowed.cumsum(axis=1) <= NEAREST)
    around = (busier[which] * use).sum(axis=1) / use.sum(axis=1)
    return X.assign(same_street=same, same_street_m=same_m, around=around)


def chance_over(log_volume, limit, misses):
    """The share of the model's past misses that would push this estimate over the limit.

    Example: the estimate is 1,250 and the limit 2,500. If 8% of streets the model had not seen
    carried more than double their estimate, the chance is 8%.
    """
    needed = np.log(limit) - np.asarray(log_volume)
    return 1 - np.searchsorted(np.sort(misses), needed, side="right") / len(misses)


def predict_chance(X_known, known, X_new, new):
    """Chance of being over for the streets in `new`, using only the counts in `known`."""

    def group(streets, inputs):  # misses are smaller near a count, so keep the two kinds apart
        near = inputs["same_street_m"].le(NEARBY_M).to_numpy()
        return streets["official_class"].to_numpy() + np.where(near, " near", "")

    def fit(rows):
        inputs = add_nearby(X_known.iloc[rows], known.iloc[rows], known.iloc[rows])
        return HistGradientBoostingRegressor(**TREES).fit(inputs, known["log_volume"].iloc[rows])

    misses = []
    for seen, hidden in KFold(INNER_FOLDS, shuffle=True, random_state=SEED).split(known):
        streets = known.iloc[hidden]
        inputs = add_nearby(X_known.iloc[hidden], streets, known.iloc[seen])
        miss = streets["log_volume"].to_numpy() - fit(seen).predict(inputs)
        misses.append(pd.DataFrame({"miss": miss, "group": group(streets, inputs)}))
    misses = pd.concat(misses).groupby("group")["miss"]

    inputs = add_nearby(X_new, new, known)
    estimate, kind, limit = fit(slice(None)).predict(inputs), group(new, inputs), new["limit"]
    chance = np.full(len(new), np.nan)
    for name in np.unique(kind[limit.notna()]):
        rows = kind == name
        chance[rows] = chance_over(estimate[rows], limit[rows], misses.get_group(name))
    return chance


def nearby_facts(streets, known):
    """Distances to the nearest counts, and the load (volume / limit) next door on this street."""
    limited = known.dropna(subset=["limit"])
    load, same_m = nearest_same_street(streets, limited, limited["volume"] / limited["limit"])
    distance = cKDTree(known[["x", "y"]]).query(streets[["x", "y"]], k=NEAREST)[0]
    any_m = np.where(distance < TWIN_M, np.inf, distance).min(axis=1)
    nearby_load = np.where(same_m <= NEARBY_M, load, np.nan)
    return streets.assign(same_m=same_m, any_m=any_m, nearby_load=nearby_load)


def score_hidden(X, known, folds):
    """Score every counted Local and Collector street while its own count is hidden."""
    parts = []
    for train, test in folds:
        seen, hidden = known.iloc[train], known.iloc[test]
        part = nearby_facts(hidden, seen)
        part["model"] = predict_chance(X.iloc[train], seen, X.iloc[test], hidden)
        parts.append(part)
    scored = pd.concat(parts).dropna(subset=["limit"]).sort_index()
    scored["over"] = scored["volume"] > scored["limit"]
    # Two rules a planner could use without AI. Long streets that touch a main road come first
    # in one; the other starts with streets beside an over count, heaviest first.
    long = (X["best_class_touching"] <= MAIN_ROAD_RANK) * 1000 + X["street_km"]
    scored["long_street_rule"] = long[scored.index]
    load = scored["nearby_load"]
    scored["neighbour_rule"] = load.fillna(0)
    rest = scored["long_street_rule"].where(load.isna(), -1)
    scored["neighbour_then_long_rule"] = np.where(load > 1, 1e6 + load, rest)
    return scored


def match_weights(scored, uncounted):
    """Uncounted streets sit further from a count, so weight the test streets to match them."""

    def cell(s):
        same = np.digitize(s["same_m"].fillna(np.inf), SAME_STREET_BINS).astype(str)
        near = np.digitize(s["any_m"], ANY_COUNT_BINS).astype(str)
        return s["official_class"] + " " + same + " " + near

    share = cell(uncounted).value_counts(normalize=True)
    return cell(scored).map(share / cell(scored).value_counts(normalize=True)).fillna(0)


def hit_rate(scored, plan, share):
    """Hit rate when a plan may pick this share of the (weighted) streets."""
    s = scored.sort_values(plan, ascending=False, kind="stable")
    weight = s["weight"].to_numpy() / s["weight"].sum()
    taken = np.clip(share - (weight.cumsum() - weight), 0, weight)
    return float((taken * s["over"]).sum() / taken.sum())


def compare(scored, plans, n_uncounted):
    """Hit rates at equal picks, with the 95% range of the model's lead over each rule.

    The range comes from redrawing the test by street name many times: blocks of one street rise
    and fall together, so redrawing single blocks would look too certain.
    """
    rng = np.random.default_rng(SEED)
    streets = list(scored.groupby("name").indices.values())
    copies = []
    for _ in range(RESAMPLES):
        rows = np.concatenate([streets[i] for i in rng.integers(0, len(streets), len(streets))])
        copies.append(scored.iloc[rng.permutation(rows)])
    result = {"random": round(float(np.average(scored["over"], weights=scored["weight"])), 3)}
    for picks in TRIAL_PICKS:
        share = picks / n_uncounted
        draws = {p: np.array([hit_rate(c, p, share) for c in copies]) for p in plans}
        lead = {p: np.quantile(draws["model"] - draws[p], [0.025, 0.975]) for p in plans[1:]}
        result[f"{picks}_picks"] = {p: round(hit_rate(scored, p, share), 3) for p in plans} | {
            "model_lead_95": {p: v.round(3).tolist() for p, v in lead.items()}
        }
    return result


def said_and_happened(scored, groups):
    """When it says 30%, is it about 30%? Compare the chance given with what happened."""
    return [
        {
            "group": str(name),
            "streets": len(g),
            "said": round(float(np.average(g["model"], weights=g["weight"])), 3),
            "happened": round(float(np.average(g["over"], weights=g["weight"])), 3),
        }
        for name, g in scored.groupby(groups, observed=True)
    ]


def distance_group(streets):
    """How far away the nearest count on the same street is."""
    near = np.where(streets["same_m"] <= NEARBY_M, "within 500 m", "further away")
    return np.where(streets["same_m"].isna(), "no count on the street", near)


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


NOTES = [
    "Verdict of the trial: a draw. The model finds about as many over streets as looking next to "
    + "streets already counted over, which needs no AI. We use it because it gives every street a "
    + "chance, and those chances match what happened.",
    "Chances were checked against how far away the nearest count on the same street is. Within "
    + "500 m they hold. With no count on the street they run a little low, and between the two they "
    + "run high. Too few high chances without a count within 500 m were tested to quote them.",
    "The win rule was fixed first: the 95% range of the model's lead had to stay above zero.",
    "The city chose which streets to count, so results on uncounted streets may be lower.",
    "predictions.parquet comes from the volume model, which does not use nearby counts, so a "
    + "street's estimate and its chance can point different ways.",
    "The road file does not say which Local streets are residential. Some of the busiest serve "
    + "shops, hospitals or industry, and our two odd-case rules do not catch those.",
]


def main():
    roads, X_all, counted, X = load_inputs()
    counts = counted[["segment_id", "daily_volume", "year", "count_days"]]
    streets = pd.DataFrame(roads[["segment_id", "name", "road_class", "official_class"]])
    streets = streets.assign(
        x=X_all["x"], y=X_all["y"], limit=streets["official_class"].map(LIMITS)
    )
    streets = streets.merge(counts, on="segment_id", how="left")
    streets = streets.astype({"year": "Int64", "count_days": "Int64"})
    streets = streets.rename(columns={"daily_volume": "volume"})
    streets["log_volume"] = np.log(streets["volume"])
    known = streets.set_index("segment_id").loc[counted["segment_id"]].reset_index()  # as in X

    todo = streets["volume"].isna() & streets["limit"].notna()
    uncounted = nearby_facts(streets[todo], known)
    chance = predict_chance(X, known, X_all[todo], uncounted)
    streets.loc[todo, "chance_over"] = uncounted["chance_over"] = chance
    streets = add_status(streets[streets["limit"].notna()].copy())
    columns = ["segment_id", "limit", "volume", "year", "status", "chance_over"]
    table = streets[columns].rename(columns={"volume": "counted_volume"}).astype({"limit": int})
    table.to_parquet(PROCESSED / "overload.parquet", index=False)

    # Test 1, how the list is really used: hide single streets, leave the counts around them.
    single = KFold(N_FOLDS, shuffle=True, random_state=SEED).split(X)
    scored = score_hidden(X, known, single)
    scored["weight"] = match_weights(scored, uncounted)
    trial = compare(scored, ["model", "neighbour_rule", "neighbour_then_long_rule"], len(uncounted))
    # Test 2, an area nobody has counted: hide 3 km squares and every street name in them.
    area = score_hidden(X, known, make_folds(X, known["name"].to_numpy()))
    high = scored[scored["model"] > HIGH_CHANCE]
    unsure = uncounted[
        (uncounted["chance_over"] > HIGH_CHANCE) & ~(uncounted["same_m"] <= NEARBY_M)
    ]
    first = streets[streets["status"] == "check_first"]
    facts = headline_facts(streets, roads)
    new = facts[f"Local_since_{NEWEST_YEAR}"]
    report = {
        "headline": (
            f"Of {new['counted']:,} Local street segments the city counted since {NEWEST_YEAR}, "
            f"{new['over']} carry more than {LIMITS['Local']:,} vehicles a day, the city's "
            f"guideline for a Local street. They are on {new['street_names']} streets."
        ),
        "test_sentence": (
            f"In a test on counted streets, {100 * trial['458_picks']['model']:.0f} of 100 picks "
            f"were over the guideline, against {100 * trial['random']:.0f} at random. Looking "
            f"next to streets already counted over found {100 * trial['458_picks']['neighbour_rule']:.0f}, "
            "too close to call."
        ),
        "check_first": {
            "streets": len(first),
            "rule": f"Highest chances, as many as were last counted in {PREDICT_YEAR}.",
            "lowest_chance": round(float(first["chance_over"].min()), 3),
            "expected_share_over": round(float(first["chance_over"].mean()), 3),
        },
        "trial": trial,
        "calibration": {
            "by_chance": said_and_happened(scored, pd.cut(scored["model"], CHANCE_BINS)),
            "by_distance_to_count": said_and_happened(scored, distance_group(scored)),
            "by_distance_when_chance_is_high": said_and_happened(high, distance_group(high)),
        },
        "area_nobody_has_counted": {
            "random_in_100": round(100 * float(area["over"].mean()), 1),
            "over_in_top_100": {
                p: int(area.nlargest(100, p)["over"].sum()) for p in ("model", "long_street_rule")
            },
        },
        "facts": facts,
        "next_to_an_over_count": uncounted.loc[uncounted["nearby_load"] > 1, "segment_id"].tolist(),
        "high_chance_but_no_count_within_500_m": unsure["segment_id"].tolist(),
        "notes": NOTES,
    }
    (REPORTS / "overload.json").write_text(json.dumps(report, indent=1))
    print(
        json.dumps({k: v for k, v in report.items() if not k.startswith(("facts", "next", "high"))})
    )


if __name__ == "__main__":
    with threadpool_limits(THREADS):
        main()
