# Learn this project from zero

Follow the data: roads → routes → trips → audience → model → ranges and chances → tests. The small examples use made-up round numbers. Real results are marked **Real** and come from `reports/`.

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
**Why.** We have no real trip data, so we need a reasonable rule.
**Example.** A neighbourhood has 100 drivers. 20 work outside the city. The other 80 choose between A (1,000 jobs, 10 min) and B (2,000 jobs, 20 min). Weights: A = 1000 × 0.449 = 449, B = 2000 × 0.202 = 404. So 42 go to A and 38 to B.
**Real.** 573,723 one-way car trips a day, average 17.6 minutes without traffic. The 0.08, the 20% and the 35% inbound share are assumptions, not data.
**Look at.** `gravity_trips` in `src/notbuilt/simulate.py`.
**How good is it?** **Real:** rank agreement with counts is 0.76 across all roads (1 is perfect), but only 0.21 among local streets. Much of the 0.76 is simply that big roads are busy.
**Interview.** *Did you validate it?* "Yes, against real counts. It orders road types well and streets of one type poorly, so it is one input, not the answer."

## 4. The audience index

**What.** For each road, mix the group shares of the neighbourhoods its simulated drivers come from. Divide by the city share. 100 is average. Only drivers who live in Toronto are in the mix; cars from outside the city are left out.
**Why.** An advertiser wants to know if a group is more common on one road than usual.
**Example.** A road gets 250 cars from each of four neighbourhoods where trades workers are 20%, 16%, 12% and 8%. Mix = 14%. If the city share is 12%, the index is 117.
**Trust rule.** A road needs at least 500 simulated trips and about 3 neighbourhoods' worth of mix. "Effective number" = (total)² ÷ (sum of squares). Here it is 4.
**Ranking.** "Most of them" = real counted volume × estimated share. It often looks like a list of the busiest roads, and the page says so.
**Look at.** `audience_index` in `src/notbuilt/audience.py`.
**Interview.** *Do you know who is in the cars?* "No. It assumes people from one neighbourhood travel alike. It is an estimate about areas, never about people."

## 5. Boosted decision trees

**What.** A decision tree asks yes/no questions and gives a number. Boosting builds many small trees, each correcting the error left by the ones before.
**Why.** It handles mixed inputs (road type, location, nearby counts) without much preparation.
**Example.** Three streets carry 100, 200 and 600. Start by guessing 300 for all. Errors: −200, −100, +300. A tree asks "touches a main road?" The first two say no (average error −150), the third yes (+300). Add half of that: guesses become 225, 225, 450. Repeat.
**In our code.** 200 trees, at most 16 leaves each, each adding 5% of its correction. The model predicts the logarithm of volume, so "twice too high" and "twice too low" count the same.
**Two uses.** `model.py` estimates volume from road facts. `overload.py` adds what nearby counts say (`add_nearby`), and that one drives the page.
**Look at.** `fit` in `src/notbuilt/model.py`, `predict_chance` in `src/notbuilt/overload.py`.
**Interview.** *Why not a neural network?* "It is a small table of about 14,000 counted roads. Boosted trees are a strong, simple choice for that."

## 6. Why random test splits flatter a model

**What.** To test a model, hide some counts and see how well it guesses them.
**Why it can cheat.** Two blocks of one street carry nearly the same cars.
**Example.** Block 1 of Oak St has 900 a day, block 2 has 920. If block 1 is in training and block 2 in the test, the model can copy the neighbour and look brilliant on a street nobody has ever counted.
**Fix for "a new area".** `make_folds` hides whole 3 km squares and removes every street name in them from training.
**But.** In real use, many uncounted blocks do have a counted neighbour. So `overload.py` also tests with single segments hidden, ignores counts within 40 m (maybe the other side of the same road), and weights the test streets so their distance to a count looks like the uncounted streets'.
**Real.** Volume model, hidden squares: middle error 37%, against 40% for guessing the typical count of the road type. Chance model, hidden squares: 24 of its top 100 were over, against 14 for a long-street rule and about 7 at random.
**Look at.** `make_folds` in `model.py`, `match_weights` in `overload.py`.
**Interview.** *What is leakage?* "The test answer sneaking into training. Here it sneaks in through neighbouring blocks."

## 7. Conformal ranges

**What.** Turn past errors on unseen roads into a range around a new estimate.
**Why.** One number hides how unsure we are.
**Example.** Nine past misses, as "times too high or low": 1.1, 1.2, 1.3, 1.4, 1.5, 1.7, 1.9, 2.2, 3.0. For 80% coverage take number ⌈(9+1) × 0.8⌉ = 8, which is 2.2. An estimate of 1,000 gets the range 455 to 2,200.
**Real.** Target 80%, actual 82.6%. Local streets need a factor of 2.61, which is wide.
**Look at.** `range_factors` in `src/notbuilt/model.py`. The page does not show these ranges.
**Interview.** *What does conformal guarantee?* "About 80% coverage on average, if new roads are like the ones tested. Uncounted roads may not be."

## 8. Chances and calibration

**What.** Chance over = share of past misses big enough to push this estimate over the guideline.
**Example.** Estimate 1,250, guideline 2,500. It would need to be more than double. If 1 in 10 past streets carried more than double their estimate, the chance is 10%.
**Calibration** asks: when the model says 60%, is it about 60%?
**Real.** Above 50%, it said 60% and 61% happened (120 test streets). Between 20% and 30%, it said 24% and 24% happened. **But** it depends on distance: more than 500 m from a count on the same street, high chances said 31% and only 20% happened. Some uncounted streets therefore get no number.
**Look at.** `chance_over` and `said_and_happened` in `src/notbuilt/overload.py`.
**Interview.** *Can a model rank well and be badly calibrated?* "Yes. Ranking is about order. Calibration is about whether the numbers are true."

## 9. Hit rate

**What.** Of the streets a plan picks, the share that really are over.
**Why.** The city can only count so many streets, so the top of the list is what matters.
**Example.** You pick 4 streets and 2 are over: hit rate 50%.
**Real.** At 458 picks (as many Local and Collector stretches as were last counted in 2025): model 56%, neighbour rule 53%, random 7%. At 1,114 picks: 43% and 42%. These are test results on counted streets, not a promise about uncounted ones.
**Look at.** `hit_rate` in `src/notbuilt/overload.py`.
**Interview.** *Why not accuracy?* "Only about 7% are over, so saying 'never over' is right about 93% of the time and useless."

## 10. Why a draw is a real result

**What.** The model led the rule by about 3 points. Redrawing the test 500 times, by street name, the 95% range of that lead ran from −4.5 to +9.5 points. It includes zero.
**Why it matters.** The rule for winning was written down before looking: the range had to stay above zero. It did not.
**Example.** Two coins' worth of luck: 56 heads and 53 heads out of 100 do not show one coin is better.
**So why use the model at all?** It gives a chance for uncounted local and collector streets, including those with no counted neighbour (though some are too uncertain to quote), and near counts those chances match what happened. It does not find more over streets.
**Look at.** `compare` in `src/notbuilt/overload.py`.
**Interview.** *So the AI was a waste?* "For ranking, a simple rule does as well. We learned that because we tested against it."

## Explain it in 60 seconds

"Every Uber I took to the airport used the same roads, and I wondered what traffic does to quieter streets. Toronto has a guideline: a local street should carry under 2,500 vehicles a day. I directed a team of AI agents to compare that with the city's own counts. Of 1,453 local street stretches counted since 2022, 108 were over. Most road stretches have no usable count, so we built a model to suggest which to count next. We tested it against a rule with no AI, check next to streets already over, and it was a draw: 56% against 53%. We also simulated commutes to estimate who drives the main roads, which is only an estimate. The whole thing is a web page where you can type your street."

## 10 hard questions

1. **Did you write the code?** No. I directed AI agents (Claude Code) that wrote it. I am learning every part, and this file is how.
2. **Did navigation apps cause this?** The project cannot say. In simulation, traffic is concentrated with fastest routes (67% on the busiest 5% of road length) and also with varied routes (63%).
3. **Are these streets unsafe or illegal?** Neither is claimed. It is a planning guideline.
4. **Is 1 in 13 true of all Toronto local streets?** No. Only of stretches counted since 2022, and the city chose them.
5. **Are all "local" streets residential?** No. Some serve shops, hospitals or industry.
6. **How good is a count?** Varies. Often a few days, sometimes one direction only.
7. **Why trust the chances?** Near a counted block they matched what happened in tests. Far from one they are weaker, and some get no number.
8. **Does the simulation match reality?** Only roughly. Weak among streets of the same type (0.21 for local).
9. **Is the advertiser view tracking people?** No. It uses census shares of neighbourhoods and simulated trips.
10. **What would you do next?** Count the suggested streets and see how many are really over. That is the test that matters.
