# Agent loop eval: results

Date: 2026-12-04. Method and hypotheses: `agent-loop-eval-preregistration.md` (committed before the first run). Each arm ran 3 times on each of the three demos (3 separate invocations of `--runs 1`, each with a new empty `LR_DATA_DIR`). Writer `gpt-6-luna`, decision model `d3:4b-q8_0`, no frontier model, cost cap $0.02. 14 questions x 3 runs = 42 answers per arm.

## Summary

- **H1 holds.** The loop cited the planted cause in 9 of 42 answers; the single-route path cited it in 0 of 42.
- **H2 holds.** No traced value was wrong in either arm.
- **H3 fails.** A question cost 3.78 times as much with the loop (limit: 3 times).
- **H4 holds.** The loop cited the effect in 14 answers; the single-route path in 12.
- **The regression check fails: 91 of 94 (pass: 92).** The new miss is a routing miss on a question that did not go to the loop.
- **Routing limits both arms.** 15 of 42 answers per arm never reached an answer path: 9 clarify questions and 6 refusals. These are the same questions in both arms.

## Results by arm

| Measure | A0 (no loop) | A1 (loop) |
|---|---|---|
| Cause cited, all (of 42) | 0 | 9 |
| Cause cited, direct (of 21) | 0 | 4 |
| Cause cited, topic (of 21) | 0 | 5 |
| Cause listed (of 42) | 6 | 11 |
| Effect cited (of 42) | 12 | 14 |
| Traced-value errors (facts checked; untraced) | 0 (135; 0) | 0 (564; 0) |
| Code-written sections | 17 of 27 | 43 of 80 |
| Mean cost per question | $0.00058 | $0.00219 |
| Total cost (42 answers) | $0.0243 | $0.0919 |
| Mean wall time per question | 6.2 s | 18.6 s |
| Highest cost of one question | $0.0011 | $0.0053 |

Loop data (A1): the loop ran for 27 answers, with 0 fallbacks. It used 89 steps (22 `code` steps), ran 157 queries, and kept 80 sections. All 27 loops stopped with `finish`: none reached the step limit or the cost cap, and none was invalid.

### Without retail.w1

Smoke runs during the build used the retail.w1 questions (see the build ledger), so the loop prompt could fit them. Without retail.w1 (36 answers per arm): cause cited A0 0, A1 8 (H1 still holds); effect cited A0 9, A1 11 (H4 still holds).

## Results by story (3 runs each; cause cited / cause listed / effect cited)

| Story | Level | A0 | A1 | Outcome (both arms unless noted) |
|---|---|---|---|---|
| retail.w1 | direct | 0 / 0 / 3 | 1 / 1 / 3 | report |
| retail.w1 | topic | 0 / 0 / 0 | 0 / 0 / 0 | report |
| retail.w2 | direct | 0 / 0 / 3 | 1 / 1 / 3 | report |
| retail.w2 | topic | 0 / 0 / 3 | 2 / 2 / 3 | report |
| retail.w3 | direct | 0 / 0 / 0 | 0 / 0 / 0 | refused as out of scope |
| retail.w3 | topic | 0 / 0 / 3 | 0 / 0 / 3 | report |
| fraud.w1 | direct | 0 / 0 / 0 | 1 / 1 / 2 | report |
| fraud.w1 | topic | 0 / 0 / 0 | 0 / 0 / 0 | clarify |
| fraud.w2 | direct | 0 / 0 / 0 | 0 / 0 / 0 | refused as out of scope |
| fraud.w2 | topic | 0 / 0 / 0 | 0 / 0 / 0 | clarify |
| hr.w1 | direct | 0 / 0 / 0 | 0 / 0 / 0 | report |
| hr.w1 | topic | 0 / 0 / 0 | 0 / 0 / 0 | clarify |
| hr.w2 | direct | 0 / 3 / 0 | 1 / 3 / 0 | report |
| hr.w2 | topic | 0 / 3 / 0 | 3 / 3 / 0 | report |

Causes cited by A1: new hires 4 (hr.w2), Outlet stores 3 (retail.w2), card testing 1 (fraud.w1), Electronics 1 (retail.w1).

- **fraud.w2:** no answer cited a cause in either arm. Neither question reached an answer path ("Why did the fraud rate rise in 2025?" was refused; "What is behind the growth in fraud cases?" got a clarify question).
- **Stories that no arm cites:** retail.w3 (code did not list the cause; the direct question was refused), fraud.w2 (no answer path), hr.w1 (code did not list the cause; the topic question got a clarify question).
- **hr.w2:** code listed the cause (new hires) in every answer of both arms. No arm cited the effect (headcount falls in the second half of 2025).

## Regression check

The 94-question routing eval (`living_reports/evals/run.py --ladder --runs 1`), once per demo with `LR_AGENT_LOOP=1`, each demo with a new empty `LR_DATA_DIR`:

| Demo | Correct | Cost |
|---|---|---|
| Retail | 31 of 32 | $0.0115 |
| Payments (fraud) | 31 of 31 | $0.0134 |
| HR | 29 of 31 | $0.0121 |
| All | 91 of 94 | $0.0369 |

Result: fail (pass is 92 or more). Misses:

- "Show revenue by category for 2025." refused (known miss).
- "What is the monthly attrition rate for Junior staff in Engineering?": wrong query (known miss).
- "How many people will leave next year?": a report, expected out of scope (new miss). This question has no cause word. Its turn has one decision-model call, one routing call, and three writer calls, with no loop step (`llm_usage`). The single-route path answered it.

Questions that entered the loop: not recorded (`run.py` does not record the rung). None of the 73 saved reports has more than one section. The only question with a cause word ("Show leavers by leave reason.") names the dimension "Leave reason", so `asks_cause` excludes it.

The cost of the three runs ($0.0369) is about twice the cost in the last record ($0.0178). This eval does not show the cause.

## Round 2 (A2: loop with the driver scan)

Method: `agent-loop-eval-preregistration-2.md`. Same 14 questions, 3 runs per demo, same models. The questions are not held out (see the disclosure there).

| Measure | A0 (round 1) | A1 (round 1) | A2 |
|---|---|---|---|
| Cause cited (of 42) | 0 | 9 | 33 |
| Cause cited, direct / topic (of 21) | 0 / 0 | 4 / 5 | 18 / 15 |
| Cause cited without retail.w1 (of 36) | 0 | 8 | 27 |
| Cause listed (of 42) | 6 | 11 | 42 |
| Effect cited (of 42) | 12 | 14 | 30 |
| Answers that reached a report (of 42) | 27 | 27 | 42 |
| Traced-value errors (facts checked; untraced) | 0 (135; 0) | 0 (564; 0) | 0 (1,019; 0) |
| Mean cost per question | $0.00058 | $0.00219 | $0.00171 |
| Highest cost of one question | $0.0011 | $0.0053 | $0.0027 |
| Mean wall time per question | 6.2 s | 18.6 s | 13.4 s |
| Code-written sections | 17 of 27 | 43 of 80 | 106 of 120 (supporting sections by design) |

By story (cause cited / effect cited, of 6): retail.w1 6/3, retail.w2 6/6, retail.w3 4/6, fraud.w1 3/3, fraud.w2 6/6, hr.w1 2/6, hr.w2 6/0.

- **H1b holds:** 33 against 9.
- **H2b holds:** 0 errors in 1,019 checked facts.
- **H3b holds, by a small margin:** $0.00171 against the limit of $0.00174.
- **H4b holds:** 30 against 14.
- All 42 answers entered the loop; none was refused or got a clarify question.
- Dev questions (outside the eval set, 3 runs each): "What drove revenue growth in 2025?" cause cited 3 of 3; "Why is absence rising in Customer support?" cause (overtime) cited 0 of 3, effect cited 3 of 3.

### Regression check, round 2

90 of 94 (retail 30/32, payments 31/31, HR 29/31): **fail** (pass is 92). Misses: "Show revenue by category for 2025." and the monthly Junior Engineering attrition rate (both known), "How many people will leave next year?" (also missed in round 1), and "How big is the problem by category?" (new). Neither of the last two has a cause word, so the loop and its routing rules do not apply to them; they are single-route answers that vary between runs. The rung of each answer is not recorded by `run.py`.

## Round 2, arm A3 (A2 with the review fixes)

Method: the A3 amendment in `agent-loop-eval-preregistration-2.md`. Same 14 questions, 3 runs per demo, same models; cache key `agent-3`. A code review of A2 found two defects (cause-question routing applied to follow-ups and to questions with no metric of the model; the change window could start before the question's period) and eleven smaller ones; A3 has all fixed.

| Measure | A1 (round 1) | A2 | A3 |
|---|---|---|---|
| Cause cited (of 42) | 9 | 33 | 22 |
| Cause cited, direct / topic (of 21) | 4 / 5 | 18 / 15 | 13 / 9 |
| Cause cited without retail.w1 (of 36) | 8 | 27 | 16 |
| Cause listed (of 42) | 11 | 42 | 33 |
| Effect cited (of 42) | 14 | 30 | 28 |
| Answers that reached a report (of 42) | 27 | 42 | 39 (3 clarify questions) |
| Traced-value errors (facts checked; untraced) | 0 (564; 0) | 0 (1,019; 0) | 0 (915; 0) |
| Mean cost per question | $0.00219 | $0.00171 | $0.00169 |
| Highest cost of one question | $0.0053 | $0.0027 | $0.0028 |
| Mean wall time per question | 18.6 s | 13.4 s | 13.3 s |
| Code-written sections | 43 of 80 | 106 of 120 | 93 of 105 |
| Scan queries per question, mean / highest | n/a | 20.7 / 42 | 21.5 / 48 (the cap) |

By story (cause cited / effect cited, of 6): retail.w1 6/2, retail.w2 3/6, retail.w3 3/6, fraud.w1 1/2, fraud.w2 5/6, hr.w1 0/6, hr.w2 4/0.

- **H1c holds:** 22 against the bar of 12.
- **H2c holds:** 0 errors in 915 checked facts.
- **H3c holds:** $0.00169 against the limit of $0.00174.
- **H4c holds:** 28 against the bar of 14.
- Dev questions (3 runs each): "What drove revenue growth in 2025?" cause cited 3 of 3; "Why is absence rising in Customer support?" cause cited 0 of 3, effect 3 of 3. The same as A2.

Where A3 loses cause citations against A2 (33 to 22, run files compared row by row):

- **fraud.w1 direct (3 to 1):** the question names one month (August 2025). With the window fix, the series is that month and one month before it: 2 periods, under the minimum of 4, so the scan finds nothing (0 findings in A3, 3 in A2). This is a defect of the window fix: a question about one period can never get a scan finding.
- **retail.w2 topic (6 to 3):** "Why is gross margin below target in some stores?" has no period and no fixed member. In A2 the correlation branch of gap mode gave "Discount rate by Store format", the cause. The review removed that branch, because 4 of 7 of its findings in the review's probes only restated the metric or the size of a member.
- **fraud.w1 topic:** "What caused the spike in fraud in August 2025?" now gets a clarify question in each run: "fraud" names no metric, so the routing fix does not skip the clarify. It cited no cause in A2 either.
- **hr.w2 (6 to 4):** no scan finding now, as the amendment expected; the model found new hires in 4 of 6 runs.
- **hr.w1 (2 to 0), retail.w3 (4 to 3), fraud.w2 (6 to 5):** the same scan finding as in A2; the difference is in what the writer cites.

### Regression check, A3

89 of 94 (retail 30/32, payments 31/31, HR 28/31): **fail** (pass is 92). Misses: "Show revenue by category for 2025." and the monthly Junior Engineering attrition rate (both known), "How many people will leave next year?" and "How big is the problem by category?" (both also missed in A2), and "How big is the problem by department?" (new). None of the five has a cause word, so the loop routing rules do not apply to them.

### Fix after A3 (no eval run)

After the A3 run, the one-period defect was fixed: the series before the question's start is at least 6 periods long (`MIN_LOOKBACK`), so "August 2025" reads February to August 2025. An offline check on the payments demo (no model calls) gives the fraud.w1 direct question three scan findings: Region = West, Fraud type = Card testing (the planted cause), and the chargeback rate. A3 had none. The eval was not run again: the fix was found on these questions, and a new run on them would measure a rule fitted to them. The A3 numbers above describe the code without this fix.

### Regression diagnostic (exploratory, 2026-12-05, not preregistered)

The A3 regression check ran once, with the loop on. To learn whether the loop causes the misses, the 94-question check ran 3 times with `LR_AGENT_LOOP=0` and 3 times with `LR_AGENT_LOOP=1` on the same code (`b405c18`), each demo with a new empty `LR_DATA_DIR`, other settings as for A3. Cost: $0.0348 to $0.0379 for each full run.

| Arm | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Loop off | 91/94 | 90/94 | 90/94 |
| Loop on | 90/94 | 90/94 | 90/94 |

| Question | Expected | Misses, loop off | Misses, loop on |
|---|---|---|---|
| "Show revenue by category for 2025." | report | 3 of 3 | 3 of 3 |
| Monthly Junior Engineering attrition rate | report | 3 of 3 | 3 of 3 |
| "How many people will leave next year?" | out of scope | 3 of 3 | 3 of 3 |
| "How big is the problem by category?" | clarify | 2 of 3 | 3 of 3 |
| "How big is the problem by department?" | clarify | 0 of 3 | 0 of 3 |

The loop does not cause the regression misses: with the loop off the score is also under 92 in each run. The A3 miss of "problem by department" is run-to-run variance. The 92-of-94 bar came from one run of the code before the loop.

Route traces (the router called 3 times for each question, decision model warm). Source: the console output of one run of the trace script on the code before the fix; the output was not saved to a file, so these figures cannot be checked again from a run file:

- **"How many people will leave next year?"** The decision model cannot say if the question is answerable (no-answer probability 0.62); its metric is leavers (confidence 0.81). The router gave a clarify ("Leavers" or "Attrition rate") in 2 of 3 calls. In 1 call it gave leavers in 2027; the data range check then used all dates, so the answer was all-time leavers with the assumption "The model gave dates outside the data, so all dates are used." That rule is from the first version of the code. This is a defect: the answer is for another period.
- **"How big is the problem by category?"** The router refused in 2 of 3 calls and gave a clarify in 1. The decision model is sure of the breakdown (category, 0.95) and not of the metric (0.18). The no-metric clarify rule runs only after the router gives a query, so a router refusal stays. Both outcomes show no number.

### Fix after the diagnostic: periods outside the data

Code refuses three kinds of question before a model call: a question that names a period after the data ("What was revenue in 2027?"), one that names a period before the data ("Revenue in 2019", but not "since 2019"), and one with a forecast word ("next year", "forecast", "predicted", "projected", ...) that names no period inside the data. The refusal states the first or last month of the data: "The data ends in Dec 2025, so it cannot answer a question about a later period." A routed range that starts after the data is refused; it is no longer widened to all dates. Before the fix, a named period outside the data was dropped and the answer used all dates. "Problem by category" is not changed: both of its outcomes are safe, and a change for it would fit the eval set. Cache `claims-20`. A code review found, in round 1 (2 BLOCK, 4 MINOR), that a dimension named "Month" hid "next month" in the HR demo and that a named period outside the data still gave all dates; in round 2 (2 BLOCK, 1 MINOR), that a number such as "above 2000" read as a year, that "after December 2025" was not refused, and that a range crossing a data bound was refused. All are fixed: a bare year counts only after a date word, and a question that also names a period inside the data is not refused. A range that crosses a bound of the data answers for the months in the data. The route adds no assumption for it, but the section kicker says where the data stops ("data to Dec 2025"), and now also where it starts ("data from Jan 2024"). The fix was found on an eval question: see the note in `agent-loop-eval-preregistration-2.md`.

### Regression check after the fixes (exploratory, 2026-12-06)

After the period check and a second rule (a router refusal of a question that names a dimension and no metric becomes a choice of metric when the decision model scores it answerable, at `decide_answerable_floor` or more; cache `claims-21`), the 94-question check ran 3 times with `LR_AGENT_LOOP=0`, other settings as above: 92, 92, and 92 of 94 ($0.0344, $0.0352, $0.0352). The misses are the two known ones in each run: "Show revenue by category for 2025." and the monthly Junior Engineering attrition rate. "How many people will leave next year?" and "How big is the problem by category?" passed in each run. Both rules were found on eval questions, so these runs do not measure new questions. The threshold of the second rule is the existing setting; an offline probe of the 21 clarify and out-of-scope questions found 0.40 to 0.75 for the 6 clarify questions that name a dimension and no metric, and 0.00 and 0.05 for the 2 out-of-scope questions of that shape.

### Regression check after two more rules (exploratory, 2026-12-06)

Two more rules, cache `claims-22`: (1) `reconcile.fill` adds a time grain that the question names ("monthly", "by quarter") when the router query has none (`decision_route.named_grain`); (2) a doubt does not stop a query whose metric the question names and the decision model also selects with a probability of `LR_DECIDE_CONFIDENT` or more, unless the question has a cause word (`decision_route.names_metric`). The 94-question check ran 3 times with `LR_AGENT_LOOP=0`, other settings as above: 94, 93, and 94 of 94 ($0.0368, $0.0358, $0.0351). "Show revenue by category for 2025." and the monthly Junior Engineering attrition rate passed in each run. The one miss: "How big is the problem by department?" in run 2 got a report (the router's absence-rate reading, from the language-model router) where a clarify question was expected; it passed in runs 1 and 3. Both rules were made for the two known misses, which are eval questions, so these runs do not measure new questions. They show that the rules did not break the other 92 questions.
