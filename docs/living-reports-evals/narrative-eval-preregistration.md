# Narrative eval: preregistration

Date: 2026-12-24. Written before the first run.

## Question

The model now writes each narrative in its own words, and a second model call checks each sentence. Does a report still state the planted stories and causes? How often does code have to write the section, and what does an answer cost?

## Arms

| Arm | Code | Text |
|---|---|---|
| N0 | `1ef63f3` | code writes each finding word (word tokens) |
| N1 | `19780f4` | the model's own words, with the sentence check |

Both arms have the same settings: writer and sentence checker `gpt-6-luna`, decision model and judge `d3:4b-q8_0`, no frontier model, no Google key. The arms run in turn on the same day.

- **Insight set:** `insights.py --arm writer --follow first`, 3 runs for each demo.
- **Why set:** `insights.py --set why` with `LR_AGENT_LOOP=1`, 3 runs for each demo.

Each invocation has `--runs 1` and a new empty `LR_DATA_DIR`. The questions and the scoring are those of `insight-eval-preregistration.md` and `agent-loop-eval-preregistration.md`. The questions are not held out.

## Hypotheses

1. **H1:** cited recall of N1 on the insight set (all levels) is not lower than N0 by more than 0.05.
2. **H2:** the share of sections that code wrote on the insight set is not higher in N1 than in N0.
3. **H3:** causes cited of 42 on the why set in N1 are not lower than N0 by more than 4.
4. **H4:** no traced value is wrong in either arm of the why set.

Also reported, with no pass mark: listed recall, effects cited, cost, and time. This eval does not measure if the free sentences are true or well written.
