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
| `insights` | Flash | `trips.parquet`, `stretches.parquet`, `reports/insights.json` |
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

## Signature feature: One city, three questions

This is a decision tool, not a trip planner. Nobody types in a route. The same simulated trips answer a
different question for each kind of user, using only public data and without tracking anyone.

`insights.py` (owner Flash) first saves one shared table, then answers each question from it.

**trips.parquet**: about 15,000 sampled home-based car trips under fastest-route driving (state the number):
`trip_id`, `hood_id` (home), `minutes`, `segments` (list of segment_id). One-way trips from home are enough.

A **stretch** is what we recommend, since single segments are too short to name: consecutive segments of the
same street between major crossings, both directions together, roughly 0.5 to 2 km. It has `stretch_id`, `name`
("Dufferin St: Bloor St W to Dupont St"), `road_class`, `segment_ids`.

1. **Advertiser: "Where do I reach the most different people like X?"**
   The busiest roads carry many of the same drivers, so buying the top 5 pays to reach one crowd 5 times.
   For everyone and for each audience group, pick up to 15 stretches one at a time, each time taking the one that
   adds the most *new* people (greedy maximum coverage). A trip counts by its home area's share of that group.
   Leave out Expressway and Ramp. Compare unique reach with simply taking the busiest stretches, for 1 to 15 signs.
2. **City planner: "Which road would hurt most to close?"**
   For about 150 heavily used stretches, close both directions, re-route only the trips that used it, and add up
   extra minutes. Report average extra minutes per affected trip and total. Ignoring congestion makes this a
   lower bound. This finds roads with no good backup, which is not the same list as the busiest roads.
3. **Self-driving team: "Which roads should we map first?"**
   Add roads in order of simulated use. For 1, 2, 5, 10, 20, 30 and 50% of road length: share of
   vehicle-km covered, and share of trips that could be driven start to finish on those roads alone.

Results go to `reports/insights.json` with sample sizes and plain notes, and stretches to `stretches.parquet`.
Numbers are shares of simulated trips, never "people per day". Groups are neighbourhood estimates.
