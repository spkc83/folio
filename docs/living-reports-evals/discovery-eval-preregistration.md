# Discovery eval: preregistration

Date: 2026-12-26. Written before any code of this feature.

## Question

Discovery proposes joins and metrics from a database that Folio has not seen. Today a language model writes that draft. The new version makes the draft with rules from types, values, keys and names, and a model is an optional second step. Does the draft get better, and does it still work with no model?

## Arms

| Arm | What makes the draft |
|---|---|
| T | today's version: the model writes the draft, code adds the joins that it left out |
| R | rules only, no model |
| RM | the rules, then the model: words, ratios, and join suggestions |
| RW | the rules, plus WordNet for unknown words (test script only, scored on column roles only) |

T and RM use the same model, `qwen2.5-coder` 7B, with 3 runs each. A result for T or RM is the median of the 3 runs. R gives the same draft each time, so it runs once.

## Data

| Database | Tables | Used for | Seen before the rules were written? |
|---|---|---|---|
| Retail, fraud and HR demos | generated | metrics | yes |
| Freight warehouse | 11, generated | metrics, joins | yes |
| AdventureWorks, Northwind, Chinook | 71, 13, 11 | joins | yes; the join rules were tuned on AdventureWorks |
| NPD FactPages (from the BURR benchmark repository) | 70 | joins, column roles | **no** |

The declared keys of AdventureWorks, Northwind, Chinook and NPD are removed before the run. They are the answer key for joins. Only keys of one column count.

**Rule for NPD.** Before this plan was written, only two counts of its files were read: 70 `CREATE TABLE` statements and 96 lines with a foreign key. Its schema stays unread until the rules, the word list and the scoring script are committed. After that, no rule and no word changes before the result is recorded. A fix to the loading script is allowed and is reported.

## Answer keys

**Demos.** The 29 handmade metrics in `living_reports/demos/{retail,fraud,hr}.py`. A metric counts as found if the draft has the same formula: the same aggregation, field or dataset, and filter. The name does not matter.

**Freight.** Written here, before the rules exist:

| Table | Formulas |
|---|---|
| `shipments` | row count; sum of `freight_charge`, `delivery_cost`, `weight_kg`; average and sum of `is_late` |
| `invoices` | sum of `billed_amount`; average of `payment_days` |
| `incidents` | row count; sum of `claim_cost` |
| `fuel_logs` | sum of `liters`, `fuel_cost` |

That is 12 formulas. The 13 joins are the ones of the freight warehouse script; two of them have no hint in the name (`shipments.consignee` to `customers`, `incidents.reported_by` to `drivers`).

**NPD column roles.** After the freeze, each numeric column that is not a key gets one role by hand (money, quantity, duration, rate, technical or other) from its name and its public description, before the rules run on it.

**Nonsense.** A sum of a rate, an identifier, a year or a snapshot value; or a ratio with an average, a minimum or a maximum as a part.

## Hypotheses

| | Hypothesis | Pass |
|---|---|---|
| H1 | Rules find the formulas | R finds at least 23 of the 29 demo formulas and at least 10 of the 12 freight formulas, and on each set at least as many as T |
| H2 | Rules propose no nonsense | R: 0 on the demos and freight |
| H3a | Joins get better on known databases | R: freight at least 11 of 13 with at most 1 wrong; AdventureWorks at least 80 of 89 with at most 12 wrong; Northwind and Chinook at least 9 each with 0 wrong |
| H3b | The join rules hold on an unseen database | NPD: F1 of R is at least 0.05 higher than F1 of today's code rules with the 95% value match, and its recall is not lower by more than 0.05 |
| H4 | The review list stays short | R proposes at most 1.5 times as many metrics as T, over the demos and freight |
| H5 | The model step changes no formula | RM has every formula and every join of R; it only adds ratios and suggested joins |
| H6 | Suggested joins are worth a look | RM: at least half of the suggested joins are right, over all five join databases together |

By design, R can find at most 25 of the 29 demo formulas: 3 ratios and "average sale value" are out of its reach.

H3a is a regression check, not evidence that the rules are general, because the rules were tuned on these databases. H3b is the real test.

## What follows from a result

- H1, H2, H3a or H5 fails: the feature does not ship until the cause is fixed. The first result stays in the record.
- H3b fails: the rules stay for the known cases, the result is reported, and the owner decides if the "one parent" rule ships.
- H4 fails: the review page needs a limit or an order for metrics before the feature ships.
- H6 fails: join suggestions are off by default.

## Also reported, with no pass mark

- For NPD numeric columns: the share with the right role, a wrong role, or "unknown", for R and RW. If RW finds many more with few wrong roles, WordNet gets its own proposal.
- How many unknown words Folio would ask about for each database.
- Joins of more than one column that are missed.
- Time for each database, and model calls and tokens for T and RM.

## Weak points

- The demos and the freight warehouse were made for Folio, and their names are clean.
- AdventureWorks, Northwind, Chinook and NPD are public, so the model can know them from training. Freight is the only join database that it cannot know, and it has only 2 joins for H6.
- NPD is one database from one industry. A pass is evidence, not proof.
- A declared key is not the only correct join. A join that is right but not declared counts as wrong.
- One small model. RM with a larger model can be better.
