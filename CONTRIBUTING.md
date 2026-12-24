# Contributing

Small, simple changes are welcome.

1. Read [CONTRACT.md](CONTRACT.md): the table formats and what we may and may not say.
2. Set up and run as in the [README](README.md).
3. Keep functions short. Make every assumption a named constant with a comment.
4. Run `.venv/bin/ruff check src tests` and `.venv/bin/python -m pytest -q`. Tests that need data are skipped until you have run the pipeline, including on GitHub.
5. Report weak results as they are. Do not tune a number to look good.

## Add your city

You need three things. The fixed column names are what the later steps read.

**Roads with IDs** (`roads.parquet`): `segment_id`, `name`, `road_class`, `official_class` (your city's own wording), `from_node`, `to_node`, `oneway` (0, 1, -1), `length_m`, `speed_kmh`, `jurisdiction`, `geometry` (in metres, not degrees). `from_node` and `to_node` must be shared where roads join.

**Counts linked to roads** (`counts.parquet`): `segment_id` (the same ID as the roads), `daily_volume` (average weekday), `year`, `count_days`, `count_type`.

**A traffic guideline by road class**: for Toronto, local under 2,500 and collector under 8,000 vehicles a day. Find your city's own published one and link it. Do not borrow Toronto's.

The simulation and audience steps also need **neighbourhoods** (`hoods.parquet`): `hood_id`, `name`, `population`, `workers`, `drivers`, `occupation_total`, `jobs`, `g_students`, `g_tech`, `g_finance`, `g_health`, `g_trades`, `g_sales`, `g_seniors`, `commuters`, `commute_in_city`, `ward`, `geometry`.

Two more inputs are used:

- **Intersection counts** (`intersections.parquet`): `segment_id`, `node`, `year`, `hours`, `cars`, `daily_estimate`. `model.py` reads this file.
- **Real trips between districts** (`rides.parquet`): `from_ward`, `to_ward`, `trips`, `minutes`, `km`. Used to check the simulation.

Replace these:

| Where | What |
|---|---|
| `download.py`: `FILES`, `CKAN` | Your data sources |
| `prepare.py`: `road_class`, `build_roads`, `SPEED_KMH`, `RECLASSIFY` | Your road file |
| `prepare.py`: `build_counts` and its limits | Your counts and their clean-up |
| `prepare.py`: `build_rides`, `ward_of` | Your real trip data and districts |
| `intersections.py`: `FILES`, `read_turns`, `GRID_TILT`, `LEAVES_BY` | Your turning counts and street grid |
| `prepare.py`: `census_table`, `census_value`, `read_jobs`, `move_jobs`, `build_hoods`, `main` | Your census and jobs |

Toronto is also written into other places, so check these too: `locked_streets.txt` (draw your own locked quarter once), `config.py` (`CRS_METRES`, `ROAD_CLASSES`), `network.py` (`LAKESHORE_LINE`), `config.py` (`LIMITS`, `RECENT_YEAR`), `model.py` (`DOWNTOWN_LONLAT`, `PREDICT_YEAR`), `overload.py` (`NEWEST_YEAR`, `PICKS`), `validate_trips.py` (25 wards), `audience.py` (`counted_arterials` reads Toronto's count file), `build_page.py` (`WEST_OF`, `EAST_OF`, the headline text) and the wording in `docs/`.

## Starter issues

The locked streets (`src/notbuilt/locked_streets.txt`) have been used; nothing scores them again, and they stay out of tests. Before testing a change, write down what would count as a win.

1. **Find more of the over streets.** In our tests on streets with an intersection count, the model finds only 34% of those over the guideline (`verdicts` in `reports/overload.json`).
2. **Find one-direction counts.** The summary file we use does not say which counts cover one direction (`build_counts`). The city's raw 15-minute files do.
3. **Say which local streets are residential.** Some of the busiest serve shops, hospitals or industry. Add a flag from a zoning or land-use source.
4. **Check intersection figures on main roads.** They are scaled for local and collector streets only (`daily_factors`).
5. **Newer job locations.** Job figures are from 2011. A newer source must be checked against real trips before it replaces them.
6. **Match streets at diagonal intersections.** We drop an intersection when a side is unclear (`streets_by_side`). A safer match would bring more streets back.
7. **Beat reading the count.** Where there are no street counts nearby, just reading the intersection counts finds 71 of its top 100 against the model's 67 (`no_street_counts_nearby`).
8. **Test the page data on GitHub.** The automatic checks skip the tests in `test_build_page.py` because the city data is not stored in git. Add a small made-up sample so they run.
