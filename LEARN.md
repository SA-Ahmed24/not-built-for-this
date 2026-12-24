# Learn this project from zero

Follow the data: roads → routes → trips → audience → intersection counts → model → ranges and chances → tests. The small examples use made-up round numbers. Real results are marked **Real** and come from `reports/`.

## 1. The road network as a graph

**What.** Each intersection is a *node*. Each direction you may drive along a road is an *edge* with a time in minutes.
**Why.** A computer cannot find routes on a picture. It can on a graph.
**Example.** A 440 m local street at an assumed 22 km/h takes 440 ÷ (22 ÷ 3.6) = 72 seconds, or 1.2 minutes. Two-way gives two edges, one-way gives one.
**Trap we hit.** The city file puts a node where lines cross, even on a bridge. Simulated cars jumped from Yonge Street onto the Gardiner. `split_overpasses` disconnects them.
**Look at.** `directed_edges` and `split_overpasses` in `src/notbuilt/network.py`.
**Interview.** *Why is the graph directed?* "One-way streets. A route from A to B may not work from B to A."

## 2. Shortest paths

**What.** Dijkstra's algorithm finds the fastest route from one start to every node.
**Why.** We need a route for each simulated trip.
**Example.** A→B is 2 min, B→C is 2 min, A→C direct is 5 min. The fastest way to C is through B: 4 min.
**Trick.** All routes from one start form a tree. Instead of walking each trip separately, start at the farthest node and pass its cars back towards the start.
**Look at.** `load_trees` and `load_one_way` in `src/notbuilt/simulate.py` (the path finding is SciPy's `dijkstra`).
**Second version.** `one_varied_round` nudges each road's time at random, so drivers do not all pick the same route.
**Interview.** *Why Dijkstra and not A\*?* "A* aims at one destination. Dijkstra gives all destinations from one start in one run, which is what we need."

## 3. The gravity model: who drives where

**What.** A place with more jobs pulls more trips. A farther place pulls fewer. The pull is `jobs × e^(−0.08 × minutes)`.
**Why.** No file says where each driver goes, so we need a reasonable rule, then check it.
**Example.** A neighbourhood has 100 drivers and, by its census figure, 20 work outside the city. The other 80 choose between A (1,000 jobs, 10 min) and B (2,000 jobs, 20 min). With decay 0.16: A = 1000 × 0.202 = 202, B = 2000 × 0.041 = 82. So 57 go to A and 23 to B.
**Real.** 573,723 one-way car trips a day, average 15 minutes without traffic. The decay is 0.16 in the city and 0.08 for trips that cross its edge. The 35% inbound share is an assumption.
**Check.** By destination ward, overlap with real weekday morning ride-hail trips went from 56% to 74%, on wards that did not set the trip distance, though we had seen their scores (`reports/trips.json`).
**Look at.** `gravity_trips` in `src/notbuilt/simulate.py`, `overlap` in `src/notbuilt/validate_trips.py`.
**Also.** Rank agreement with street counts is 0.76 across all roads (1 is perfect), but only 0.21 among local streets.
**Interview.** *Did you validate it?* "Against real rides by ward, and against counts. It is weak among local streets, so it is one input, not the answer."

## 4. The audience index

**What.** For each road, mix the group shares of the neighbourhoods its simulated drivers come from. Divide by the city share. 100 is average. Only drivers who live in Toronto are in the mix; cars from outside the city are left out.
**Why.** An advertiser wants to know if a group is more common on one road than usual.
**Example.** A road gets 250 cars from each of four neighbourhoods where trades workers are 20%, 16%, 12% and 8%. Mix = 14%. If the city share is 12%, the index is 117.
**Trust rule.** A road needs at least 500 simulated trips and about 3 neighbourhoods' worth of mix. "Effective number" = (total)² ÷ (sum of squares). Here it is 4.
**Above or below.** The page only calls a road above or below average where the call is the same in every rerun, including one where trips follow real ride flows.
**Real.** 94% to 98% of main road calls survive that ride swap, and 84% to 89% survive every version. This is agreement between our versions, not accuracy.
**Ranking.** "Most of them" = real counted volume × estimated share. It often looks like a list of the busiest roads, and the page says so.
**Look at.** `audience_index` and `check_calls` in `src/notbuilt/audience.py`.
**Interview.** *Do you know who is in the cars?* "No. It assumes people from one neighbourhood travel alike. It is an estimate about areas, never about people."

## 5. Intersection counts

**What.** At a corner the city writes down each car by the side it came from and how it turned. A street's traffic there is cars entering by its side plus cars leaving by it.
**Why.** Many streets never had a counter laid across them, but their corner was counted.
**Example.** Look at the east side. A driver from the north is heading south, so their **left** turn leaves by the **east**. Leaving east: 30 left turns from the north, 20 right turns from the south, 200 straight from the west = 250. Entering from the east: 250. Total 500 cars in an 8 hour count. If a full day were 1.6 times that (a made-up factor), the estimate is 800.
**Care.** It is "an estimate from the city's intersection count", never a street count.
**A mistake worth remembering.** Our matching of streets to sides went wrong where roads meet diagonally. Faircroft Blvd, a local street, showed about 37,600 vehicles a day: that was Kingston Rd. The code ran, the tests passed, and the scores looked fine. An independent check that rebuilt the matching found it (see `board/`). Now any intersection with an unclear side is dropped.
**Look at.** `streets_by_side`, `LEAVES_BY`, `cars_by_side` and `daily_factors` in `src/notbuilt/intersections.py`.
**Interview.** *Why scale it?* "The count covers 8 or 14 hours. We learn the factor from streets that have both kinds of count, without the locked ones."

## 6. Boosted decision trees

**What.** A decision tree asks yes/no questions and gives a number. Boosting builds many small trees, each correcting the error left by the ones before.
**Why.** It handles mixed inputs (road type, location, counts) without much preparation.
**Example.** Three streets carry 100, 200 and 600. Start by guessing 300 for all. Errors: −200, −100, +300. A tree asks "touches a main road?" The first two say no (average error −150), the third yes (+300). Add half of that: guesses become 225, 225, 450. Repeat.
**In our code.** Two sets of 200 trees, at most 16 leaves each, each adding 5% of its correction: one aims at the average and one at the middle value. Their answers are averaged. They predict the logarithm of volume, so "twice too high" and "twice too low" count the same.
**Inputs.** Road facts, simulated flows, nearby street counts and intersection counts. A road's own street count is hidden while it is tested.
**One last step.** When a street's intersection was counted and no street count on the same street is within 500 m, the estimate moves 30% of the way to that count (on logs). Example: trees say 1,000, the intersection says 2,000, the result is 1,000 × 2^0.3 ≈ 1,231. The 30% was picked after seeing results.
**Real.** Version 2 (before that step), on 3,492 locked roads: middle error 25%, 86% within a factor of 2. The current model has no locked score. On the streets used to build the method, it does about the same as version 2 did there.
**Look at.** `fit`, `add_evidence`, `blend` and `estimate` in `src/notbuilt/model.py`.
**Interview.** *Why not a neural network?* "It is a small table of about 14,000 counted roads. Boosted trees are a strong, simple choice. A bigger model did not move the hit rate on our tuning streets."

## 7. Why random test splits flatter a model

**What.** To test a model, hide some counts and see how well it guesses them.
**Why it can cheat.** Two blocks of one street carry nearly the same cars.
**Example.** Block 1 of Oak St has 900 a day, block 2 has 920. If block 1 is in training and block 2 in the test, the model can copy the neighbour and look brilliant on a street nobody has ever counted.
**Fix for "a new area".** `area_folds` hides whole 3 km squares and removes every street name in them from training. Intersection counts stay visible, because in real use we have them there.
**But.** Many real uncounted blocks do have a counted neighbour. So we also test with single roads hidden, ignore counts within 40 m (maybe the other side of the same road), and weight the test streets to look like the uncounted ones.
**Real (streets used to build the method).** With every street count hidden in whole squares, the current model found 67 over streets in its top 100, 23 without intersection counts, about 7 at random. Just reading the intersection counts, with no AI, found 71. That could be luck. This test is much harsher than real use: only 2 of 3,579 uncounted streets with an intersection count have no street count within 500 m.
**Look at.** `area_folds` and `TWIN_M` in `model.py`, `match_weights` in `exam.py`.
**Interview.** *What is leakage?* "The test answer sneaking into training. Here it can sneak in through neighbouring blocks."

## 8. A locked test, and why tuning scores flatter

**What.** A quarter of counted roads, drawn at random once, is set aside. Nothing is learned, chosen or tuned on it. When the method is final it is scored.
**Why.** Every time you pick the better of two recipes on the same streets, some of what you pick is luck.
**Example.** Five recipes are really all 60% good. On your tuning streets they happen to score 55, 58, 61, 64 and 70. You keep the 70. On new streets it goes back to about 60.
**Real.** On the locked quarter, version 2 scored 62% at 458 picks (`reports/locked_test.json`). That result is frozen: nothing scores those streets again. The current model has no locked score. On the streets used to build it, it scores 65% (`trial_folds` in `reports/overload.json`); do not set that beside the 62 as if they were the same kind of test.
**Twice, not once.** After the diagonal-intersection bug, version 2 was scored a second time: 60% first, 62% second. Both are in `openings` in `locked_test.json`. The reason was a data bug, not tuning.
**Keep them locked.** The streets are listed by id in `locked_streets.txt`. Drawing by row number would have unlocked some after a new download.
**Look at.** `locked_quarter` in `src/notbuilt/exam.py`.
**Interview.** *Why not tune a bit more now?* "Then the locked streets would become tuning streets and the 62 would stop being honest."

## 9. Conformal ranges

**What.** Turn past errors on unseen roads into a range around a new estimate.
**Why.** One number hides how unsure we are.
**Example.** Nine past misses, as "times too high or low": 1.1, 1.2, 1.3, 1.4, 1.5, 1.7, 1.9, 2.2, 3.0. For 80% coverage take number ⌈(9+1) × 0.8⌉ = 8, which is 2.2. An estimate of 1,000 gets the range 455 to 2,200.
**Real.** Target 80%, actual 80.0%, measured on hidden streets with ranges learned on the other folds (`reports/model.json`). These are streets used to build the method.
**Look at.** `range_factors` in `src/notbuilt/model.py`. The page does not show these ranges.
**Interview.** *What does conformal guarantee?* "About 80% coverage on average, if new roads are like the ones tested. Uncounted roads may not be."

## 10. Chances and calibration

**What.** Chance over = share of past misses big enough to push this estimate over the guideline. Misses come from streets of the same class with the same kind of evidence.
**Example.** Estimate 1,250, guideline 2,500. It would need to be more than double. If 1 in 10 past streets carried more than double their estimate, the chance is 10%.
**Calibration** asks: when the model says 40%, is it about 40%?
**Real (current model, streets used to build the method).** Between 35% and 50% it said 41% and 43% happened (191 streets). Between 50% and 65% it said 58% and 49% happened (86 streets): still too sure. Above 65% it said 75% and 79% happened (91 streets).
**Look at.** `chance_over` and `chances` in `overload.py`, `said_and_happened` in `exam.py`.
**Interview.** *Can a model rank well and be badly calibrated?* "Yes. Ranking is about order. Calibration is about whether the numbers are true."

## 11. Hit rate

**What.** Of the streets a plan picks, the share that really are over.
**Why.** The city can only count so many streets, so the top of the list is what matters.
**Example.** You pick 4 streets and 2 are over: hit rate 50%.
**Real (version 2, locked).** At the share of streets that matches 458 picks (as many as were last counted in 2025): model 62%, without intersection counts 58%, intersection-then-neighbour rule 52%, neighbour rule 49%, random 6%.
**Look at.** `hit_rate` in `src/notbuilt/exam.py`.
**Interview.** *Why not accuracy?* "Few streets are over. Calling every street 'within' is right about 94% of the time and finds nothing."

## 12. A noise ceiling

**What.** The best score the data itself allows.
**Why.** Traffic changes and counts are short. If the city disagrees with itself, no model can agree with it every time.
**Example.** 100 streets are found over. Counted again, 77 are still over. A perfect list, marked by the second count, would score 77, not 100.
**Real.** Local streets recounted within six months: 93% of pairs agree within a factor of 2, and a street found over is over again 77% of the time (53 such cases).
**Look at.** `recount_agreement` in `src/notbuilt/exam.py`.
**Interview.** *So could you reach 90%?* "Not honestly for this list, when the city's own recount repeats only 77% of the time."

## 13. Two judges that disagree

**What.** To set how fast trips fade with distance, we asked two sources.
**Why it matters.** Picking the source that gives the prettier score is a way to fool yourself.
**Example.** One friend says a trip takes 20 minutes, another says 10. If neither measured what you need, taking the middle and saying so is better than quoting the one you like.
**Real.** Census commute times point to a decay of about 0.08. Real ride trips point to 0.24, but rides are short hops, not commutes. We took the middle, 0.16. The cost: our in-city trips now average 20 minutes, while census drivers report about 26.
**Look at.** `DECAY_PER_MINUTE` in `simulate.py`, `census_driver_minutes` in `validate_trips.py`.
**Interview.** *Is 74% accuracy?* "No. It is overlap with one kind of trip. Nobody has true data on who drives each road."

## 14. Why a draw is a real result

**What.** In the locked test, version 2 led the neighbour rule by 13 points at 458 picks. Redrawing the test 500 times, by street name, the 95% range of that lead ran from −2 to +26 points. It includes zero.
**Why it matters.** The rule for winning was written down before looking: the range had to stay above zero. It did not.
**Example.** With only a few dozen picks, one or two lucky streets move the score by several points.
**So why use the model at all?** It gives a chance for uncounted local and collector streets (some are too uncertain to quote), and its daily estimates are better than without intersection counts. It has not been shown to find more over streets than simple rules.
**Look at.** `compare` in `src/notbuilt/exam.py`.
**Interview.** *So the AI was a waste?* "For ranking, we cannot show it beats a simple rule. We know that because we tested against one."

## 15. Write the rule first, then let someone break it

**What.** Before testing a change, write down what would count as a win. Then ask someone else to attack the result. If a simpler version passes too, keep that one.
**Why.** After seeing numbers, it is easy to move the goalposts.
**Example.** Rule: "find more over streets, and the whole 95% range of the gain must be above zero." A gain of +7 with range +3 to +11 passes. A gain of +7 with range −2 to +16 does not.
**Real.** The 30% step was first a weight learned from data, with the rule posted before the test. A reviewer (an AI agent) tried to break it, could not, and suggested a fixed 0.3. Over 10 splits the top 100 of the harsh test went from 61.8 to 68.5, against 71.0 for the no-AI rule (`reports/blend_test.json`). Hit rates on single hidden streets barely changed. The 0.3 was picked after seeing results, and these are not locked streets.
**Saying no to a win.** We also tried the 30% step on every quiet street with its own intersection count. The middle error there fell by about 1 point, on streets used to build the method, but high chances drifted up, so we left it out.
**A test can be harsher than real life.** Emptying whole 3 km squares is good for showing weaknesses, but almost no real street is that cut off.
**Look at.** `blend` in `model.py`, `src/notbuilt/blend_test.py`.
**Interview.** *So is the new model better?* "Better in the harsh test on streets we built with. It has no locked score, so I don't claim more."

## Explain it in 60 seconds

"Every Uber I took to the airport used the same roads, and I wondered what traffic does to quieter streets. Toronto has a guideline: a local street should carry under 2,500 vehicles a day. I directed a team of AI agents to compare that with the city's own counts. Of 1,453 local street stretches counted since 2022, 108 were over. For streets not counted, a model suggests which to count next. On streets we had locked away, our earlier model was right 62% of the time, a draw with simple rules. In a harsher test, simply reading the city's intersection counts still edged our current model. Its daily estimates did get better with those counts. We also estimate who drives the main roads, checked against real ride trips, but nobody can measure that. It is all a web page where you can type your street."

## 10 hard questions

1. **Did you write the code?** No. I directed AI agents (Claude Code) that wrote it. I am learning every part, and this file is how.
2. **Did you look at the locked test twice?** Yes, for version 2. A data bug gave some side streets the main road's traffic. We fixed it and scored again: 60% became 62%. That is not proof of a better model.
3. **Does the model beat a simple rule?** Not shown. In the locked test, version 2 got 62% against 49% and 52%, and both ranges include zero. In the harsh test the current model found 67 of 100 and reading the intersection count found 71, which could be luck.
4. **Can it reach 90%?** Not honestly for the hit list. The city's recounts repeat an over finding 77% of the time.
5. **Did navigation apps cause this?** The project cannot say. In simulation the busiest 5% of road length carries 64% of driving with fastest routes and 61% with varied routes.
6. **Are these streets unsafe or illegal?** Neither is claimed. It is a planning guideline.
7. **Is 1 in 13 true of all Toronto local streets?** No. Only of stretches counted since 2022, and the city chose them.
8. **Is an intersection figure a count of the street?** No. It is an estimate from a count at the corner.
9. **Is "who drives here" accurate?** Unknown. It overlaps real ride trips by 74% (37% for a guess that ignores distance) and uses neighbourhood shares. It never tracks anyone.
10. **What would you do next?** Count the suggested streets and see how many are really over. That is the test that matters.
