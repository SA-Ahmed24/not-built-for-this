# Data contract

Each step reads files made by earlier steps and writes its own. If a column must
change, post on the board first so nobody downstream breaks.

Run a step with `PYTHONPATH=src .venv/bin/python -m sameroads.<step>`.

| Step | Owner | Writes |
|---|---|---|
| `download` | Oracle | `data/raw/*` |
| `prepare` | Oracle | `roads`, `counts`, `hoods` in `data/processed/` |
| `simulate` | Flash | `flows.parquet`, `hood_flows.parquet`, `reports/simulation.json` |
| `audience` | Flash | `audience.parquet` |
| `model` | Mister Terrific | `predictions.parquet`, `reports/model.json` |
| `build_map` | Spider-Man | `docs/data/*` read by `docs/index.html` |

**roads.parquet** (GeoParquet, EPSG:26917), one row per drivable segment:
`segment_id` (int, = CENTRELINE_ID), `name`, `road_class` (one of config.ROAD_CLASSES),
`from_node`, `to_node`, `oneway` (0 both ways, 1 from->to, -1 to->from), `length_m`,
`speed_kmh` (assumed driving speed), `jurisdiction`, `geometry`

**counts.parquet**, one row per usable counted segment:
`segment_id`, `daily_volume` (average weekday vehicles), `year`, `count_days`, `count_type`

**hoods.parquet** (GeoParquet, EPSG:26917), one row per neighbourhood (158):
`hood_id`, `name`, `population`, `workers`, `drivers` (people who commute by car as driver),
`jobs` (attraction for trips), plus audience group counts:
`g_students`, `g_tech`, `g_finance`, `g_health`, `g_trades`, `g_sales`, `g_seniors`,
and each group's denominator is documented in `prepare.py`; `geometry`

**flows.parquet**, one row per segment in roads:
`segment_id`, `flow_nav` (daily simulated cars when everyone takes the single fastest route),
`flow_varied` (same trips when drivers spread over reasonable routes)

**hood_flows.parquet** (long): `segment_id`, `hood_id`, `flow` (flow_nav split by home neighbourhood)

**audience.parquet**: `segment_id`, `<group>_index` for each group
(100 = same as city average, 150 = 1.5x), `reliable` (bool: enough simulated trips to say anything)

**predictions.parquet**, one row per segment in roads:
`segment_id`, `predicted_volume`, `low`, `high` (80% range), `observed_volume` (null if uncounted),
`confidence` (`counted` / `medium` / `low`)

## Signature feature: The Road Not Taken

Pick any two places. See the route everyone is given, the **ghost routes** nobody is given, and a
**Same Road Score**. The browser does the routing itself on our network, so no trip leaves the visitor's computer.

One definition, used by both Python and JavaScript so results match:

- **Fastest route**: least driving minutes on the simulate.py network.
- **Ghost route**: found by multiplying the minutes of roads already used by `GHOST_PENALTY` (1.5) and routing
  again, up to 5 times. Keep one if its true time is at most 20% longer than the fastest and it shares under 60%
  of its length with every route already kept. Local streets are penalised except within 1 km of either end,
  because sending through-traffic down quiet residential streets is a harm, not a discovery.
- **Same Road Score** (0 to 100): take 10 start intersections within 1.5 km of A and 10 end intersections within
  1.5 km of B, so 100 neighbour trips. For every km of *your* fastest route, count how many of the 100 use it.
  The score is the average over the route, weighted by length.

`explore.py` (owner Flash) writes `reports/explore.json`:
- `famous_trips`: 6 to 8 recognisable trips with coordinates, minutes, score and ghost routes (extra minutes each)
- `score_percentiles`: scores of about 300 random city trips, so the page can say "more same-y than 80% of trips"
- `two_minutes`: a sample of trips where drivers split evenly over routes at most 0, 1, 2 or 5 minutes slower.
  For each: average extra minutes, share of vehicle-km on the busiest 1% and 5% of roads, km of road used
- `ghost_roads`: top named streets (not Local) with much more `flow_varied` than `flow_nav`, with a minimum flow

`docs/data/network.json` (owner Spider-Man) holds the compact graph the browser routes on.
