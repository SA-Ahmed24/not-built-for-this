"""Turn the city's intersection counts into an estimate for each street that meets there.

At an intersection, someone writes down every car by the side it came from (n, e, s, w) and the way
it turned (r, t, l). Every car using a street at that corner either enters from it or leaves by it,
so entering plus leaving is that street's traffic. This covers thousands of streets that never had
a counter laid across them.
"""

from itertools import chain

import geopandas as gpd
import pandas as pd

from notbuilt.config import PROCESSED, RAW
from notbuilt.exam import locked_quarter
from notbuilt.network import angle_between, headings

FILES = ["intersections_2010s.csv", "intersections_2020s.csv"]
VEHICLES = ["cars", "truck", "bus"]
SIDES = {"n": 90, "e": 0, "s": 270, "w": 180}  # direction of each side, in degrees from east
# Which movements leave by each side. Someone coming from the north drives south, so their left
# turn goes east: "leaves by the east" includes (from n, turning l).
LEAVES_BY = {
    "n": [("s", "t"), ("e", "r"), ("w", "l")],
    "e": [("w", "t"), ("s", "r"), ("n", "l")],
    "s": [("n", "t"), ("w", "r"), ("e", "l")],
    "w": [("e", "t"), ("n", "r"), ("s", "l")],
}
# Toronto's "north" is really about 17 degrees west of north, and the counts use the local sense.
GRID_TILT = 17
# Sides are 90 degrees apart, so 45 off is a coin toss. 30 leaves a margin on both sides of that.
MAX_OFF = 30
AT_INTERSECTION = 2  # the file's code for a count at an intersection, not along a street
FULL_COUNTS = (8, 14)  # hours in the two kinds of count; a few unfinished ones are left out


def read_turns(path):
    """One row per count: vehicles for each side and turn (nr, nt, nl, er, ...), and hours seen."""
    turns = {
        side + turn: [f"{side}_appr_{kind}_{turn}" for kind in VEHICLES]
        for side in SIDES
        for turn in "rtl"
    }
    ids = ["count_id", "centreline_id", "count_date", "centreline_type"]
    raw = pd.read_csv(path, usecols=[*ids, *chain(*turns.values())])
    raw = raw[raw["centreline_type"] == AT_INTERSECTION]
    table = pd.DataFrame({name: raw[columns].sum(axis=1) for name, columns in turns.items()})
    table["hours"] = 0.25  # each row is 15 minutes
    table["count_id"] = raw["count_id"]
    table["node"], table["date"] = raw["centreline_id"], raw["count_date"]
    how = {name: "sum" for name in table.columns} | {"node": "first", "date": "first"}
    return table.groupby("count_id").agg({k: v for k, v in how.items() if k != "count_id"})


def cars_by_side(turns):
    """Cars entering plus leaving by each side. One-way streets need no special case: they simply
    have nobody entering, or nobody leaving."""
    parts = []
    for side in SIDES:
        entering = turns[[side + turn for turn in "rtl"]].sum(axis=1)
        leaving = turns[[start + turn for start, turn in LEAVES_BY[side]]].sum(axis=1)
        parts.append(turns[["node", "date", "hours"]].assign(side=side, cars=entering + leaving))
    table = pd.concat(parts, ignore_index=True)
    return table[table["cars"] > 0]


def streets_by_side(roads):
    """Which street lies on which side of each intersection (columns segment_id, node, side).

    We only keep an intersection where every road there clearly has a side of its own. Where roads
    meet diagonally it is a guess which one was called "north", and a wrong guess gives a quiet
    street the traffic of the main road.
    """
    lines = roads.geometry.values
    ends = pd.concat(
        pd.DataFrame(
            {
                "segment_id": roads["segment_id"],
                "node": roads[node],
                "angle": headings(lines, start),
            }
        )
        for node, start in (("from_node", True), ("to_node", False))
    )
    off = pd.DataFrame(
        {side: angle_between(ends["angle"], angle + GRID_TILT) for side, angle in SIDES.items()}
    )
    ends["side"] = off.idxmin(axis=1).to_numpy()
    unclear = (off.min(axis=1) > MAX_OFF).to_numpy() | ends.duplicated(["node", "side"], keep=False)
    return ends.loc[~ends["node"].isin(ends["node"][unclear]), ["segment_id", "node", "side"]]


def daily_factors(ends, counts, roads):
    """What to multiply an 8 or 14 hour count by to get a full day.

    Learned from quiet streets that have both kinds of count, because those are the streets we show
    it for. We take the middle ratio, so a few odd pairs do no harm.
    """
    quiet = roads.loc[roads["official_class"].isin(["Local", "Collector"]), "segment_id"]
    both = ends[ends["segment_id"].isin(quiet)].merge(counts, on="segment_id")
    ratio = both["daily_volume"] / both["cars"]
    return {hours: float(ratio[both["hours"] == hours].median()) for hours in FULL_COUNTS}


def main():
    roads = gpd.read_parquet(PROCESSED / "roads.parquet")
    counts = pd.read_parquet(PROCESSED / "counts.parquet")
    turns = pd.concat(read_turns(RAW / name) for name in FILES)
    ends = cars_by_side(turns).merge(streets_by_side(roads), on=["node", "side"])
    # Keep the newest count at each end of a street.
    ends = ends[ends["hours"].isin(FULL_COUNTS)].sort_values(["date", "cars"])
    ends = ends.drop_duplicates(["segment_id", "node"], keep="last")
    ends["year"] = ends["date"].str[:4].astype(int)
    factors = daily_factors(ends, counts[~locked_quarter(counts["segment_id"])], roads)
    ends["daily_estimate"] = ends["cars"] * ends["hours"].map(factors)
    columns = ["segment_id", "node", "year", "hours", "cars", "daily_estimate"]
    ends[columns].to_parquet(PROCESSED / "intersections.parquet", index=False)
    print(f"intersections.parquet: {len(turns)} counts give {ends['segment_id'].nunique()} streets")
    print("a full day is this many times the count, by hours counted:", factors)


if __name__ == "__main__":
    main()
