import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from notbuilt import audience, network, simulate


def toy_roads(rows):
    """rows: (from, to, oneway, length_m)"""
    table = pd.DataFrame(rows, columns=["from_node", "to_node", "oneway", "length_m"])
    table["speed_kmh"] = 60.0  # 1000 m takes 1 minute
    return table


def toy_net(roads):
    nodes, edges = network.directed_edges(roads)
    return {"n": len(nodes), "n_seg": len(roads), **edges}


def one_commute(start, end, cars):
    places = {
        "depart": np.array([start, end]),
        "arrive": np.array([start, end]),
        "hood": np.array([0, 1]),
        "n_hoods": 2,
    }
    return places, np.array([[0.0, cars], [0.0, 0.0]])


def total_flow(net, places, trips):
    return simulate.drive(net, places, trips, net["minutes"]).sum(axis=1).tolist()


def test_one_way_streets_are_respected():
    # A one-way shortcut 0->1, and a long two-way road back.
    net = toy_net(toy_roads([(0, 1, 1, 1000), (0, 2, 0, 3000), (2, 1, 0, 3000)]))
    # Out on the shortcut, back the long way.
    assert total_flow(net, *one_commute(0, 1, 10)) == [10, 10, 10]


def test_direction_code_minus_one():
    _, edges = network.directed_edges(toy_roads([(0, 1, -1, 1000)]))
    assert edges["u"].tolist() == [1] and edges["v"].tolist() == [0]


def test_parallel_roads_keep_the_fastest_instead_of_adding():
    net = toy_net(toy_roads([(0, 1, 0, 2000), (0, 1, 0, 1000)]))
    matrix, _, _ = network.make_graph(net["n"], net["u"], net["v"], net["minutes"])
    assert np.isclose(matrix[0, 1], 1.0)
    assert total_flow(net, *one_commute(0, 1, 4)) == [0, 8]


def test_trips_add_up_along_a_tree_and_keep_their_home():
    #  0 - 1 - 2
    #      |
    #      3
    net = toy_net(toy_roads([(0, 1, 0, 1000), (1, 2, 0, 1000), (1, 3, 0, 1000)]))
    places = {
        "depart": np.array([0, 2, 3]),
        "arrive": np.array([0, 2, 3]),
        "hood": np.array([0, -1, -1]),
        "n_hoods": 1,
    }
    trips = np.zeros((3, 3))
    trips[0, 1], trips[0, 2] = 5, 7
    by_hood = simulate.drive(net, places, trips, net["minutes"])
    assert by_hood[:, 0].tolist() == [24, 10, 14]  # there and back
    assert by_hood[:, 1].sum() == 0


def test_gravity_sends_every_driver_and_prefers_near_jobs():
    places = {
        "hood": np.array([0, 1, 2, -1]),
        "drivers": np.array([100.0, 0, 0, 0]),
        "jobs": np.array([0.0, 50, 50, 0]),
        "gate_weight": np.array([0.0, 0, 0, 1]),
        "outbound": np.array([0.3, 0.1, 0.1, 0]),
    }
    trips = simulate.gravity_trips(np.array([[0.0, 5, 30, 10]] * 4), places)
    assert np.isclose(trips[0].sum(), 100)
    assert trips[0, 1] > trips[0, 2]
    assert np.isclose(trips[0, 3], 30)  # this area's own outbound share
    assert np.isclose(trips[3].sum(), 100 * simulate.INBOUND_PER_RESIDENT)


def test_concentration_is_zero_when_even_and_high_when_not():
    length = np.full(100, 100.0)
    even = simulate.concentration(np.ones(100), length)
    assert abs(even["gini"]) < 1e-9
    assert np.isclose(even["vkm_share_top_10pct_road_length"], 0.1)
    uneven = simulate.concentration(np.r_[1000.0, np.zeros(99)], length)
    assert uneven["gini"] > 0.98
    assert uneven["vkm_share_top_1pct_road_length"] == 1.0


def test_audience_index_compares_the_road_mix_with_the_city():
    hoods = pd.DataFrame({"hood_id": [1, 2, 3], "population": 100, "occupation_total": 100})
    for group in audience.DENOMINATORS:
        hoods[f"g_{group}"] = [30, 10, 20]  # city share is 20%
    hood_flows = pd.DataFrame(
        {"segment_id": [7, 8, 8, 8], "hood_id": [1, 1, 2, 3], "flow": [900.0, 400, 400, 400]}
    )
    result = audience.audience_index([7, 8, 9], hood_flows, hoods).set_index("segment_id")
    assert np.isclose(result.tech_index[7], 150)
    assert np.isclose(result.tech_index[8], 100)
    # Segment 7 has one neighbourhood only and 9 has no trips at all.
    assert result.reliable.tolist() == [False, True, False]


def test_a_street_passing_under_an_expressway_is_not_connected_to_it():
    # Node 0 is where an east-west expressway crosses a north-south street.
    roads = gpd.GeoDataFrame(
        {
            "from_node": [1, 0, 3, 0],
            "to_node": [0, 2, 0, 4],
            "road_class": ["Expressway", "Expressway", "Local", "Local"],
        },
        geometry=shapely.linestrings(
            [[[-100, 0], [0, 0]], [[0, 0], [100, 0]], [[0, -100], [0, 0]], [[0, 0], [0, 100]]]
        ),
    )
    out = network.split_overpasses(roads)
    assert out.to_node[0] == out.from_node[1] != 0  # expressway goes straight on
    assert out.to_node[2] == out.from_node[3] == 0  # street keeps the original node


def test_an_expressway_that_ends_at_a_street_stays_connected():
    roads = gpd.GeoDataFrame(
        {
            "from_node": [1, 2, 0],
            "to_node": [0, 0, 3],
            "road_class": ["Expressway", "Major Arterial", "Major Arterial"],
        },
        geometry=shapely.linestrings(
            [[[0, -100], [0, 0]], [[-100, 0], [0, 0]], [[0, 0], [100, 0]]]
        ),
    )
    out = network.split_overpasses(roads)
    assert out.from_node.tolist() == [1, 2, 0] and out.to_node.tolist() == [0, 0, 3]


def test_top_hoods_are_the_three_biggest_shares_of_a_road():
    hoods = pd.DataFrame({"hood_id": [1, 2, 3, 4], "name": ["a", "b", "c", "d"]})
    flows = pd.DataFrame({"segment_id": 7, "hood_id": [1, 2, 3, 4], "flow": [10, 40, 30, 20]})
    found, empty = audience.top_hoods([7, 8], flows, hoods)
    assert [(h["name"], h["share"]) for h in found] == [("b", 0.4), ("c", 0.3), ("d", 0.2)]
    assert empty == []


def test_best_spots_skip_nearby_pieces_of_the_same_street():
    pool = pd.DataFrame(
        {
            "segment_id": [1, 2, 3, 4],
            "name": ["King", "King", "King", "Queen"],
            "x": [0, 500, 9000, 100],
            "y": 0,
            "score": [9, 8, 7, 6],
        }
    )
    assert audience.best_spots(pool, "score").segment_id.tolist() == [1, 3, 4]


def test_pattern_notices_when_a_rerun_scrambles_the_map():
    ids = np.arange(100)
    base = pd.DataFrame({"segment_id": ids, "tech_index": ids * 1.0, "reliable": True})
    same = audience.pattern({"base": base, "again": base}, ids, "tech")
    assert same["rank_agreement"] == 1 and same["top_fifth_that_stays"] == 1
    flipped = base.assign(tech_index=-base.tech_index)
    assert audience.pattern({"base": base, "again": flipped}, ids, "tech")["rank_agreement"] == -1


def test_like_rides_moves_drivers_between_wards_but_keeps_how_many_leave_home():
    places = {"hood": np.array([0, 1, -1]), "ward": np.array([1, 2, 0])}
    trips = np.array([[6.0, 4.0, 5.0], [5.0, 5.0, 0.0], [1.0, 1.0, 0.0]])
    rides = pd.DataFrame({"from_ward": [1, 2], "to_ward": [2, 1], "trips": [10, 10]})
    changed = simulate.like_rides(trips, places, rides)
    assert changed[0].tolist() == [0, 10, 5]  # in-city total 10 kept, outbound untouched
    assert changed[1].tolist() == [10, 0, 0]
    assert changed[2].tolist() == trips[2].tolist()


def test_a_call_holds_only_if_every_version_agrees_on_the_side_of_100():
    def table(values):
        frame = pd.DataFrame({"segment_id": [1, 2, 3], "reliable": True})
        for group in audience.DENOMINATORS:
            frame[f"{group}_index"] = values
        return frame

    others = {"real_rides": table([130, 90, None]), "new_starts": table([110, 120, 80])}
    holds, summary = audience.check_calls(table([120, 80, 90]), others, [1, 2, 3])
    assert holds["tech_holds"].tolist() == [True, False, False]
    assert summary["tech"]["same_call_with_real_rides"] == 0.667
