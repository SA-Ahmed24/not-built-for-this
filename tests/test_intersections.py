import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.affinity import rotate
from shapely.geometry import LineString

from notbuilt import intersections
from notbuilt.config import CRS_METRES


def one_count(**cars):
    """A single count at node 1, with the given movements and zero for the rest."""
    movements = {side + turn: 0 for side in "nesw" for turn in "rtl"} | cars
    return pd.DataFrame([movements | {"node": 1, "date": "2024-05-01", "hours": 8.0}])


@pytest.mark.parametrize(
    ("movement", "leaves_by"),
    # From the north you drive south: left is east, right is west. And so on round the compass.
    [("nl", "e"), ("nr", "w"), ("nt", "s"), ("sl", "w"), ("sr", "e"), ("st", "n"),
     ("el", "s"), ("er", "n"), ("et", "w"), ("wl", "n"), ("wr", "s"), ("wt", "e")],
)  # fmt: skip
def test_each_movement_enters_by_one_side_and_leaves_by_another(movement, leaves_by):
    table = intersections.cars_by_side(one_count(**{movement: 10}))
    assert dict(zip(table["side"], table["cars"], strict=True)) == {movement[0]: 10, leaves_by: 10}


def test_two_way_and_one_way_streets():
    # 100 cars go straight from north to south and 40 come back. 30 turn onto the east street,
    # which is one-way going away, so nobody comes out of it. Nobody uses the west.
    table = intersections.cars_by_side(one_count(nt=100, st=40, nl=30))
    cars = table.set_index("side")["cars"]
    assert cars.to_dict() == {"n": 170, "s": 140, "e": 30}


def roads_at_one_intersection(ends):
    """Straight roads from node 1 to each {segment_id: (x, y)}."""
    return gpd.GeoDataFrame(
        {"segment_id": list(ends), "from_node": 1, "to_node": range(2, 2 + len(ends))},
        geometry=[LineString([(0, 0), end]) for end in ends.values()],
        crs=CRS_METRES,
    )


def sides(roads):
    matched = intersections.streets_by_side(roads)
    return matched[matched["node"] == 1].set_index("segment_id")["side"].to_dict()


def test_streets_are_matched_to_the_side_they_leave_by():
    """Four streets at node 1 on Toronto's tilted grid. One is drawn towards the node."""
    roads = roads_at_one_intersection({10: (0, 100), 20: (100, 0), 30: (0, -100), 40: (-100, 0)})
    lines = [rotate(line, 17, origin=(0, 0)) for line in roads.geometry]
    lines[1] = LineString(lines[1].coords[::-1])
    roads = roads.set_geometry(gpd.GeoSeries(lines, crs=CRS_METRES))
    roads.loc[1, ["from_node", "to_node"]] = [3, 1]
    assert sides(roads) == {10: "n", 20: "e", 30: "s", 40: "w"}


@pytest.mark.parametrize(
    "ends",
    [
        # Kingston Rd and Sandown Ave: all four legs about 41 degrees off, a coin toss.
        {1: (41, 91), 2: (-39, -92), 3: (-90, 43), 4: (87, -49)},
        # Finch Ave E and Cherokee Blvd: the same, a little less.
        {1: (84, -54), 2: (-83, 55), 3: (61, 79), 4: (-52, -85)},
        # Four clear streets and a fifth between two of them: one of the five has no side.
        {1: (-29, 96), 2: (96, 29), 3: (29, -96), 4: (-96, -29), 5: (70, 71)},
    ],
)
def test_an_intersection_with_an_unclear_side_is_dropped_whole(ends):
    assert sides(roads_at_one_intersection(ends)) == {}


def test_daily_factor_ignores_main_roads_and_odd_pairs():
    roads = pd.DataFrame({"segment_id": range(5), "official_class": ["Local"] * 4 + ["Expressway"]})
    ends = pd.DataFrame({"segment_id": range(5), "hours": 8.0, "cars": 100.0})
    counts = pd.DataFrame({"segment_id": range(5), "daily_volume": [180, 180, 180, 9999, 1]})
    factors = intersections.daily_factors(ends, counts, roads)
    assert factors[8] == pytest.approx(1.8) and np.isnan(factors[14])
