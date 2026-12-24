"""Turn the pipeline's tables into the small JSON files the website reads.

The page is static, so everything it can ever show has to be prepared here.
Three files: map.json (streets and counts, loaded first), who.json ("who drives
here", loaded after) and page.json (headline and the two ranked lists).
"""

import json
import re

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from notbuilt import config

# Line simplifying tolerance in metres: smaller than a road is wide, so invisible.
SIMPLIFY_METRES = 3
# Degrees are stored as whole numbers of 1e-5 degrees (about a metre).
COORD_SCALE = 100_000
# Pieces of a same-named street further apart than this are treated as separate
# streets (Toronto's old boroughs reused names such as Church St).
SAME_STREET_METRES = 1000
# Streets shown as "count next".
NEXT_STREETS = 30
# Counts older than this are too old to describe today's traffic (CONTRACT.md).
RECENT_YEAR = 2015
GROUPS = ["students", "tech", "finance", "health", "trades", "sales", "seniors"]
STATUSES = ["none", "over", "within", "old_count", "check_first", "not_counted"]
# When a street has many pieces, show the first kind in this order that it has.
SHOW_ORDER = ["over", "within", "counted", "old_count", "check_first", "not_counted", "none"]


def slugify(text):
    """'St Mark's Rd' -> 'st-marks-rd', used in links such as page#st-marks-rd."""
    text = re.sub(r"['’.]", "", text.lower())
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def split_streets(roads):
    """Number each real street: same name, and pieces no further apart than 1 km."""
    street = np.empty(len(roads), dtype=int)
    next_id = 0
    for rows in roads.groupby("name", sort=True).indices.values():
        # Every vertex of every piece, so long pieces still link to their neighbours.
        points = [np.asarray(roads.geometry.iloc[i].segmentize(200).coords) for i in rows]
        owner = np.repeat(np.arange(len(rows)), [len(p) for p in points])
        pairs = cKDTree(np.vstack(points)).query_pairs(SAME_STREET_METRES, output_type="ndarray")
        links = np.zeros((len(rows), len(rows)), dtype=bool)
        links[owner[pairs[:, 0]], owner[pairs[:, 1]]] = True
        count, labels = connected_components(links, directed=False)
        # Longest part first, so it gets the plain link without a number.
        lengths = np.bincount(labels, weights=roads.length_m.to_numpy()[rows], minlength=count)
        rank = np.argsort(np.argsort(-lengths, kind="stable"))
        street[rows] = next_id + rank[labels]
        next_id += count
    return street


def best_segment(part):
    """The piece a street's card opens on: the busiest of the most telling kind."""
    kind = part.status.where(part.status != "none", np.where(part.volume > 0, "counted", "none"))
    order = kind.map(SHOW_ORDER.index)
    top = part.assign(order=order, chance=part.chance.fillna(0))
    top = top.sort_values(["order", "volume", "chance"], ascending=[True, False, False])
    return int(top.row.iloc[0])


def encode_line(line):
    """[x0, y0, dx1, dy1, ...] in 1e-5 degrees; small differences make a small file."""
    points = np.round(np.asarray(line.coords)[:, :2] * COORD_SCALE).astype(int)
    steps = np.diff(points, axis=0)
    steps = steps[(steps != 0).any(axis=1)]
    return np.vstack([points[:1], steps]).ravel().tolist()


def load_table():
    """roads joined with counts and overload, one row per segment, in roads order."""
    roads = gpd.read_parquet(config.PROCESSED / "roads.parquet")
    counts = pd.read_parquet(config.PROCESSED / "counts.parquet")
    over = pd.read_parquet(config.PROCESSED / "overload.parquet")
    table = roads.merge(counts[["segment_id", "daily_volume", "year"]], on="segment_id", how="left")
    table = table.merge(
        over[["segment_id", "limit", "status", "chance_over"]], on="segment_id", how="left"
    )
    table["row"] = np.arange(len(table))
    table["volume"] = table.daily_volume.round().fillna(0).astype(int)
    table["year"] = table.year.fillna(0).astype(int)
    table["limit"] = table["limit"].fillna(0).astype(int)
    table["status"] = table.status.fillna("none")
    table["chance"] = table.chance_over
    return table


def hood_of(table):
    """Name of the neighbourhood each segment's middle is in (or nearest to)."""
    hoods = gpd.read_parquet(config.PROCESSED / "hoods.parquet")[["name", "geometry"]]
    hoods = hoods.to_crs(table.crs).rename(columns={"name": "hood"})
    middles = gpd.GeoDataFrame(geometry=table.geometry.interpolate(0.5, normalized=True))
    joined = gpd.sjoin_nearest(middles, hoods, how="left")
    return joined[~joined.index.duplicated()].sort_index().hood


def street_list(table):
    """[name, link, neighbourhood, row to show] for every street, in street order."""
    streets, used = [], set()
    for _, part in table.groupby("street", sort=True):
        row = best_segment(part)
        name = part.name.iloc[0]
        slug, number = slugify(name), 2
        while slug in used:
            slug, number = f"{slugify(name)}-{number}", number + 1
        used.add(slug)
        streets.append([name, slug, table.hood.iloc[row], row])
    return streets


def map_data(table, streets):
    """Everything needed to draw the map and fill a street's card, as columns."""
    lines = table.geometry.simplify(SIMPLIFY_METRES).to_crs(config.CRS_LATLON)
    classes = config.ROAD_CLASSES
    return {
        "classes": classes,
        "statuses": STATUSES,
        "streets": streets,
        "n": table.street.tolist(),
        "c": [classes.index(c) for c in table.road_class],
        "s": [STATUSES.index(s) for s in table.status],
        "l": table["limit"].tolist(),
        "v": table.volume.tolist(),
        "y": table.year.tolist(),
        "p": [-1 if pd.isna(p) else int(round(p * 100)) for p in table.chance],
        "g": [encode_line(line) for line in lines],
    }


def who_data(table, audience):
    """Audience numbers for reliable segments only, keyed by row number."""
    merged = table[["row", "segment_id"]].merge(audience, on="segment_id")
    merged = merged[merged.reliable]
    names, rows = [], {}
    for record in merged.to_dict("records"):
        top = []
        for name, share in top_hoods(record):
            if name not in names:
                names.append(name)
            top.append([names.index(name), round(100 * share)])
        index = [int(round(record[f"{g}_index"])) for g in GROUPS]
        rows[str(record["row"])] = [index, top]
    return {"groups": GROUPS, "hoods": names, "rows": rows}


def top_hoods(record):
    """(name, share) pairs from audience.parquet's top_hoods column, if present."""
    value = record.get("top_hoods")
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return []
    if isinstance(value, str):
        value = json.loads(value)
    pairs = []
    for item in value:
        if isinstance(item, dict):
            pairs.append((item["name"], float(item["share"])))
        else:
            pairs.append((item[0], float(item[1])))
    return pairs


def spot_lists(table, report):
    """Flash's ranked main-road spots per group, pointed at rows of the map."""
    row_of = dict(zip(table.segment_id, table.row))
    lists = {}
    for group in GROUPS:
        found = report["groups"][group]
        kept = report["stability"][group]["new_starts"]
        lists[group] = {
            "spots": [
                [int(row_of[s["segment_id"]]), int(round(s["index"])), s["cross_streets"]]
                for s in found["spots"]
            ],
            "line": found["plain_line"],
            "kept": kept["audience_only_spots_surviving"],
        }
    return lists


def next_list(table):
    """Uncounted streets on the model's list, highest chance first, one per street."""
    first = table[table.status == "check_first"].sort_values("chance", ascending=False)
    return [int(r) for r in first.drop_duplicates("street").head(NEXT_STREETS).row]


def page_data(table, audience_report, overload_report):
    """Headline, test result and the two ranked lists."""
    spots = spot_lists(table, audience_report)
    following = next_list(table)
    over = table[table.status == "over"]
    local_counted = table[(table["limit"] == 2500) & table.status.isin(["over", "within"])]
    return {
        "headline": overload_report.get("headline", ""),
        "test": overload_report.get("test", {}),
        "odd": sorted(
            int(r)
            for r in table.row[table.segment_id.isin(overload_report.get("odd_segment_ids", []))]
        ),
        "over_segments": len(over),
        "local_counted": len(local_counted),
        "local_over": int((local_counted.status == "over").sum()),
        "recent_year": RECENT_YEAR,
        "spots": spots,
        "next": following,
    }


def build():
    """Read the pipeline's outputs and return the three files' contents."""
    table = load_table()
    table["street"] = split_streets(table)
    table["hood"] = hood_of(table).to_numpy()
    audience = pd.read_parquet(config.PROCESSED / "audience.parquet")
    report_path = config.REPORTS / "overload.json"
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    spots_report = json.loads((config.REPORTS / "audience.json").read_text())
    return {
        "map": map_data(table, street_list(table)),
        "who": who_data(table, audience),
        "page": page_data(table, spots_report, report),
    }


def main():
    config.DOCS_DATA.mkdir(parents=True, exist_ok=True)
    for name, data in build().items():
        path = config.DOCS_DATA / f"{name}.json"
        path.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False))
        print(f"{path.name}: {path.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
