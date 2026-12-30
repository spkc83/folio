"""Which table does a column point to? An owner says it when more than one table holds its values.

A run stores the tables of each such column, the choice of code first (``choose_joins``). An
answer is stored for each column, so a new column gets its own question and the other answers
stay. A question covers the columns with the same tables and the same choice of code.
"""
from datetime import datetime

from pydantic import BaseModel

from folio_graph import NodeChange, Proposal
from living_reports.discovery.answers import last_run
from living_reports.discovery.candidates import ParentOption
from living_reports.discovery.merge import rejected_proposals
from living_reports.reports.lineage import MACHINES, proposers_of
from living_reports.store import Store

Column = tuple[str, str]  # table and column, by their names in the catalog


class TableColumn(BaseModel):
    table: str
    column: str


class ParentChoice(TableColumn):
    """A column whose values are in the key of more than one table."""

    options: list[ParentOption]


class ParentQuestion(BaseModel):
    columns: list[TableColumn]
    options: list[ParentOption]
    # What code chooses with no answer. ``None``: the last run found no choice for the columns.
    choice: str | None
    answer: str | None = None
    by: str | None = None
    at: datetime | None = None


class ParentQuestions(BaseModel):
    open: list[ParentQuestion]
    answered: list[ParentQuestion]


def _choices(store: Store, source_id: str) -> dict[Column, list[ParentOption]]:
    """The tables of each column that had more than one in the last discovery run.

    A table whose join a person rejected after that run is not one of them: the next run
    does not use it. The run itself left out what was rejected before it.
    """
    run = last_run(store, source_id)
    found = [ParentChoice(**c) for c in run.get("parent_choices", [])]
    if not found:
        return {}
    since = datetime.fromisoformat(run["started_at"]) if "started_at" in run else None
    datasets = _datasets(store)
    rejected = {_join(p.change, datasets) for p in rejected_proposals(store.graph)
                if since and p.decided_at and p.decided_at >= since}
    # A join that is proposed again is open again.
    rejected -= {_join(p.change, datasets) for p in store.graph.pending()}
    return {(c.table, c.column): [o for o in c.options if (
        source_id, (c.table, c.column), o.table) not in rejected] for c in found}


def _datasets(store: Store) -> dict[str, tuple[str, str]]:
    """The source and the catalog name of the table of each dataset, live or pending."""
    payloads = {p.change.id: p.change.payload for p in store.graph.pending()
                if isinstance(p.change, NodeChange) and p.change.kind == "Dataset"}
    payloads |= {n.id: n.payload for n in store.graph.slice().nodes("Dataset")}
    return {i: (p["source_id"], p["table"].rsplit(".", 1)[-1]) for i, p in payloads.items()}


def _join(change, datasets: dict[str, tuple[str, str]]) -> tuple[str, Column, str] | None:
    """The source, the column and the parent of a proposed join on one column."""
    if not isinstance(change, NodeChange) or change.kind != "Relationship":
        return None
    p = change.payload
    if len(p["from_columns"]) != 1 or not {p["from_dataset"], p["to_dataset"]} <= datasets.keys():
        return None
    source_id, table = datasets[p["from_dataset"]]
    return source_id, (table, p["from_columns"][0]), datasets[p["to_dataset"]][1]


def _answers(store: Store, source_id: str) -> dict[Column, tuple[str, str, str]]:
    """Each answered column: the parent, the person and the time."""
    return {(t, c): (parent, by, at) for t, c, parent, by, at in store.rows(
        "SELECT table_name, column_name, parent, by, at FROM discovery_parents "
        "WHERE source_id = ? ORDER BY table_name, column_name", (source_id,))}


def _confirmed(live, source_id: str) -> dict[Column, str]:
    """The parent of each column that has a confirmed join, by the table names of the catalog."""
    tables = {n.id: n.payload["table"].rsplit(".", 1)[-1] for n in live.nodes("Dataset")
              if n.payload["source_id"] == source_id}
    return {(tables[p["from_dataset"]], p["from_columns"][0]): tables[p["to_dataset"]]
            for n in live.nodes("Relationship") if len((p := n.payload)["from_columns"]) == 1
            and {p["from_dataset"], p["to_dataset"]} <= tables.keys()}


def picks(store: Store, live, source_id: str) -> dict[Column, str]:
    """The parent that each column must get when its values allow it. A confirmed join comes
    before an answer, so no answer adds a second parent to it."""
    answered = {column: a[0] for column, a in _answers(store, source_id).items()}
    return answered | _confirmed(live, source_id)


def answer_parent(
    store: Store, source_id: str, columns: list[TableColumn], parent: str, by: str
) -> None:
    """Store ``parent`` for each column. The caller checks the owner role."""
    if not columns:
        raise ValueError("Give at least one column")
    choices = _choices(store, source_id)
    for c in columns:
        if parent not in {o.table for o in choices.get((c.table, c.column), [])}:
            raise ValueError(f"{parent} is not one of the tables that Folio found for "
                             f"{c.table}.{c.column}. Run discovery again")
    at = store.ts(store.now())
    with store.transaction():
        for c in columns:
            store.execute("INSERT OR REPLACE INTO discovery_parents VALUES (?, ?, ?, ?, ?, ?)",
                          (source_id, c.table, c.column, parent, by, at))


def forget_parent(store: Store, source_id: str, columns: list[TableColumn]) -> None:
    """Remove the answers for these columns. The caller checks the owner role."""
    with store.transaction():
        for c in columns:
            store.execute("DELETE FROM discovery_parents WHERE source_id = ? AND table_name = ? "
                          "AND column_name = ?", (source_id, c.table, c.column))


def contradicted(store: Store, proposals: list[Proposal]) -> dict[str, str]:
    """Why each of these joins must wait, by proposal id: an owner chose another table for its
    column, and no discovery run used that answer yet.

    The next run withdraws such a join. It keeps a join that a person proposed, so an answer
    does not hold that one back. An answer whose table is no option now holds nothing back.
    """
    joins = [p for p in proposals if isinstance(p.change, NodeChange)
             and p.change.kind == "Relationship" and set(proposers_of(store, p)) <= {*MACHINES}]
    if not joins or store.row("SELECT 1 FROM discovery_parents LIMIT 1") is None:
        return {}
    datasets, live = _datasets(store), store.graph.slice()
    found = {p.id: join for p in joins if (join := _join(p.change, datasets))}
    chosen = {s: _open_answers(store, live, s) for s in {join[0] for join in found.values()}}
    return {pid: f"An owner chose {answer} for {'.'.join(column)}. Run discovery again to get "
                 "that join, or remove the answer"
            for pid, (source_id, column, parent) in found.items()
            if (answer := chosen[source_id].get(column)) and answer != parent}


def named_after(store: Store, held, pending: list[Proposal]) -> set[str]:
    """The pending metrics that go with the ``held`` joins, by proposal id: the count of the
    column of such a join, which has the name of the old table ("Number of employees"), and a
    ratio that uses this count. Only items of a machine: the next run gives those a new name."""
    columns = {f"{p.change.payload['from_dataset']}.{p.change.payload['from_columns'][0]}"
               for p in pending if p.id in held}
    metrics = [p for p in pending if columns and isinstance(p.change, NodeChange)
               and p.change.kind == "MetricBinding"
               and set(proposers_of(store, p)) <= {*MACHINES}]
    counts = {p.change.id: p.id for p in metrics if (m := p.change.payload.get("measure"))
              and m["agg"] == "count_distinct" and m["field"] in columns}
    return {*counts.values(), *(p.id for p in metrics if counts.keys() & set(
        (p.change.payload.get("ratio") or {}).values()))}


def _open_answers(store: Store, live, source_id: str) -> dict[Column, str]:
    """The answers that the next run can use: the table is an option, and no join is confirmed."""
    choices, confirmed = _choices(store, source_id), _confirmed(live, source_id)
    return {column: parent for column, (parent, _, _) in _answers(store, source_id).items()
            if column not in confirmed
            and parent in {o.table for o in choices.get(column, [])}}


def questions(store: Store, source_id: str) -> ParentQuestions:
    """The open questions, the one of the most columns first, and the answers, the newest first.

    An answer closes a question only while its table is one of the options, and a confirmed
    join closes it too.
    """
    choices, answers = _choices(store, source_id), _answers(store, source_id)
    confirmed = _confirmed(store.graph.slice(), source_id)

    def grouped(columns: dict[Column, tuple]) -> list[ParentQuestion]:
        groups: dict[tuple, ParentQuestion] = {}
        for (table, column), (answer, by, at) in columns.items():
            options = choices.get((table, column), [])
            choice = options[0].table if options else None
            key = (frozenset(o.table for o in options), choice, answer, by, at)
            groups.setdefault(key, ParentQuestion(
                columns=[], options=options, choice=choice, answer=answer, by=by, at=at,
            )).columns.append(TableColumn(table=table, column=column))
        return list(groups.values())

    asked = {c: (None, None, None) for c, options in choices.items()
             if len(options) > 1 and c not in confirmed
             and (c not in answers or answers[c][0] not in {o.table for o in options})}
    return ParentQuestions(
        open=sorted(grouped(asked), key=lambda q: -len(q.columns)),
        answered=sorted(grouped(answers), key=lambda q: q.at, reverse=True))
