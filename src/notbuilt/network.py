"""Turn the road file into a driving network: one-way edges, gateways and start points."""

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from notbuilt import config

GATEWAY_WEIGHT = {"Expressway": 5.0, "Major Arterial": 1.0}  # a highway brings more cars
EDGE_METRES = 250  # how close to the city boundary counts as "at the edge"
GATEWAY_MERGE_METRES = 400  # road ends closer than this are one gateway
# (lat, lon) of the city's two lake corners. Boundary points below this line face water.
LAKESHORE_LINE = [(43.590, -79.540), (43.790, -79.130)]
DIVERGE_DEGREES = 45  # cars only leave a highway at a shallow angle
POINTS_PER_HOOD = 5  # random starting intersections per neighbourhood
TINY_MINUTES = 0.001  # every edge needs a positive time so routes have a clear order


def directed_edges(roads):
    """One edge per direction you may drive: start u, end v, minutes and road row."""
    nodes = np.unique(np.r_[roads.from_node, roads.to_node])
    a, b = np.searchsorted(nodes, roads.from_node), np.searchsorted(nodes, roads.to_node)
    minutes = (roads.length_m / (roads.speed_kmh / 3.6) / 60).to_numpy()
    minutes = np.maximum(minutes, TINY_MINUTES)
    row = np.arange(len(roads))
    ahead, back = roads.oneway.to_numpy() >= 0, roads.oneway.to_numpy() <= 0
    edges = {
        "u": np.r_[a[ahead], b[back]],
        "v": np.r_[b[ahead], a[back]],
        "minutes": np.r_[minutes[ahead], minutes[back]],
        "seg": np.r_[row[ahead], row[back]],
    }
    return nodes, edges


def make_graph(n, u, v, minutes):
    """Sparse matrix of driving times, plus which edge each matrix entry came from.

    Two roads can join the same pair of nodes. A sparse matrix would ADD their
    times together, so keep only the fastest one.
    """
    keys = u * n + v
    order = np.lexsort((minutes, keys))
    first = np.ones(len(order), dtype=bool)
    first[1:] = keys[order][1:] != keys[order][:-1]
    chosen = order[first]
    matrix = csr_matrix((minutes[chosen], (u[chosen], v[chosen])), shape=(n, n))
    return matrix, keys[chosen], chosen


def largest_component(n, u, v):
    """Mark the biggest set of nodes where you can drive from any one to any other."""
    matrix = csr_matrix((np.ones(len(u)), (u, v)), shape=(n, n))
    _, label = connected_components(matrix, directed=True, connection="strong")
    return label == np.bincount(label).argmax()


def headings(geometry, at_start):
    """Compass angle (degrees) of each road line as it leaves one of its ends."""
    reach = np.minimum(15, shapely.length(geometry))  # look 15 m along the road
    far = shapely.length(geometry) - reach
    here = shapely.line_interpolate_point(geometry, np.where(at_start, 0, shapely.length(geometry)))
    there = shapely.line_interpolate_point(geometry, np.where(at_start, reach, far))
    step = shapely.get_coordinates(there) - shapely.get_coordinates(here)
    return np.degrees(np.arctan2(step[:, 1], step[:, 0]))


def angle_between(a, b):
    """Smallest angle between two headings, 0 to 180."""
    return np.abs((a - b + 180) % 360 - 180)


def split_overpasses(roads):
    """Disconnect highways from the roads that only cross above or below them.

    The city file puts a shared node wherever two lines cross, even on a bridge, so
    without this, simulated cars hop onto the Gardiner from Yonge Street.
    """
    geometry = roads.geometry.values
    n = len(roads)
    ends = pd.DataFrame(
        {
            "row": np.r_[np.arange(n), np.arange(n)],
            "end": np.repeat(["from_node", "to_node"], n),
            "node": np.r_[roads.from_node, roads.to_node],
            "heading": np.r_[headings(geometry, True), headings(geometry, False)],
            "road_class": np.r_[roads.road_class, roads.road_class],
        }
    )
    roads = roads.copy()
    next_id = int(ends.node.max()) + 1
    crossed = ends.node[ends.road_class == "Expressway"]
    for _, here in ends[ends.node.isin(crossed)].groupby("node"):
        left = here
        while len(left) > 2:
            highway = left[left.road_class == "Expressway"]
            angles = highway.heading.to_numpy()
            gap = angle_between(angles[:, None], angles[None, :])
            if len(angles) < 2 or gap.max() < 180 - DIVERGE_DEGREES:
                break  # no expressway carries straight on here
            axis = angles[np.unravel_index(gap.argmax(), gap.shape)[0]]
            turn = angle_between(left.heading.to_numpy(), axis)
            along = np.minimum(turn, 180 - turn) <= DIVERGE_DEGREES
            level = left[along & left.road_class.isin(["Expressway", "Ramp"])]
            left = left.drop(level.index)
            if len(left) == 0:
                break  # nothing crosses, so there is nothing to disconnect
            for row, end in zip(level.row, level.end):
                roads.loc[roads.index[row], end] = next_id
            next_id += 1
    return roads


def node_positions(roads, nodes):
    """Coordinates of each node, taken from the ends of the road lines."""
    xy = np.zeros((len(nodes), 2))
    for column, end in (("from_node", 0), ("to_node", -1)):
        points = shapely.get_point(roads.geometry.values, end)
        xy[np.searchsorted(nodes, roads[column])] = shapely.get_coordinates(points)
    return xy


def on_lake_side(xy):
    """True for points along the lake, which is not a place cars drive in from."""
    line = shapely.points([p[1] for p in LAKESHORE_LINE], [p[0] for p in LAKESHORE_LINE])
    west, east = gpd.GeoSeries(line, crs=config.CRS_LATLON).to_crs(config.CRS_METRES)
    slope = (east.y - west.y) / (east.x - west.x)
    return (xy[:, 0] > west.x) & (xy[:, 1] < west.y + slope * (xy[:, 0] - west.x))


def find_gateways(roads, nodes, xy, boundary):
    """Places where expressways and major arterials cross the city edge.

    A road counts if it runs from the edge INTO the city. Roads that run along the
    edge (like Steeles Avenue) do not make every corner a gateway.
    """
    edge = shapely.boundary(boundary)
    shapely.prepare(edge)
    near = shapely.distance(shapely.points(xy), edge)
    lake = on_lake_side(xy)
    major = roads[roads.road_class.isin(list(GATEWAY_WEIGHT))]
    a = np.searchsorted(nodes, major.from_node)
    b = np.searchsorted(nodes, major.to_node)
    classes = np.r_[major.road_class, major.road_class]
    found = {}
    for here, there, road_class in zip(np.r_[a, b], np.r_[b, a], classes):
        inward = near[there] - near[here]
        length = np.linalg.norm(xy[there] - xy[here])
        if near[here] < EDGE_METRES and not lake[here] and inward > 0.5 * length:
            found[here] = max(found.get(here, 0.0), GATEWAY_WEIGHT[road_class])
    # Merge road ends that are next to each other (two carriageways, ramps).
    gateways = []
    for node, weight in sorted(found.items(), key=lambda item: (-item[1], item[0])):
        for gate in gateways:
            if np.linalg.norm(xy[node] - gate["xy"]) < GATEWAY_MERGE_METRES:
                gate["nodes"].append(node)
                break
        else:
            gateways.append({"xy": xy[node], "nodes": [node], "weight": weight})
    return gateways


def build_network(roads, gateways, nodes, edges):
    """Give every gateway a way in and a way out, then keep the connected part.

    Separate "enter" and "leave" nodes stop cars U-turning through a gateway.
    """
    n, k = len(nodes), len(gateways)
    pairs = [(node, i) for i, gate in enumerate(gateways) for node in gate["nodes"]]
    node, gate = np.array(pairs, dtype=int).T
    # To find the connected part, pretend every gateway link leads to one outside hub.
    hub = np.full(len(node), n + 2 * k)
    keep = largest_component(n + 2 * k + 1, np.r_[edges["u"], node, hub],
                             np.r_[edges["v"], hub, node])  # fmt: skip
    u = np.r_[edges["u"], n + gate, node]
    v = np.r_[edges["v"], node, n + k + gate]
    minutes = np.r_[edges["minutes"], np.full(2 * len(node), TINY_MINUTES)]
    seg = np.r_[edges["seg"], np.full(2 * len(node), -1)]  # -1 marks "not a road"
    usable = np.r_[keep[:n], np.ones(2 * k, dtype=bool)]
    ok = usable[u] & usable[v]
    links = {"u": u[ok], "v": v[ok], "minutes": minutes[ok], "seg": seg[ok]}
    return {"n": n + 2 * k, "n_seg": len(roads), **links}


def build_places(hoods, xy, candidates, gateways, n_nodes, seed=config.SEED):
    """Starting and ending points: a few per neighbourhood, plus one per gateway."""
    # Share of each area's workers whose workplace is outside Toronto (census).
    outbound = 1 - hoods.commute_in_city / hoods.commuters
    rng = np.random.default_rng(seed)
    points = gpd.GeoDataFrame(geometry=shapely.points(xy[candidates]), crs=hoods.crs)
    joined = gpd.sjoin(points, hoods[["geometry"]], predicate="within")
    rows = []
    for h, hood in enumerate(hoods.itertuples()):
        inside = candidates[joined.index[joined.index_right == hoods.index[h]]]
        if len(inside) == 0:
            centre = np.array(hood.geometry.representative_point().coords[0])
            inside = candidates[[np.linalg.norm(xy[candidates] - centre, axis=1).argmin()]]
        picked = rng.choice(inside, min(POINTS_PER_HOOD, len(inside)), replace=False)
        for node in picked:
            share = 1 / len(picked)
            rows.append((node, node, h, hood.drivers * share, hood.jobs * share, 0.0,
                         outbound.iloc[h], hood.ward))  # fmt: skip
    k = len(gateways)
    for i, gate in enumerate(gateways):
        rows.append((n_nodes + i, n_nodes + k + i, -1, 0.0, 0.0, gate["weight"], 0.0, 0))
    names = ["depart", "arrive", "hood", "drivers", "jobs", "gate_weight", "outbound", "ward"]
    table = pd.DataFrame(rows, columns=names)
    places = {name: table[name].to_numpy() for name in names}
    places["n_hoods"] = len(hoods)
    return places


def load_city():
    """Everything a routing step needs, built from the prepared files."""
    roads = gpd.read_parquet(config.PROCESSED / "roads.parquet").reset_index(drop=True)
    hoods = gpd.read_parquet(config.PROCESSED / "hoods.parquet").reset_index(drop=True)
    roads = split_overpasses(roads)
    nodes, edges = directed_edges(roads)
    xy = node_positions(roads, nodes)
    boundary = hoods.geometry.buffer(20).union_all().buffer(-20)  # close slivers between hoods
    gateways = find_gateways(roads, nodes, xy, boundary)
    net = build_network(roads, gateways, nodes, edges)
    # Trips start on ordinary streets you can drive out from and back to.
    routable = largest_component(len(nodes), edges["u"], edges["v"])
    street = roads[~roads.road_class.isin(["Expressway", "Ramp"])]
    index = np.unique(np.searchsorted(nodes, np.r_[street.from_node, street.to_node]))
    candidates = index[routable[index]]
    places = build_places(hoods, xy, candidates, gateways, len(nodes))
    return {"roads": roads, "hoods": hoods, "nodes": nodes, "xy": xy, "net": net,
            "gateways": gateways, "candidates": candidates, "places": places}  # fmt: skip
