# Data contract: Not Built For This

**In one sentence:** Toronto says a residential street should carry under 2,500 vehicles a day. This project shows
which ones carry more, uses a model to suggest which uncounted streets to check next, and estimates which
neighbourhoods the drivers on main roads come from.

Run a step with `PYTHONPATH=src .venv/bin/python -m notbuilt.<step>`, in this order.

| Step | Owner | Writes |
|---|---|---|
| `download` | Oracle | `data/raw/*` |
| `prepare` | Oracle | `roads`, `counts`, `hoods` (parquet, in `data/processed/`) |
| `simulate` | Flash | `flows`, `hood_flows`, `reports/simulation.json` |
| `audience` | Flash | `audience`, `reports/audience.json` |
| `model` | Mister Terrific | `predictions`, `reports/model.json` |
| `overload` | Mister Terrific | `overload`, `reports/overload.json` |
| `build_page` | Spider-Man | `docs/data/*`, read by `docs/index.html` |

**roads** (EPSG:26917): `segment_id`, `name`, `road_class` (config.ROAD_CLASSES), `official_class` (the city's own
wording, so "Pending" streets can be told apart from true Local ones), `from_node`, `to_node`, `oneway` (0, 1, -1),
`length_m`, `speed_kmh` (assumed), `jurisdiction`, `geometry`

**counts**: `segment_id`, `daily_volume` (average weekday), `year`, `count_days`, `count_type`

**hoods** (158 areas): `hood_id`, `name`, `population`, `workers`, `drivers`, `occupation_total`, `jobs`,
`g_students`, `g_tech`, `g_finance`, `g_health`, `g_trades`, `g_sales`, `g_seniors`, `geometry`

**flows**: `segment_id`, `flow_nav`, `flow_varied`. **hood_flows**: `segment_id`, `hood_id`, `flow`

**predictions**: `segment_id`, `predicted_volume`, `low`, `high`, `observed_volume`, `confidence`

**overload**, one row per segment whose `official_class` is Local or Collector:
`segment_id`, `limit` (2500 or 8000), `counted_volume`, `year`, `status` and `chance_over` (0 to 1, uncounted only)
- `status`: `over` or `within` (counted since 2015), `old_count` (counted before 2015), `check_first`
  (uncounted and high on the model's list), `not_counted`

**audience**, one row per segment: `segment_id`, `<group>_index` (100 = city average), `reliable`,
`top_hoods` (up to 3 names with their share of simulated drivers)

## Rules for what we may say

- "Over the city's guideline", never "illegal", "dangerous" or "over the limit".
- The guideline comes from the city's [Road Classification System](https://www.toronto.ca/services-payments/streets-parking-transportation/traffic-management/road-classification-system/about-the-road-classification-system/):
  Local under 2,500, Collector 2,500 to 8,000 vehicles a day.
- Counted streets were chosen by the city, so shares apply to counted streets only.
- An uncounted street is "worth checking", never "overloaded".
- We can't say navigation apps cause any of this.
- "Who drives here" is an estimate from home neighbourhoods in a simulation plus 2021 census shares. It never
  describes real individuals. Volume in the advertiser view comes from real counts; only the *mix* is simulated.
- The advertiser view covers arterial roads only. We don't suggest ads on residential streets.
