# Agent loop eval, round 2: preregistration

Date: 2026-12-04. Written before the first run of the new arm. It adds one arm to `agent-loop-eval-preregistration.md`; the method, the question files, and the scoring are the same.

## What changed

Round 1 (`agent-loop-eval-results.md`) gave the loop 9 of 42 cause citations. Three causes of the misses:

1. The model chose the breakdown by guess. It seldom ran the one that holds the cause (Junior inside Engineering, North inside Apparel, card testing inside Digital goods), and it queried the parts of a ratio in place of the related rate.
2. The router stopped 15 of 42 answers: the decision model doubted "why" questions (6 refusals), and two measures of the same thing gave a clarify question (9).
3. Each kept section had a writer, so the cost was 3.78 times the single-route cost.

The new arm (A2, cache key `agent-2`) changes the loop:

- **Driver scan** (`harness/drivers.py`): after step `a0`, code splits the change by each small dimension, two levels deep, and compares the related metrics. Its findings (at most 3) are steps that the model reads; if the model keeps none, code keeps the first one.
- **Related metrics** of a sum or a count also include the other sums and counts (new hires for the headcount).
- **Routing of cause questions with the loop on:** a doubt of the decision model does not refuse a query that compiles, and a choice between two measures uses the first one as an assumption. A refusal of the router itself stays.
- **Supporting sections** are written by code from their top claims (the driver's claims first). Only the lead section has a writer.

## Disclosure

The scan was designed after reading the round-1 misses on these 14 questions, and its thresholds were checked offline (no model calls) on the routed queries of the round-1 A0 reports. The rules are general (no story, metric, or member names in the code), but the eval questions are not held out. The results record reports this. The two dev questions of the build ledger ("What drove revenue growth in 2025?", "Why is absence rising in Customer support?") are reported separately as a check outside the eval set; they were used for prompt tuning in round 1.

Question files (SHA-256, first 16 characters): `why_fraud.yaml` 5f50d15ca5499595, `why_hr.yaml` 9cdeba36db375dc6, `why_retail.yaml` 128bb8ef7fca8c13.

## Arm and settings

A2: `LR_AGENT_LOOP=1` with the code of this round. All other settings as in round 1: writer `gpt-6-luna`, decision model `d3:4b-q8_0`, no frontier model, no Google key, cost cap $0.02, 3 runs per demo, each with a new empty `LR_DATA_DIR`. A0 and A1 are not run again: their round-1 numbers are the baselines.

## Hypotheses

1. **H1b:** A2 cites the cause in at least 3 more of 42 answers than A1 (9).
2. **H2b:** traced-value errors are 0.
3. **H3b:** the mean cost of a question in A2 is at most 3 times the A0 mean of round 1 ($0.00058), so at most $0.00174.
4. **H4b:** A2 cites the effect in at least as many answers as A1 (14).

## Regression check

The 94-question routing eval runs once with the loop on, as in round 1. Pass: at least 92 of 94. Round 1 gave 91 with one new miss on a question that did not enter the loop; the record reports each miss and whether it entered the loop.

## Amendment: arm A3 (2026-12-04, written before the first A3 run)

A code review of the A2 build found two defects that change what A2 measured, and ten smaller ones. A3 (cache key `agent-3`) is A2 with all twelve fixed. The A2 results stay in the record as run; A3 is a new arm, not a replacement.

Changes from A2:

- **Routing (defect 1):** the two routing rules for cause questions now apply only when the loop runs (a new report with no selection), the question names a metric, and it has no future word ("will", "next year", "forecast", ...). A two-measure clarify also stays when the decision model is sure of the other measure. In A2 the rules also applied to follow-ups and to questions with no metric of the model, so A2 could answer a question that it must refuse.
- **Change window (defect 2):** when the question gives a start date, the scan reads the question's period plus an equally long period before it, and the change must start in the question's period. In A2 the window could start before the question's period (for hr.w2 it found a 2024 rise).
- **Smaller fixes:** a monthly snapshot is not compared per day and keeps its last month; a distinct count is not split by member; gap mode compares rates and averages only, and the correlation branch is removed; an outcome-only dimension (fraud type, leave reason) is its own finding and does not stop the base breakdown; the code-kept finding never replaces the named lead; a multi-step question with no cause word keeps its breakdown; the scan runs at most 48 queries.

Disclosure: the reviewer read the A2 run files (for example the hr.w2 sections), and the fixes were checked offline (no model calls) on the three demos. The questions are still not held out.

Settings: as for A2, with `LR_AGENT_LOOP=1` and the A3 code. 3 runs per demo, each with a new empty `LR_DATA_DIR`; then the two dev questions (3 runs each); then the 94-question regression check once with the loop on.

Hypotheses (the same bars as A2, so A3 can be compared with A1 and A2):

1. **H1c:** A3 cites the cause in at least 12 of 42 answers.
2. **H2c:** traced-value errors are 0.
3. **H3c:** the mean cost of a question is at most $0.00174.
4. **H4c:** A3 cites the effect in at least 14 of 42 answers.

Expected direction, stated before the run: the routing fix can lower the cause count against A2 (33), because fewer doubted questions reach the loop. The record reports the number of refusals and clarify questions in A3 against A2. The window fix can lower the effect and cause counts of hr.w2: in the offline check, the headcount question of hr.w2 gets no scan finding, because the headcount moves less than 3% between the two windows of the question's period.

Regression check: pass at 92 of 94 or more, as before. The record lists each miss and whether it entered the loop.

## Note: forecast refusal (2026-12-05, after the A3 run)

The exploratory regression diagnostic in the results record found that a routed range after the data was widened to all dates. The fix (a code refusal of questions that name a period outside the data or have a forecast word, and of a routed range that starts after the data) was found on the eval question "How many people will leave next year?". Three regression questions ("What will revenue be next year?", "What will fraud loss be next year?", and this one) now get the refusal from code, not from the models. A later regression score on these three questions measures a rule that was written for them. A new arm must state this, and it must report the score with and without these three questions.
