"""Estimate average weekday vehicles on every road, including those the city never counted.

The model learns from about 14,000 counted segments. The hard part is not the model but an honest
error figure: see `make_folds` for how it is tested and `range_factors` for the 80% range.
"""

import json

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.model_selection import GroupKFold
from threadpoolctl import threadpool_limits

from notbuilt.config import CRS_LATLON, CRS_METRES, PROCESSED, REPORTS, ROAD_CLASSES, SEED
from notbuilt.network import split_overpasses

# Counts span 1993 to 2026. Uncounted roads are predicted for the last complete year of data.
PREDICT_YEAR = 2025
DOWNTOWN_LONLAT = (-79.3817, 43.6487)  # King St and Bay St, the middle of the financial district
BLOCK_M = 3000  # side of the map squares held out together
N_FOLDS = 5
INNER_FOLDS = 3  # used inside the training data to measure the usual error
COVERAGE = 0.80  # the share of roads whose true count should fall inside low..high
THREADS = 4  # as fast as using them all, and leaves the computer usable

# Boosted trees: many small decision trees, each correcting the ones before it. Early stopping is
# off because it would tune itself on a random split, which leaks (see make_folds).
TREES = {
    "max_iter": 200, "max_leaf_nodes": 16, "learning_rate": 0.05,
    "early_stopping": False, "random_state": SEED,
}  # fmt: skip

# `medium` confidence needs both: an 80% range no wider than "half to double", and enough counts
# in that road class to have checked the range properly. Every other uncounted road is `low`.
MEDIUM_MAX_FACTOR = 2.0
MEDIUM_MIN_COUNTS = 500

FLOWS = ["log_flow_nav", "log_flow_varied"]
FEATURES = [
    "class_rank", "is_oneway", "length_m", "street_km", "x", "y", "km_downtown",
    "roads_at_ends_min", "roads_at_ends_max", "best_class_touching",
    "people_per_km2", "jobs_per_km2", "year",
]  # fmt: skip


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
    """Return roads, model inputs for every road, and the counted roads with their own inputs.

    `counted` lines up with `X`, row by row. Each counted road gets the year it was counted, so
    the model can learn how traffic changed; every other road gets PREDICT_YEAR.
    """
    roads = gpd.read_parquet(PROCESSED / "roads.parquet")
    hoods = gpd.read_parquet(PROCESSED / "hoods.parquet")
    flows = pd.read_parquet(PROCESSED / "flows.parquet")
    counts = pd.read_parquet(PROCESSED / "counts.parquet")
    # The city joins roads that only cross on a bridge. Undo that before looking at road ends.
    X_all = build_features(split_overpasses(roads), hoods, flows).assign(year=PREDICT_YEAR)

    facts = roads[["segment_id", "name", "road_class", "official_class"]]
    counted = counts.merge(facts, on="segment_id", how="left")
    row = pd.Series(roads.index, roads["segment_id"]).loc[counts["segment_id"]]
    X = X_all.loc[row].assign(year=counts["year"].to_numpy()).reset_index(drop=True)
    return roads, X_all, counted, X


def make_folds(X, names, n_folds=N_FOLDS):
    """Split counted roads into train and test so the model cannot copy a neighbour's answer.

    Two pieces of one street carry nearly the same cars. A random split puts one in training and
    the other in the test, which flatters the model. So we hide whole 3 km map squares, and also
    drop every street name in the test from training, because long streets cross many squares.
    """
    squares = block_ids(X["x"], X["y"])
    folds = GroupKFold(n_folds, shuffle=True, random_state=SEED).split(X, groups=squares)
    return [(train[~np.isin(names[train], names[test])], test) for train, test in folds]


def block_ids(x, y):
    """Name the BLOCK_M map square each point falls in."""
    return np.array([f"{a:.0f}_{b:.0f}" for a, b in zip(x // BLOCK_M, y // BLOCK_M, strict=True)])


def range_factors(errors, classes):
    """How far to stretch each class's estimate so that 80% of true counts fall inside.

    This is conformal calibration: collect the errors made on roads the model had not seen, sort
    them, and take the size that covers 80%. Errors are in logs, so the answer is a factor:
    2.0 means the range runs from half the estimate to double it.
    """
    factors = {}
    for name, e in pd.Series(np.abs(errors)).groupby(np.asarray(classes)):
        rank = min(int(np.ceil((len(e) + 1) * COVERAGE)), len(e))  # +1 corrects small samples
        factors[name] = float(np.exp(np.sort(e)[rank - 1]))
    return factors


def fit(X, y, names):
    """Fit on all the data given, and measure the usual error on parts hidden from the model.

    Testing calls this on training folds alone, so nothing about the test roads can slip in.
    """
    errors = np.empty(len(y))
    for train, test in make_folds(X, names, INNER_FOLDS):
        inner = HistGradientBoostingRegressor(**TREES).fit(X.iloc[train], y[train])
        errors[test] = y[test] - inner.predict(X.iloc[test])
    return HistGradientBoostingRegressor(**TREES).fit(X, y), errors


def validate(X, y, classes, names):
    """Predict every counted road from a model that never saw it. Returns a table and the models."""
    out = pd.DataFrame({"actual": y, "road_class": classes})
    models = []
    for number, (train, test) in enumerate(make_folds(X, names)):
        model, errors = fit(X.iloc[train], y[train], names[train])
        factors = range_factors(errors, classes[train])
        median = pd.Series(y[train]).groupby(classes[train]).median()
        out.loc[test, "fold"] = number
        out.loc[test, "model"] = model.predict(X.iloc[test])
        out.loc[test, "factor"] = pd.Series(classes[test]).map(factors).to_numpy()
        # The baseline to beat: guess the middle count of the road's class.
        out.loc[test, "class_median"] = pd.Series(classes[test]).map(median).to_numpy()
        models.append((model, test))
    return out, models


def score(actual, predicted):
    """Error figures for one set of held-out predictions. Both inputs are log vehicles."""
    miss = actual - predicted
    return {
        "n": len(actual),
        "median_abs_pct_error": round(float(100 * np.median(np.abs(np.exp(-miss) - 1))), 1),
        "within_factor_2": round(float((np.abs(miss) <= np.log(2)).mean()), 3),
        "r2_log": round(float(1 - (miss**2).sum() / ((actual - actual.mean()) ** 2).sum()), 3),
    }


def score_all(held_out, column):
    """Scores overall and for each road class."""
    by_class = {n: score(g["actual"], g[column]) for n, g in held_out.groupby("road_class")}
    return {"All": score(held_out["actual"], held_out[column])} | by_class


def coverage(held_out):
    """Did 80% of the true counts really land inside the range?"""
    inside = np.abs(held_out["actual"] - held_out["model"]) <= np.log(held_out["factor"])
    return {
        "target": COVERAGE,
        "actual": round(float(inside.mean()), 3),
        "by_class": inside.groupby(held_out["road_class"]).mean().round(3).to_dict(),
    }


def compare_flows(with_flows, without_flows):
    """The same test with and without the simulated flows, fold by fold."""

    def error(held_out):
        return ((held_out["actual"] - held_out["model"]) ** 2).groupby(held_out["fold"]).mean()

    cut = 1 - error(with_flows) / error(without_flows)
    return {
        "with_flows": score(with_flows["actual"], with_flows["model"]),
        "without_flows": score(without_flows["actual"], without_flows["model"]),
        "squared_error_cut_by_fold": cut.round(3).tolist(),
    }


def importance(models, X, y):
    """Shuffle one input at a time on held-out roads and see how much worse the model gets."""
    drops = [
        permutation_importance(
            model, X.iloc[test], y[test], scoring="r2", n_repeats=3, random_state=SEED
        ).importances_mean
        for model, test in models
    ]
    ranked = pd.Series(np.mean(drops, axis=0), X.columns).sort_values(ascending=False)
    return {name: round(float(lost), 4) for name, lost in ranked.items()}


def confidence_label(road_class, factors, n_counts):
    """How far to trust the estimate for uncounted roads of one class. See MEDIUM_MAX_FACTOR."""
    enough = n_counts.get(road_class, 0) >= MEDIUM_MIN_COUNTS
    return "medium" if enough and factors[road_class] <= MEDIUM_MAX_FACTOR else "low"


def make_predictions(roads, log_volume, factors, counted, held_out):
    """One row per road, as described in CONTRACT.md.

    Counted roads show what the model said while their part of the city was hidden from it, so
    comparing predicted with observed is a fair test, not the model repeating an answer.
    """
    n_counts = counted["road_class"].value_counts()
    labels = {name: confidence_label(name, factors, n_counts) for name in factors}
    table = pd.DataFrame(
        {
            "log_volume": log_volume,
            "factor": roads["road_class"].map(factors).to_numpy(),
            "confidence": roads["road_class"].map(labels).to_numpy(),
        },
        index=pd.Index(roads["segment_id"], name="segment_id"),
    )
    seen = counted["segment_id"]
    table.loc[seen, "log_volume"] = held_out["model"].to_numpy()
    table.loc[seen, "factor"] = held_out["factor"].to_numpy()
    table.loc[seen, "confidence"] = "counted"
    table["predicted_volume"] = np.exp(table["log_volume"])
    table["low"] = table["predicted_volume"] / table["factor"]
    table["high"] = table["predicted_volume"] * table["factor"]
    table["observed_volume"] = counted.set_index("segment_id")["daily_volume"]
    columns = ["predicted_volume", "low", "high", "observed_volume", "confidence"]
    return table[columns].reset_index()


NOTES = [
    "Road class does most of the work: compare the model with the class_median baseline.",
    "Some of the error is in the counts: many last 1 to 3 days, and some cover one direction only.",
    "The city chose which roads to count, so uncounted roads may differ in ways we cannot test.",
    "Do not quote numbers for expressways or ramps: only 35 expressway counts, and trees cannot "
    + "predict above what they have seen, so Highway 401 is probably far too low.",
    "A simulated flow of zero means the simulation cannot see the street, not that it is empty.",
    "Importance shows what the model relies on, not what causes traffic.",
]


def main():
    roads, X_all, counted, X = load_inputs()
    y = np.log(counted["daily_volume"].to_numpy())
    classes, names = counted["road_class"].to_numpy(), counted["name"].to_numpy()

    held_out, models = validate(X, y, classes, names)
    without_flows, _ = validate(X[FEATURES], y, classes, names)

    final, errors = fit(X, y, names)
    factors = range_factors(errors, classes)
    predictions = make_predictions(roads, final.predict(X_all), factors, counted, held_out)
    predictions.to_parquet(PROCESSED / "predictions.parquet", index=False)

    scores = {name: score_all(held_out, name) for name in ("model", "class_median")}
    best, plain = scores["model"]["All"], scores["class_median"]["All"]
    report = {
        "headline": (
            f"On streets and map squares hidden from the model, the middle error was "
            f"{best['median_abs_pct_error']:.0f}% and {100 * best['within_factor_2']:.0f}% of "
            f"estimates were within a factor of 2 of the count. Guessing the middle count of each "
            f"road class gives {plain['median_abs_pct_error']:.0f}% and "
            f"{100 * plain['within_factor_2']:.0f}%."
        ),
        "notes": NOTES,
        "counted_roads": len(counted),
        "uncounted_roads": len(roads) - len(counted),
        "test_on_hidden_squares": scores,
        "range_80": coverage(held_out)
        | {"factor_by_class": {k: round(v, 2) for k, v in factors.items()}},
        "do_simulated_flows_help": compare_flows(held_out, without_flows),
        "r2_lost_if_shuffled": importance(models, X, y),
        "confidence_counts": predictions["confidence"].value_counts().to_dict(),
        "predict_year": PREDICT_YEAR,
    }
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "model.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    with threadpool_limits(THREADS):
        main()
