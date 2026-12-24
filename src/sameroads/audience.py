"""Estimate which groups live where each road's drivers come from.

For every road we mix the home neighbourhoods' group shares, weighted by how many
simulated trips each neighbourhood puts on that road, and compare with the city.
100 means the city average, 150 means one and a half times as common.

LIMITATION: this assumes people who live in the same neighbourhood travel alike.
It does not know who is actually in any car, so read it as a neighbourhood
estimate and never as tracking of people. Cars from outside the city have no home
neighbourhood and are left out of the mix.
"""

import numpy as np
import pandas as pd

from sameroads import config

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


def main():
    roads = pd.read_parquet(config.PROCESSED / "roads.parquet", columns=["segment_id"])
    hoods = pd.read_parquet(
        config.PROCESSED / "hoods.parquet",
        columns=["hood_id", *set(DENOMINATORS.values()), *[f"g_{g}" for g in DENOMINATORS]],
    )
    hood_flows = pd.read_parquet(config.PROCESSED / "hood_flows.parquet")
    result = audience_index(roads.segment_id.to_numpy(), hood_flows, hoods)
    result.to_parquet(config.PROCESSED / "audience.parquet", index=False)
    index = result[result.reliable].filter(like="_index")
    print(f"{int(result.reliable.sum())} of {len(result)} segments reliable")
    print(np.round(index.quantile([0.05, 0.5, 0.95]), 0).T.to_string())


if __name__ == "__main__":
    main()
