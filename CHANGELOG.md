# Changelog

## Unreleased

### Changed

- Discovery works without a model. Code makes the draft from keys, values, types, and names, and the same database gives the same draft. A model is an optional second step for names and ratios.
- Each column gets at most one join, to the smallest key that holds its values. A table that holds fewer of the values does not win over a table that the column names. Before, a column could get a join to each table with the same key.
- Both parts of a ratio must be a sum or a count. This rule also holds for an imported ratio.
- The model writes each narrative as one or two connected paragraphs in its own words. Before, code wrote each finding word, and a section read as a list of short facts.
- A second model call checks each sentence against the findings. Only the sentences that fail go back to the writer. **The words are now probable, not proven.** The numbers are still written by code.
- Members that miss the same target are one finding: "2 of the 5 categories missed the gross margin target of 35.00%: ...".
- The total of a rate reads "Overall gross margin", not "Total gross margin".
- Citations show as small numbers after each sentence.

### Added

- The model page lists the words of column names that Folio does not know. An owner says what a word measures, and the next run uses the answer.
- Snapshot tables get averages: Folio does not add the salary of each month. Only money that adds up over the dates, such as revenue or cost, gets a total.
- The model page asks an owner which table a column points to when more than one table holds its values. One question covers all columns with the same tables. The next run uses the answer and withdraws its older proposal to the other table. Until that run, the older proposal cannot be confirmed.
- `LR_DISCOVERY_SUGGEST_JOINS`: the model suggests a join for a column that code could not place. The default is off. A suggested join has a mark, and **Confirm all** leaves it out.
- The probe of a metric says which names and which better direction the model added. A label that adds or leaves out a subject word becomes a synonym.
- A rerun does not propose a second table for a column that has a confirmed join, while the confirmed table holds the values.
- After you reject a join, the next discovery run can propose the next table that holds the values.
- `LR_VERIFY_MODEL` sets the model that checks the sentences. The default is `LR_SMALL_MODEL`.
- `LR_PROMPT_CACHE`: Folio marks the part of a prompt that it sends again, so that a hosted model reads it at a lower price. The cost of a turn now includes the cache prices.
- `LR_VERIFY_CHANGED_ONLY`: a second check of a section asks only about the sentences that have no verdict yet.

## 0.2.0

This release makes the semantic model easier to build on an unfamiliar database and keeps it current after the database changes. Folio detects and proposes. A person confirms.

### Added

- **Check for changes** on the model page. The check finds new, renamed, retyped, and removed columns and tables, and it proposes the updates. It makes no model call. `LR_SYNC_MINUTES` runs it on a timer.
- Retire: a field, a dataset, a join, or a metric can leave the model through a proposal. Old report editions still reproduce.
- Discovery finds keys that the database does not declare, with an exact count.
- Discovery checks that the values of a join match. It drops a join below 50% and warns below 95%.
- Discovery adds a join that the model left out, if at least 95% of its values match.
- Discovery finds a second join to the same table, for example `ship_store_id` and `store_id`.
- Discovery reads up to `LR_DISCOVERY_MAX_TABLES` tables (default 100), 20 for each model call.
- Discovery proposes ratios, a better direction, field synonyms, and dataset descriptions. It reads the comments of the database.
- Ossie import reads version 0.3 documents.
- A warning when a change moves a question to another join. The warning is on a removed join and on a new join, and it names both joins.
- **Show rejected changes** on the model page proposes the rejected changes of the source again.
- A clear message when the model does not match its data, for example after a change of the source file.

### Changed

- A rerun of discovery keeps each label, synonym, target, and formula that a person confirmed. Before, a rerun and **Confirm all** replaced them.
- Discovery does not propose an item again after a person rejected it.
- A proposal that is out of date cannot be confirmed.
- When a table gets a new primary key, discovery keeps the old key only if its values are still unique.
- The model writes the text of a filtered section, such as a drill-down to one channel. Before, a check rejected sentences that did not repeat the filter, and code wrote the section. The heading can now name the filter for all sentences.
- When a check rejects a draft, the writer gets the full message, not only a code.

### Known limits

- The source check does not look for new rows and does not refresh reports.
- Discovery can miss a join when the two column names have no word in common.
- Folio does not check the database part of a table name in an Ossie document.

### Upgrade

An existing data folder keeps working. Folio adds the new table at the first start.
