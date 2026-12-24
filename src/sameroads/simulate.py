"""Simulate car commutes on Toronto's roads: everyone on the fastest route, or spread out.

The idea: make a list of trips (who drives from where to where), send each trip
along a route, and count how many cars end up on every road.

Nothing here is measured traffic or Google data. Every trip is simulated.
"""

import json
import re
from concurrent.futures import ProcessPoolExecutor

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.sparse.csgraph import dijkstra
from scipy.stats import spearmanr

from sameroads import config
from sameroads.network import GATEWAY_WEIGHT, POINTS_PER_HOOD, load_city, make_graph, path_edges

# How fast interest in a destination fades with driving time: exp(-0.08 * minutes).
# A job 10 free-flow minutes further away is chosen a bit under half as often.
# Chosen by reasoning (city commutes are mostly tens of minutes), not fitted to counts.
DECAY_PER_MINUTE = 0.08

# Cars also cross the city edge. These are round assumptions, not data: about one in
# five Toronto drivers works outside the city, and commuters coming in outnumber them.
OUTBOUND_SHARE = 0.20  # share of resident drivers who work outside the city
INBOUND_PER_RESIDENT = 0.35  # cars coming in from outside, per resident driver

VARIED_ROUNDS = 20
SPREAD = 0.25  # sigma of the lognormal nudge: a typical misjudgement of about 25%
SPREADS_TO_TEST = [0.1, 0.25, 0.5]
SENSITIVITY_ROUNDS = 5  # fewer rounds, to keep the run short
MIN_HOOD_FLOW = 5  # daily cars; smaller neighbourhood rows are dropped to keep files small

PEARSON_LATLON = (43.6777, -79.6248)
AIRPORT_RADIUS_METRES = 2800
# Highway name -> pattern that matches its segments and ramps in the road file.
HIGHWAYS = {
    "401": r"\b401\b",
    "409": r"\b409\b",
    "427": r"\b427\b",
    "Gardiner / QEW": r"Gardiner|(?i:\bqew\b)",
}
BATCH = 100  # trees computed at once; limits memory
WORKERS = 7


# Printed into the report so nobody reads the numbers without the limits.
NOTES = [
    (
        "Simulated car commutes (there and back), not measured traffic and not Google data."
    ),
    (
        "Live congestion is ignored. Real navigation apps reroute around jams, which spreads "
        "traffic more than flow_nav does."
    ),
    (
        "Nobody knows how people would drive with no app: flow_varied is a comparison scenario, "
        "not a measurement."
    ),
    (
        "Driving speeds are an assumed table by road type. Trips with both ends outside the "
        "city, turn delays and signal delays are not simulated."
    ),
]

# ---------------------------------------------------------------- loading trips


def load_trees(dist, pred, demand):
    """Count the cars passing through each node of several shortest-path trees.

    One row per starting point. demand[row, node] is how many trips end at node.
    Walking from the farthest node to the nearest, each node hands its cars to the
    node before it, so one pass handles every trip at once.
    """
    total = demand.astype(float)
    rows = np.arange(len(dist))
    farthest_first = np.argsort(-dist, axis=1)
    for node in farthest_first.T:
        parent = pred[rows, node]
        ok = parent >= 0
        total[rows[ok], parent[ok]] += total[rows[ok], node[ok]]
    return total


def load_one_way(net, u, v, starts, ends, trips, minutes, columns, out):
    """Drive trips[i, j] cars from starts[i] to ends[j] and add them to out[segment, column]."""
    n = net["n"]
    matrix, keys, chosen = make_graph(n, u, v, minutes)
    seg = net["seg"][chosen]
    for first in range(0, len(starts), BATCH):
        batch = slice(first, first + BATCH)
        dist, pred = dijkstra(matrix, indices=starts[batch], return_predecessors=True)
        demand = np.array([np.bincount(ends, weights=row, minlength=n) for row in trips[batch]])
        total = load_trees(dist, pred, demand)
        for i, column in enumerate(columns[batch]):
            node = np.flatnonzero((pred[i] >= 0) & (total[i] > 0))
            road = seg[np.searchsorted(keys, pred[i, node] * n + node)]
            real = road >= 0  # gateway links are not roads
            out[road[real], column] += total[i, node[real]]


def drive(net, places, trips, minutes):
    """Morning trips out from home and the same trips back in the evening.

    Returns cars per (road segment, home neighbourhood). The last column holds
    cars whose home is outside the city.
    """
    out = np.zeros((net["n_seg"], places["n_hoods"] + 1))
    home = places["hood"]  # -1 for gateways, which lands in the last column
    depart, arrive = places["depart"], places["arrive"]
    load_one_way(net, net["u"], net["v"], depart, arrive, trips, minutes, home, out)
    # Evening: a tree on the reversed roads gives every route INTO home.
    load_one_way(net, net["v"], net["u"], arrive, depart, trips, minutes, home, out)
    return out


# ---------------------------------------------------------------- who goes where


def travel_minutes(net, places):
    """Fastest driving time from every place to every other place."""
    matrix, _, _ = make_graph(net["n"], net["u"], net["v"], net["minutes"])
    depart = places["depart"]
    batches = [
        dijkstra(matrix, indices=depart[i : i + BATCH])[:, places["arrive"]]
        for i in range(0, len(depart), BATCH)
    ]
    return np.vstack(batches)


def gravity_trips(minutes, places):
    """Gravity model: trips[home, destination] in cars per day, one way.

    Busy destinations pull more trips, far ones fewer.
    """
    hood = places["hood"] >= 0
    pull = np.exp(-DECAY_PER_MINUTE * minutes)  # unreachable (inf) becomes 0
    jobs = np.where(hood, places["jobs"], 0.0)
    gate = places["gate_weight"]

    def split(cars, attraction):
        weight = pull * attraction
        total = weight.sum(axis=1, keepdims=True)
        return cars[:, None] * np.divide(weight, total, out=np.zeros_like(weight), where=total > 0)

    residents = np.where(hood, places["drivers"], 0.0)
    trips = split(residents * (1 - OUTBOUND_SHARE), jobs)
    trips += split(residents * OUTBOUND_SHARE, gate)
    incoming = INBOUND_PER_RESIDENT * residents.sum() * gate / gate.sum()
    trips += split(incoming, jobs)
    return trips


def one_varied_round(job):
    """One group of drivers who each judge road's time a little differently."""
    net, places, trips, spread, round_number = job
    rng = np.random.default_rng([config.SEED, round_number])
    noise = rng.lognormal(0.0, spread, net["n_seg"])
    factor = np.where(net["seg"] >= 0, noise[net["seg"]], 1.0)
    return drive(net, places, trips, net["minutes"] * factor).sum(axis=1)


def varied_flow(net, places, trips, spread, pool, rounds):
    """Average the same trips over several rounds of randomly nudged road times."""
    jobs = [(net, places, trips, spread, i) for i in range(rounds)]
    return sum(pool.map(one_varied_round, jobs)) / rounds


# ---------------------------------------------------------------- building places


def city_trips(city):
    """The simulation's trip table and the fastest minutes behind it."""
    minutes = travel_minutes(city["net"], city["places"])
    return gravity_trips(minutes, city["places"]), minutes


# ---------------------------------------------------------------- reporting


def concentration(flow, length_m):
    """How unevenly driving is spread over the road network."""
    km = length_m / 1000
    vkm = flow * km
    order = np.argsort(flow)  # quietest road first
    length_share = np.r_[0, np.cumsum(km[order]) / km.sum()]
    vkm_share = np.r_[0, np.cumsum(vkm[order]) / vkm.sum()]
    # Gini: 0 if every road is equally busy, near 1 if a few roads carry it all.
    gini = 1 - np.sum(np.diff(length_share) * (vkm_share[1:] + vkm_share[:-1]))
    result = {"gini": round(float(gini), 4)}
    for top in (1, 5, 10):
        share = 1 - np.interp(1 - top / 100, length_share, vkm_share)
        result[f"vkm_share_top_{top}pct_road_length"] = round(float(share), 4)
    result["km_used"] = round(float(km[flow >= 1].sum()), 1)
    result["km_total"] = round(float(km.sum()), 1)
    result["vehicle_km"] = round(float(vkm.sum()))
    return result


def count_check(flows, roads, counts):
    """Rank correlation with real counts: does the simulation order roads like reality?"""
    table = roads[["segment_id", "road_class"]].assign(**flows)
    table = table.merge(counts[["segment_id", "daily_volume"]], on="segment_id")
    groups = [("all", table), *table.groupby("road_class")]
    result = {}
    for name, part in groups:
        if len(part) < 20:
            continue
        result[name] = {"counted_segments": len(part)}
        for column in flows:
            rho = spearmanr(part[column], part.daily_volume).statistic
            result[name][column] = None if np.isnan(rho) else round(float(rho), 3)
    return result


# ---------------------------------------------------------------- airport case study


def airport_study(city):
    """One driver from every neighbourhood to Pearson: how many share the same highway?"""
    roads, net, nodes, xy = city["roads"], city["net"], city["nodes"], city["xy"]
    gateways, candidates = city["gateways"], city["candidates"]
    point = gpd.GeoSeries(shapely.points([PEARSON_LATLON[::-1]]), crs=config.CRS_LATLON)
    pearson = np.array(point.to_crs(config.CRS_METRES).iloc[0].coords[0])
    # Pearson is just outside the road file. A trip is finished when it reaches any
    # highway crossing of the city edge near the airport (the 409 and 427 ends).
    near = [
        i
        for i, gate in enumerate(gateways)
        if gate["weight"] == GATEWAY_WEIGHT["Expressway"]
        and np.linalg.norm(gate["xy"] - pearson) < AIRPORT_RADIUS_METRES
    ]
    ends = len(nodes) + len(gateways) + np.array(near)  # those gateways' "leave" nodes
    matrix, keys, chosen = make_graph(net["n"], net["u"], net["v"], net["minutes"])

    uses = np.zeros(len(roads))
    used_highways = []
    for hood in city["hoods"].itertuples():
        centre = np.array(hood.geometry.representative_point().coords[0])
        start = candidates[np.linalg.norm(xy[candidates] - centre, axis=1).argmin()]
        dist, pred = dijkstra(matrix, indices=start, return_predecessors=True)
        end = ends[dist[ends].argmin()]
        path = path_edges(pred, keys, chosen, net["n"], start, end)
        route = np.array([net["seg"][e] for e in path if net["seg"][e] >= 0], dtype=int)
        if len(route) == 0:
            continue
        uses[route] += 1
        names = " ".join(roads.name.iloc[route])
        used_highways.append({h for h, word in HIGHWAYS.items() if re.search(word, names)})

    total = len(used_highways)
    share = uses / total
    return {
        "note": (
            "Simulated fastest free-flow route from one point in each neighbourhood to the city "
            "edge nearest Pearson. Live traffic is ignored. Trips ending at one place must "
            "share their last few kilometres."
        ),
        "neighbourhoods": total,
        "highways": {
            h: {
                "neighbourhoods": sum(h in used for used in used_highways),
                "share": round(sum(h in used for used in used_highways) / total, 3),
            }
            for h in HIGHWAYS
        },
        "segments": [
            {"segment_id": int(roads.segment_id.iloc[i]), "share": round(float(share[i]), 3)}
            for i in np.flatnonzero(share >= 0.05)
        ],
    }


# ---------------------------------------------------------------- run everything


def main():
    city = load_city()
    roads, net, places = city["roads"], city["net"], city["places"]
    counts = pd.read_parquet(config.PROCESSED / "counts.parquet")
    config.REPORTS.mkdir(exist_ok=True)
    print(f"{city['routable'].sum()} routable nodes, {len(city['gateways'])} gateways", flush=True)

    trips, minutes = city_trips(city)
    mean_minutes = float((trips * np.where(np.isfinite(minutes), minutes, 0)).sum() / trips.sum())

    by_hood = drive(net, places, trips, net["minutes"])
    flow_nav = by_hood.sum(axis=1)
    print("fastest-route flows done", flush=True)
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        flow_varied = varied_flow(net, places, trips, SPREAD, pool, VARIED_ROUNDS)
        varied = {
            s: varied_flow(net, places, trips, s, pool, SENSITIVITY_ROUNDS) for s in SPREADS_TO_TEST
        }
    print("varied flows done", flush=True)

    ids = roads.segment_id.to_numpy()
    flows = {"flow_nav": flow_nav, "flow_varied": flow_varied}
    pd.DataFrame({"segment_id": ids, **flows}).to_parquet(
        config.PROCESSED / "flows.parquet", index=False
    )
    seg_row, hood = np.nonzero(by_hood[:, :-1] >= MIN_HOOD_FLOW)
    pd.DataFrame(
        {
            "segment_id": ids[seg_row],
            "hood_id": city["hoods"].hood_id.to_numpy()[hood],
            "flow": by_hood[seg_row, hood].astype("float32"),
        }
    ).to_parquet(config.PROCESSED / "hood_flows.parquet", index=False)

    length_m = roads.length_m.to_numpy()
    report = {
        "notes": [
            *NOTES,
        ],
        "assumptions": {
            "decay_per_minute": DECAY_PER_MINUTE,
            "outbound_share": OUTBOUND_SHARE,
            "inbound_per_resident_driver": INBOUND_PER_RESIDENT,
            "gateway_weight": GATEWAY_WEIGHT,
            "points_per_neighbourhood": POINTS_PER_HOOD,
            "varied_rounds": VARIED_ROUNDS,
            "spread": SPREAD,
            "sensitivity_rounds": SENSITIVITY_ROUNDS,
        },
        "one_way_car_trips_per_day": round(float(trips.sum())),
        "mean_free_flow_trip_minutes": round(mean_minutes, 1),
        "gateways": len(city["gateways"]),
        "flow_nav": concentration(flow_nav, length_m),
        "flow_varied": concentration(flow_varied, length_m),
        "spread_sensitivity": {str(s): concentration(f, length_m) for s, f in varied.items()},
        "spearman_with_counts": count_check(flows, roads, counts),
    }
    (config.REPORTS / "simulation.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))

    airport = airport_study(city)
    (config.REPORTS / "airport.json").write_text(json.dumps(airport))
    print({k: v for k, v in airport.items() if k != "segments"})


if __name__ == "__main__":
    main()
