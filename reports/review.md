# Independent review, 24 December 2026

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
