# Agent loop eval: preregistration

Date: 2026-12-04. This file and the question files are fixed before the first run. A change after the first run is a new, dated file.

## Question

Does the agent loop find the cause of a change that the demo data plants? And does it find the cause more often than the single-query path?

The insight eval (`insight-eval-preregistration.md`) measures whether a report states a planted story. A "why" question needs more: the report must also state what caused the story. One certified query rarely shows a cause. The agent loop can run a query, read the result, and run the next query.

## Stories and questions

Seven planted stories have a cause that a second query can show. The cause comes from the generator code (`living_reports/demos/retail.py`, `fraud.py`, `hr.py`), so each question has a known answer.

| Story | Effect in the question | Planted cause | Generator |
|---|---|---|---|
| retail.w1 | Electronics gross margin falls in 2025 | Electronics discount share +10 points from 2025-07-01 | `retail.py:89` |
| retail.w2 | Outlet stores miss the 35% margin target | Outlet discount share +12 points | `retail.py:88` |
| retail.w3 | The return rate rises in Q4 2025 | North Apparel return probability 0.18 from 2025-10-01 | `retail.py:91` |
| fraud.w1 | The Digital goods fraud rate jumps in August 2025 | A card-testing burst: 400 small Online transactions, fraud probability 0.5 | `fraud.py:23,102` |
| fraud.w2 | The fraud rate rises in 2025 | Contactless fraud multiplier 1.5 to 4.0 by quarter of 2025; also the August burst | `fraud.py:107-108` |
| hr.w1 | Engineering attrition rises in 2025 | Engineering Junior leave probability x3 from 2025-04-01 | `hr.py:69-70` |
| hr.w2 | Headcount falls in the second half of 2025 | Hire weight 0.3 from 2025-07-01 (a hiring freeze) | `hr.py:35` |

Fraud.w2 has two planted causes. Each one counts as the cause. The results record gives the cause that each answer cites.

Each story has two questions:

| Level | Meaning | Example (retail.w1) |
|---|---|---|
| direct | names the effect and its segment | "Why did Electronics gross margin fall in 2025?" |
| topic | names the metric only | "What drove the change in gross margin in 2025?" |

The files are `living_reports/evals/why_retail.yaml`, `why_fraud.yaml`, and `why_hr.yaml`: 7 stories and 14 questions. They use the story and question format of the insight eval.

### The premise of each question holds in the data

Measured on 2026-12-04 on data from each demo's `generate()` (a deterministic generator), with DuckDB:

| Story | Effect (measured) | Cause (measured) |
|---|---|---|
| retail.w1 | Electronics margin 28.2% in Q1-Q2 2025, 19.2% in Q3-Q4 | Electronics discount rate 10.8-10.9% in Q1-Q2, 20.7-20.9% in Q3-Q4 |
| retail.w2 | Outlet margin 25.3%; Flagship and Standard 35.4% | Outlet discount rate 22.3%; Flagship and Standard 10.3% |
| retail.w3 | Return rate 5.77% in Q3 2025, 6.68% in Q4 | Q4 2025 Apparel return rate: North 18.7%; East, South, West 8.6-9.0% |
| fraud.w1 | Digital goods fraud cases: July 9, August 205, September 9 | Card testing cases: July 5, August 200, September 6 |
| fraud.w2 | Fraud rate 0.315% in 2024, 0.508% in 2025 | Contactless cases 137 in 2024, 458 in 2025. Q3 2025 rate 0.796%, 0.433% without August |
| hr.w1 | Engineering attrition 1.10% in Q1 2025, 1.88% in Q2-Q3 | Engineering Junior attrition 0.99% in 2024, 2.61% in 2025; other levels 1.03-1.35% |
| hr.w2 | Headcount 12,849 in June 2025, 12,323 in December | New hires 1,366 in H1 2025, 423 in H2 |

## Scoring

Code scores each answer. No model judges it. The scorer is `living_reports/evals/insights.py`, with the rules of the insight eval.

- **Cause cited (primary):** a claim that the report text cites matches a cause rule of the story. A cause rule names a metric or a segment that the effect does not name, for example `discount_rate` for a margin question.
- **Cause listed:** a candidate claim of the report matches a cause rule, cited or not.
- **Effect cited:** a cited claim matches an `effect` rule of the story. This shows whether the answer still answers the question.

The cause rules do not check the period. A claim of the right direction on the right segment is enough, because the cause is not present before its start date in the generator.

Each answer also gives:

- **Traced-value errors:** for each fact that the report text cites, code runs the fact's query again on the source and compares the value. A difference is an error. This must be 0.
- **Code-written sections:** the sections whose text code wrote because each draft failed.
- **Cost and wall time** per question, from the turn's cost ledger and a clock.
- **Loop data (A1 only):** steps used, `code` steps, queries run, kept sections, the stop reason (`finish`, step limit, cost cap), and the fallback count (the loop failed and the single-route path answered).

## Arms

| Arm | Path | Setting |
|---|---|---|
| A0 | today: route, then the single-route answer (code mode when the router sets `multi_step`) | `LR_AGENT_LOOP=0` |
| A1 | the agent loop for questions that `needs_loop` selects, else as A0 | `LR_AGENT_LOOP=1` |

Both arms:

- The writer is `gpt-6-luna` (`LR_SMALL_MODEL`). The decision model is `d3:4b-q8_0` (`LR_DECIDE_MODEL`). It routes first and judges the drafts.
- No frontier rung (`LR_FRONTIER_MODEL` unset) and no Google key.
- `LR_AGENT_MAX_COST` is $0.02 (the default).
- 3 runs for each arm and demo. Each run has a new empty `LR_DATA_DIR`, so `answer_cache` is empty.
- The demo source holds every row of the demo data, as in the insight eval.

Size: 14 questions x 3 runs = 42 answers per arm. The A1 loop cost is at most about 42 x $0.02 = $0.84 (the cap stops the loop after the step that passes it).

## Hypotheses

1. **H1:** A1 cites the cause in more answers than A0, in total and at each level. A difference of fewer than 3 answers of 42 (or fewer than 2 of 21 at one level) counts as no difference.
2. **H2:** traced-value errors are 0 in both arms.
3. **H3:** the mean cost of a question in A1 is at most 3 times the mean cost in A0.
4. **H4:** A1 cites the effect in at least as many answers as A0. The loop must not lose the answer to the question.

## Regression check

The 94-question routing eval (`living_reports/evals/run.py`, `questions_<demo>.yaml`) runs once with `LR_AGENT_LOOP=1`, with the settings of the last record (`docs/reference.md`, "Known limits": 92 of 94 correct). Pass: at least 92 of 94 correct. The record also gives the number of questions that entered the loop.

## Reported

- Cause cited, cause listed, and effect cited, by arm, level, and story.
- For fraud.w2, the cause that each answer cites (Contactless or card testing).
- The stories that no arm cites, and for each one, whether code listed the cause.
- Traced-value errors, code-written sections, cost, wall time, and the loop data.
- The regression check.

## Known before the first run

- The direct questions name the effect, so A0 can cite the effect but needs a lucky route to cite the cause. A0 can cite the cause for retail.w3 and hr.w1, where the cause is a narrower segment of the same metric, if the router picks a breakdown by that dimension.
- A local writer arm is not part of this eval. Small local models are weak at multi-step tool use (agent loop design, §10).
