"""Estimate average weekday vehicles on every road, including those the city never counted.

The model learns from about 14,000 counted segments. It may look at three things: facts about the
road, counts on other roads nearby, and the city's intersection counts. A road's own street count
is always hidden while that road is being tested.
"""

import json

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy.spatial import cKDTree
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.model_selection import GroupKFold, KFold
from threadpoolctl import threadpool_limits

from notbuilt.config import (
    CRS_LATLON,
    CRS_METRES,
    LIMITS,
    PROCESSED,
    RECENT_YEAR,
    REPORTS,
    ROAD_CLASSES,
    SEED,
)  # fmt: skip
from notbuilt.exam import locked_quarter, locked_test
from notbuilt.network import split_overpasses

# Counts span 1993 to 2026. Uncounted roads are predicted for the last complete year of data.
PREDICT_YEAR = 2025
DOWNTOWN_LONLAT = (-79.3817, 43.6487)  # King St and Bay St, the middle of the financial district
BLOCK_M = 3000  # side of the map squares held out together
N_FOLDS = 5
COVERAGE = 0.80  # the share of roads whose true count should fall inside low..high
THREADS = 4  # as fast as using them all, and leaves the computer usable

# Boosted trees: many small decision trees, each correcting the ones before it. Early stopping is
# off because it would tune itself on a random split, which would peek at the answers.
TREES = {
    "max_iter": 200, "max_leaf_nodes": 16, "learning_rate": 0.05,
    "early_stopping": False, "random_state": SEED,
}  # fmt: skip

# `medium` confidence needs both: an 80% range no wider than "half to double", and enough counts
# in that road class to have checked the range properly. Every other uncounted road is `low`.
MEDIUM_MAX_FACTOR = 2.0
MEDIUM_MIN_COUNTS = 500
MIN_GROUP = 50  # with fewer counts than this, use the range of the whole road class

NEAREST = 5  # how many surrounding counts to look at
NEARBY_M = 500  # a count on the same street this close probably describes this road too
# Counts closer than this are ignored: the other side of a divided road is the same road, and
# would make the test look better than it is. It also stops a road seeing its own count.
TWIN_M = 40
# How far to move from the trees' guess to the street's own intersection count, see blend. Learned
# inside the training folds, the share came out between 0.20 and 0.42. We picked 0.3 after seeing
# those results, because one fixed number is simpler and scored about the same (blend_test.json).
OWN_COUNT_SHARE = 0.3
EVIDENCE = ["intersection count", "count on the same street", "road only"]

FLOWS = ["log_flow_nav", "log_flow_varied"]


def build_features(roads, hoods, flows):
    """One row of inputs per road, using only facts known for every road (never a count)."""
    middle = roads.interpolate(0.5, normalized=True)
    f = pd.DataFrame(index=roads.index)
    f["class_rank"] = roads["road_class"].map(ROAD_CLASSES.index)  # 0 = Expressway, 5 = Local
    f["is_oneway"] = (roads["oneway"] != 0).astype(int)
    f["length_m"] = roads["length_m"]
    f["street_km"] = roads.groupby("name")["length_m"].transform("sum") / 1000
    f["x"], f["y"] = middle.x, middle.y
    to_metres = Transformer.from_crs(CRS_LATLON, CRS_METRES, always_xy=True)
    centre_x, centre_y = to_metres.transform(*DOWNTOWN_LONLAT)
    f["km_downtown"] = np.hypot(middle.x - centre_x, middle.y - centre_y) / 1000

    # Ends: how many other roads join here, and what is the most important one?
    ends = pd.concat(
        pd.DataFrame({"road": roads.index, "node": roads[column], "rank": f["class_rank"]})
        for column in ("from_node", "to_node")
    )
    at_node = ends.groupby("node").size()
    others = pd.DataFrame({c: roads[c].map(at_node) - 1 for c in ("from_node", "to_node")})
    f["roads_at_ends_min"], f["roads_at_ends_max"] = others.min(axis=1), others.max(axis=1)
    touching = ends.merge(ends, on="node", suffixes=("", "_other"))
    touching = touching[touching["road"] != touching["road_other"]]
    best = touching.groupby("road")["rank_other"].min()
    f["best_class_touching"] = best.reindex(f.index).fillna(len(ROAD_CLASSES))  # 6 = touches none

    areas = hoods[["geometry"]].assign(
        people_per_km2=hoods["population"] / hoods.area * 1e6,
        jobs_per_km2=hoods["jobs"] / hoods.area * 1e6,
    )
    points = gpd.GeoDataFrame(geometry=middle, crs=roads.crs)
    near = gpd.sjoin_nearest(points, areas)  # nearest, as some roads sit just past the city edge
    near = near[~near.index.duplicated()]
    f["people_per_km2"], f["jobs_per_km2"] = near["people_per_km2"], near["jobs_per_km2"]

    by_segment = flows.set_index("segment_id")
    for column in ("flow_nav", "flow_varied"):
        f["log_" + column] = np.log1p(roads["segment_id"].map(by_segment[column]))
    return f


def load_inputs():
    """Return every road, the facts the model may use, the counted roads and the corner estimates.

    `known` holds the counted roads in the order of counts.parquet, with their facts in `X_known`.
    Each gets the year it was counted, so the model can learn how traffic changed; every other
    road gets PREDICT_YEAR.
    """
    roads = gpd.read_parquet(PROCESSED / "roads.parquet")
    hoods = gpd.read_parquet(PROCESSED / "hoods.parquet")
    flows = pd.read_parquet(PROCESSED / "flows.parquet")
    counts = pd.read_parquet(PROCESSED / "counts.parquet")
    # The city joins roads that only cross on a bridge. Undo that before looking at road ends.
    X = build_features(split_overpasses(roads), hoods, flows).assign(year=PREDICT_YEAR)

    streets = pd.DataFrame(roads[["segment_id", "name", "road_class", "official_class"]])
    streets["x"], streets["y"] = X["x"], X["y"]
    ends = pd.read_parquet(PROCESSED / "intersections.parquet").sort_values("year")
    ends["log_volume"] = np.log(ends["daily_estimate"])
    corners = ends.groupby("segment_id").agg(
        corner_newest=("log_volume", "last"), log_volume=("log_volume", "mean"),
        corner_year=("year", "last"), corner_ends=("year", "size"),
    )  # fmt: skip
    corners = streets.merge(corners, on="segment_id")
    own = ["segment_id", "corner_newest", "corner_year", "corner_ends"]
    streets = streets.merge(corners[own], on="segment_id", how="left")

    row = pd.Series(roads.index, roads["segment_id"]).loc[counts["segment_id"]]
    known = streets.loc[row].reset_index(drop=True)
    known["volume"], known["year"] = counts["daily_volume"], counts["year"]
    known["log_volume"] = np.log(known["volume"])
    X_known = X.loc[row].reset_index(drop=True).assign(year=known["year"])
    return roads, streets, X, known, X_known, corners


def same_street(streets, sources, value):
    """What `sources` on the same street say: the closest value, how far away it is, and an average
    that trusts close ones more. All NaN where the street has none."""
    closest, metres, average = np.full((3, len(streets)), np.nan)
    xy, there = streets[["x", "y"]].to_numpy(), sources[["x", "y"]].to_numpy()
    value = np.asarray(value)
    by_name = sources.groupby("name").indices
    for name, rows in streets.groupby("name").indices.items():
        if name == "Unnamed" or name not in by_name:
            continue
        k = range(1, min(NEAREST, len(by_name[name])) + 1)
        distance, which = cKDTree(there[by_name[name]]).query(xy[rows], k=k)
        values = value[by_name[name]][which]
        distance = np.where(distance < TWIN_M, np.inf, distance)  # see TWIN_M
        ok = np.isfinite(distance).any(axis=1)
        rows, distance, values = rows[ok], distance[ok], values[ok]
        first = distance.argmin(axis=1)[:, None]
        closest[rows] = np.take_along_axis(values, first, axis=1)[:, 0]
        metres[rows] = np.take_along_axis(distance, first, axis=1)[:, 0]
        trust = 1 / (distance + 100) ** 2  # 100 m keeps one very close count from deciding alone
        average[rows] = (values * trust).sum(axis=1) / trust.sum(axis=1)
    return closest, metres, average


def look_around(streets, sources, usual, prefix):
    """Turn one kind of count into inputs, always compared with the usual count of its class."""
    busier = (sources["log_volume"] - sources["road_class"].map(usual)).to_numpy()
    closest, metres, average = same_street(streets, sources, busier)
    distance, which = cKDTree(sources[["x", "y"]]).query(streets[["x", "y"]], k=2 * NEAREST)
    allowed = distance >= TWIN_M
    use = allowed & (allowed.cumsum(axis=1) <= NEAREST)
    around = (busier[which] * use).sum(axis=1) / use.sum(axis=1)
    columns = {"same": closest, "same_m": metres, "same_average": average, "around": around}
    return pd.DataFrame({f"{prefix}_{k}": v for k, v in columns.items()}, index=streets.index)


def add_evidence(X, streets, known, corners):
    """Add what counts say. `known` must not include any street count that should stay hidden."""
    usual = known.groupby("road_class")["log_volume"].median()
    f = pd.concat([X, look_around(streets, known, usual, "street")], axis=1)
    if corners is not None:
        f = pd.concat([f, look_around(streets, corners, usual, "corner")], axis=1)
        f["corner_here"] = streets["corner_newest"] - streets["road_class"].map(usual)
        f[["corner_year", "corner_ends"]] = streets[["corner_year", "corner_ends"]]
    return f


def area_folds(X, names, n_folds=N_FOLDS, seed=SEED):
    """Folds for "no street counts nearby": none anywhere near the tested road.

    We hide whole 3 km map squares, and also drop every street name in the test from training,
    because long streets cross many squares. Intersection counts stay visible: they are a separate
    survey, and in real use we have them there.
    """
    squares = block_ids(X["x"], X["y"])
    folds = GroupKFold(n_folds, shuffle=True, random_state=seed).split(X, groups=squares)
    return [(train[~np.isin(names[train], names[test])], test) for train, test in folds]


def block_ids(x, y):
    """Name the BLOCK_M map square each point falls in."""
    return np.array([f"{a:.0f}_{b:.0f}" for a, b in zip(x // BLOCK_M, y // BLOCK_M, strict=True)])


def evidence(inputs):
    """The best thing we know about each road. Errors differ a lot between the three."""
    corner = inputs.get("corner_year", pd.Series(np.nan, inputs.index)) >= RECENT_YEAR
    near = inputs["street_same_m"] <= NEARBY_M
    choices = ["intersection count", "count on the same street"]
    return pd.Series(np.select([corner, near], choices, "road only"), inputs.index)


def nearby_facts(streets, known):
    """How far the nearest counts are, and how full the same street is next door (count / limit).
    Not inputs: exam.py uses the distances, and the load is the simple rule the model must beat."""
    limit = known["official_class"].map(LIMITS)
    limited = known[limit.notna()]
    load, metres, _ = same_street(streets, limited, limited["volume"] / limit[limit.notna()])
    distance = cKDTree(known[["x", "y"]]).query(streets[["x", "y"]], k=NEAREST)[0]
    return pd.DataFrame(
        {
            "same_m": metres,
            "any_m": np.where(distance < TWIN_M, np.inf, distance).min(axis=1),
            "neighbour_load": np.where(metres <= NEARBY_M, load, np.nan),
        },
        index=streets.index,
    )


def fit(inputs, y):
    """Two versions of the same model: one aims at the average, one at the middle value, which
    ignores odd counts. Their average was slightly better than either."""
    return [
        HistGradientBoostingRegressor(**TREES, loss=loss).fit(inputs, y)
        for loss in ("squared_error", "absolute_error")
    ]


def blend(guess, inputs, roads):
    """Move the trees' guess part of the way to the street's own intersection count.

    Only for quiet streets with a recent intersection count and no street count close by on the
    same street. Quiet, because that is where the scaling to a full day was learned.
    """
    recent = evidence(inputs) == "intersection count"
    near = inputs["street_same_m"] <= NEARBY_M
    use = recent & ~near & roads["official_class"].isin(LIMITS)
    return np.where(use, guess + OWN_COUNT_SHARE * (roads["corner_newest"] - guess), guess)


def estimate(X_known, known, X_new, new, corners, drop=()):
    """Predict log vehicles for the roads in `new`, using only the street counts in `known`."""
    seen = add_evidence(X_known, known, known, corners).drop(columns=list(drop))
    inputs = add_evidence(X_new, new, known, corners).drop(columns=list(drop))
    models = fit(seen, known["log_volume"])
    guess = np.mean([m.predict(inputs) for m in models], axis=0)
    return blend(guess, inputs, new), inputs, models


def exam_folds(X, known):
    """The two tests, as (train, test) row numbers. The locked quarter is in neither of them."""
    rest = np.flatnonzero(~locked_quarter(known["segment_id"]))
    splits = {
        "hidden_street": KFold(N_FOLDS, shuffle=True, random_state=SEED).split(rest),
        "hidden_area": area_folds(X.iloc[rest], known["name"].to_numpy()[rest]),
    }
    return {name: [(rest[a], rest[b]) for a, b in split] for name, split in splits.items()}


def predict_hidden(X, known, corners, folds, drop=()):
    """Predict each tested road while its own street count is hidden. One row per tested road."""
    parts = []
    for number, (train, test) in enumerate(folds):
        seen, hidden = known.iloc[train], known.iloc[test]
        guess, inputs, models = estimate(X.iloc[train], seen, X.iloc[test], hidden, corners, drop)
        # The baseline to beat: guess the middle count of the road's class.
        middle = seen.groupby("road_class")["log_volume"].median()
        rows = hidden[["segment_id", "name", "road_class", "official_class", "log_volume"]]
        rows = rows.assign(fold=number, estimate=guess, evidence=evidence(inputs))
        rows["trees_only"] = np.mean([m.predict(inputs) for m in models], axis=0)  # no blend
        rows["class_median"] = hidden["road_class"].map(middle)
        parts.append(pd.concat([rows, nearby_facts(hidden, seen)], axis=1))
    return pd.concat(parts).sort_index()


def range_factors(rows):
    """How far to stretch an estimate so that 80% of true counts fall inside.

    This is conformal calibration: collect the errors made on roads whose count was hidden, sort
    them, and take the size that covers 80%. Errors are in logs, so the answer is a factor: 2.0
    means the range runs from half the estimate to double it. One factor per class and evidence.
    """
    miss = (rows["log_volume"] - rows["estimate"]).abs()

    def factor(e):
        rank = min(int(np.ceil((len(e) + 1) * COVERAGE)), len(e))  # +1 corrects small samples
        return float(np.exp(np.sort(e)[rank - 1]))

    whole = miss.groupby(rows["road_class"]).agg(factor)
    groups = miss.groupby([rows["road_class"], rows["evidence"]])
    big = groups.agg(factor)[groups.size() >= MIN_GROUP]
    return {(c, e): big.get((c, e), whole[c]) for c in whole.index for e in EVIDENCE}


def look_up(factors, rows):
    """The range factor for each road."""
    return np.array(
        [factors[key] for key in zip(rows["road_class"], rows["evidence"], strict=True)]
    )


def range_check(rows):
    """How often the true count falls inside the range, using ranges learned on the other folds."""
    inside = []
    for fold, group in rows.groupby("fold"):
        factors = look_up(range_factors(rows[rows["fold"] != fold]), group)
        inside.append((group["log_volume"] - group["estimate"]).abs() <= np.log(factors))
    inside = pd.concat(inside)
    return {
        "target": COVERAGE,
        "actual": round(float(inside.mean()), 3),
        "by_class": inside.groupby(rows["road_class"]).mean().round(3).to_dict(),
        "measured_on": "the hidden_street test, with ranges learned on the other folds",
    }


def score(rows, column="estimate"):
    """Error figures for hidden roads. Everything is in log vehicles."""
    miss = (rows["log_volume"] - rows[column]).abs()
    spread = rows["log_volume"] - rows["log_volume"].mean()
    return {
        "n": len(rows),
        "median_abs_pct_error": round(
            float(100 * np.median(np.abs(np.exp(rows[column] - rows["log_volume"]) - 1))), 1
        ),
        "within_factor_2": round(float((miss <= np.log(2)).mean()), 3),
        "r2_log": round(float(1 - (miss**2).sum() / (spread**2).sum()), 3),
    }


def score_all(rows, column="estimate"):
    """Scores overall, for each road class and for each kind of evidence."""
    groups = [("All", rows), *rows.groupby("road_class"), *rows.groupby("evidence")]
    return {name: score(g, column) for name, g in groups}


def importance(models, inputs, y):
    """Shuffle one input at a time on hidden roads and see how much worse the model gets."""
    lost = permutation_importance(models[0], inputs, y, n_repeats=3, random_state=SEED)
    ranked = pd.Series(lost.importances_mean, inputs.columns).sort_values(ascending=False)
    return {name: round(float(v), 4) for name, v in ranked.items()}


def make_predictions(streets, everywhere, hidden):
    """One row per road, as described in CONTRACT.md.

    Counted roads show what the model said while their own count was hidden from it, so comparing
    predicted with observed is a fair test, not the model repeating an answer.
    """
    factors = range_factors(hidden)
    table = everywhere.set_index("segment_id")
    seen = hidden.set_index("segment_id")
    table.loc[seen.index, ["estimate", "evidence"]] = seen[["estimate", "evidence"]]
    factor = look_up(factors, table)
    table["predicted_volume"] = np.exp(table["estimate"])
    table["low"] = table["predicted_volume"] / factor
    table["high"] = table["predicted_volume"] * factor
    table["observed_volume"] = np.exp(seen["log_volume"])
    enough = table["road_class"].map(hidden["road_class"].value_counts()) >= MEDIUM_MIN_COUNTS
    table["confidence"] = np.where(enough & (factor <= MEDIUM_MAX_FACTOR), "medium", "low")
    table.loc[seen.index, "confidence"] = "counted"
    columns = ["predicted_volume", "low", "high", "observed_volume", "confidence", "evidence"]
    return table.loc[streets["segment_id"], columns].reset_index()


NOTES = [
    "Road class does most of the work: compare the model with the class_median baseline.",
    "Some of the error is in the counts: many last 1 to 3 days. See recounts in overload.json.",
    "The city chose which roads to count, so uncounted roads may differ in ways we cannot test.",
    "An intersection count may be newer than the street count it is tested against. That is fair "
    + "for filling gaps, which is what we do, but it is not a forecast.",
    "Do not quote numbers for expressways or ramps: only 35 expressway counts, and trees cannot "
    + "predict above what they have seen, so Highway 401 is probably far too low.",
    "A simulated flow of zero means the simulation cannot see the street, not that it is empty.",
    f"Some estimates are moved {OWN_COUNT_SHARE:.0%} of the way to the street's own intersection "
    + "count. That share was picked after seeing results, see blend_test.json.",
    "Importance shows what the trees rely on, before the blend, on one fold of the hidden_street "
    + "test. It does not show what causes traffic.",
    "The headline is version 2 on the locked roads, frozen in locked_test.json. Everything else is "
    + "the present model on roads used to build the method, so it may flatter the model a little.",
]


def main():
    _, streets, X_all, known, X, corners = load_inputs()
    folds = exam_folds(X, known)
    tests = {}
    for name, split in folds.items():
        rows = predict_hidden(X, known, corners, split)
        rows["without_intersections"] = predict_hidden(X, known, None, split)["estimate"]
        tests[name] = rows.assign(test=name)
    no_flows = predict_hidden(X, known, corners, folds["hidden_street"], FLOWS)
    pd.concat(tests.values()).to_parquet(PROCESSED / "exam.parquet", index=False)

    # The exam is over: now use every count.
    whole = KFold(N_FOLDS, shuffle=True, random_state=SEED).split(known)
    hidden = predict_hidden(X, known, corners, whole)
    guess, inputs, _ = estimate(X, known, X_all, streets, corners)
    everywhere = streets[["segment_id", "road_class"]].assign(
        estimate=guess, evidence=evidence(inputs)
    )
    predictions = make_predictions(streets, everywhere, hidden)
    predictions.to_parquet(PROCESSED / "predictions.parquet", index=False)

    train, test = folds["hidden_street"][0]
    seen, unseen = known.iloc[train], known.iloc[test]
    _, inputs, models = estimate(X.iloc[train], seen, X.iloc[test], unseen, corners)
    columns = ["estimate", "without_intersections", "class_median"]
    report = {
        "headline": locked_test()["daily_volume"]["sentence"],
        "notes": NOTES,
        "counted_roads": len(known),
        "uncounted_roads": len(streets) - len(known),
        "tests": {name: {c: score_all(rows, c) for c in columns} for name, rows in tests.items()},
        "range_80": range_check(tests["hidden_street"]),
        "do_simulated_flows_help": {
            "with_flows": score(tests["hidden_street"]), "without_flows": score(no_flows),
        },
        "r2_lost_if_shuffled": importance(models, inputs, unseen["log_volume"]),
        "confidence_counts": predictions["confidence"].value_counts().to_dict(),
        "evidence_counts": predictions["evidence"].value_counts().to_dict(),
        "predict_year": PREDICT_YEAR,
    }  # fmt: skip
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "model.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    with threadpool_limits(THREADS):
        main()
