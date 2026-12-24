# Progress checkpoint

If work stops, read this file, `CONTRACT.md` and `board/board.py read`, then continue from the first unticked box.

Chosen idea (24 Dec 2026): **Not Built For This**, plus a "who drives here" view for advertisers.

- [x] Oracle: download, prepare, tests
- [x] Flash: network, simulate, audience (overpass bug fixed)
- [x] Flash: trim simulate.py, add top_hoods and reports/audience.json
- [x] Mister Terrific: final model on fixed flows, overload.py, tests
- [x] Spider-Man: build_page.py, docs/index.html
- [ ] Batman: independent review, fixes done
- [x] Lois Lane: README, LEARN.md, LINKEDIN.md, CONTRIBUTING.md
- [ ] Fury: security scan, final reviews, push to GitHub

## Round two: accuracy (owner asked for work until 9pm, 24 December)
Test rule: a quarter of counted segments is locked away (seed 7) and scored once at the end.
Result, hit rate at 458 picks on the locked streets: 62%, a draw with the simple rules. Earlier
tuning figures (up to 73%) were too high, partly because of the wrong-road bug, so do not quote them.
Radar signs added nothing, so they stay out to keep things simple.
- [x] Measure the ceiling: a city recount within 6 months agrees within a factor of 2 for about 9 in 10 streets; a Local segment found over is over again 77% of the time
- [x] Use cars entering and leaving each intersection (raw turning counts) in the model
- [x] Fit trip distances to real data (kept 2011 job spread: 2025 totals matched rides worse)
- [x] Check "who drives here" against real ward-to-ward ride trips and census commute times
- [x] Locked test (Mister Terrific, 24 Dec: a draw on the hit list). Opened twice because of a data bug; both results are in reports/overload.json
- [x] Move into src/, update tests, reports, page, README, LEARN
- [x] Batman rechecks, push
