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

The simulation and audience steps also need **neighbourhoods** (`hoods.parquet`): `hood_id`, `name`, `population`, `workers`, `drivers`, `occupation_total`, `jobs`, `g_students`, `g_tech`, `g_finance`, `g_health`, `g_trades`, `g_sales`, `g_seniors`, `geometry`.

Replace these:

| Where | What |
|---|---|
| `download.py`: `FILES`, `CKAN` | Your data sources |
| `prepare.py`: `road_class`, `build_roads`, `SPEED_KMH`, `RECLASSIFY` | Your road file |
| `prepare.py`: `build_counts` and its limits | Your counts and their clean-up |
| `prepare.py`: `census_table`, `census_value`, `read_jobs`, `move_jobs`, `build_hoods`, `main` | Your census and jobs |

Toronto is also written into other places, so check these too: `config.py` (`CRS_METRES`, `ROAD_CLASSES`), `network.py` (`LAKESHORE_LINE`), `model.py` (`DOWNTOWN_LONLAT`, `PREDICT_YEAR`), `overload.py` (`LIMITS`, the year settings), `audience.py` (`counted_arterials` reads Toronto's count file), `build_page.py` (`WEST_OF`, `EAST_OF`, the headline text) and the wording in `docs/`.

## Starter issues

1. **Find one-direction counts.** Some counts cover one direction of a two-way street and the summary file we use does not say which (`build_counts`). The city's raw 15-minute count files name the direction, so use them to flag these.
2. **Say which local streets are residential.** Some of the busiest serve shops, hospitals or industry. Add a flag from a zoning or land-use source.
3. **Better chances far from a count.** With no count within 500 m on the same street, chances are not dependable, and some streets get no number (`overload.py`).
4. **Improve the simulation inside a road class.** Its ranking agrees well with counts across all roads, but weakly among local streets (0.21 on a scale where 1 is perfect, see `reports/simulation.json`). Try turn delays or through trips.
5. **Fit the distance setting.** `DECAY_PER_MINUTE` in `simulate.py` was chosen by reasoning. Fit it on some counts and test it on others.
6. **Test the page data on GitHub.** The automatic checks skip the tests in `test_build_page.py` because the city data is not stored in git. Add a small made-up sample so they run.
