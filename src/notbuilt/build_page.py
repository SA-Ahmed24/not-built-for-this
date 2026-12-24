"""Turn the pipeline's tables into the small JSON files the website reads.

The page is static, so everything it can ever show has to be prepared here.
Three files: map.json (streets and counts, loaded first), who.json ("who drives
here", loaded after) and page.json (headline, ranked lists and shading).
"""

import json
import re
from datetime import date

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from notbuilt import audience as audience_step
from notbuilt import config, model

# Line simplifying tolerance in metres: smaller than a road is wide, so invisible.
SIMPLIFY_METRES = 3
# The city's outline is only a backdrop, so it can be rougher.
OUTLINE_METRES = 15
SHORE_CUT_METRES = 20
# Metres of street and path per hectare that make a piece land, not water.
LAND_PATHS = 3
# Degrees are stored as whole numbers of 1e-5 degrees (about a metre).
COORD_SCALE = 100_000
# Pieces of a same-named street further apart than this are treated as separate
# streets (Toronto's old boroughs reused names such as Church St).
SAME_STREET_METRES = 1000
# Streets shown as "count next".
NEXT_STREETS = 30
# Counts older than this are too old to describe today's traffic (CONTRACT.md).
RECENT_YEAR = 2015
# Rough west/east lines (longitude, near Keele St and Victoria Park Ave) used to
# say which part of the city a pattern sits in.
WEST_OF, EAST_OF = -79.47, -79.30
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


def city_outline():
    """The city's land, mainland and islands, so the page can tell it from the lake.

    Neighbourhood areas cover the harbour too, so they are cut along the City's own
    shoreline. A piece with almost no streets or paths on it is water.
    """
    lines = pd.read_csv(config.RAW / "centreline.csv", usecols=["FEATURE_CODE_DESC", "geometry"])
    lines.columns = ["kind", "geometry"]
    lines = lines[lines.kind.isin(["Major Shoreline", "Local", "Trail", "Walkway"])]
    lines = gpd.GeoDataFrame(
        lines.kind, geometry=shapely.from_geojson(lines.geometry), crs=config.CRS_LATLON
    ).to_crs(config.CRS_METRES)
    hoods = gpd.read_parquet(config.PROCESSED / "hoods.parquet").to_crs(config.CRS_METRES)
    # Cutting a wide strip closes a 37 m gap in the shoreline; the land is grown back after.
    shore = lines[lines.kind == "Major Shoreline"].union_all().buffer(SHORE_CUT_METRES)
    # Growing the areas by a metre closes hairline gaps between neighbours.
    pieces = hoods.geometry.buffer(1).union_all().difference(shore)
    pieces = gpd.GeoDataFrame(geometry=[pieces], crs=lines.crs).explode(ignore_index=True)
    paths = lines[lines.kind != "Major Shoreline"]
    found = gpd.sjoin(pieces, paths.assign(metres=paths.length), predicate="contains")
    per_hectare = found.groupby(level=0).metres.sum() / (pieces.area / 10_000)
    dry = pieces[per_hectare.reindex(pieces.index).fillna(0) > LAND_PATHS]
    land = dry.buffer(SHORE_CUT_METRES).union_all().simplify(OUTLINE_METRES)
    parts = gpd.GeoSeries([land], crs=lines.crs).to_crs(config.CRS_LATLON).explode()
    return [encode_line(part.exterior) for part in parts]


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


def unusable_counts(table):
    """Rows the city did count but with no weekday figure we can use (see prepare.py).

    The page must not call these "never counted".
    """
    city = pd.read_csv(config.RAW / "midblock_counts.csv", usecols=["centreline_id"])
    found = table.segment_id.isin(city.centreline_id) & (table.volume == 0)
    return table.row[found].tolist()


def map_data(table, streets):
    """Everything needed to draw the map and fill a street's card, as columns."""
    lines = table.geometry.simplify(SIMPLIFY_METRES).to_crs(config.CRS_LATLON)
    classes = config.ROAD_CLASSES
    return {
        "classes": classes,
        "statuses": STATUSES,
        "streets": streets,
        "hoods": sorted(table.hood.unique()),
        "h": pd.Categorical(table.hood, categories=sorted(table.hood.unique())).codes.tolist(),
        "n": table.street.tolist(),
        "c": [classes.index(c) for c in table.road_class],
        "s": [STATUSES.index(s) for s in table.status],
        "l": table["limit"].tolist(),
        "v": table.volume.tolist(),
        "y": table.year.tolist(),
        "p": [-1 if pd.isna(p) else round(p * 100) for p in table.chance],
        "g": [encode_line(line) for line in lines],
        "land": city_outline(),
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
        index = [round(record[f"{g}_index"]) for g in GROUPS]
        # 1 where "above" or "below" average survives the checks in audience.py.
        holds = [int(record[f"{g}_holds"]) for g in GROUPS]
        rows[str(record["row"])] = [index, top, holds]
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
    """Flash's ranked list per group (where the most drivers are), pointed at map rows."""
    row_of = dict(zip(table.segment_id, table.row))

    def rows(spots):
        return [
            [int(row_of[s["segment_id"]]), round(s["index"]), s["cross_streets"]]
            for s in spots
        ]

    return {
        group: {
            "spots": rows(report["groups"][group]["spots"]),
            "line": report["groups"][group]["plain_line"],
        }
        for group in GROUPS
    }


def shading(table, audience, report):
    """Every trustworthy main road sorted into fifths by each group's index (0 lowest).

    A ranked list of the most concentrated spots changed too much between reruns,
    but the overall pattern did not, so the page shades the pattern instead.
    """
    merged = table[["row", "segment_id", "road_class"]].merge(audience, on="segment_id")
    merged = merged[merged.road_class.isin(audience_step.ARTERIALS) & merged.reliable]
    middles = table.geometry.iloc[merged.row].interpolate(0.5, normalized=True)
    longitude = middles.to_crs(config.CRS_LATLON).x.to_numpy()
    part = np.select(
        [longitude < WEST_OF, longitude > EAST_OF],
        ["west", "east"], "middle",
    )
    groups = {}
    for group in GROUPS:
        ranks = merged[f"{group}_index"].rank(method="first", pct=True).to_numpy()
        fifth = np.minimum((ranks * 5 - 1e-9).astype(int), 4)
        holds = merged[f"{group}_holds"].to_numpy(dtype=bool)
        shares = pd.Series(part[(fifth == 4) & holds]).value_counts(normalize=True)
        groups[group] = {
            # "x" marks a road whose side of the average is too close to call.
            "fifth": "".join(str(f) if h else "x" for f, h in zip(fifth, holds)),
            "part": shares.index[0],
            "percent": round(100 * shares.iloc[0]),
            "pattern": report["groups"][group]["pattern_line"],
            "calls": report["groups"][group]["calls_line"],
        }
    return {"rows": merged.row.tolist(), "groups": groups}


def one_per_street(rows, table):
    """The first row of each street, in the given order, so lists don't repeat."""
    return [int(r) for r in table.iloc[rows].drop_duplicates("street").row]


def next_list(table):
    """Uncounted streets to count next: highest chance first, one row per street."""
    first = table[table.status == "check_first"].sort_values("chance", ascending=False)
    return one_per_street(first.row.tolist(), table)[:NEXT_STREETS]


def comparison(locked):
    """Version 2's locked test: the AI against the simple rules, in the report's numbers.

    The current model has no such score, because those streets were already used twice.
    """
    test = locked["over_the_guideline"]["trial"]
    picks = test["458_picks"]
    rules = ["neighbour_rule", "counts_only_rule"]
    return {
        "model": round(100 * picks["model"]),
        "neighbour": round(100 * picks["neighbour_rule"]),
        "counts": round(100 * picks["counts_only_rule"]),
        "random": round(100 * test["random"]),
        # The rule fixed before testing: a win needs the whole 95% range above zero.
        "drew": [rule for rule in rules if picks["model_lead_95"][rule][0] <= 0],
        # Opened a second time after a data bug, so the first result is shown too.
        "first": round(100 * locked["openings"]["first"]["458_picks"]["model"]),
    }


def gains_and_limits(report):
    """What intersection counts add where no street was counted, and the best anyone could do."""
    recounts = report["ceiling"]["city_recounts_within_6_months"]["Local"]
    return {
        # The report's own words: the no-AI rule did better here, and it must say so.
        "area": report["no_street_counts_nearby"]["sentence"],
        "over_again": round(100 * recounts["over_again"]),
    }


def intersections(table):
    """{row: [about how many a day, year]} for stretches with no usable street count.

    These are estimates made from a count of the intersection, so they are rounded
    to two figures and the page never calls them a street count.
    """
    over = pd.read_parquet(config.PROCESSED / "overload.parquet")
    merged = table[["row", "segment_id", "status"]].merge(over, on="segment_id", suffixes=("", "_o"))
    keep = merged.status.isin(["check_first", "not_counted"]) & merged.intersection_volume.notna()
    found = {}
    for record in merged[keep].itertuples():
        volume = record.intersection_volume
        step = 10 ** max(1, len(str(int(volume))) - 2)
        found[str(record.row)] = [int(round(volume / step) * step), int(record.intersection_year)]
    return found


def headline(report):
    """A short opening line and the exact counts behind it, both from the report.

    "Local" is the city's road class, not a promise that the street is residential.
    """
    facts = report["facts"]["Local_since_2022"]
    over, counted = facts["over"], facts["counted"]
    short = (f"1 in {round(counted / over)} counted stretches of local street carries more "
             "traffic than the city's own guideline")
    exact = (f"{over:,} of {counted:,} stretches counted since 2022 carried more than 2,500 "
             f"vehicles a day. They are on {facts['street_names']:,} street names.")
    return short, exact


def downloaded_on():
    """'23 December 2026': the City changes its counts daily, so the page says which day's."""
    day = json.loads((config.REPORTS / "data.json").read_text())["counts_downloaded"]
    day = date.fromisoformat(day)
    return f"{day.day} {day:%B %Y}"


def page_data(table, audience, audience_report, report, locked):
    """Headline, test results, caveats and the ranked list."""
    row_of = dict(zip(table.segment_id, table.row))

    def rows(ids):
        return [int(row_of[i]) for i in ids]

    return {
        "headline": headline(report)[0],
        "details": headline(report)[1],
        "downloaded": downloaded_on(),
        "trips": json.loads((config.REPORTS / "trips.json").read_text())["line"],
        "compared": comparison(locked),
        # How far an estimate moves towards the street's own intersection count.
        "own_count_percent": round(100 * model.OWN_COUNT_SHARE),
        **gains_and_limits(report),
        "next": next_list(table),
        "beside": rows(report["next_to_an_over_count"]),
        "no_number": rows(report["high_chance_but_no_count_within_500_m"]),
        "unusable": unusable_counts(table),
        "intersection": intersections(table),
        "odd": {str(row_of[c["segment_id"]]): c["odd"] for c in report["facts"]["odd_cases"]},
        "recent_year": RECENT_YEAR,
        "spots": spot_lists(table, audience_report),
        "shading": shading(table, audience, audience_report),
    }


def build():
    """Read the pipeline's outputs and return the three files' contents."""
    table = load_table()
    table["street"] = split_streets(table)
    table["hood"] = hood_of(table).to_numpy()
    audience = pd.read_parquet(config.PROCESSED / "audience.parquet")
    report = json.loads((config.REPORTS / "overload.json").read_text())
    spots_report = json.loads((config.REPORTS / "audience.json").read_text())
    locked = json.loads((config.REPORTS / "locked_test.json").read_text())
    return {
        "map": map_data(table, street_list(table)),
        "who": who_data(table, audience),
        "page": page_data(table, audience, spots_report, report, locked),
    }


def main():
    config.DOCS_DATA.mkdir(parents=True, exist_ok=True)
    for name, data in build().items():
        path = config.DOCS_DATA / f"{name}.json"
        path.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False))
        print(f"{path.name}: {path.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
