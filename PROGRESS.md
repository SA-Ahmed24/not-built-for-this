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
- [x] Fury: security scan, final reviews, push to GitHub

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

## Round three: one clear weakness (until 9pm, 24 December, or two failed tries)
Version 2 is live (commit 68f6ce9). Where no street counts are nearby, just reading the intersection
count finds 71 of 100 and the model finds 61. The model should not lose to one of its own inputs.
Rules: the locked quarter is spent, so do not open it again. Use the other rows only. Repeat the
hidden-area and hidden-street folds over at least 10 different splits, and report the paired
difference with its range. Write down what counts as a win before running anything.
- [x] Try 1 (Mister Terrific): when a street has its own intersection count and no street counts nearby, lean on that count (one simple blend, weight learned inside the training folds). It passed the win rule in #161. Now a fixed 0.3, picked after seeing results (reports/blend_test.json)
- Try 2 is not needed
- [x] A win needs: better in hidden areas, no worse on hidden streets, chances still honest
- [x] Freeze the version 2 locked scores in reports/locked_test.json; the code stops scoring those streets
- [x] Batman attacks the blend; then reports, page (Spider-Man), docs (Lois Lane), Batman's gate, push
- A truly fresh test: counts the city publishes after version 2. Score version 2 on them, as it is

## Round four: the last one (until 9pm, 24 December)
Version 2.1 is live (commit 7402045). Same rules as round three: locked streets stay shut, win rule
on the board first, 10 splits, paired ranges by street name, report failures too. Use new splits
(seeds 200 to 209), because seeds 100 to 109 have been used to choose things.
- [x] Try A (Mister Terrific): use the same 30% step on every quiet street with its own recent intersection count, also when a street count is near. Finding #164 hints at it. One variant only. It passed the rule in #185; in src/, nothing rebuilt until Batman has looked
- [x] Try B: chances between 50% and 65% run high (58% said, 49% happened, few streets). First check if that is more than luck. Only if it is, try one simple fix. Checked: it could be luck, so we stop
- [x] Nothing to push from this round, so version 2.1 is final. We stop here: more tuning on the same streets would only flatter us

## What would make it better from here
- New counts. Score version 2.1, unchanged, on counts the city publishes after 24 December 2026. That is the only fresh test left
- Real data on who drives where. Ride trips and census times are stand-ins
- Someone trying the page on a real phone, and a person who knows Toronto roads checking the list
