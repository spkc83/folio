# Narrative eval: results

Date: 2026-12-24. Method and hypotheses: `narrative-eval-preregistration.md` (written before the first run). Two versions of the code ran in turn with the same settings: N0 (`1ef63f3`, code writes each finding word) and N1 (`19780f4`, the model's own words with the sentence check). 3 runs for each arm and demo. The total cost was $0.62.

| | Result |
|---|---|
| H1: cited recall on the insight set is not lower by more than 0.05 | **Holds:** 0.54 against 0.55 |
| H2: code does not write a larger share of the sections | **Holds:** 5% against 17% |
| H3: causes cited are not lower by more than 4 | **Holds:** 30 of 42 in both arms |
| H4: no traced value is wrong | **Holds:** 0 errors in both arms |

## Insight set

Cited recall (listed recall in brackets), mean of 3 runs. Each level has 42 answers for each arm.

| Arm | Direct | Topic | Open | All | Sections that code wrote | USD (3 runs) |
|---|---|---|---|---|---|---|
| N0 | 0.88 (0.90) | 0.62 (0.62) | 0.14 (0.14) | 0.55 (0.56) | 35 of 208 (17%) | 0.127 |
| N1 | 0.90 (0.90) | 0.57 (0.60) | 0.14 (0.14) | 0.54 (0.55) | 11 of 206 (5%) | 0.305 |

- "All" for each run: N0 0.57, 0.50, 0.57; N1 0.50, 0.57, 0.55. The difference between the arms is smaller than the difference between runs.
- Most of the topic difference is one question, retail story 1: cited in 3 of 3 runs in N0 and 1 of 3 in N1. In N1 the claim was also not listed in the other two runs, so the writer had no claim to cite.

## Why set

| Measure (of 42 answers) | N0 | N1 |
|---|---|---|
| Cause cited (listed) | 30 (36) | 30 (34) |
| Effect cited | 28 | 31 |
| Traced-value errors (facts checked; untraced) | 0 (867; 0) | 0 (1,177; 0) |
| Lead sections that code wrote | 12 | 6 |
| Mean cost for each question | $0.00146 | $0.00292 |
| Highest cost of one question | $0.0027 | $0.0048 |
| Mean time for each question | 12.7 s | 23.3 s |

Code writes the supporting sections in both arms by design.

## What it means

- The free text states as many planted stories and causes as the stricter text, and the model's draft survives more often.
- **It costs more.** The insight set cost 2.4 times as much, and a "why" question 2.0 times as much and 1.8 times as long. The sentence check adds at least one model call for each section that the model writes.

## Limits

- The scorer counts cited claims. It does not measure if the free sentences are true or well written.
- The questions are not held out.
- Other jobs used the machine during the run, so the times are approximate. The arms ran in turn, but not under an equal load.
- **The costs are too low in both arms.** Added on 2026-12-24, after the run: the provider wrote each prompt of 1,024 tokens or more to its cache, at 1.25 times the input price, and Folio counted plain input. The input part of the real cost was up to 25% higher. `LR_PROMPT_CACHE` (added later) stops this.
