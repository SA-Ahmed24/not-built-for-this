# Not Built For This

A map of which Toronto local and collector streets were counted carrying more traffic than the city's guideline, and which uncounted ones are worth checking next.

**Live page: https://sa-ahmed24.github.io/not-built-for-this/**

![The map, with counted streets over the guideline in orange](docs/screenshot.png)

The city's [Road Classification System](https://www.toronto.ca/services-payments/streets-parking-transportation/traffic-management/road-classification-system/about-the-road-classification-system/) says a local street should carry under 2,500 vehicles a day, and a collector street 2,500 to 8,000. "Over the guideline" does not mean illegal or dangerous.

## What we found

- **108 of 1,453** local street stretches counted since 2022 carried more than 2,500 vehicles a day (about 1 in 13). They are on 84 streets. The city chose what to count, so this says nothing about uncounted streets.
- **The AI only drew with a simple rule.** In a test on counted streets, 56% of the model's top picks were over, against 53% for "check next to a street already counted over". Picking at random gives 7%. The gap between model and rule is too small to call.
- **We cannot blame navigation apps.** In our simulation, the busiest 5% of road length carries 67% of the driving when everyone takes the fastest route, and 63% when drivers spread over similar routes. Both are simulated, not measured.
- **Estimating daily traffic is hard.** On hidden parts of the city the volume model's middle error was 37%. Just guessing the typical count for the road type gives 40%.
- **"Who drives here" often adds little.** For students, health workers and seniors, the top 15 main-road spots are nearly the same as the 15 busiest roads. Trades differs most (7 of 15).

## Who it is for

- **Residents:** type your street and see what was counted.
- **Planners:** a list of uncounted streets worth counting.
- **Advertisers:** main roads only, with real counts and an *estimated* mix of who drives them.

## How it works

```mermaid
flowchart LR
  A[City open data] --> B[prepare<br>roads, counts, neighbourhoods]
  B --> C[simulate<br>car commutes]
  C --> D[audience<br>who drives, estimated]
  C --> E[model / overload<br>chance a street is over]
  B --> E
  D --> F[build_page<br>small JSON files]
  E --> F
  F --> G[static web page]
```

To learn it step by step, read [LEARN.md](LEARN.md).

## Run it

Needs Python 3.12 or newer. Tested with 3.12 on macOS. The data download is about 45 MB.

```bash
git clone https://github.com/SA-Ahmed24/not-built-for-this
cd not-built-for-this

# Just look at the page (its data is already in docs/data)
python3 -m http.server 8123 -d docs      # then open http://localhost:8123

# Rebuild everything from the city's files
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
for step in download prepare simulate audience model overload build_page; do
  PYTHONPATH=src .venv/bin/python -m notbuilt.$step || break
done

# Check
.venv/bin/python -m pytest -q
.venv/bin/ruff check src tests
```

`download` skips files you already have. The numbers here come from files downloaded on 23 December 2026. The city updates its count file often, so a fresh download can change them.

## What each file does

| File | Job |
|---|---|
| `src/notbuilt/config.py` | Shared folders, map projection, road classes, random seed |
| `src/notbuilt/download.py` | Fetches the city's files and records the date |
| `src/notbuilt/prepare.py` | Cleans them into roads, counts and neighbourhoods |
| `src/notbuilt/network.py` | Turns roads into a driving network; fixes bridges that looked like junctions |
| `src/notbuilt/simulate.py` | Simulates car commutes and counts cars per road |
| `src/notbuilt/audience.py` | Estimates the mix of drivers on main roads |
| `src/notbuilt/model.py` | Builds road facts and tests a daily-volume model |
| `src/notbuilt/overload.py` | Compares counts with the guideline and ranks what to count next |
| `src/notbuilt/build_page.py` | Writes the page's data files |
| `docs/` | The web page |
| `reports/` | The numbers each step produced |
| `tests/` | Automated checks |
| `CONTRACT.md` | The table formats and the rules on wording |

## Limits

- A count is often only a few days and can be years old. Some cover one direction only. The summary file we use does not say which, but the city's raw 15-minute files do.
- We use the city's midblock count summary only. Counts with no usable weekday figure are left out, and the city publishes other counts (such as at intersections) that we do not use. "Not counted" means not in the data we use.
- "Local" is the city's road class. It does not always mean a residential street.
- Uncounted streets are never called over. They are only "worth checking".
- Chances are reliable near an existing count on the same street (within 500 m), less so elsewhere.
- The simulation covers car commutes only. No live congestion, turns or signals. Speeds are assumed.
- Job locations come from 2011. Population and occupations come from the 2021 census.
- "Who drives here" is based on where simulated drivers live. Cars from outside the city are left out. It tracks no real person. Nothing here is Google data.

## Data and licence

From the City of Toronto's Open Data portal: [Centreline](https://open.toronto.ca/dataset/toronto-centreline-tcl/), [midblock traffic counts](https://open.toronto.ca/dataset/traffic-volumes-midblock-vehicle-speed-volume-and-classification-counts/), [neighbourhoods](https://open.toronto.ca/dataset/neighbourhoods/), [neighbourhood profiles](https://open.toronto.ca/dataset/neighbourhood-profiles/) and [Wellbeing Toronto economics](https://open.toronto.ca/dataset/wellbeing-toronto-economics/).

[Contains information licensed under the Open Government Licence – Toronto](https://open.toronto.ca/open-data-license/).

The code is under the [MIT licence](LICENSE).

## How it was built

Syed Abdullah Ahmed ([SA-Ahmed24](https://github.com/SA-Ahmed24)) had the question and directed a team of AI agents (Claude Code). The agents wrote the code and these documents, and reviewed each other's work. Their conversation, including the mistakes, is in [board/](board/).

Want to help? See [CONTRIBUTING.md](CONTRIBUTING.md).
