# Data contract: Not Built For This

**In one sentence:** Toronto says a residential street should carry under 2,500 vehicles a day. This project shows
which ones carry more, uses a model to suggest which uncounted streets to check next, and estimates which
neighbourhoods the drivers on main roads come from.

Run a step with `PYTHONPATH=src .venv/bin/python -m notbuilt.<step>`, in this order.

| Step | Owner | Writes |
|---|---|---|
| `download` | Oracle | `data/raw/*` |
| `prepare` | Oracle | `roads`, `counts`, `hoods`, `rides` (parquet, in `data/processed/`) |
| `simulate` | Flash | `flows`, `hood_flows`, `hood_flows_check`, `reports/simulation.json` |
| `audience` | Flash | `audience`, `reports/audience.json` |
| `validate_trips` | Flash | `reports/trips.json` (trips against real rides and the census) |
| `intersections` | Mister Terrific | `intersections` |
| `model` | Mister Terrific | `predictions`, `exam`, `reports/model.json` |
| `overload` | Mister Terrific | `overload`, `reports/overload.json` |
| `blend_test` (optional, about 2 minutes, nothing else needs it) | Mister Terrific | `reports/blend_test.json` |
| `build_page` | Spider-Man | `docs/data/*`, read by `docs/index.html` |

**roads** (EPSG:26917): `segment_id`, `name`, `road_class` (config.ROAD_CLASSES), `official_class` (the city's own
wording, so "Pending" streets can be told apart from true Local ones), `from_node`, `to_node`, `oneway` (0, 1, -1),
`length_m`, `speed_kmh` (assumed), `jurisdiction`, `geometry`

**counts**: `segment_id`, `daily_volume` (average weekday), `year`, `count_days`, `count_type`

**hoods** (158 areas): `hood_id`, `name`, `population`, `workers`, `drivers`, `occupation_total`, `jobs`,
`g_students`, `g_tech`, `g_finance`, `g_health`, `g_trades`, `g_sales`, `g_seniors`, `commuters`, `commute_in_city` (workers with a usual workplace, and those
working inside Toronto), `ward`, `geometry`

**rides** (real ride-hail trips, weekday mornings, autumn 2025): `from_ward`, `to_ward`, `trips`, `minutes`, `km`

**flows**: `segment_id`, `flow_nav`, `flow_varied`. **hood_flows**: `segment_id`, `hood_id`, `flow`

**intersections**, one row per street end where the city counted turning cars (newest count): `segment_id`, `node`,
`year`, `hours` (8 or 14), `cars` (entering plus leaving), `daily_estimate` (scaled to a day, for Local and Collector)

**predictions**: `segment_id`, `predicted_volume`, `low`, `high`, `observed_volume`, `confidence`, `evidence`
(`intersection count`, `count on the same street` or `road only`)

**exam**: every hidden-street prediction used to mark the model, in two tests (`hidden_street`, `hidden_area`).
`trees_only` is the estimate before the blend with the street's own intersection count. The locked quarter of counted roads (listed by id in `src/notbuilt/locked_streets.txt`) must never be used to choose, tune or score anything again.
What version 2 scored on it is frozen in `reports/locked_test.json`

**overload**, one row per segment whose `official_class` is Local or Collector:
`segment_id`, `limit` (2500 or 8000), `counted_volume`, `year`, `status`, `chance_over` (0 to 1, uncounted only),
`intersection_volume` and `intersection_year` (empty unless the city counted an intersection on it since 2015;
also empty when the estimate is above the highest street count the city ever took on that class)
- `status`: `over` or `within` (counted since 2015), `old_count` (counted before 2015), `check_first`
  (uncounted and high on the model's list), `not_counted`

**audience**, one row per segment: `segment_id`, `<group>_index` (100 = city average), `reliable`,
`top_hoods` (up to 3 names with their share of simulated drivers), `<group>_holds` (the above or below 100 call is
the same in every rerun and with real ride flows)

## Rules for what we may say

- "Over the city's guideline", never "illegal", "dangerous" or "over the limit".
- The guideline comes from the city's [Road Classification System](https://www.toronto.ca/services-payments/streets-parking-transportation/traffic-management/road-classification-system/about-the-road-classification-system/):
  Local under 2,500, Collector 2,500 to 8,000 vehicles a day.
- Counted streets were chosen by the city, so shares apply to counted streets only.
- An uncounted street is "worth checking", never "overloaded".
- `intersection_volume` is "an estimate from the city's intersection count", never "a street count".
- We can't say navigation apps cause any of this.
- "Who drives here" is an estimate from home neighbourhoods in a simulation plus 2021 census shares. It never
  describes real individuals. Volume in the advertiser view comes from real counts; only the *mix* is simulated.
- Never call the audience index accurate: no true driver data exists. Say a road is above or below average only
  where `<group>_holds` is true.
- The advertiser view covers arterial roads only. We don't suggest ads on residential streets.
