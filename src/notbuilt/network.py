"""Turn the road file into a driving network: nodes, one-way edges, gateways, start points.

simulate.py and the later analysis steps all route on this same network.
"""

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from notbuilt import config

# A highway entrance carries several times the cars of a main street.
GATEWAY_WEIGHT = {"Expressway": 5.0, "Major Arterial": 1.0}
EDGE_METRES = 250  # how close to the city boundary counts as "at the edge"
GATEWAY_MERGE_METRES = 400  # road ends closer than this are one gateway
# (lat, lon) of the south-west and south-east corners of the city. Boundary points
# below the straight line between them face Lake Ontario.
LAKESHORE_LINE = [(43.590, -79.540), (43.790, -79.130)]

# Cars can only leave a highway at a shallow angle. Anything meeting a through
# expressway more sharply than this is a bridge or underpass, not a junction.
DIVERGE_DEGREES = 45

POINTS_PER_HOOD = 5  # random starting intersections per neighbourhood
TINY_MINUTES = 0.001  # every edge needs a positive time so routes have a clear order


def directed_edges(roads):
    """Turn road segments into one-direction edges, respecting one-way streets.

    Returns the node ids and a dict of arrays: start u, end v, minutes, segment row.
    """
    nodes = np.unique(np.concatenate([roads.from_node.to_numpy(), roads.to_node.to_numpy()]))
    a = np.searchsorted(nodes, roads.from_node.to_numpy())
    b = np.searchsorted(nodes, roads.to_node.to_numpy())
    minutes = (roads.length_m / (roads.speed_kmh / 3.6) / 60).to_numpy()
    minutes = np.maximum(minutes, TINY_MINUTES)
    row = np.arange(len(roads))
    ahead = roads.oneway.to_numpy() >= 0
    back = roads.oneway.to_numpy() <= 0
    edges = {
        "u": np.concatenate([a[ahead], b[back]]),
        "v": np.concatenate([b[ahead], a[back]]),
        "minutes": np.concatenate([minutes[ahead], minutes[back]]),
        "seg": np.concatenate([row[ahead], row[back]]),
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

    The city file puts a shared node wherever two lines cross, even on a bridge.
    Without this step, simulated cars hop onto the Gardiner from Yonge Street.
    Where an expressway carries straight on through a node, it (and any ramp
    leaving at a shallow angle) is moved to its own copy of that node.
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
    coords, index = shapely.get_coordinates(roads.geometry.values, return_index=True)
    first = np.r_[True, index[1:] != index[:-1]]
    last = np.r_[index[1:] != index[:-1], True]
    xy[np.searchsorted(nodes, roads.from_node)] = coords[first]
    xy[np.searchsorted(nodes, roads.to_node)] = coords[last]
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
    """Add a way in and a way out for every gateway, then keep the connected part.

    The road file stops at the city edge, so a one-way highway leaving town is a
    dead end. Each gateway gets an "enter" node (only leads into the city) and a
    "leave" node (only reached from the city), so nobody can U-turn through it.
    """
    n = len(nodes)
    ends = [(node, i) for i, gate in enumerate(gateways) for node in gate["nodes"]]
    node = np.array([e[0] for e in ends], dtype=int)
    gate = np.array([e[1] for e in ends], dtype=int)
    k = len(gateways)
    enter, leave, hub = n + gate, n + k + gate, n + 2 * k

    # To find the connected part, pretend every gateway link leads to one outside hub.
    check_u = np.r_[edges["u"], node, np.full(len(node), hub)]
    check_v = np.r_[edges["v"], np.full(len(node), hub), node]
    keep = largest_component(hub + 1, check_u, check_v)

    link_u = np.r_[enter, node]
    link_v = np.r_[node, leave]
    u = np.r_[edges["u"], link_u]
    v = np.r_[edges["v"], link_v]
    minutes = np.r_[edges["minutes"], np.full(len(link_u), TINY_MINUTES)]
    seg = np.r_[edges["seg"], np.full(len(link_u), -1)]
    usable = np.r_[keep[:n], np.ones(2 * k, dtype=bool)]
    ok = usable[u] & usable[v]
    return {
        "n": n + 2 * k,
        "u": u[ok],
        "v": v[ok],
        "minutes": minutes[ok],
        "seg": seg[ok],
        "n_seg": len(roads),
    }


def street_nodes(roads, nodes, routable):
    """Intersections where a trip can start: on an ordinary street, in the connected part."""
    street = roads[~roads.road_class.isin(["Expressway", "Ramp"])]
    index = np.unique(np.searchsorted(nodes, np.r_[street.from_node, street.to_node]))
    return index[routable[index]]


def build_places(hoods, xy, candidates, gateways, n_nodes):
    """Starting and ending points: a few per neighbourhood, plus one per gateway."""
    rng = np.random.default_rng(config.SEED)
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
            rows.append((node, node, h, hood.drivers * share, hood.jobs * share, 0.0))
    k = len(gateways)
    for i, gate in enumerate(gateways):
        rows.append((n_nodes + i, n_nodes + k + i, -1, 0.0, 0.0, gate["weight"]))
    names = ["depart", "arrive", "hood", "drivers", "jobs", "gate_weight"]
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
    # Trips start only where you can drive out and back without leaving the city file.
    routable = largest_component(len(nodes), edges["u"], edges["v"])
    candidates = street_nodes(roads, nodes, routable)
    places = build_places(hoods, xy, candidates, gateways, len(nodes))
    return {
        "roads": roads,
        "hoods": hoods,
        "nodes": nodes,
        "xy": xy,
        "net": net,
        "gateways": gateways,
        "routable": routable,
        "candidates": candidates,
        "places": places,
    }


def path_edges(pred, keys, chosen, n, start, end):
    """Edge numbers along the tree path from start to end, in driving order."""
    path = []
    node = end
    while node != start:
        before = pred[node]
        if before < 0:
            return []
        path.append(chosen[np.searchsorted(keys, before * n + node)])
        node = before
    return path[::-1]
