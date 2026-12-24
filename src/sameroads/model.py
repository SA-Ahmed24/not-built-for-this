"""Estimate average weekday vehicles on every road, including those the City never counted.

The model learns from about 14,000 counted segments. The hard part is not the model but an honest
error figure: see `make_folds` for how it is tested, and `fit_with_range` for the 80% range.
"""

import json

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from sklearn.compose import make_column_transformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LinearRegression
from sklearn.model_selection import GroupKFold, KFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from threadpoolctl import threadpool_limits

from sameroads.config import CRS_LATLON, CRS_METRES, PROCESSED, REPORTS, ROAD_CLASSES, SEED

# Counts span 1993 to 2026. Uncounted roads are predicted for the last complete year of data.
PREDICT_YEAR = 2025
DOWNTOWN_LONLAT = (-79.3817, 43.6487)  # King St and Bay St, the middle of the financial district
BLOCK_M = 3000  # side of the map squares held out together
N_FOLDS = 5
COVERAGE = 0.80  # the share of roads whose true count should fall inside low..high

# Only two settings, small trees or medium trees. A longer search barely changed the error.
SETTINGS = [
    {"max_iter": 150, "max_leaf_nodes": 8},
    {"max_iter": 200, "max_leaf_nodes": 16},
]
INNER_FOLDS = 3  # used inside the training data to pick a setting and measure the usual error

# `medium` needs both: the 80% range is no wider than "half to double", and the road class has
# enough counts for that range to have been checked properly. Everything else uncounted is `low`.
MEDIUM_MAX_FACTOR = 2.0
MEDIUM_MIN_COUNTS = 500
# GEH works on hourly traffic. We assume a tenth of the day's cars pass in the busiest hour.
PEAK_HOUR_SHARE = 0.10

FLOWS = ["log_flow_nav", "log_flow_varied"]
FEATURES = [
    "class_rank", "is_oneway", "length_m", "street_km", "x", "y", "km_downtown",
    "roads_at_ends_min", "roads_at_ends_max", "best_class_touching",
    "people_per_km2", "jobs_per_km2", "year",
]  # fmt: skip


def build_features(roads, hoods, flows=None):
    """One row of inputs per road, using only facts known for every road (never a count)."""
    middle = roads.interpolate(0.5, normalized=True)
    f = pd.DataFrame(index=roads.index)
    f["class_rank"] = roads["road_class"].map(ROAD_CLASSES.index)  # 0 = Expressway, 5 = Local
    f["is_oneway"] = (roads["oneway"] != 0).astype(int)
    f["length_m"] = roads["length_m"]
    f["street_km"] = roads.groupby("name")["length_m"].transform("sum") / 1000
    f["x"], f["y"] = middle.x, middle.y
    centre = Transformer.from_crs(CRS_LATLON, CRS_METRES, always_xy=True).transform(
        *DOWNTOWN_LONLAT
    )
    f["km_downtown"] = np.hypot(middle.x - centre[0], middle.y - centre[1]) / 1000

    # Ends: how many other roads join here, and what is the most important one?
    ends = pd.concat(
        [
            pd.DataFrame({"road": roads.index, "node": roads[column], "rank": f["class_rank"]})
            for column in ("from_node", "to_node")
        ]
    )
    at_node = ends.groupby("node")["rank"].size()
    first, last = roads["from_node"].map(at_node) - 1, roads["to_node"].map(at_node) - 1
    f["roads_at_ends_min"], f["roads_at_ends_max"] = np.minimum(first, last), np.maximum(first, last)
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

    if flows is not None:
        by_segment = flows.set_index("segment_id")
        for column in ("flow_nav", "flow_varied"):
            f["log_" + column] = np.log1p(roads["segment_id"].map(by_segment[column]))
    return f


def make_folds(kind, X, names, n_folds=N_FOLDS):
    """Split counted roads into train and test.

    random: any road can be tested while the next piece of the same street is in training, so the
            model can nearly copy the answer. Shown only to expose how flattering that is.
    street: every piece of a named street is on the same side of the split.
    blocks: whole 3 km map squares are held out, so the model has to work in a part of the city
            where it has seen no counts. This is the headline.
    blocks_and_street: a stress test. As blocks, and training also loses every other piece of the
            streets being tested, since long roads run through many squares.
    """
    if kind == "random":
        return list(KFold(n_folds, shuffle=True, random_state=SEED).split(X))
    groups = names if kind == "street" else block_ids(X["x"], X["y"])
    folds = list(GroupKFold(n_folds, shuffle=True, random_state=SEED).split(X, groups=groups))
    if kind == "blocks_and_street":
        folds = [(train[~np.isin(names[train], names[test])], test) for train, test in folds]
    return folds


def block_ids(x, y):
    """Name the BLOCK_M map square each point falls in."""
    return np.array([f"{a:.0f}_{b:.0f}" for a, b in zip(x // BLOCK_M, y // BLOCK_M, strict=True)])


def new_model(settings):
    """Boosted trees: many small decision trees, each correcting the ones before it."""
    # Early stopping is off because it would tune itself on a random split, which leaks.
    return HistGradientBoostingRegressor(
        learning_rate=0.05, early_stopping=False, random_state=SEED, **settings
    )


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


def fit_with_range(X, y, classes, names, kind="blocks"):
    """Pick a setting and the 80% range using only the data given, then fit on all of it.

    Testing calls this on training folds alone, so nothing about the test roads can slip in.
    """
    folds = make_folds(kind, X, names, INNER_FOLDS)
    errors = []
    for settings in SETTINGS:
        unseen = np.empty(len(y))
        for train, test in folds:
            model = new_model(settings).fit(X.iloc[train], y[train])
            unseen[test] = y[test] - model.predict(X.iloc[test])
        errors.append(unseen)
    best = int(np.argmin([np.mean(e**2) for e in errors]))
    model = new_model(SETTINGS[best]).fit(X, y)
    return model, range_factors(errors[best], classes), SETTINGS[best]


def linear_baseline():
    """A straight-line model on the same inputs, with one constant per road class."""
    return make_pipeline(
        make_column_transformer(
            (OneHotEncoder(handle_unknown="ignore"), ["class_rank"]), remainder=StandardScaler()
        ),
        LinearRegression(),
    )


def validate(kind, X, y, classes, names):
    """Predict every counted road from a model that never saw it. Returns a table and the models."""
    out = pd.DataFrame({"actual": y, "road_class": classes})
    fitted = []
    for number, (train, test) in enumerate(make_folds(kind, X, names)):
        a, b = X.iloc[train], X.iloc[test]
        model, factors, settings = fit_with_range(a, y[train], classes[train], names[train], kind)
        class_median = pd.Series(y[train]).groupby(classes[train]).median()
        out.loc[test, "fold"] = number
        out.loc[test, "model"] = model.predict(b)
        out.loc[test, "factor"] = pd.Series(classes[test]).map(factors).to_numpy()
        out.loc[test, "class_median"] = pd.Series(classes[test]).map(class_median).to_numpy()
        out.loc[test, "linear"] = linear_baseline().fit(a, y[train]).predict(b)
        fitted.append((model, test, settings))
    return out, fitted


def score(actual, predicted, classes):
    """Error figures for one set of held-out predictions. Both inputs are log vehicles."""
    miss = actual - predicted
    factor = np.exp(np.abs(miss))  # 2.0 = the estimate is half or double the count
    cars, estimate = np.exp(actual) * PEAK_HOUR_SHARE, np.exp(predicted) * PEAK_HOUR_SHARE
    geh = np.sqrt(2 * (estimate - cars) ** 2 / (estimate + cars))
    around_class = actual - actual.groupby(classes).transform("mean")
    result = {
        "n": len(actual),
        "r2_log": 1 - (miss**2).sum() / ((actual - actual.mean()) ** 2).sum(),
        # Knowing the road class already explains most differences. This asks what is left.
        "r2_log_within_class": 1 - (miss**2).sum() / (around_class**2).sum(),
        "median_abs_pct_error": 100 * np.median(np.abs(np.exp(-miss) - 1)),
        "within_factor_1.5": (factor <= 1.5).mean(),
        "within_factor_2": (factor <= 2).mean(),
        "geh_under_5": (geh < 5).mean(),
    }
    return {key: round(float(value), 3) for key, value in result.items()}


def score_all(held_out, column="model"):
    """Scores overall and for each road class."""
    groups = [("All", held_out)] + [
        (name, held_out[held_out["road_class"] == name]) for name in ROAD_CLASSES
    ]
    return {name: score(g["actual"], g[column], g["road_class"]) for name, g in groups}


def coverage(held_out):
    """Did 80% of the true counts really land inside the range?"""
    inside = np.abs(held_out["actual"] - held_out["model"]) <= np.log(held_out["factor"])
    by_fold = inside.groupby(held_out["fold"]).mean()
    return {
        "target": COVERAGE,
        "actual": round(float(inside.mean()), 3),
        "by_class": inside.groupby(held_out["road_class"]).mean().round(3).to_dict(),
        "lowest_and_highest_fold": [round(by_fold.min(), 3), round(by_fold.max(), 3)],
    }


def importance(fitted, X, y, top=10):
    """Shuffle one input at a time on held-out roads and see how much worse the model gets."""
    drops = [
        permutation_importance(
            model, X.iloc[test], y[test], scoring="r2", n_repeats=3, random_state=SEED
        ).importances_mean
        for model, test, _ in fitted
    ]
    ranked = pd.Series(np.mean(drops, axis=0), X.columns).sort_values(ascending=False)
    return [{"feature": k, "r2_lost_if_shuffled": round(v, 4)} for k, v in ranked[:top].items()]


def flow_check(flows, counts, roads):
    """Do roads with more simulated cars also have more counted cars, within each class?"""
    table = counts.merge(flows, on="segment_id").merge(roads[["segment_id", "road_class"]])
    return {
        name: {
            "n": len(g),
            "rank_correlation_nav": round(g["daily_volume"].corr(g["flow_nav"], "spearman"), 3),
            "rank_correlation_varied": round(
                g["daily_volume"].corr(g["flow_varied"], "spearman"), 3
            ),
            "share_with_zero_flow_nav": round(float((g["flow_nav"] <= 0).mean()), 3),
        }
        for name, g in table.groupby("road_class")
    }


def compare_flows(with_flows, without_flows):
    """Ablation: the same test with and without the simulated flows, fold by fold."""

    def error(held_out):
        return ((held_out["actual"] - held_out["model"]) ** 2).groupby(held_out["fold"]).mean()

    gain = 1 - error(with_flows) / error(without_flows)
    return {
        "with_flows": score_all(with_flows)["All"],
        "without_flows": score_all(without_flows)["All"],
        "squared_error_cut_by_fold": gain.round(3).tolist(),
        "folds_improved": int((gain > 0).sum()),
    }


def confidence_label(road_class, factors, n_counts):
    """The label for uncounted roads of one class. See MEDIUM_MAX_FACTOR for the reasoning."""
    enough = n_counts.get(road_class, 0) >= MEDIUM_MIN_COUNTS
    narrow = factors.get(road_class, np.inf) <= MEDIUM_MAX_FACTOR
    return "medium" if enough and narrow else "low"


def make_predictions(roads, X_all, model, factors, counts, held_out):
    """One row per road, as described in CONTRACT.md.

    Uncounted roads use the final model. Counted roads show what the model said when their part of
    the city was hidden from it, for the year of the count, so comparing it with observed_volume
    is a fair test and not the model repeating an answer it was given.
    """
    n_counts = roads["road_class"][roads["segment_id"].isin(counts["segment_id"])].value_counts()
    log_volume = pd.Series(model.predict(X_all), roads["segment_id"])
    factor = pd.Series(roads["road_class"].map(factors).to_numpy(), roads["segment_id"])
    label = roads["road_class"].map(lambda c: confidence_label(c, factors, n_counts))
    label = pd.Series(label.to_numpy(), roads["segment_id"])

    seen = counts["segment_id"].to_numpy()
    log_volume.loc[seen] = held_out["model"].to_numpy()
    factor.loc[seen] = held_out["factor"].to_numpy()
    label.loc[seen] = "counted"
    volume = np.exp(log_volume)
    return pd.DataFrame(
        {
            "predicted_volume": volume,
            "low": volume / factor,
            "high": volume * factor,
            "observed_volume": counts.set_index("segment_id")["daily_volume"],
            "confidence": label,
        }
    ).rename_axis("segment_id").loc[roads["segment_id"]].reset_index()
