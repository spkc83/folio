# Folio reference

This document gives the detailed rules of Folio. For an overview and the quick start, read the [README](../README.md). For the design, read [living-reports-design.md](living-reports-design.md).

## Reports

A report is one HTML page with four views: Narrative, Dashboard, Decision brief, and Evidence. The model writes the sentences. Each number in them is a token that points to a traced value. Each sentence names the claims that support it. Code computes the claims, and a model checks each sentence against them. Select a number to see where it comes from. Select a citation number to see the evidence for the claim. Each chart shows values on hover and on keyboard focus, and has a table view. You can download a published edition as one HTML file that works without the server.

Each total tile shows the change against the previous period and a sparkline of the last 12 months. For an unbounded query, the current period is the last 12 months and the previous period is the 12 months before. For a bounded query, the previous period has the same number of months before the start. If the data ends before the end of the query, the current period stops at the last month of the data. The previous period then has the same months, one query length before. Example: at demo moment 1, the data ends in November 2025. For "What was the revenue in 2025?", the tile shows `$20.9M`, with the label `Jan 2025 – Nov 2025 vs Jan 2024 – Nov 2024`. Thus the tile does not compare 11 months with 12 months. The kicker of the report says `Revenue, Jan 2025 – Dec 2025 (data to Nov 2025)`. If the data starts after the start of the query, the kicker also says so. Example: with data from January 2024 to December 2025, the kicker for "Revenue from 2023 to 2025" says `Revenue, Jan 2023 – Dec 2025 (data from Jan 2024)`. The chart kit has three more forms: small multiples, delta bars, and a tall segmented bar. A query by month and by a dimension with five or six members shows as small multiples.

You can also explore a report with no model call. Each report carries a cube: the metric components at the grain of the report dimensions and month. Use the filter row, or select a bar, to set one scope for the whole report. Drag across a line to select a range of months. Example: select Online, and the gross margin tile changes from `33.46%` to `33.38%`. The page calculates the margin as the gross profit of Online divided by the revenue of Online, not as a mean of rates.

The Exploring bar shows the scope with Reset and a Pin button that names the section, for example "Pin 'Channels' with this scope". If the report has more than one section, select the section first. Values under a scope are not traced. To trace them, pin the scope. A pin adds a draft section, so the report needs checks and signatures again. The exported file keeps the filters, the cross-filter, the brush, the compare tool, and a drill by the cube dimensions.

## Home

The home page has an ask box, a dataset panel, and four sections.

- **Dataset panel.** Select a dataset (a source) in the **Dataset** list. A question that you type goes to that dataset. Certified and suggested questions keep their own dataset. The panel shows the terms that you can ask about: the metrics, the dimensions ("By"), and the time field with its date range. Select a term to add its label to the question. Open a table to see its modeled columns. Each column shows its type, its count of distinct values, its share of nulls, and up to three example values. The panel shows only the columns in the model, because Folio can answer only about them. The data comes from `GET /api/sources/{source_id}/schema`.
- **Certified questions.** When an owner publishes a team or business-critical edition, each section of the edition becomes a certified question. A chip shows the question, a Verified badge, the owner, and the date. Select a chip to open the published edition. This answer makes no model call. The live report shows the Verified badge only while its content equals that edition.
- **Find a report.** Type a word to find reports by title or by the label of a number. The list shows at most 20 reports.
- **This week.** The weekly digest shows the top changes of the last seven days and suggested questions. Code builds the digest. It makes no model call.
- **What changed.** Each change card shows the word New for 24 hours. A resolved card stays for seven days and shows the word Resolved.

While Folio builds an answer, a progress panel shows four plain stages: "Understand your question", "Get the numbers", "Write the report and check each statement", and "Save the report". Each done stage shows its time. The panel does not name the internal steps or the models. A stage never goes back: a second draft or a try with the frontier tier stays in the stage that runs, so the panel shows each stage one time. The page sends a `progress_id` with the question and reads `GET /api/progress/{progress_id}`. The record is in memory only, and it stays for 15 minutes. The report page shows the same panel for a follow-up question.

Folio answers one question at a time for each user. While an answer runs, the page locks the ask box. If the same user sends the same question again (same source, report, and choice), the API refuses it with status 409 until the first answer ends. If a typed question already has a saved answer, the answer cache returns the same report. Thus a repeated question does not make a second report. A repeated follow-up question on a report still adds a new section.

The **Model** link opens the model page. If discovery or an import has proposals that wait for a person, the home page also shows the line "Review the model (N proposals)".

Demo controls are in one "Demo controls" disclosure at the bottom. They show only when `LR_DEMO_MODE` is `true`.

## Ask and edit a report

The draft page shows the routed question of each section as chips. Example: `Metric Revenue`, `By Channel`, `Region = East`, `Dates 2025`. Select a chip to change it. A chip change runs the section again with no model call. If a paragraph cites a value that the new query does not have, Folio removes that paragraph and tells you.

If Folio keeps a paragraph, its values can change under the words, so the page shows a note. In both cases, use "Regenerate wording" to write new words. A chip can change a filter with `=`, `≠`, or "is empty". A filter with another operator shows as a chip that you cannot edit.

Select a bar, a table cell, a month range, a number, or a section heading to point at it. The ask bar then names the selection, for example "Ask about Channel = Online…". The next question uses the selection as a filter. Folio adds the filter in code, so the model cannot drop it. You can always select a different member, in any chart or table, also after you explore a sub-segment. If a chart cannot apply the selection (for example, its cube does not carry that dimension), the chart shows all its data with the note "Not filtered" and the reason, and it stays selectable. If the report has no cube, a selection does not re-filter the charts, but the next question still uses it.

Under each section, follow-up chips suggest the next view. Code makes every candidate from the vocabulary: each dimension that the section does not use, "Over time", and the top member by each of those dimensions. Each candidate is a query that compiles against the semantic model. The section keeps the first three, in vocabulary order. With `LR_RANK_FOLLOW_UPS=true`, the decision model orders the candidates first, by which one most likely explains the section's top claim. The ranking is off by default. A section with a line also offers "Compare with previous period". Some sections filter to one member that the question names and break down by another dimension, such as the chip "Electronics by Brand". Such a section states that member's largest change first. A change in the wrong direction for its metric (a margin that falls, a return rate that rises) comes before a change in the right direction. The section's leading claim before this rule comes second. A follow-up adds a section with one narration call. An exported file has no follow-up chips.

Each section has a menu with these commands:

- **Shorter**, **Expand**, and **Regenerate wording**: one model call for each draft, with at most `LR_NARRATE_ATTEMPTS` drafts. The words pass the same checks as a new narrative (see "Claims and evidence"), and sentences that still fail after the last draft are removed. If each draft fails, the section does not change.
- **Swap chart**: shows the forms that fit the query. No model call.
- **Edit wording**: opens the words in place. Values stay `{fact:id}` tokens. The server checks the text when you save. No model reads your words, so the Evidence view then shows "Not reviewed." for the section.
- **Remove section**: asks you to confirm. The ids of the other sections do not change. Folio closes the threads on the removed section.

Under each chart, Move up, Move down, and Remove block change the order of the blocks. Remove block also asks you to confirm. Helpful and Not helpful record your feedback on a section. The feedback does not change the report.

Only an author can change the words: a user with the author role, or the author of the report. A contributor does not get this right.

These actions make you a contributor, and a contributor cannot sign the report: a chip change, a question or a follow-up on the report, Shorter, Expand, Regenerate wording, Edit wording, and Remove section. A chart swap, a block move, a block removal, and feedback change no value and no word, so they do not make you a contributor. Before an owner or a compliance user makes a first change that makes them a contributor, the page warns once: "Editing this means you cannot sign this report."

Each change returns the draft to the changed state, so the report needs "Run checks" again. The cost on the control rail is the total for all turns on the report. The export and the edition pages show none of these controls.

## Structured output

Each model call sends a JSON schema with the prompt. The Ollama, OpenAI, and Google backends give the schema to the provider. Ollama and OpenAI use the schema to constrain decoding, so the model can only write valid JSON. The router schema also limits the IDs to the vocabulary of the semantic model: metric IDs, dimension names, and time grains. Thus the model cannot write an ID that does not exist.

The router writes the bare name of a dimension, such as `region`, and Folio changes it to the member ID, such as `stores.region`. If two datasets have a dimension with the same name, the router writes the member ID. The small tier gets four filter operators (`eq`, `ne`, `in`, `not_in`) and text values. The frontier tier gets all operators.

The router schema gives flat filters only. The query form also accepts nested `and` and `or` groups, but a grammar for a recursive schema is large. The API, code mode, and the UI can send groups.

A JSON schema forces valid JSON, but it does not force short JSON. Without limits, a small model can fill one field until it reaches the token cap. Thus `call_json` gives each array a `maxItems` of 12 and each free-text string a `maxLength` of 1,000 characters. It also limits each call to 2,048 output tokens. Ollama enforces these limits during decoding.

Keep each limit below 2,000. If a limit is 2,000 or more, llama.cpp rejects the schema with "failed to parse grammar", and each call fails. Thus `bound_schema` also reduces a larger limit that a model declares to 1,999.

Discovery asks small questions about a draft that code made. The names of the metrics and the tables in each schema are enums, so the model cannot write a name that does not exist. One question covers at most 10 metrics, one column, or one list of 60 totals. Each free-text string has a `maxLength` of 200 or less.

The Anthropic backend does not send the schema. Folio validates every output and asks the model for a repair, so all backends stay safe.

A schema cannot make a model refuse. If a question has no matching metric, the schema forces the model to select a real metric or to give an `out_of_scope` reason. A relevance check is necessary for this case.

## Routing: decision model and judge

A decision model gives probabilities for a set of options. It does not write text. Folio uses one for three optional steps: routing, a check of the routed question, and the judge of the narration. Ollama 0.35 and later, and vLLM, serve these models on `POST /v1/systemone`. A model name that starts with `gemini/` uses the Gemini Decisions API instead. Set `LR_DECIDE_MODEL` to turn on the steps, for example `ollama/d3:4b-q8_0`. A model tag that ends in `mlx`, `mxfp8`, or `nvfp4`, and a model that has only these tags (such as `pplx-decider-flash`), runs only on Apple silicon. On other machines, use a `q8_0` tag. If the model is not set or does not answer, Folio uses the router alone. When the app starts, it loads the decision model and the judge in the background, because a cold load (about 75 seconds for `d3:4b-q8_0`) takes longer than a decision call can wait (10 seconds). If a call fails, Folio starts the load again for the next call. Thus a model that the server unloaded after 30 minutes with no use comes back.

**Periods outside the data.** Folio reports on the data. It does not forecast. Before a model call, code refuses these questions:

- The question names a period that starts after the last day of the data. Example: "What was revenue in 2027?" or "Show revenue for January 2026." "After" the last period of the data also counts: "Revenue after December 2025".
- The question names a period that ends before the first day of the data. Example: with data from January 2024, "Revenue in 2019". A period after "since" or "after" does not count: "Revenue since 2019" asks for all the data.
- The question has a forecast word. The forecast words are "next year", "next quarter", "next month", and "next week" (also with "coming", "following", or "upcoming" in place of "next", and with a count, such as "next 3 months"), "forecast", "forecasted", "forecasting", "predict", "predicted", "predicting", "prediction", "projected", and "projection". "Next" counts from the last period of the data, as "this" does. The word "will" alone does not refuse a question. A word inside the name of a metric or a dimension does not count. 

A question that also names a period inside the data is not refused. Examples: "Revenue from 2023 to 2025" reads the data that it has, and "Was revenue in Q4 2025 higher than predicted?" asks about Q4 2025. A question with no period can be refused when it is about the data: "How does revenue compare with the projected target?" A year with no date word before it ("in", "for", "during", "since", "after", "from", "to", "through", "until", "between", "and", or "before") is not a period: "Which stores had revenue above 2000?" names an amount.

The refusal gives the first or the last month of the data. Example (HR demo): for "How many people will leave next year?", Folio answers "The data ends in Dec 2025, so it cannot answer a question about a later period." Without this rule, the question did not get a period, and the answer used all dates: an answer for a different period.

If a route gives a time range that starts after the last day of the data, Folio also refuses the question. If a range ends before the data starts, Folio removes the range and shows the assumption "The model gave dates outside the data, so all dates are used."

**Decision-first routing.** With `LR_ROUTE_MODE=decision` (the default), the decision model routes a plain question, and the language model is not called for the route. One decision request asks four questions: is the question answerable, which metric, which breakdown ("none" or one dimension), and which grain ("none", day, week, month, quarter, or year). Code then adds the values, the period, and the count that the question names (step 1 and step 2 below). Example: for "Give me the top 3 brands by revenue.", the decision model gives revenue, brand, and no grain. Code adds the limit 3. The query is revenue by brand, the 3 largest. For "the 2 lowest regions", code sorts from the smallest value. If the question names one value of the breakdown dimension, such as "the Online channel", code makes it a filter with no breakdown. If the named period is not longer than the grain, such as "January 2025" by month, code drops the grain and shows one number. If the question has no time word, such as "month", "monthly", "trend", "over time", or "growing", code sets no grain. If the question asks how a value moves ("changing", "moving", "trending", "growing") and the decision model chooses no grain, the language model routes the question. A metric name in the plural, such as "return rates", names the metric.

The language model routes the question in these cases:

- The probability of an answer is below `LR_DECIDE_CONFIDENT`. Exception: if the two most probable metrics are close, Folio asks which metric the person means, with no language-model call.
- The question has a word that a choice cannot express: an exclusion ("excluding", "except", "without"), a threshold ("above", "more than", "at least"), "per", "ratio", or a request for rows ("list", "which orders").
- The question names two metrics, or two dimensions that it does not filter. Example: "Show revenue by region and channel."
- The question does not name a metric by its label or a synonym. The decision model always selects one metric, so a vague question such as "How is the business doing?" would get the nearest metric. A name inside a longer name does not count: "voluntary attrition rate" names one metric, not two.
- The query does not compile.

With `LR_ROUTE_MODE=model`, the language model routes every question. When the language model routes, each step below adds a check to its query. No step removes a choice that it made.

1. **Code finds the entities.** Before any model call, code finds four items in the question:
   - A value of a small dimension, as a whole word. Example: "Online" in "What is the return rate in the Online channel?" gives `channel = Online`. A value with a capital letter must match its case, and a capital at the start of a sentence does not count. Thus "New sales by region?" does not give `customer_segment = New`.
   - One explicit period: a year, a month and a year, a quarter, or "last month", "last quarter", "last year", or "this year". "Last" means the last complete period in the data. "This" means the calendar period that holds the last day of the data, to its end. Example: with data to 30 November 2025, "this year" is 1 January 2025 to 1 January 2026. Thus a certified question about "this year" counts the December rows when they arrive.
   - A start date: "after" or "since" before a period. "After March 2025" gives 1 April 2025. "Since March 2025" gives 1 March 2025. This is not the period "March 2025".
   - A count of items, such as "top 3".
   - A value of a large dimension. The router prompt lists the values of a dimension only when it has 12 values or fewer. For a larger dimension, Folio keeps a value index: up to 5,000 values for each dimension, read once for each data time. Code joins the words of the question (1 to 4 words, in lower case) to the index. A dimension with more than 5,000 values has no index.
2. **Code fills the gaps.** If the router query has no filter on that dimension, no time range, or no limit, Folio adds the item that the question names. If the question names a time grain ("monthly", "by quarter", "each week") and the router query has no grain, Folio adds the grain. Example: "What is the monthly attrition rate for Junior staff in Engineering?" gets the grain month and the assumption "By month, as the question asks." The report shows an assumption for each added item. If the filled query does not compile, Folio keeps the router query.
   - If the router gives only one bound of the named period, Folio adds the other bound. Example: for "What was the revenue in 2024?", the router query `{"start": "2024-01-01"}` gets `"end": "2025-01-01"`. Without the end, the answer includes 2024 and all later data.
   - If the question has a start date and asks how a value moves ("change", "moving", "grew"), the series also shows the months before the start date. A change needs a "before" to compare with. Example: for "How did attrition for Junior engineers change after March 2025?", the router query `{"start": "2025-04-01", "grain": "month"}` loses its start. The report shows the assumption "The months before April 2025 too, to compare." Folio removes only a start that is the start date or the month before it. A question with no movement word keeps its start: "What was the revenue since March 2025?" counts from 1 March 2025.
   - If the router breaks down by a dimension and also filters that dimension to one value, Folio removes the breakdown and keeps the filter. Example: "gross margin by channel, where the channel is Online" gives one row. Folio shows the one number. A filter inside an "or" group does not count.
3. **Code checks the filter values.** Each filter value of an indexed dimension must be a stored value. Code compares the value with the index in lower case and writes the stored spelling.
   - If the value is not in the index, code finds the near values (Jaro-Winkler similarity 0.85 or more, 5 at most). If one value is near, Folio uses it and shows an assumption. Example: "Sales in Nort region" gives `region = North` and the assumption 'Read "Nort" as North.'
   - If two or more values are near, the decision model selects one of them or "none of these". A probability below `LR_VALUE_PICK_MIN` counts as "none". For "none", or with no decision model, Folio asks which value the person means. Example: for "Revenue for store Leeds" with the stores "Leeds Central" and "Leeds North", Folio asks "Leeds North" or "Leeds Central".
   - If no value is near, the filter stays. The query then finds no rows, and Folio says so.
4. **The decision model checks the reading (first rung only).** It gets the question, and the metrics of the graph with their definitions and synonyms. It answers two questions: can the metrics answer the question, and which metric does the question ask about?
   - If the router gave a query and the decision model finds the question not answerable, the route carries a doubt. The ladder then asks the frontier model. With no frontier model, the answer is "out of scope", and the person can use Explore.
   - Exception: the question names the metric of the query, the decision model selects the same metric with a probability of `LR_DECIDE_CONFIDENT` or more, and the question has no cause word. Then the route carries no doubt, and Folio uses the router's query. Example: for "Show revenue by category for 2025.", the decision model selects revenue, but it gives the answerable question a low probability.
   - If the router refused and the decision model is confident of one metric, the ladder also asks the frontier model. With no frontier model, the refusal stays.
   - If the two most probable metrics are close and the router selected one of them, Folio asks which measure the person means. Example: if the router selects revenue for "How much did we make by channel?" and gross profit is close, Folio asks "Revenue by Channel" or "Gross profit by Channel".
   - If the decision model is confident of a metric that the router did not select, Folio asks the same question with the two readings.
   - If the question names no metric, Folio asks the same question with the router's metric and the most probable other metric of the decision model. A name, a synonym, or the last word of a name counts: "margin" names "Gross margin". Example: for "How is the business doing?", if the router selects revenue and the decision model prefers gross margin, Folio asks "Revenue" or "Gross margin". If the router refuses a question that names a dimension and no metric, and the decision model finds the question answerable (`LR_DECIDE_ANSWERABLE_FLOOR` or more), Folio asks the same question with the two most probable metrics by that dimension. Example: for "How big is the problem by category?", Folio asks a question such as "Discounts by Category" or "Revenue by Category". A question about a concept that the model does not have, such as "How many employees work in each region?", gets a low score and stays refused.
   - Folio compiles each option before it shows it. If the options give the same result, Folio uses the router query.
5. **The judge checks the narration.** After the code checks pass, the judge (`LR_JUDGE_MODEL`, default `LR_DECIDE_MODEL`) reads the text of the section with its data brief, and answers up to four yes-or-no questions (see "Claims and evidence", step 5). The judge does not read the title or the heading. A question below `LR_JUDGE_FLOOR` goes back to the writer as a repair note, the same as a failed code check. After `LR_NARRATE_ATTEMPTS` drafts, the ladder asks the next rung, or code writes the section.

The answer cache key includes the decision model, the route mode, the judge, and the five thresholds. Thus a change to one of these settings does not use an old answer.

## Agent loop (why questions)

A "why" question needs more than one query. The first query shows the change. A second query shows what moved with it. With `LR_AGENT_LOOP=1`, Folio answers such a question with a bounded loop: the language model runs a query, reads the result, and selects the next step. The loop is off by default.

Example (retail demo): "Why did Electronics gross margin fall in 2025?"

1. Code runs the routed query as step `a0`: gross margin for Electronics by quarter. The model reads 28.2% in Q1 and Q2 and 19.2% in Q3 and Q4.
2. The model runs the discount rate with the same filter and grain (step `a1`). It reads 10.8% in Q1 and 20.7% in Q3.
3. The model finishes. It keeps `a0` as the lead section and `a1` as a supporting section.

Folio uses the loop when all of these conditions are true:

- The question has a cause word, or the router marks the question as multi-step. The cause words are "why", "drove", "driving", "driven", "driver", "drivers", "cause", "causes", "caused", "causing", "behind", "reason", "reasons", "explain", "explains", and "explained". A word inside the name of a metric or a dimension does not count: "Show leavers by leave reason." asks for a breakdown. "Drives" is not a cause word: "Which channel drives the most revenue?" is one query.
- The router gives a query. After a clarify, the option that the person selects starts the loop.
- The question starts a new report. A follow-up or a selected question does not use the loop.

With the loop on, the router does not stop some cause questions for two reasons that apply to other questions. If the decision model doubts that the metrics can answer the question, Folio still uses the router's query, because the loop looks for the cause in the data. If the router offers two measures (for example the fraud rate and the fraud cases), Folio uses the first one and shows it as an assumption ("Used: Fraud rate."). These two rules apply only when all of these conditions are true:

- The question starts a new report. For a follow-up, the router stops the question as before, because the loop does not run.
- The question names a metric. "Why is customer satisfaction falling?" names no metric of the model, so the doubt stops it.
- The question does not ask about the future. The words "will", "next year", "next quarter", "next month", "next week", "forecast", "predict", and "projected" stop the rules.
- For two measures: the decision model is not sure of the other measure. If it is sure, the person selects the measure.

A refusal from the router itself stays.

Each step is one model call with a JSON schema. The model selects one action:

| Action | What code does | What the model reads next |
|---|---|---|
| `query` | Runs one certified query | Up to 24 rows with formatted values (of a longer result, the first 4 and the last 20), the row count, and the period. A query with no rows under its filters gives "No rows match". |
| `find_values` | Finds the values of a dimension near a text (the value index) | Up to 5 values, or "no match" |
| `code` | Runs a short TypeScript program in the Deno sandbox. The program can call `metrics_query` and `find_values` several times. | The result of each query in the program |
| `finish` | Ends the loop. `keep` names the query steps for the report, and `lead` names the step that answers the question. Code always keeps the lead step. | Nothing |

The loop has these limits:

- 6 model steps, 8 queries, and 4 sections. The routed query (`a0`) and the findings of the driver scan (`c1` to `c3`) count in the 8 queries.
- The driver scan runs at most 48 queries of its own. These do not count in the 8 queries, because they do not show in the report.
- The cost of the question: when the turn costs more than `LR_AGENT_MAX_COST` (default $0.02), the loop stops.
- A repeated query does not run. The model reads "Already run as step a0", and the step counts.
- A query that does not compile or finds no rows is a result for the model, not an error.

### Driver scan

For a cause question, code runs a driver scan after step `a0`. The scan uses DuckDB on the results of certified queries. It does not call a model.

1. Change window. Code gets the metric of `a0` by month (by quarter if `a0` uses quarters), to the end of the period of the question. If the question has a start date, the series also has a period of the same length before the start, but at least 6 periods. The change must start in the period of the question. For example, "the second half of 2025" gives a series from January to December 2025, and the change starts between July and December. "August 2025" gives a series from February to August 2025. If the question has no start date, the series starts at the start of the data, and the change starts in the latest half of the series. Code finds the largest level shift or the largest spike in one period. Code compares a sum or a count of daily events per day, because a short month has fewer orders. Code compares a count of monthly rows (employee-months) per period. For daily events, a last period with only some of its days is not used. Monthly rows have one day in each month, so their last month is complete. A last quarter with only some of its months is not used.
2. Breakdown. For each dimension with 12 values or fewer, code divides the change into one part for each member. The parts add up to the change. If the part of a member is larger than its share of the base by 25 points or more, the member is a driver. Code then filters to the driver and does the breakdown one more time. A dimension that only sorts the events (each member's attrition rate is 0% or 100%, such as the leave reason) gets the breakdown of the event count (leavers). This breakdown is a separate finding: it does not replace the driver of the base. Code does not divide a distinct count (stores, cards), because one store can be in two members, and the parts do not add up to the change.
3. Related metrics. Code compares the two windows for each related metric. A related metric must move by 15% or more, and not only together with the metric of `a0`. For a rate, the related metrics are the other rates and averages on the same dataset. For a sum or a count, they also include the other sums and counts, for example new hires and leavers for the headcount.

A question with no period can ask about a gap. For it, code first compares the member that the filters fix with the other members, for each related rate or average. An example is the discount rate of Outlet stores against the other store formats. Code does not compare a sum or a count, because it only shows the size of the member. Without a fixed member, or with no gap of 15% or more, code looks for a change.

Each finding (at most 3) is a step `c1`, `c2`, `c3` that already ran. The model reads it with a note, for example: "Job level = Junior gives 100% of the change of Attrition rate with 33% of the base: 1.03% before 2025-04-01, 3.13% from 2025-04-01." If the model keeps no finding, code keeps the first one. If the model keeps 4 steps, the finding replaces the last kept step that is not the lead. The findings come in this order: the driver of the base, the breakdown of the events, the related metric, and the driver inside the first driver.

If the router's query for a cause question has more than one dimension, step `a0` uses no dimension. The scan and the model break the change down.

If the loop stops with no `finish`, code keeps each query step with rows, at most 4, and the first step is the lead. Code skips a step that differs from a kept step only in its dates. If no step has rows, or the model gives invalid output two times in a row, Folio answers the routed query as before.

The model writes no report text. Each kept query becomes a section with claims and code checks. Only the lead section has a writer and a judge. Code writes each supporting section from its top claims. For a driver finding, code writes the claims about the driver first. The heading of a section that code writes names the values that the filters fix, for example "Return rate by Region and month for Apparel". Folio writes the supporting sections first and the lead section last, and then shows the lead section first. The report keeps the assumptions of the routed question. If a frontier model is set and every draft of the lead section fails, the loop gives no report: the ladder answers the routed query and asks the frontier model, as without the loop.

The writer of the lead section sees the claims of the other sections with their tokens, and it can cite them. Code checks each cited number. Only a model checks the words of a sentence that links two sections, such as "the margin fell in the quarter that the discount rate rose". The Evidence view shows these sentences as "Probable, not proven". If the lead section has only connecting words between its numbers, the view shows "Only connecting words".

The progress panel shows all loop steps in the stage "Get the numbers". The control rail shows the rung "agent loop". With the loop on, the answer cache key includes `agent-3`.

### Prompt cache

Some hosted models keep the start of a prompt for a time, and they read it again at a lower price. To write it costs more than plain input. Example: for `gpt-6-luna`, one million tokens cost $0.10 plain, $0.125 to write, and $0.01 to read.

`LR_PROMPT_CACHE` has three values:

- **`auto`** (default): Folio marks the rules and the data of a section, because a redraft and a second check send them again. Folio writes nothing else to the cache.
- **`off`:** Folio writes nothing to the cache.
- **`provider`:** Folio sends no cache setting. The default of OpenAI writes each full prompt of 1,024 tokens or more, also a prompt that is sent only once.

The setting applies to a model that has a `cache_write` price in `living_reports/pricing.yaml`. The OpenAI and Anthropic backends can mark a prompt. For other models, Folio sends a plain prompt. The cost of a turn uses the cache prices.

## Claims and evidence

Code computes the findings and every number. The model tells the story in its own words. Code and a second model call check each sentence. This is how a section is written:

1. **Code prepares a data brief.** The brief names what the query counted, in plain words. Example: "Revenue · Region is North · by Category and month · Jan 2024 – Nov 2025 · 104,290 sales". The brief holds a compact table of the result. A long series rolls up to quarters, half-years, or years, and the brief says so. A table that cannot be summed, such as a rate by region and month, keeps every dimension and shows the last periods. Nothing is cut without a note.
2. **Code computes the candidate claims.** A claim (a finding) has one of ten kinds: value, compare, rank, share, extreme, change, trend, target, targets, or peak. The kind `targets` puts all members of a breakdown in one finding: "2 of the 5 categories missed the gross margin target of 35.00%: Grocery (24.99%) and Electronics (25.70%)". It leads the section when two or more members miss. Code computes each claim from the facts and writes its text from a template. Example: "Store had the highest revenue of the 3 channels ($24.7M, 58.33% of $42.4M)". For a count, the words are "the most" and "the fewest": "Engineering had the most leavers of the 6 departments". A period that the data does not fill is named by its real span, for example "Jul–Nov 2025", and a trend never says "rose in every period" across it. A change can end in such a period only for a rate or an average. A sum over 2 months is not comparable with a sum over 3 months. Vague words have fixed meanings: "flat" is a change within 2%, "sharply" is a change of 20% or more. A trend counts its steps after the first period, and names its flat steps: "Gross margin fell in 1 of the 5 months after Jun 2025 and was flat in 4". A change names a turn between its two ends that goes past the flat line: "Discount rate rose sharply from 10.00% in Jan 2025 to 13.00% in Mar 2025 (+30.0%), a change for the worse, after a low of 8.00% in Feb 2025". A breakdown by two dimensions names each member as a pair ("South and Outlet had the highest discount rate of the 11 region and store format pairs"). It also gets the results by each dimension alone. The dimension that splits the members most gets an extreme claim and a comparison of its highest and lowest member. If its highest member is 1.25 times its lowest member or more, these claims lead the section. Example (retail demo, 2025): "Outlet had the highest discount rate of the 3 store formats (23.04%)" and "Outlet's discount rate (23.04%) was 2.1× Flagship's (11.00%)". The total of a breakdown names what it adds up and its period: "Overall discount rate across all region and store format pairs was 13.86% in 2025" (a sum has "Total" in place of "Overall"). A peak is one month at least twice the median of the other months, with each neighbor month at most half of it. The claim names the month and the ratio to the median month. A rate over more than 6 months gets its series by quarter. The query engine computes each quarter's rate from the rows, because a rate cannot be summed from its months. The evidence of such a value says "the quarterly value, computed from the quarter's rows (not a sum)". A value that code adds up from months says "sum of 3 monthly values". Code orders the claims by salience. If a question asks how a value moves ("changing", "grew", "trend") by a dimension over time, and names no member, the member with the largest change leads. Example: for "How is revenue changing by channel?", the first claim is "Revenue for Online rose sharply from $2.4M in 2024 H1 to $4.7M in 2025 H2 (+95.2%), a change for the better". The trend of the total comes second. The words "better" and "worse" come only from the metric (see "Direction and targets").
3. **The model writes a draft.** The model writes one or two connected paragraphs. For each sentence, it gives the text and the ids of the findings that support it. The stored text has three kinds of tokens:
   - `{fact:id}`: a value. Code writes the number. If the model types a value of a finding that it names, such as "35%", code changes the value into its token.
   - `{cite:id}`: a finding that supports the sentence. Code puts it before the last mark of the sentence. It shows as a small citation number and adds no words.
   - `{claim:id}`: the full sentence of a finding. The sections that code writes use it.

   Reports from earlier versions can also hold `{word:id}`, the finding word of a claim. Folio still shows and checks these tokens.

   Example (retail demo, "Discount rate by store format"): "Outlet had the highest discount rate among the three formats, at 22.04%; its rate was about 2.2× that of Standard, while Standard and Flagship were nearly level at 10.05% and 10.03%, respectively." The model wrote the words. Code wrote the four values.

   The model can propose claims once for each section. It writes `focus`, up to 3 member labels from the table, and code gives each member the claims of a member that the question names: rank, share, and compare. These claims rank below the leading claims of the section. It writes `cross`, up to 2 comparisons with a member of an earlier section. Code computes each one only for the same metric over the same period, and each side names the filters of its section, for example "West (all)" against "West (Web)". The model then writes the draft again with the new claims. The section stores `focus`, so a refresh computes the same claims again.
4. **Code checks each sentence.** Code rejects a sentence for these reasons:
   - It has a digit or a number word, such as "million" or "twice", outside a token. A date such as "in 2025", "Q3 2025", or "2024 H1" is permitted.
   - It has an amount in words, such as "three times the margin" or "ten points behind". A count of members ("two of the five regions") is permitted.
   - It has a word of cause, such as "because" or "driven by".
   - It has a token with an unknown id, or it names no finding.
   - It uses a ratio as a difference ("exceeded Apparel by 1.2×"), or a negative change after "fell by".
   - It calls a total an average, or an average a total.
   - It has more than 45 words.

   A title and a heading are plain labels: no token and no finding word. The heading must name the values that the section's filters fix, for example "Gross margin by store format for Click & collect in East". If a heading fails, code writes the heading. A recommendation must name the claims that it rests on. It cannot have a digit or a word of cause.
5. **A model checks each sentence.** A second model call (`LR_VERIFY_MODEL`, by default the writer's model) reads the sentences in order, next to the findings and the table. For each sentence, it answers if the findings support it, and gives the problem if they do not. It reads what each value is, so "Apparel led at 49.54%" fails when 49.54% is the margin of Beauty. A sentence with no answer is not supported. A sentence keeps its answer in the next draft if the sentence before it is the same. In a second check, the sentences that have a verdict are marked "[already checked]", and the model writes only about the other sentences. To check all sentences each time, set `LR_VERIFY_CHANGED_ONLY=false`.

   When a decision model is set, it then answers up to three yes-or-no questions about the whole text: does it answer the question, is the most important claim missing, and does the recommendation follow from its claims.
6. **The loop ends.** The writer gets its last draft back, with each rejected sentence and its problem, and keeps the other sentences. It gets `LR_NARRATE_ATTEMPTS` drafts (default 3). After that, code takes the best draft and removes the sentences that failed. Code checks what is left again, because a sentence such as "Sales followed" can depend on the sentence that was removed. If more than half of the best draft failed, the section fails, and the ladder asks the frontier model, if one is set. If that model also fails, code writes the section from the top claims. The report says "Written by code" and gives the check that the last draft failed. If a removed sentence held a finding that the recommendation rests on, code removes the recommendation too.

   If a draft leaves out the most important claim, code adds it at the start. A rewrite (Shorter, Expand, Regenerate wording) gets the same checks, but not this addition. A section with no time axis can use a change, a trend, or a peak of its total. It then also shows a small line of that series under its main chart.

**Direction and targets.** A metric in the semantic model can state its better direction (`better`: `higher` or `lower`) and, for a rate or an average, a `target`. Code uses them in the claims. The model can use them in a sentence only when a claim supports it. Examples from the retail demo, where a higher gross margin is better (target 35%) and a lower return rate is better (target 8%):

- A change claim ends with "a change for the worse": "Gross margin fell from 34.24% in Q3 2024 to 31.05% in Q3 2025 (-9.3%), a change for the worse".
- A rank or an extreme claim states only the place: "Online had the highest return rate of the 3 channels (7.15%)". The claim adds no "best" or "worst".
- A target claim compares a value with the target: "Gross margin for Outlet was 25.60%, below the target of 35.00%". The total of a breakdown names the whole breakdown: "Total return rate across all regions was 5.79%, below the target of 8.00%". If the value and the target round to the same text, the claim adds "(both round to" and the rounded value. The better direction decides which side is a miss: below is a miss for gross margin, and above is a miss for the return rate. A member that misses the target leads the section. A member that meets it gets a claim only when the question names it. The section total always gets one.

The target is a derived fact with the basis "the target in the metric definition", so the evidence shows it as a row next to the value. A target on a sum or a count is rejected, because a total depends on the length of the period. A metric with no `better` gets no judgment.

**Evidence.** The charts of a section show the data that its claims read. Thus a reader can see each claim. Each claim ends with a citation chip. The chip shows the check state: "[3✓]" is checked, "[3!]" is stale, and "[3]" is not checked. A claim is checked only when every value that it cites is present. A stale claim is a claim that the new data does not support.

Select a chip to show the claim in the charts. The other marks fade, and the cited marks get a ring. A chart with none of the claim's rows fades as a whole. To clear the selection, press Escape or select the chip again. Some values are not in a chart, for example a change, a share, a target, or a section total. The claim then shows these values, with the calculation when code computed them: "Change in discount rate for Flagship, Q1 2025 to Q3 2025: +44.7% = (Q3 2025 - Q1 2025) / Q1 2025".

Some claims read values that the main chart does not show. Example: a change by quarter in a section with bars by region. The section then shows a small chart of those values: a line for a series, or bars for the rows of a comparison. Claims with points on the same chart share it. Each chart has a source line with the refresh date, the counted data, the definition version, and the trace state. Each number opens a card with its lineage. When a claim cites the number, the card has the button "Show finding 3 in the charts". A legend line in each section tells which words code checked.

The Evidence view ("Claims and proof") lists each claim with its proof. The lineage of each value (metric version, data source, query) is under "For auditors". The Decision brief shows each recommendation with the claims behind it.

**Two levels of assurance.** The verdict of a claim covers the claim only. It does not cover the words around the claim, or what the text leaves out. The Evidence view shows "How each section was checked", with three lines for each section:

- **The numbers.** Code proves each claim. The line counts the checked claims and all claims, for example "Checked against the data (2 of 2 claims)".
- **The sentences.** One of four results: "Checked by a model against the findings, in a call of its own. Probable, not proven.", "Only connecting words, such as “also”. Checked by code.", "Fixed sentences that code wrote.", or "Not reviewed."
- **What the text leaves out.** A decision model checks this. If no decision model is set, the line is "Not reviewed." This check is never more than probable.

Example: the finding "Online had the highest return rate of the 3 channels (7.15%)" is proven. The sentence "Online customers return more than others" is the model's own. Only the sentence check can reject it. The check can miss an error, and by default the same model writes and checks. To use another model for the check, set `LR_VERIFY_MODEL`.

The section stores the record in `review`. The name of the model that reviewed the words shows only under "For auditors".

**Refresh.** After new data loads, code checks every claim again. A claim that the new data does not support is marked "No longer true with the new data", and the section offers "Rewrite this section". Folio does not rewrite text on its own. If the new data changes a value that a second model read, the words show "Reviewed by a second model before the data changed. Not reviewed since." A chip change that changes a value does the same. A rewrite reviews the words again.

**Limits.** A member with a negative value makes the shares of the other members exceed 100%. In a heading, a name that holds a finding word, such as "Greater London", can fail; code then writes the heading. The checks guarantee that each number is a computed fact. They do not guarantee the facts: those depend on the metric definitions and the query engine. Only a model checks the words of a sentence, so an error in the words can pass. A true claim can still mislead by what the text leaves out; the judge's question about a missing claim is probabilistic. A recommendation is an opinion; only the claims behind it are checked.

**Dates.** The query engine reads the end of a date range as exclusive. An end on the last day of a month, or on the last day of the data, becomes the next day. Thus the last day stays in the result. This also applies to an end that a person meant as exclusive: write the first day of the next month for that case. Every display shows the inclusive last month: "Jan 2024 – Nov 2025". Values show as labels, for example "Jan 2024" for a month.

## Data sources

Folio reads analytical data only through a source. A source runs one read-only `SELECT` at a time. It returns at most 1,000 rows, and it stops a query after 20 s. Each value records its source and the data time of the source.

- **The demo source.** `duckdb_demo` is a DuckDB file in `<LR_DATA_DIR>/sources/`. At startup, the API builds it from the demo data in `<LR_DATA_DIR>/demo/<demo>/`. If the data is not there, or a generator has a new version, the API generates it first. The demo has two moments (see "Demo datasets" in the README). "Load the next data snapshot" in the demo controls rebuilds the file at moment 2.
- **DuckDB sources.** A DuckDB source opens a database file read-only, with no access to other files or to the network. A `files` source copies Parquet or CSV files into one DuckDB file.
- **Postgres sources.** A Postgres source opens one read-only connection for each query and sets a statement timeout. Install the driver with the `postgres` extra: `uv pip install --python .venv/bin/python -e ".[dev,postgres]" -c constraints.txt`.

Example of `LR_SOURCES`:

```json
{"warehouse": {"kind": "postgres", "dsn": "postgresql://folio@db.example.com:5432/analytics"},
 "shop": {"kind": "duckdb", "files": {"sales": "data/sales.parquet"}}}
```

`GET /api/health` checks each source. If a source cannot answer, the health check answers 503 and gives a short reason without the DSN. A question on that source fails with the message "The data source warehouse is not available." If the source answers but has no table or column that the model uses, the message is "The model does not match the data in warehouse. An owner can select Check for changes on the model page."

Each demo has its own data folder. If the folder of a demo holds the model of other data, Folio writes an error to the log at the start, and the demo selector refuses that demo. To correct this, stop Folio, move the `app.sqlite` files of that folder away, and start Folio again.

With `LR_DEMO=orders` and no `LR_SOURCE_PATH`, the API seeds no demo model. The model then comes from discovery or from an import (section "The model page").

To load the active demo into Postgres, run `.venv/bin/python scripts/load_demo_postgres.py`. The script reads the DSN from `LR_PG_DSN`. It writes the tables of the demo at moment 2. The `orders` demo needs `--source <orders file>`.

## The model page

The model page (`/model`) turns a source into a semantic model. A person confirms each item. No seed code is necessary. Only an owner can run discovery, import, confirm, rename, reject, or certify.

### Connect a source and run discovery

1. Add the source to `LR_SOURCES`. Example: `{"shop": {"kind": "duckdb", "files": {"sales": "data/sales.parquet"}}}`.
2. Start Folio and open `http://localhost:3100/model`.
3. Select the source, and then select **Run discovery**.
4. Read the probe of each item.
5. Select **Confirm** for one item, or **Confirm all**.

Discovery needs no model. Code reads the catalog of the source: tables, columns, types, declared keys, row counts, distinct counts, null rates, and the comments of the database. It measures the keys, the 0/1 columns, and the snapshot tables on the data. Then it makes the draft. The same database gives the same draft.

| Column | Proposal | Example |
|---|---|---|
| Only 0 and 1 | A rate and a count | `sales.is_returned` gives "Returned rate" and "Returned count" |
| Money or a quantity | A sum | `sales.discount` gives "Total discount" |
| A price, a rate, a score, or a length of time | An average | `invoices.payment_days` gives "Average payment days" |
| The many side of a join | A distinct count | `sales.store_id` gives "Number of stores" |
| A date in the table | The time field, and a count of the rows | `sales.sale_date` gives "Number of sales" |
| Text with 2 to 100 distinct values, or a year | A dimension | `stores.region` |

**Evidence.** For each column, the first evidence that applies decides: a key, the 0/1 values, your answer about a word, the comment of the database, and then the type and the words of the name. If nothing applies, Folio proposes no metric. It does not guess.

**Snapshot tables.** Some tables have one row for each thing and each date. Example: `employee_months` has one row for each employee and month. A sum of the salaries over 24 months counts each person 24 times, so Folio proposes "Average salary" and no total. Money that adds up over the dates, such as revenue, sales, or cost, gets a total. Example: a table has one row for each store and day, with a revenue of $100, $120, and $80 on three days. Folio proposes "Total revenue", which is $300. A name or a comment with a word such as "inventory", "standard", or "ytd" gets the average.

**The model improves the draft.** If a model answers, it can give better labels, definitions, synonyms, an empty better direction, and up to 6 ratios of two metrics. Code checks each answer. The model cannot change a formula, a time field, or a join that code found.

- A label of the model replaces the label of code only if it keeps each subject word and adds no new one. It can use the words of the old label, the column, and the table, with units and currencies written out. Example: "Total amount eur" can become "Total amount in euros", but "Late rate" cannot become "Delivery rate".
- Any other label becomes a synonym. Example: "Attrition rate" becomes a synonym of "Leaver rate".
- Folio refuses a label or a synonym that names another table or the column of another metric. Example: "Number of customers" is no name for the number of deliveries. It also refuses a unit or a currency that the column does not have, such as pounds for `weight_kg`.
- Code writes the label of a ratio, for example "Freight charge per shipment". A label of the model replaces it by the same rules.
- The probe of the metric says what the model added or changed. Example: "The model added the names: Attrition rate, Turnover. The model says that lower is better." Read these words before you confirm the metric.

If the model does not answer, the run says "Names were not improved: the model did not answer", and the draft stays. Discovery never proposes a target, because a target is a business decision.

**Join suggestions of the model.** With `LR_DISCOVERY_SUGGEST_JOINS=true`, the model can also suggest a join for a column that code could not place. This is off by default, because only 7 of 17 suggestions were right in the discovery eval. **Confirm all** leaves out each suggested join.

**Words that Folio does not know.** The page lists the words that stopped a metric, with their columns. Example: `teu` in `shipments.teu`. Select what the word measures, for example "Quantity", and then select **Save**. The next discovery run uses your answer for every source. "Not a measure" stops the question and gives no metric. Your earlier answers are under **Your answers**, where you can change or remove them. Only an owner can answer.

**Which table a column points to.** The values of a column can be in the key of more than one table. Folio then chooses one table (see "How Folio finds joins"), and the page asks you about it. One question covers all columns with the same tables and the same choice of Folio. Example: 18 columns match `wlbpoint` (6,276 keys), `wellbore_coordinates` (6,303 keys), and `wellbore_npdid_overview` (6,303 keys).

1. Read the question before you confirm the joins.
2. Select the table that the columns point to. Folio's choice is already selected.
3. Select **Save**.
4. Run discovery again.

The next run proposes the join to your table and withdraws its older proposal to the other table. The rules are:

- If you give no answer, Folio uses its own choice. **Confirm all** then confirms that choice.
- Until that run, you cannot confirm the older join to the other table. Example: you save `wellbore_coordinates`, and the join to `wlbpoint` is still in the list. **Confirm all** leaves this join out and tells you to run discovery again. It also leaves out the metric that counts the column, because the next run gives this metric the name of your table. To confirm it, remove your answer first. A join that a person proposed is not held back.
- If you reject a join after a run, the question does not offer its table.
- If you save Folio's choice, the question closes too.
- An answer never changes a confirmed join. Folio does not ask about a column that has a confirmed join or a declared foreign key.
- If your table does not hold the values now, or if you rejected the join, Folio chooses again and asks again.
- Folio keeps the answer for each column of the source. A new column gets its own question.
- **Your answers** lists these answers too. You can change or remove each one. Only an owner can answer.

Folio then checks each item on the data:

- A relationship must have a unique key on its one side. Example: "stores.store_id is unique over 120 rows". If a key has duplicates, Folio drops the relationship and gives the count of duplicate keys.
- The values of a relationship must match. Example: "100% of sales.store_id match". Below 50%, Folio drops the relationship. Below 95%, Folio proposes it with a warning. If the count takes more than 20 seconds, the probe says that the values were not checked.
- If two joins connect the same tables, each join on another name gets a role. Example: `sales.ship_store_id` gives the join `sales_stores_ship`. A question about stores uses the join on `store_id`.
- If the metric of a ratio fails, the ratio fails too.
- Both parts of a ratio must be a sum or a count. This rule also holds for an imported ratio. Example: Folio drops "average order value per shipment", because an average is no part of a ratio.
- A metric compiles through the query engine and runs once with a limit of one row. The probe shows the metric label and the value. If the metric needs a dropped relationship, Folio drops the metric too.
- A column with a type that Folio cannot read (for example `BLOB` or `TIME`) is not proposed. The run lists it as dropped with the reason "unsupported type BLOB".

Each item that passes becomes a proposal. Nothing changes in the model until a person confirms it. **Confirm all** confirms in this order: sources, datasets, fields, relationships, metrics. It leaves out each join that the model suggested. Confirm such a join alone, after you read it. If you confirm one metric before its field, the page shows "Confirm sales.revenue first" and writes nothing. **Rename** changes the label of a field or a metric. The id does not change. The person who renames an item becomes its proposer, so another owner must confirm it. The page confirms only proposals from discovery or an import.

Discovery never moves a dataset of another source. If `sales` belongs to `duckdb_demo`, a run on a second source drops `sales` and each item that uses it, with the reason "sales belongs to source duckdb_demo". This rule needs a confirmed `sales`. If the tables of the first source are still pending, a run on a second source with the same table names replaces them. Confirm the proposals of the first source before you run discovery on the second source.

If you run discovery again, Folio keeps what a person confirmed. The rules are:

- A confirmed label, synonym, definition, format, better direction, target, or formula stays. Example: an owner names `fraud_rate` "Fraud share" and sets the target 0.02. A rerun drafts the label "Fraud rate" and no target. Folio proposes nothing.
- Discovery can fill an empty value. Example: if `revenue` has no better direction, a rerun can propose "higher".
- The catalog updates the type and the keys of a table.
- If a table has a new primary key, the old key stays only while its values are unique, because a confirmed join can need it. Example: a rebuilt `stores` table has the key `id`, and each `store_code` is there twice. The run lists `stores.store_code` as dropped with the reason "it has 12 duplicate keys". After you confirm the dataset, Folio refuses a question that needs the join on `store_code`. Without this rule, the join would count each sale twice.
- If the draft has a different formula for a confirmed metric, the page says "The confirmed formula stays for: revenue."
- If a metric, a join, or a column is in the model under another name, Folio does not add it again.
- If a pending item from an earlier run has another name for the same formula or join, the new item replaces it. If a person edited or renamed the pending item, or if a pending ratio uses it, the item keeps its name.
- If a new draft joins a column to another table, the new join replaces the older proposal of discovery. A proposal of a person stays.
- If you confirmed a join for a column, a rerun does not propose a second table for it while the confirmed table holds the values.
- If you reject a join, the next run can propose the next table that holds the values. Example: you reject the join from `payment.student_id` to `student`, and the next run proposes `student_profile`.
- Folio does not propose an item again after a person rejected it. To propose it again, send `include_rejected: true` to `POST /api/model/discover`.
- An item that is out of date cannot be confirmed. If a person changed the metric after the proposal, the confirm fails with "revenue changed after this was proposed." This rule applies to every proposal.

**Source with many tables.** A run reads at most `LR_DISCOVERY_MAX_TABLES` tables (default 100). It takes tables with joins first, then the largest tables. The run lists each table that it did not read.

**How Folio finds joins.** A declared foreign key always wins. For each other column, Folio uses these rules:

1. The names must match. Examples: `sales.store_id` and `stores.store_id`, or `vendor_id` and the table `vendor`. `UnitPrice` and `unit_price` are the same name.
2. A name with only technical words, such as `seq_no`, is no join column. A measure, such as `list_price`, is no join column either.
3. The key of the other table must hold at least 95% of the values.
4. If more than one table passes, the table with the fewest keys wins. But a table that holds fewer of the values never wins over a table that the column names. Example: `student` holds 100% of the values of `payment.student_id`, and the smaller table `student_profile` holds 96%. The join goes to `student`. The probe names the other tables: "These tables also hold the values: student_profile." The page also asks you which table is right, and your answer wins.
5. If no table passes, Folio proposes the table that the column names, from 50% of the values, with a warning.

**Limits of discovery.**

- Folio misses a join when the two names have no word in common. Example: `shipments.consignee` holds customer ids.
- Rule 4 can select a small table that holds the values by chance, or a table beside the right one with the same key. Answer the questions about tables, and read each join before you confirm it.
- Folio finds a join on more than one column only if the database declares it.
- A money column gets a sum only. Add "Average sale value" yourself, or accept a ratio from the model.
- A column of the type boolean gets a count and no rate, because the databases cannot average a boolean. A 0/1 column of numbers gets both.
- In a snapshot table, the count of a 0/1 column is correct for an event, such as `is_leaver`. For a state, such as `is_active`, it counts each thing one time for each date. Do not confirm that count.
- A table of daily totals, with one row for each store and day, looks like a snapshot table. Revenue, sales, and cost get a total there. Other columns, such as `amount`, `units`, or `visits`, get an average only. Add the total yourself.
- In a snapshot table, a running total gets a wrong total if its name and comment do not say so. Example: `revenue` that contains all revenue since January. Do not confirm that metric.
- Questions do not use a join from a table to itself, such as `employees.reports_to`.

### Check a source for changes

A database changes after you build the model. Select **Check for changes** on the model page to find the differences. The check makes no model call. It compares the tables and columns of the source with the model, and it changes nothing until an owner approves.

| Change in the source | What Folio proposes |
|---|---|
| A new column | A new field |
| A column with a new name | The same field, which reads the new column |
| A column that is gone | Retire the field, and each metric and join that needs it |
| A column with a new type | The same field with the new type |
| A table that is gone | Retire the dataset, its fields, and each metric and join that needs it |
| A new table | No proposal. A card on the home page tells you to run discovery. |

Example: a nightly load renames `sales.revenue` to `net_revenue`. The page shows "Column renamed? sales: revenue → net_revenue" and the effect "sales.revenue reads net_revenue in place of revenue". Select **Approve**. The id `sales.revenue` stays, so the metric `revenue` and its reports keep working.

A rename is a guess. Folio makes it when one column goes, one column comes, the types are the same, and the statistics are similar. If two new columns are possible, Folio makes no guess. If you reject a rename, the next check proposes a removal and a new column. If you reject another change, later checks do not show it. Select **Show rejected changes** to propose it again.

A change can move a question to another join. Example: `sales.store_id` is gone, and the join on `ship_store_id` stays. The text of the change then has the warning "questions about sales by stores then use the join sales_stores_ship in place of sales_stores, so their values can change". A new join from discovery has the same warning if it replaces a path. Folio makes the warning each time you open the page, so it follows your last decision. If two changes each retire a join, the warning names the join that stays after both.

One approval applies every effect in the list, or none of them. A report that uses a retired metric keeps its last checked values, and its change card says that the report could not update. Old editions stay correct, because each edition reads the model of its own time.

The first look at a source saves how the source looks now. A discovery run or a check is a first look. Later checks report what changed after that. If a column comes back, the next check withdraws the proposal. If a source shows no tables, the check stops with an error and proposes nothing.

To run the check on a timer, set `LR_SYNC_MINUTES` to a number of minutes. The default is 0 (off). The timer only proposes. The check does not look for new rows, and it does not refresh reports.

### Model files (Ossie)

Folio exports the confirmed model as an Apache Ossie document, version 0.2.0.dev0. Select **Export** on the model page, or call `GET /api/model/export`. Each metric has its SQL text, so other tools can read it. Folio keeps its typed metric (measure, label, format, and certification) in a `folio` entry of `custom_extensions`.

To import a document, open **Import** on the model page, paste the document, and select **Import document**. An import is one more source of proposals: Folio checks it, probes it, and a person confirms it. The import has these rules:

- The document is at most 1 MB and at most 32 levels deep. Its `version` must start with `0.2` or `0.3`. YAML anchors and aliases are not accepted.
- The person who imports a document is the proposer of its items, so another owner confirms them.
- A relationship must join columns of its two datasets. Two datasets cannot read the same table.
- A metric with only SQL text must be one aggregate over one dataset, with no subquery. Example: `sum(sales.revenue) filter (where sales.channel <> 'Online')`. Folio drops other metrics with the reason.
- An imported SQL metric stays uncertified, also when the document says that it is certified. An owner certifies it with `POST /api/model/metrics/{id}/certify` after a review of the SQL text.
- A key that the document does not state keeps its live value. Example: a document with no target for `gross_margin` does not remove the target.
- A field that holds an aggregate becomes a metric that is not certified. A ratio of two aggregates becomes three metrics. Example: `gross_margin` with the text `SUM(gross_profit) / SUM(revenue)` gives `gross_margin_numerator`, `gross_margin_denominator`, and the ratio `gross_margin`.
- In a 0.3 document, a text field with no dimension mark becomes a dimension when the source has 2 to 50 distinct values and more than twice as many rows.
- In the Postgres dialect, a ratio of two whole numbers is not imported. Postgres drops the decimals, and a Folio ratio keeps them. Cast one side to numeric in the document.
- Folio does not check the database part of a table name. Example: `retail.main.sales` reads `main.sales` of the selected source.
- A computed field must be one row expression over the columns of its dataset, with no aggregate and no subquery.

## Demo users

The demo has seeded users. The user selector is in the "Demo controls" disclosure on the home page and in the control rail of a report. It shows only when `LR_DEMO_MODE` is `true`. Folio has no real identity system.

| User | Role |
|---|---|
| `ana` | Author |
| `omar` | Owner |
| `priya` | Owner |
| `chidi` | Compliance |

The demo has two owners because of the four-eyes rule: the person who proposes a model change cannot confirm it. For example, if `omar` runs discovery, `priya` confirms the proposals.

## Measure a model

Measure a model:

```bash
LR_SMALL_MODEL=ollama/qwen2.5-coder:1.5b .venv/bin/python -m living_reports.evals.run --tier small --runs 3 --out results.json
```

The evaluator uses the demo source at moment 2 and the eval questions of the demo that `LR_DEMO` names (`living_reports/evals/questions_<demo>.yaml`). Add `--ladder` to measure the escalation ladder. Add `--limit 6` to use every sixth question as a sample. To measure on another source, add `--source <id>`. To seed the demo model on that source, add `--seed-source <id> --seed-dialect postgres --seed-schema public`.

The result has a `narration` summary: the sections that the model wrote, the sections that code wrote (`fallback_rate`), the drafts per section, the first drafts that passed, and the count of each draft outcome (`passed`, `code_check`, `judge`, `invalid_json`). Each item in `answers` keeps, for each draft, its outcome, its problems, and its readable text. The `routing` summary counts the answers that the decision model routed and the answers that the language model routed, and the correct answers of each.

An OpenAI reasoning model (`gpt-5`, `o1`, `o3`, `o4` names) gets `max_completion_tokens` and minimal reasoning effort, and no temperature. A `gpt-6` model gets `max_completion_tokens`, the reasoning effort `none`, and the temperature.

## Known limits

- **Accuracy is measured only on generated data, with single runs.** On the three demo datasets (94 questions), with a small hosted model as the writer and `d3:4b-q8_0` as the decision model, one run gave 92 correct answers. The decision model routed 61 questions, and all 61 were correct. Two misses remain: Folio refuses "Show revenue by category for 2025.", and it gives a wrong query for the monthly attrition rate of one job level in one department. No traced value was wrong in any run. The evals measure the routed query, not the quality of the narration. Section 9 of the technical report (`docs/papers/checked-narration.md`) gives the details. The older results are in `docs/living-reports-evals/`.
- **A model can answer with the wrong metric.** For "How many employees work in each region?", the small model returned order counts with an "Employee" title. The 7B model asked a clarifying question instead. A decision model (`LR_DECIDE_MODEL`) adds a relevance check, but its probabilities are not calibrated. Tune the thresholds with the evals before real use.
- **The 2B decision model is not reliable enough.** With `d3:2b-q8_0`, the probability that a question is answerable is below 0.2 for some real questions, for example 0.04 for "Break down orders by region." Folio then refuses the question. Use a 4B or larger decision model.
- **Code proves the numbers, not the sentences.** A model checks each sentence against the findings. It can accept a sentence that a finding does not support, for example a small overstatement such as "stood apart from its peers". Code rejects only the errors that it can define: a wrong number, a word of cause, a ratio used as a difference, and the wrong aggregate word.
- **The judge does not see the title or the heading.** Thus a wrong claim in a title, such as "Online leads revenue", gets no judge check. In a test, a 4B judge read plain labels such as "Trend over time." as stated facts and sent correct sections back to the writer.
- **A certified question can become a draft again.** If a definition that the question uses changes, the question is not current. The chip says "Definitions changed since". Then a selection asks the question again with one narration call. The new report is traced, but it is not verified until an owner publishes it.
- **A source without as-of reads cannot split a change.** Plain Postgres and DuckDB files have no as-of reads. Thus Folio cannot split a difference between two editions into new data and a new definition.
- **A Postgres source never uses the result cache.** Its data time is the server time, so each query runs again.
- **Conversational data connection is not built.** A person cannot connect a new data file through the conversation. Use the model page ("The model page").
- **Deployment is single-tenant.** Add a container or a microVM around the Deno process before any shared deployment.
- **Any user can close a thread.** The API rejects a second close (409) and a decision that states a value (422). It does not limit who can close a thread.
- **Permissions are for a demo.** The `X-LR-User` header selects the user, so it gives no real security. Keep the API on the local host. If `LR_DEMO_MODE` is `false`, the API rejects all data requests until a real identity provider exists.
- **Folio cannot explore some reports.** A report has no cube if it has more than 5,000 cube cells. A date bound that is not on day 1 of a month also stops the cube. A top query, such as the top 3 channels, stops the cube if the report has other queries. The cube reads only the rows of the widest report query, so it never shows rows that the report does not cover. It also reads one previous period of the same length, for the change and the compare tool. For a top query, it reads only the members that the query shows. If no single query covers all the others, the report has no cube. The filter row then says that exploration is off. Only a sum, a count, an average, or a ratio of two sums or counts can be re-aggregated. A metric on a dataset with no time field stops the cube, because the cube is monthly. For any other metric, the chart keeps its own data under a selection, with the note "Not filtered" and the reason.
- **A chip changes only simple filters.** The chips show and change filters with one member and one operator. A filter group (and, or) stays in the query, but no chip shows it.
- **Refreshed text can become stale.** A refresh updates values and charts, but it keeps the narration. The wording challenge reviews this text. The Evidence view says when a review of the words is older than the data.
