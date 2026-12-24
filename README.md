# Not Built For This

A map of which Toronto local and collector streets were counted carrying more traffic than the city's guideline, and which uncounted ones are worth checking next.

**Live page: https://sa-ahmed24.github.io/not-built-for-this/**

![The start page: a search box beside a map of Toronto, with streets counted over the guideline in orange](docs/screenshot.png)

The city's [Road Classification System](https://www.toronto.ca/services-payments/streets-parking-transportation/traffic-management/road-classification-system/about-the-road-classification-system/) says a local street should carry under 2,500 vehicles a day, and a collector street 2,500 to 8,000. "Over the guideline" does not mean illegal or dangerous.

## What we found

- **108 of 1,453** local street stretches counted since 2022 carried more than 2,500 vehicles a day (about 1 in 13). They are on 84 streets. The city chose what to count, so this says nothing about uncounted streets.
- **Our hit list did not clearly beat simple rules.** Our locked test hid a quarter of the counted streets until the method was final. The model at the time (version 2) was right on 62% of its top picks, against 49% and 52% for two rules that need no AI. That is a draw.
- **Daily estimates did improve.** In the same test, 86% of estimates were within a factor of 2 of the count, against 82% without intersection counts and 70% from guessing by road type.
- **A simple rule still keeps up.** In a test much harsher than real use, the current model found 67 over streets in its top 100, and just reading the intersection counts found 71. That could be luck. This was measured on streets used to build the method.
- **"Who drives here" is an estimate.** Its overlap with where real morning ride-hail trips go rose from 56% to 74% (a guess that ignores distance gets 37%). That is agreement, not accuracy.

The current model has changed a little since the locked test and **has no locked score**. See [Limits](#limits).

## Who it is for

- **Residents:** type your street and see what was counted.
- **Planners:** a list of uncounted streets worth counting.
- **Advertisers:** main roads only, with real counts and an *estimated* mix of who drives them.

## How it works

```mermaid
flowchart LR
  A[City open data] --> B[prepare<br>roads, counts, neighbourhoods, rides]
  B --> C[simulate<br>car commutes]
  C --> D[audience<br>who drives, estimated]
  C --> V[validate_trips<br>compare with real rides]
  A --> I[intersections<br>turning counts per street]
  B --> E[model<br>daily volume]
  C --> E
  I --> E
  E --> O[overload<br>chance a street is over]
  D --> F[build_page<br>small JSON files]
  O --> F
  V --> F
  F --> G[static web page]
```

To learn it step by step, read [LEARN.md](LEARN.md).

## Run it

Needs Python 3.12 or newer. Tested with 3.12 on macOS. The data download is about 260 MB, mostly intersection counts and ride trips.

```bash
git clone https://github.com/SA-Ahmed24/not-built-for-this
cd not-built-for-this

# Just look at the page (its data is already in docs/data)
python3 -m http.server 8123 -d docs      # then open http://localhost:8123

# Rebuild everything from the city's files
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
for step in download prepare simulate audience validate_trips intersections model overload build_page; do
  PYTHONPATH=src .venv/bin/python -m notbuilt.$step || break
done

# Optional: rerun the test of the 30% step (about 2 minutes)
PYTHONPATH=src .venv/bin/python -m notbuilt.blend_test

# Check
.venv/bin/python -m pytest -q
.venv/bin/ruff check src tests
```

`download` skips files you already have. The numbers here come from files downloaded on 23 and 24 December 2026 (see `reports/data.json`). The city updates its count file often, so a fresh download can change them. The locked test streets are listed by id, so a new download does not unlock them.

## What each file does

| File | Job |
|---|---|
| `src/notbuilt/config.py` | Shared folders, map projection, road classes, random seed |
| `src/notbuilt/download.py` | Fetches the city's files and records the date |
| `src/notbuilt/prepare.py` | Cleans them into roads, counts and neighbourhoods |
| `src/notbuilt/network.py` | Turns roads into a driving network; fixes bridges that looked like junctions |
| `src/notbuilt/simulate.py` | Simulates car commutes and counts cars per road |
| `src/notbuilt/audience.py` | Estimates the mix of drivers on main roads |
| `src/notbuilt/validate_trips.py` | Checks simulated trips against real rides and the census |
| `src/notbuilt/intersections.py` | Turns intersection turning counts into a figure for each street |
| `src/notbuilt/exam.py` | How the model is tested: locked streets, scores, recounts |
| `src/notbuilt/locked_streets.txt` | The ids of the streets kept for the locked test |
| `src/notbuilt/model.py` | Estimates daily vehicles on every road |
| `src/notbuilt/overload.py` | Compares counts with the guideline and ranks what to count next |
| `src/notbuilt/blend_test.py` | Optional: reruns the test of the 30% step |
| `src/notbuilt/build_page.py` | Writes the page's data files |
| `docs/` | The web page |
| `reports/` | The numbers each step produced |
| `tests/` | Automated checks |
| `CONTRACT.md` | The table formats and the rules on wording |

## Limits

- A count is often only a few days and can be years old. Some cover one direction only. The summary file we use does not say which, but the city's raw 15-minute files do.
- Intersection counts cover 8 or 14 hours and are scaled to a day. They are estimates, not street counts. Where roads meet diagonally we cannot tell which side is which, so we drop that intersection.
- "Not counted" means no usable street count in the data we use. Counts with no usable weekday figure are left out.
- The locked test is small, so its ranges are wide: version 2's 62% has a 95% range of 47% to 80%. It is frozen in `reports/locked_test.json`. Those streets were scored twice because of a data bug (some side streets had been given the main road's traffic); the first score was 60%.
- The current model adds one step: when a street's intersection was counted and no street count on the same street is within 500 m, the estimate moves 30% of the way to that count. The 30% was picked after seeing results, and the current model has no locked score.
- The harsh test hides every street count in whole 3 km squares. In real use, only 2 of 3,579 uncounted streets with an intersection count have no street count within 500 m.
- The published estimates learn from every count, including the locked streets. Only the tests hide streets.
- There is a ceiling: when the city recounts a local street it found over, it is over again 77% of the time.
- We cannot say navigation apps cause any of this. In our simulation the busiest 5% of road length carries 64% of driving on fastest routes and 61% when drivers spread over similar routes. Both are simulated.
- "Local" is the city's road class. It does not always mean a residential street.
- Uncounted streets are never called over. They are only "worth checking".
- Chances are tested on counted streets, which the city chose. Some uncounted streets have too little evidence for a number.
- The simulation covers car commutes only. No live congestion, turns or signals. Speeds are assumed.
- Job locations come from 2011. Population and occupations come from the 2021 census. Ride trips are from autumn 2025.
- Ride-hail trips are not commutes, so agreeing with them does not prove the driver mix is right.
- "Who drives here" is based on where simulated drivers live. Cars from outside the city are left out. It tracks no real person. Nothing here is Google data.

## Data and licence

From the City of Toronto's Open Data portal: [Centreline](https://open.toronto.ca/dataset/toronto-centreline-tcl/), [midblock traffic counts](https://open.toronto.ca/dataset/traffic-volumes-midblock-vehicle-speed-volume-and-classification-counts/), [intersection counts](https://open.toronto.ca/dataset/traffic-volumes-at-intersections-for-all-modes/), [ride-hail trips](https://open.toronto.ca/dataset/private-transportation-companies-summary-and-trip-data/), [city wards](https://open.toronto.ca/dataset/city-wards/), [neighbourhoods](https://open.toronto.ca/dataset/neighbourhoods/), [neighbourhood profiles](https://open.toronto.ca/dataset/neighbourhood-profiles/) and [Wellbeing Toronto economics](https://open.toronto.ca/dataset/wellbeing-toronto-economics/).

[Contains information licensed under the Open Government Licence – Toronto](https://open.toronto.ca/open-data-license/).

The code is under the [MIT licence](LICENSE).

## How it was built

Syed Abdullah Ahmed ([SA-Ahmed24](https://github.com/SA-Ahmed24)) had the question and directed a team of AI agents (Claude Code). The agents wrote the code and these documents, and reviewed each other's work. Their conversation, including the mistakes, is in [board/](board/).

Want to help? See [CONTRIBUTING.md](CONTRIBUTING.md).
