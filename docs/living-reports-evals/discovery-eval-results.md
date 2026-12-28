# Discovery eval: results

Date: 2026-12-28. Method, hypotheses and pass marks: `discovery-eval-preregistration.md` (written before the code). The rules, the word list and the scoring were committed (`afec53e`) before the NPD files were opened. No rule and no word changed between that commit and this record. All numbers are measured, unless a line says something else.

| | Result |
|---|---|
| H1: rules find the formulas | **Holds:** 24 of 29 on the demos and 11 of 12 on freight; the model draft (T) finds 11 and 3 |
| H2: rules propose no nonsense | **Holds:** 0; T proposes 9 |
| H3a: joins on known databases | **Holds:** see the table |
| H3b: the join rules hold on an unseen database | **Fails:** F1 0.42 against 0.47 for the older code, and recall 0.51 against 0.77 |
| H4: the review list stays short | **Holds:** 57 metrics against 58 for T |
| H5: the model step changes no formula | **Holds:** no change in 24 runs |
| H6: suggested joins are worth a look | **Fails:** 7 of 17 right in each of the 3 runs |

H3b is the only test of the join rules on a database that was not seen before. The rules are worse there than the code that they replace.

## Joins

base: the older name rules with the 95% value match. R: the new rules. RM: the new rules with the model step (median of 3 runs).

| Database | Declared keys | base: right, wrong, F1 | R: right, wrong, F1 | RM: right, wrong, F1 | Suggested by the model: right |
|---|---|---|---|---|---|
| Freight | 13 | 10, 1, 0.83 | 11, 0, 0.92 | 13, 0, 1.00 | 2 of 2 |
| AdventureWorks | 89 | 78, 89, 0.61 | 84, 5, 0.94 | 86, 10, 0.93 | 2 of 7 |
| Northwind | 13 | 9, 0, 0.82 | 9, 0, 0.82 | 10, 0, 0.87 | 1 of 1 |
| Chinook | 11 | 9, 0, 0.90 | 9, 0, 0.90 | 11, 0, 1.00 | 2 of 2 |
| **NPD** (unseen) | 96 | 74, 146, 0.47 | 49, 89, 0.42 | 49, 94, 0.41 | 0 of 5 |

Arm T on freight: 10 right, 2 wrong, F1 0.80. Arm T was not run on the other join databases.

## Why the rules fail on NPD

This part was made after the result. It decides nothing.

R misses 47 of the 96 joins.

- **23 joins go to another parent.** NPD has groups of tables with the same key. The rule takes the smallest key that holds 95% of the values. `wellbore_npdid_overview` is the declared parent and has 6,303 wells. `wlbpoint` has 6,276 of them, so the rule takes `wlbpoint`: 15 joins. In 22 of the 23 cases, the two tables hold the same share of the values, so the values alone cannot decide. The rule for one parent was tuned on AdventureWorks, where the smaller table is usually the right one.
- **24 joins get no parent.** The older code misses 22 of them too. One column is empty.

R finds no join that the older code misses.

Of the 89 wrong joins, 66 are on a column with no declared key, and for 63 of these the target holds every value. Some can be right joins that nobody declared. Nobody checked them, and the plan counts them as wrong in both arms.

## Roles of the numeric columns of NPD

| Arm | Right | Wrong | Unknown | Columns |
|---|---|---|---|---|
| R | 31 | 55 | 125 | 211 |
| RW (with WordNet) | 31 | 55 | 125 | 211 |

- NPD writes the words of a name together (`prfprdoilnetmillsm3`), and the rules split only at an underscore, a digit or a capital letter. WordNet does not know such a string, so it adds nothing. This is no result about WordNet on names with separate words.
- The most frequent wrong roles: the minutes and seconds of a coordinate taken for a duration (24), and a depth or a core length taken for a rate (17). The second group depends on the key: it calls a depth a quantity, but the rules average a depth and do not sum it, and the scorer counts that as a rate.
- Folio would ask a person about 91 unknown words on NPD, 13 on AdventureWorks, 2 on Northwind and Chinook, 1 on retail, and 0 on fraud, HR and freight.

## Other numbers

- Keys of more than one column that R misses: 1 on AdventureWorks, 0 on the others.
- Time and model use for one run (median for T and RM):

| Database | base | R | RM | RM: calls, input tokens, output tokens |
|---|---|---|---|---|
| Freight | 0.6 s | 1.6 s | 27 s | 7, 3,159, 1,915 |
| AdventureWorks | 12.5 s | 29.0 s | 190 s | 29, 18,510, 12,711 |
| Northwind | 1.0 s | 3.4 s | 23 s | 4, 2,064, 1,579 |
| Chinook | 0.5 s | 1.6 s | 22 s | 5, 2,340, 1,584 |
| NPD | 9.9 s | 24.9 s | 394 s | 64, 46,354, 22,186 |

T needs 30 to 51 s and 1 call for each of the demos and freight. RM needs 17 to 20 s and 2 or 3 calls for a demo. Other jobs used the machine, so the times are approximate: one NPD run of RM took 1,506 s.

## What follows, from the plan

- H3b fails: the rules stay for the known cases, and the owner decides if the "one parent" rule ships.
- H6 fails: join suggestions are off by default.
- NPD is now a seen database. A new parent rule needs another unseen database for a fair test.

## Changes and exceptions

- **Two fixes of the loading script after the freeze.** The first (`44db095`) stops a dump from reading other local files, and corrects an escaped quote in MySQL text. It was made before NPD was opened. The second was made after: PostgreSQL accepts a row with fewer values than the table has columns, and DuckDB does not, so 468 rows of one NPD table were lost. Now they load. No arm ran on NPD before this fix.
- **The key of the column roles was written by a language model**, not by a person, from the names, units and comments. It was complete before any arm ran on NPD.
- T gives no result on AdventureWorks: the older version stopped with an error there. No hypothesis uses it.
- A draft of the rules ran on AdventureWorks and Northwind while they were built, and defects seen there were fixed. No words were added after that.
- The prompts of the model step were tuned after answers on freight, HR and retail were seen. So freight is no independent evidence for H6.
- The sums of 0/1 columns in the HR table `employee_months` do not count as nonsense, because the answer key holds two of them.

## Limits

- The three runs of RM gave the same counts each time. They show no spread, and they are not three independent samples.
- H6 rests on 17 suggestions from one small model.
- NPD is one database from one industry.
