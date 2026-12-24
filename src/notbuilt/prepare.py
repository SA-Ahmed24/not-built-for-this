"""Turn the raw City files into the tables in CONTRACT.md: roads, hoods, counts and rides."""

import zipfile

import geopandas as gpd
import numpy as np
import openpyxl
import pandas as pd
import shapely

from notbuilt.config import CRS_LATLON, CRS_METRES, PROCESSED, RAW, ROAD_CLASSES

# Assumed average daytime driving speed in km/h, *including* waits at lights and stop signs.
# These are judgement calls, not measurements. The midblock counts report free-flow spot
# speeds (median: Expressway 118, Major 50, Minor 45, Collector 38, Local 34); a whole trip
# is slower than that, so every value here sits below its spot speed.
SPEED_KMH = {
    "Expressway": 80,
    "Ramp": 45,
    "Major Arterial": 35,
    "Minor Arterial": 32,
    "Collector": 28,
    "Local": 22,
}

# "Pending" segments are built streets the City has not classified yet (76 of them have been
# counted, and they join up pieces of the network), so they are treated as local streets.
# Left out: Laneway (alleys, median 100 to 200 cars a day, not somewhere to route people),
# Other (mostly private driveways and park roads), Access Road and Busway (not public
# through roads), and everything that is not a road at all (trails, rivers, railways).
RECLASSIFY = {"Pending": "Local"}


def road_class(description):
    """Map the City's feature description onto one of our classes, or None to drop it."""
    if description.endswith(" Ramp"):
        return "Ramp"
    description = RECLASSIFY.get(description, description)
    return description if description in ROAD_CLASSES else None


def build_roads(centreline):
    """One row per drivable street segment, with the nodes a router needs."""
    keep = centreline.assign(road_class=centreline["FEATURE_CODE_DESC"].map(road_class))
    keep = keep[keep["road_class"].notna()]
    # Each geometry is a one-part MultiLineString; line_merge turns it into a plain line.
    lines = shapely.line_merge(shapely.from_geojson(keep["geometry"].to_numpy()))
    roads = gpd.GeoDataFrame(
        {
            "segment_id": keep["CENTRELINE_ID"].astype(int),
            "name": keep["LINEAR_NAME_FULL"].fillna("Unnamed"),
            "road_class": keep["road_class"],
            # The city's own wording. "Pending" streets are routed as Local, but the city's
            # traffic guideline does not apply to them yet.
            "official_class": keep["FEATURE_CODE_DESC"],
            "from_node": keep["FROM_INTERSECTION_ID"].astype(int),
            "to_node": keep["TO_INTERSECTION_ID"].astype(int),
            # 1 = one-way in the direction the line was drawn (from->to), -1 = against it.
            "oneway": keep["ONEWAY_DIR_CODE"].fillna(0).astype(int),
            "jurisdiction": keep["JURISDICTION"],
        },
        geometry=lines,
        crs=CRS_LATLON,
    ).to_crs(CRS_METRES)
    roads["length_m"] = roads.length
    roads["speed_kmh"] = roads["road_class"].map(SPEED_KMH)
    columns = [
        "segment_id", "name", "road_class", "official_class", "from_node", "to_node", "oneway",
        "length_m", "speed_kmh", "jurisdiction", "geometry",
    ]  # fmt: skip
    return roads[columns].reset_index(drop=True)


# Count clean-up. Only values that are physically implausible for the type of street are
# removed; hard but possible cases stay, and `year` is kept so the model can judge age.
# Above this, a count on a local residential street is taken to be a counter fault. The data
# has 7 (up to 57,328, where the same street's other count is 2,139).
MAX_LOCAL_VOLUME = 15_000
# An arterial is a main road: under this many cars a day means a closure or a broken tube.
MIN_ARTERIAL_VOLUME = 500
# Under this on any street, the counter was almost certainly not working.
MIN_VOLUME = 10


# Autumn weekdays, 6 to 10 in the morning: the rides most like a trip to work.
RIDE_MONTHS = ["09", "10", "11"]
RIDE_HOURS = (6, 9)


def build_rides(path):
    """Real ride-hail trips between wards: how many, how long (minutes) and how far (km)."""
    parts = []
    columns = ["dt", "pickup_hr", "pickup_ward", "dropoff_ward", "trips_total",
               "duration_avg", "distance_avg"]  # fmt: skip
    with zipfile.ZipFile(path) as archive:
        for month in RIDE_MONTHS:
            file = archive.open(f"trips_2025{month}.csv")
            for d in pd.read_csv(file, usecols=columns, chunksize=400_000):
                d = d[d.pickup_hr.str[11:13].astype(int).between(*RIDE_HOURS)]
                d = d[pd.to_datetime(d.dt).dt.day_of_week < 5]
                d = d.assign(minutes=d.trips_total * d.duration_avg,
                             km=d.trips_total * d.distance_avg)  # fmt: skip
                wards = ["pickup_ward", "dropoff_ward"]
                parts.append(d.groupby(wards)[["trips_total", "minutes", "km"]].sum())
    rides = pd.concat(parts).groupby(level=[0, 1]).sum().reset_index()
    for column, source in (("from_ward", "pickup_ward"), ("to_ward", "dropoff_ward")):
        # Wards look like "10 - Spadina-Fort York"; trips leaving the city have no number.
        rides[column] = pd.to_numeric(rides[source].str.extract(r"^(\d\d) ")[0])
    rides = rides.dropna(subset=["from_ward", "to_ward"])
    rides = rides.assign(trips=rides.trips_total, minutes=rides.minutes / rides.trips_total,
                         km=rides.km / rides.trips_total)  # fmt: skip
    columns = ["from_ward", "to_ward", "trips", "minutes", "km"]
    return rides[columns].astype({"from_ward": int, "to_ward": int}).reset_index(drop=True)


def ward_of(hoods, wards):
    """The ward number that holds (or is nearest to) a point inside each neighbourhood."""
    wards = wards.to_crs(CRS_METRES)
    wards = wards.assign(ward=wards["AREA_SHORT_CODE"].astype(int))[["ward", "geometry"]]
    points = gpd.GeoDataFrame(geometry=hoods.representative_point(), crs=hoods.crs)
    joined = gpd.sjoin_nearest(points, wards)
    return joined[~joined.index.duplicated()].ward.reindex(hoods.index)


def build_counts(midblock, roads):
    """One row per counted road segment with a believable average weekday volume.

    Known limit: the City says some counts cover only one direction of a two-way street, and
    the summary file does not say which, so those cannot be found and remain in the data.
    """
    counts = midblock.merge(
        roads[["segment_id", "road_class"]], left_on="centreline_id", right_on="segment_id"
    )
    volume = counts["avg_weekday_daily_vol"]
    bad = (
        volume.isna()
        | (volume < MIN_VOLUME)
        | ((counts["road_class"] == "Local") & (volume > MAX_LOCAL_VOLUME))
        | (counts["road_class"].str.endswith("Arterial") & (volume < MIN_ARTERIAL_VOLUME))
    )
    counts = counts[~bad]
    return pd.DataFrame(
        {
            "segment_id": counts["segment_id"],
            "daily_volume": counts["avg_weekday_daily_vol"],
            "year": pd.to_datetime(counts["latest_count_date_start"]).dt.year,
            "count_days": (counts["latest_count_duration"] / 24).round().astype(int),
            "count_type": counts["latest_count_type"],
        }
    ).reset_index(drop=True)


def census_value(rows, section, label):
    """Find one row of the census sheet by its section heading AND its label.

    Labels repeat ("65 years and over" appears many times, for different groups of people),
    so a label alone could silently pick the wrong table. Headings are not indented.
    """
    current, found = None, []
    for row in rows:
        text = str(row[0] or "")
        if not text.startswith(" "):
            current = text.strip()
        if current == section and text.strip() == label:
            found.append(row[1:])
    if len(found) != 1:
        raise LookupError(f"{len(found)} rows called {label!r} under {section!r}")
    values = np.array(found[0], dtype=float)
    if np.isnan(values).any():
        raise ValueError(f"missing values in {label!r}")
    return values.astype(int)


AGE = "Total - Age groups of the population - 25% sample data"
LABOUR = "Total - Population aged 15 years and over by labour force status - 25% sample data"
OCCUPATION = (
    "Total - Labour force aged 15 years and over by occupation - Broad category - "
    "National Occupational Classification (NOC) 2021 - 25% sample data"
)
DESTINATION = (
    "Total - Commuting destination for the employed labour force aged 15 years and over "
    "with a usual place of work - 25% sample data"
)
COMMUTE = (
    "Total - Main mode of commuting for the employed labour force aged 15 years and over "
    "with a usual place of work or no fixed workplace address - 25% sample data"
)

# Denominators, for turning a count into a share:
#   g_students (age 15 to 24, "student age", not confirmed students) and g_seniors (65+)
#       are shares of `population`.
#   g_tech, g_finance, g_health, g_trades, g_sales are occupation groups, shares of
#       `occupation_total` (labour force with an occupation, which includes job seekers).
CENSUS_COLUMNS = {
    "population": [(AGE, AGE)],
    "workers": [(LABOUR, "Employed")],
    "drivers": [(COMMUTE, "Car, truck or van - as a driver")],
    "occupation_total": [(OCCUPATION, "All occupations")],
    # Workers with a usual workplace, and those whose workplace is inside Toronto.
    "commuters": [(DESTINATION, DESTINATION)],
    "commute_in_city": [
        (DESTINATION, "Commute within census subdivision (CSD) of residence")
    ],
    "g_students": [(AGE, "15 to 19 years"), (AGE, "20 to 24 years")],
    "g_seniors": [(AGE, "65 years and over")],
    "g_finance": [(OCCUPATION, "1 Business, finance and administration occupations")],
    "g_tech": [(OCCUPATION, "2 Natural and applied sciences and related occupations")],
    "g_health": [(OCCUPATION, "3 Health occupations")],
    "g_sales": [(OCCUPATION, "6 Sales and service occupations")],
    "g_trades": [
        (OCCUPATION, "7 Trades, transport and equipment operators and related occupations")
    ],
}


def census_table(rows):
    """One row per neighbourhood with the census numbers we use."""
    header = {str(row[0]).strip(): row[1:] for row in rows[:3]}
    table = pd.DataFrame({"hood_id": np.array(header["Neighbourhood Number"], dtype=int)})
    for column, parts in CENSUS_COLUMNS.items():
        table[column] = sum(census_value(rows, section, label) for section, label in parts)
    return table


def read_jobs(path):
    """Jobs located in each of the old 140 areas (Toronto Employment Survey 2011).

    "Local Employment" counts jobs at workplaces in the area, not residents who have a job.
    """
    book = openpyxl.load_workbook(path, read_only=True)
    rows = list(book["RawData-Ref Period 2011"].iter_rows(values_only=True))
    start = next(i for i, row in enumerate(rows) if row[0] == "Neighbourhood")
    table = pd.DataFrame(rows[start + 1 :], columns=rows[start])
    table = table.dropna(subset=["Neighbourhood Id"])
    return pd.Series(
        table["Local Employment"].to_numpy(dtype=float),
        index=table["Neighbourhood Id"].to_numpy(dtype=int),
    )


def move_jobs(jobs_old, parent, weight):
    """Hand each old area's jobs to the new areas made from it, in proportion to `weight`.

    `parent` maps new area -> old area. `weight` is street length: it stands in for how much
    built-up land each piece has, and unlike plain area it is not fooled by parks and lake.
    The total number of jobs does not change.
    """
    share = weight / weight.groupby(parent).transform("sum")
    return parent.map(jobs_old) * share


def build_hoods(census, boundaries, old_boundaries, jobs_old, roads):
    """Join census, boundaries and jobs into one row per neighbourhood."""
    hoods = gpd.GeoDataFrame(
        {
            "hood_id": boundaries["AREA_LONG_CODE"].astype(int),
            "name": boundaries["AREA_NAME"],
        },
        geometry=boundaries.geometry,
        crs=boundaries.crs,
    ).to_crs(CRS_METRES)
    merged = hoods.merge(census, on="hood_id", how="inner", validate="one_to_one")
    if not len(merged) == len(hoods) == len(census):
        raise ValueError("census and boundary neighbourhood numbers do not all match")

    # Which old area is each new one inside? Test one point that is certainly inside it.
    old = old_boundaries.to_crs(CRS_METRES)
    old = old.assign(old_id=old["AREA_SHORT_CODE"].astype(int))[["old_id", "geometry"]]
    points = gpd.GeoDataFrame(geometry=merged.representative_point(), crs=CRS_METRES)
    parent = gpd.sjoin(points, old, how="left", predicate="within")["old_id"]
    if parent.isna().any() or parent.nunique() != len(jobs_old):
        raise ValueError("could not match the old and new neighbourhoods")

    middles = gpd.GeoDataFrame(geometry=roads.interpolate(0.5, normalized=True), crs=CRS_METRES)
    middles["length_m"] = roads["length_m"]
    inside = gpd.sjoin(middles, merged[["geometry"]], predicate="within")
    street_length = inside.groupby("index_right")["length_m"].sum()
    street_length = street_length.reindex(merged.index, fill_value=0)

    merged["jobs"] = move_jobs(jobs_old, parent.astype(int), street_length)
    columns = ["hood_id", "name", *CENSUS_COLUMNS, "jobs", "geometry"]
    return merged[columns].sort_values("hood_id").reset_index(drop=True)


def main():
    PROCESSED.mkdir(parents=True, exist_ok=True)

    centreline = pd.read_csv(RAW / "centreline.csv", low_memory=False)
    roads = build_roads(centreline)
    roads.to_parquet(PROCESSED / "roads.parquet", index=False)
    print(f"roads.parquet: {len(roads)} segments")

    midblock = pd.read_csv(RAW / "midblock_counts.csv")
    counts = build_counts(midblock, roads)
    counts.to_parquet(PROCESSED / "counts.parquet", index=False)
    print(f"counts.parquet: {len(counts)} of {len(midblock)} city counts kept")

    book = openpyxl.load_workbook(RAW / "census_profiles.xlsx", read_only=True)
    census = census_table(list(book["hd2021_census_profile"].iter_rows(values_only=True)))
    jobs_old = read_jobs(RAW / "jobs_2011.xlsx")
    hoods = build_hoods(
        census,
        gpd.read_file(RAW / "neighbourhoods.geojson"),
        gpd.read_file(RAW / "neighbourhoods_140.geojson"),
        jobs_old,
        roads,
    )
    hoods["ward"] = ward_of(hoods, gpd.read_file(RAW / "wards.geojson"))
    hoods.to_parquet(PROCESSED / "hoods.parquet", index=False)
    rides = build_rides(RAW / "rides_2025.zip")
    rides.to_parquet(PROCESSED / "rides.parquet", index=False)
    print(f"rides.parquet: {rides.trips.sum()} morning trips between wards")
    print(
        f"hoods.parquet: {len(hoods)} areas, jobs {hoods['jobs'].sum():.0f} "
        f"(source {jobs_old.sum():.0f}), drivers {hoods['drivers'].sum()}"
    )


if __name__ == "__main__":
    main()
