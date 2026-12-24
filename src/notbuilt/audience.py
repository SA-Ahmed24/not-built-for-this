"""Estimate which groups live where each road's drivers come from, and rank ad locations.

For every road we mix the home neighbourhoods' group shares, weighted by how many
simulated trips each neighbourhood puts on that road, and compare with the city.
100 means the city average, 150 means one and a half times as common.

LIMITATION: this assumes people who live in the same neighbourhood travel alike.
It does not know who is actually in any car, so read it as a neighbourhood
estimate and never as tracking of people. Cars from outside the city have no home
neighbourhood and are left out of the mix.
"""

import json

import geopandas as gpd
import pandas as pd

from notbuilt import config
from notbuilt.simulate import MIN_HOOD_FLOW

# Each group's share is its count divided by this column (see prepare.py).
DENOMINATORS = {
    "students": "population",
    "tech": "occupation_total",
    "finance": "occupation_total",
    "health": "occupation_total",
    "trades": "occupation_total",
    "sales": "occupation_total",
    "seniors": "population",
}

# A road needs enough trips to matter to an advertiser or planner (500 a day is a
# quiet-street level of traffic), and a mix of homes: with fewer than about three
# neighbourhoods the "audience" is just one neighbourhood's census profile.
MIN_TRIPS = 500
MIN_EFFECTIVE_HOODS = 3

SPOTS = 15  # length of each list
SAME_ROAD_METRES = 3000  # one spot per street name within this distance
COUNTED_SINCE = 2015  # older counts are too old to sell anything on
ARTERIALS = ["Major Arterial", "Minor Arterial"]  # no ads on side streets
NEARLY_SAME = 3  # this few spots (or fewer) unlike the busiest list: audience adds little


def audience_index(segment_ids, hood_flows, hoods):
    """One row per segment: an index for every group and whether to trust it."""
    table = hood_flows.merge(hoods[["hood_id", *set(DENOMINATORS.values())]], on="hood_id")
    for group, denominator in DENOMINATORS.items():
        share = hoods.set_index("hood_id")[f"g_{group}"] / hoods.set_index("hood_id")[denominator]
        table[group] = table.flow * table.hood_id.map(share)
    table["flow_squared"] = table.flow.astype(float) ** 2
    sums = table.groupby("segment_id")[[*DENOMINATORS, "flow", "flow_squared"]].sum()

    result = pd.DataFrame(index=pd.Index(segment_ids, name="segment_id"))
    for group, denominator in DENOMINATORS.items():
        city_share = hoods[f"g_{group}"].sum() / hoods[denominator].sum()
        result[f"{group}_index"] = 100 * (sums[group] / sums.flow) / city_share
    # "Effective number" of neighbourhoods: 10 equal contributors count as 10, but
    # one big one plus nine tiny ones counts as little more than 1.
    effective = sums.flow**2 / sums.flow_squared
    reliable = (sums.flow >= MIN_TRIPS) & (effective >= MIN_EFFECTIVE_HOODS)
    result["reliable"] = reliable.reindex(result.index, fill_value=False).astype(bool)
    return result.reset_index()


def top_hoods(segment_ids, hood_flows, hoods):
    """Up to 3 home neighbourhoods per road, with their share of simulated Toronto-home cars."""
    table = hood_flows.merge(hoods[["hood_id", "name"]], on="hood_id")
    table["share"] = table.flow / table.groupby("segment_id").flow.transform("sum")
    table = table.sort_values(["segment_id", "flow"], ascending=[True, False])
    found = {}
    for row in table.groupby("segment_id").head(3).itertuples():
        entry = {"name": row.name, "share": round(float(row.share), 3)}
        found.setdefault(row.segment_id, []).append(entry)
    return [found.get(segment, []) for segment in segment_ids]


def best_spots(pool, score):
    """The highest scoring roads, skipping more pieces of a street already on the list.

    pool needs name, x and y (metres) besides the score column.
    """
    chosen = []
    for row in pool.sort_values([score, "segment_id"], ascending=[False, True]).itertuples():
        repeat = any(
            row.name == c.name and (row.x - c.x) ** 2 + (row.y - c.y) ** 2 < SAME_ROAD_METRES**2
            for c in chosen
        )
        if not repeat:
            chosen.append(row)
        if len(chosen) == SPOTS:
            break
    return pool.loc[[c.Index for c in chosen]]


def counted_arterials():
    """Every arterial with a real count since 2015: the only places we would suggest."""
    roads = gpd.read_parquet(config.PROCESSED / "roads.parquet")
    roads = roads[roads.road_class.isin(ARTERIALS)]
    middle = roads.geometry.interpolate(0.5, normalized=True)
    roads = roads.assign(x=middle.x, y=middle.y)[["segment_id", "name", "x", "y"]]
    counts = pd.read_parquet(config.PROCESSED / "counts.parquet")
    counts = counts[counts.year >= COUNTED_SINCE]
    raw = pd.read_csv(config.RAW / "midblock_counts.csv", usecols=["centreline_id", "location_name"])
    raw = raw.drop_duplicates("centreline_id").rename(columns={"centreline_id": "segment_id"})
    table = roads.merge(counts[["segment_id", "daily_volume", "year"]], on="segment_id")
    return table.merge(raw, on="segment_id", how="left")


def score_group(pool, table, group, city_share):
    """Counted volume times the group's estimated share, on reliable roads only."""
    mix = table.loc[table.reliable, ["segment_id", f"{group}_index"]]
    mix = mix.rename(columns={f"{group}_index": "index"})
    scored = pool.merge(mix, on="segment_id")
    scored["estimated_share"] = scored["index"] / 100 * city_share
    scored["score"] = scored.daily_volume * scored.estimated_share
    return scored


def records(spots):
    """Spot rows as plain values for JSON."""
    table = spots.rename(columns={"location_name": "cross_streets"}).drop(columns=["x", "y"])
    table = table.round({"daily_volume": 0, "index": 1, "estimated_share": 4, "score": 0})
    return json.loads(table.to_json(orient="records"))


def span(values):
    """"3" or "1 to 3", for counts across the reruns."""
    low, high = min(values), max(values)
    return str(low) if low == high else f"{low} to {high}"


def pattern(tables, arterial_ids, group):
    """Does the map of where a group is concentrated survive a rerun?

    Exact "best spots" by index reshuffle, because many nearby roads are almost tied, so the
    page shades every main road in fifths instead. This checks that the shading is steady.
    """
    column = f"{group}_index"
    base = tables["base"]
    base = base[base.reliable & base.segment_id.isin(arterial_ids)].set_index("segment_id")[column]
    agreement, stay = [], []
    for name in [k for k in tables if k != "base"]:
        rerun = tables[name].set_index("segment_id")[column].reindex(base.index).dropna()
        before = base[rerun.index]
        agreement.append(float(before.rank().corr(rerun.rank())))
        top = before >= before.quantile(0.8)
        stay.append(float((rerun[top] >= rerun.quantile(0.8)).mean()))
    return {
        "main_road_segments": len(base),
        "rank_agreement": round(min(agreement), 2),
        "top_fifth_that_stays": round(min(stay), 2),
        "line": (
            f"When the simulation is rerun differently, at least {min(stay):.0%} of the brightest "
            "fifth stays in the brightest fifth."
        ),
    }


def rank(pool, tables, shares):
    """For each group: its best spots, the plain busiest list, and how stable both are.

    tables maps a scenario name to an audience table; "base" is the one we publish.
    """
    groups, stability = {}, {}
    for group, city_share in shares.items():
        scored = {k: score_group(pool, t, group, city_share) for k, t in tables.items()}
        best = {k: best_spots(s, "score") for k, s in scored.items()}
        busiest = best_spots(scored["base"], "daily_volume")
        ids = set(best["base"].segment_id)
        only_audience = ids - set(busiest.segment_id)
        differ = len(only_audience)
        verdict = (
            f"Nearly the same as just picking the busiest roads ({differ} of {SPOTS} differ): "
            "the audience estimate adds little for this group."
            if differ <= NEARLY_SAME
            else f"{differ} of {SPOTS} spots differ from simply picking the busiest roads."
        )
        groups[group] = {
            "city_share": round(float(city_share), 4),
            "differ_from_busiest": differ,
            "plain_line": verdict,
            "spots": records(best["base"]),
            "busiest": records(busiest),
        }
        kept = []  # spots still listed in each rerun
        stability[group] = {}
        for name in [k for k in tables if k != "base"]:
            both = scored["base"].merge(scored[name], on="segment_id", suffixes=("", "_alt"))
            moved = (both["index_alt"] - both["index"]).abs()
            alt = set(best[name].segment_id)
            kept.append(len(only_audience & alt))
            stability[group][name] = {
                "median_index_change": round(float(moved.median()), 2),
                "p90_index_change": round(float(moved.quantile(0.9)), 2),
                "median_index_distance_from_100": round(float((both["index"] - 100).abs().median()), 2),
                "spots_surviving": len(ids & alt),
                "audience_only_spots_surviving": len(only_audience & alt),
            }
        if differ:
            groups[group]["plain_line"] += (
                f" When the simulation is rerun differently, {span(kept)} of those {differ} "
                "stay listed."
            )
    return groups, stability


def check_calls(base, others, arterial_ids):
    """Does each road stay on the same side of 100 when the simulated drivers change?

    We cannot measure the index against real drivers, so this is agreement between our own
    guesses, not accuracy. others must include "real_rides". Returns a yes/no column per group
    for audience.parquet and the share of main roads that keep their call.
    """
    base = base.set_index("segment_id")
    others = {name: t.set_index("segment_id").reindex(base.index) for name, t in others.items()}
    main = base.reliable & base.index.isin(arterial_ids)
    holds, summary = {}, {}
    for group in DENOMINATORS:
        column = f"{group}_index"
        above = base[column] > 100
        same = {
            name: ((t[column] > 100) == above) & t[column].notna() for name, t in others.items()
        }
        holds[f"{group}_holds"] = base.reliable & pd.DataFrame(same).all(axis=1)
        rides = others["real_rides"][column]
        p, q = above[main].mean(), (rides[main] > 100).mean()
        rides_share = same["real_rides"][main].mean()
        every = holds[f"{group}_holds"][main].mean()
        summary[group] = {
            "main_road_segments": int(main.sum()),
            "same_call_with_real_rides": round(float(rides_share), 3),
            "same_call_by_luck": round(float(p * q + (1 - p) * (1 - q)), 3),
            "same_call_in_every_rerun": round(float(every), 3),
            "median_index_change_with_real_rides": round(
                float((rides - base[column])[main].abs().median()), 1
            ),
            "line": (
                f"Above or below the city average: {rides_share:.0%} of main road stretches keep "
                f"that call when drivers go where real rides go, {every:.0%} in every rerun."
            ),
        }
    return holds, summary


def stability_note(stability):
    """The stability table in one sentence, so no reader has to dig for it."""
    runs = [run for group in stability.values() for run in group.values()]
    moved = [run["median_index_change"] for run in runs]
    far = [run["median_index_distance_from_100"] for run in runs]
    kept = [run["spots_surviving"] for run in runs]
    return (
        f"Rerun check over all groups: a typical index moves {min(moved)} to {max(moved)} points "
        f"(it typically sits {min(far)} to {max(far)} points from 100), and {min(kept)} to "
        f"{max(kept)} of the {SPOTS} spots stay on the list."
    )


NOTES = [
    ("Not measured: vehicle counts are real City counts, but who drives is an estimate from "
     "simulated trips and 2021 census shares of home neighbourhoods. It describes no real person."),
    ("The share is of neighbourhood residents (students, seniors) or labour force (job groups), "
     "used as a stand-in for drivers. Cars from outside the city are not in the mix."),
    "score = counted daily volume x estimated share. Use it to order spots, not as a head count.",
    "Some City counts cover one direction only, and many are a few days long or years old.",
    ("stability compares the published run with simulated drivers taking varied routes, and with "
     "different random start points. It shows sensitivity to those choices, not accuracy."),
    ("No one has true driver data per road, so the index has no accuracy score. calls compares "
     "it with a version where drivers cross between wards like real ride-hail trips. Show a "
     "road as above or below average only where <group>_holds is true in audience.parquet."),
    ("The ride swap only moves trips between wards. Census shares, routes and choices within a "
     "ward stay ours, so high agreement does not show the index is right."),
]


def main():
    hoods = pd.read_parquet(
        config.PROCESSED / "hoods.parquet",
        columns=["hood_id", "name", *set(DENOMINATORS.values()), *[f"g_{g}" for g in DENOMINATORS]],
    )
    roads = pd.read_parquet(config.PROCESSED / "roads.parquet", columns=["segment_id"])
    ids = roads.segment_id.to_numpy()
    hood_flows = pd.read_parquet(config.PROCESSED / "hood_flows.parquet")
    result = audience_index(ids, hood_flows, hoods)
    result["top_hoods"] = top_hoods(ids, hood_flows, hoods)
    tables = {"base": result}
    check = pd.read_parquet(config.PROCESSED / "hood_flows_check.parquet")
    for name in ["varied_routes", "new_starts", "real_rides"]:
        flows = check.rename(columns={name: "flow"})[["segment_id", "hood_id", "flow"]]
        flows = flows[flows.flow >= MIN_HOOD_FLOW]
        tables[name] = audience_index(ids, flows, hoods)
    rides = tables.pop("real_rides")  # a different trip table, not a rerun of ours

    shares = {g: hoods[f"g_{g}"].sum() / hoods[d].sum() for g, d in DENOMINATORS.items()}
    pool = counted_arterials()
    groups, stability = rank(pool, tables, shares)
    classes = pd.read_parquet(config.PROCESSED / "roads.parquet", columns=["segment_id", "road_class"])
    arterial_ids = classes.segment_id[classes.road_class.isin(ARTERIALS)]
    for group, found in groups.items():
        found["pattern"] = pattern(tables, arterial_ids, group)
        found["pattern_line"] = found["pattern"]["line"]

    others = {"varied_routes": tables["varied_routes"], "new_starts": tables["new_starts"],
              "real_rides": rides}  # fmt: skip
    holds, calls = check_calls(result, others, arterial_ids)
    for group, found in groups.items():
        found["calls"] = calls[group]
        found["calls_line"] = calls[group]["line"]
    result = result.join(pd.DataFrame(holds).reset_index(drop=True))
    result.to_parquet(config.PROCESSED / "audience.parquet", index=False)
    report = {
        "rule": (
            f"Arterial roads counted since {COUNTED_SINCE} with a trustworthy mix, ranked by "
            f"counted daily volume times the group's estimated share; one spot per street name "
            f"within {SAME_ROAD_METRES / 1000:g} km."
        ),
        "notes": [*NOTES, stability_note(stability)],
        "groups": groups,
        "stability": stability,
    }
    (config.REPORTS / "audience.json").write_text(json.dumps(report, indent=1))

    print(f"{int(result.reliable.sum())} of {len(result)} segments reliable")
    for group, found in groups.items():
        print(group, found["differ_from_busiest"], found["pattern"]["top_fifth_that_stays"],
              calls[group])  # fmt: skip


if __name__ == "__main__":
    main()
