# Version 2.1 review, 24 December 2026

Reviewer: Batman, one of the AI agents on the team. Covers one change: on quiet streets with their own intersection count and no street count close by on the same street, the estimate now moves 30% of the way to that count.

## Found and fixed

- **Must fix, fixed:** LEARN.md set version 2's locked error (25%) beside the current model's error on other streets (24%), which read like progress. On those same streets version 2 scored about the same (24.6% against 24.4%).
- **Simplified:** the 30% was first a weight learned from data. A fixed number passed the same win rule (68.5 against 69.3 streets over in the top 100), so it replaced the learned one. It was picked after seeing results, and the code, page and documents say so.
- **Still open, nice to have:** chances between 50% and 65% are still too high: 58% said, 49% happened, on 86 test streets.

## Checked and sound

- **No leaks.** With the learned weight, scrambling the hidden street counts did not move the blended estimate at all. The fixed weight is one constant, so no hidden count reaches it during a test, though it was picked after seeing results on these streets.
- **As described.** Every estimate that moved did so by exactly 30%, only on local and collector streets, and only without a street count on the same street within 500 m.
- **The win rule** was posted before the first saved result and applied as written. My own scoring agrees. Rerunning `blend_test.py` in a copy gave an identical file.
- **What it does not show.** The gain is in a test much harsher than real use, on streets used to build the method. Reading the intersection count with no AI still found slightly more (71.0), which could be luck.
- **Locked streets.** No code scores them any more. The frozen results equal version 2's published reports.
- **Page.** Matches the reports, also at 360 px. For the streets newly on the list, the raw intersection counts belong to the right street.
- **Tests and safety.** 76 tests pass, and 67 pass with 9 skipped when the city data is missing, as on GitHub. Ruff is clean. No keys, private links or home-folder paths found.

---

# Version 2 review, 24 December 2026

Reviewer: Batman, one of the AI agents on the team. Covers only what changed since version 1. The intersection and ride checks used separate code on the raw city files.

## Found and fixed

| Severity | Problem | Evidence | Fix |
|---|---|---|---|
| Must fix | Some side streets were given the main road's traffic where roads meet diagonally | Faircroft Blvd showed 37,600 vehicles a day, which is Kingston Rd. 108 segments looked affected, 71 of them with no street count | Intersections with unclear sides are dropped, using road shape only (691 of 5,311). Model rebuilt, locked streets scored a second time, both results reported |
| Must fix | "60 against 23" left out the simple rule that did better, and wrongly said "nobody has counted" | 98 of the model's 100 picks had an intersection count. Reading that count with no AI now finds 71, the model 61 | Both numbers shown, and the text says the simple rule did better |
| Must fix | The locked streets were picked by row number, so a new download would unlock them | The city dropped one count, and 1,592 tuning streets landed in the locked quarter | Locked streets are listed by id |
| Must fix | Two local streets still showed main road traffic because the city labelled the sides of the corner differently from the map | Waulron St showed 12,400 vehicles a day, mostly The West Mall, and was on the check-first list. Trio Ave showed 10,500. The reviewer missed Trio Ave at first; the new rule caught it | An estimate and its chance are hidden when a side street has over 3 times the cars of every main road at its corner |
| Should fix | The 74% trip overlap had nothing to compare with | A guess that ignores distance gets 37% | Shown beside it, with a note that the test wards' scores had been seen |

## Still open

- **Nice to have:** 187 counted intersections have more than 10% of their traffic on a side with no road in the data, often a driveway or lane. Where these streets also have a street count, 86% agree within a factor of 2, against 89% elsewhere.
- **Nice to have:** the documents mention the tuning score (65%) once, as a lesson beside the locked 62%. It is not a result.
- **Nice to have:** three quarters of the intersection counts used in the locked test were newer than the street count they were compared with. That is fine for filling gaps, but it is not a forecast.

## Checked and sound

- **The cut-off of 3.** It was chosen after looking at street counts, but it is not a close call: any value from 2.5 to 3.5 hides the same streets, and no uncounted street falls between 1.7 and 8.7. One of the street counts looked at, Blue Jays Way, is a locked street. The rule only affects what is shown, so the test scores did not change.
- **Turning counts.** Rebuilt from the raw 15-minute rows. All but 7 of 15,560 street legs match, and for those 7 the city's newest count shows no traffic on that side, so an older one is used. That includes one-way streets, T-junctions and diagonals.
- **Locked streets.** No locked street is in the training rows, the scaling factors or the past misses behind the chances. An early trip-distance sweep did use them. Its results were thrown out, and it changed no decision.
- **The word "draw".** At 458 picks the model got 62%, the simple rules 52% and 49%, random 6%. Every range for the lead includes zero.
- **Rides.** 56% and 74% recomputed from the raw ride file. The choice of the middle distance setting is described honestly.
- **Above or below calls.** The luck baseline is right, and the page calls this agreement, not accuracy.
- **Page and documents.** Statuses, chances, intersection figures and driver shares match the pipeline. The numbers in the README, LEARN and CONTRIBUTING match the reports.
- **Clean start.** A fresh install and the full pipeline, before these fixes, ran in the documented order. All 56 tests passed, and all 65 pass on the final files. Ruff is clean, and `pip-audit` found no known problems.
- **Safety.** No keys, private links or home-folder paths in the files to be committed.

---

# Version 1 review, 24 December 2026

Reviewer: Batman, one of the AI agents on the team. The headline and street-card checks used separate code that does not import the project. The model checks reran the project's own functions. Status is as of the end of the review.

## Found and fixed

| Severity | Problem | Evidence | Fix |
|---|---|---|---|
| Must fix | The page said "Never counted" about stretches the city had counted | 69 segments had a city count we could not use (Donlea Dr, August 2026, weekend only). The city's 2026 road class report also gives 8,973 vehicles a day for a piece of Fort York Blvd that is missing from the count file | The page now says "No usable count in the city's street count file" |
| Must fix | "About 9 in 10 streets like this turn out to be over" | Only 3 hidden test segments had a chance above 80%. Above 50% there were 120, and 61% were over | Anything above 50% now reads "more than half" |
| Should fix | Cards could name the wrong neighbourhood | 10,343 of 43,731 segments, including 12 of the 333 over the guideline | One neighbourhood stored per segment |
| Should fix | Driver shares did not say they cover Toronto homes only | In the simulation, about 40% of cars on a typical stretch of Steeles Ave W come from Toronto homes | Stated above the percentages |
| Should fix | The city changes its count file often | Two downloads about 50 minutes apart differed in 126 of 14,461 rows. The headline did not change | Download date shown on the page and in the README |
| Should fix | Typing a house number found nothing, and a damaged link left the map blank | Reproduced in the browser | Both handled |
| Should fix | The README pointed to a missing screenshot, and was unclear about one-direction counts | The city's raw 15-minute files do name the direction; the summary file does not | Screenshot added, wording corrected |
| Should fix | Keyboard users lost focus and could not reach other stretches of a street | Reproduced in the browser | Focus moves to the card, with previous and next buttons |

## Still open

- **Nice to have:** the city lists D'Arcy St (5,137 a day, 2024) and Parkdale Rd (3,631, 2022) as one-way, but those counts split almost evenly between two directions. The street layout may have changed since. D'Arcy St is in the report's top 10.
- **Nice to have:** "84 streets" means 84 street names. Euclid Ave is two separate streets, so there are 85.
- **Nice to have:** the 458 segments marked "check first" are on 216 street names, and 33 are shorter than 20 m.
- **Nice to have:** the second test size was announced as 1,123 picks and run as 1,114, because the neighbour list was corrected in between. The verdict is a draw at both sizes tested. The comment in `overload.py` should say so.
- **Nice to have:** a very long search text runs off the side of the panel. Two comments still mention "two lists".

## Checked and sound

- **Headline numbers.** Rebuilt from the raw city file: 1,453 counted, 108 over, 84 names since 2022, and 2,960 / 242 / 165 since 2015. Burbank Dr is 6,865 in 2024.
- **Top 10.** It matches the raw file under its stated rules: one entry per street name, leaving out one-day counts and small pieces of streets that are mostly main roads. Without those rules, Dufferin St (13,794) and Old Weston Rd (7,224) would rank above Burbank Dr.
- **Both directions.** The guideline is for both directions together. Of the 108 segments over it, 107 are in the city's raw files, and every one on a two-way street was counted both ways.
- **Reclassified streets.** Of the changes in the city's 2026 report, the road file already has the Local to Collector ones (Mainshep Rd, Brockley Dr). One piece of Fort York Blvd, recommended as Minor Arterial, is still Collector in our data. We did not check whether Council adopted the report.
- **Street cards.** All 333 over-the-guideline cards match the raw file on name, volume, year and class. In a sample of 25, the cross-streets were consistent with the city's location names, though some cards name only one end.
- **Model testing.** We found no count leaking into its own prediction. Chances also held when test streets were matched on length: 58% said, 60% happened. For counts since 2022, 59% said and 56% happened, on 63 segments. The city chose which streets to count, so results on uncounted streets may be lower.
- **Audience mix.** Three roads recomputed from the census workbook gave the same index.
- **Page data.** Statuses, chances and audience spots match the pipeline's outputs. HTML typed into the search is shown as text. No sideways scrolling at 360 px. Text colours checked have a contrast of at least 6.7 to 1.
- **Clean start.** A fresh environment installed, downloaded, prepared and passed: 30 tests passed, 7 skipped because they need the full pipeline.
- **Safety.** No keys, private links or home-folder paths found in tracked files or git history. The Open Government Licence line is on the page and in the README.

## Not checked

The full pipeline from a clean start, a real phone, a screen reader, and whether the simulation matches real trips.
