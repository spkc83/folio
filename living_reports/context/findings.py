"""Compare a catalog with the live model: one finding for each change in the source.

A finding holds every graph change that it needs, so a person decides once. A renamed column
updates the field, the joins, and the keys together. A column that is gone retires the field
and each metric and join that cannot run without it.
"""
from dataclasses import dataclass, field
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from folio_graph import Node, NodeChange, RetireChange
from living_reports.context.memory import Memory, SeenColumn
from living_reports.discovery.merge import change_key
from living_reports.semantic.kinds import (
    IDENTIFIER,
    DimensionSpec,
    FieldPayload,
    MetricBindingPayload,
)
from living_reports.semantic.projections import _metric_refs
from living_reports.sources.base import Catalog

Change = NodeChange | RetireChange
FindingKind = Literal["new_column", "renamed_column", "removed_column", "changed_type",
                      "new_table", "removed_table"]
NULL_RATE_GAP = 0.05
DISTINCT_GAP = 0.2


@dataclass
class Finding:
    kind: FindingKind
    title: str
    detail: str
    subject: dict[str, str]
    changes: list[Change] = field(default_factory=list)  # the main change first


def expression_columns(payload: dict) -> set[str]:
    """The columns that a computed field reads."""
    e = payload.get("expression")
    if not e:
        return set()
    try:
        return {c.name for c in sqlglot.parse_one(e["sql"], read=e["dialect"]).find_all(exp.Column)}
    except SqlglotError:
        return set()


def _renamed_sql(expression: dict, old: str, new: str) -> dict:
    tree = sqlglot.parse_one(expression["sql"], read=expression["dialect"])
    for column in tree.find_all(exp.Column):
        if column.name == old:
            column.set("this", exp.to_identifier(new, quoted=column.this.args.get("quoted")))
    return {**expression, "sql": tree.sql(dialect=expression["dialect"])}


def _alike(old: SeenColumn, new: SeenColumn) -> bool:
    """The same data under another name, as far as the statistics can say."""
    if old.type is None or old.type != new.type:
        return False
    if old.null_rate is not None and new.null_rate is not None:
        if abs(old.null_rate - new.null_rate) > NULL_RATE_GAP:
            return False
    if old.distinct_count and new.distinct_count:
        gap = abs(old.distinct_count - new.distinct_count)
        if gap > DISTINCT_GAP * max(old.distinct_count, new.distinct_count):
            return False
    if None not in (old.min, old.max) and (old.min, old.max) == (new.min, new.max):
        return True
    a, b = set(old.samples), set(new.samples)
    return bool(a and b) and len(a & b) * 2 >= min(len(a), len(b))


class _Model:
    """The live payloads of one source. An edit is seen by the edits after it, so two
    findings that change one node build on each other."""

    def __init__(self, nodes: list[Node], source_id: str):
        self.datasets = {n.id: dict(n.payload) for n in nodes
                         if n.kind == "Dataset" and n.payload["source_id"] == source_id}
        self.fields = {n.id: dict(n.payload) for n in nodes
                       if n.kind == "Field" and n.payload["dataset"] in self.datasets}
        self.relationships = {
            n.id: dict(n.payload) for n in nodes if n.kind == "Relationship"
            and {n.payload["from_dataset"], n.payload["to_dataset"]} & self.datasets.keys()
        }
        self.metrics = {n.id: _metric_refs(MetricBindingPayload(**n.payload))
                        for n in nodes if n.kind == "MetricBinding"}

    def plain(self, dataset: str) -> dict[str, list[str]]:
        """Column -> the fields that read it directly."""
        out: dict[str, list[str]] = {}
        for i, p in self.fields.items():
            if p["dataset"] == dataset and p.get("expression") is None:
                out.setdefault(p["column"], []).append(i)
        return out

    def computed(self, dataset: str, column: str) -> list[str]:
        return [i for i, p in self.fields.items()
                if p["dataset"] == dataset and column in expression_columns(p)]

    def columns(self, dataset: str) -> set[str]:
        """Every column that the model needs from the dataset's table."""
        out = set(self.plain(dataset))
        for p in self.fields.values():
            if p["dataset"] == dataset:
                out |= expression_columns(p)
        for p in self.relationships.values():
            for end in ("from", "to"):
                if p[f"{end}_dataset"] == dataset:
                    out |= set(p[f"{end}_columns"])
        return out

    def rename(self, dataset: str, old: str, new: str) -> list[Change]:
        ids = self.plain(dataset).get(old, [])
        out: list[Change] = []
        for i in ids:
            self.fields[i]["column"] = new
            out.append(NodeChange(id=i, kind="Field", payload=dict(self.fields[i])))
        for i in self.computed(dataset, old):
            p = self.fields[i]
            p["expression"] = _renamed_sql(p["expression"], old, new)
            out.append(NodeChange(id=i, kind="Field", payload=dict(p)))

        def swap(columns: list[str]) -> list[str]:
            return [new if c == old else c for c in columns]

        d = self.datasets[dataset]
        edited = {**d, "primary_key": swap(d["primary_key"]),
                  "unique_keys": [swap(k) for k in d["unique_keys"]]}
        if edited != d:
            self.datasets[dataset] = edited
            out.append(NodeChange(id=dataset, kind="Dataset", payload=edited))
        for i, p in self.relationships.items():
            edited = dict(p)
            for end in ("from", "to"):
                if p[f"{end}_dataset"] == dataset:
                    edited[f"{end}_columns"] = swap(p[f"{end}_columns"])
            if edited != p:
                self.relationships[i] = edited
                out.append(NodeChange(id=i, kind="Relationship", payload=edited))
        return out

    def remove_column(self, dataset: str, column: str) -> list[Change]:
        fields = [*self.plain(dataset).get(column, []), *self.computed(dataset, column)]
        joins = [i for i, p in self.relationships.items() for end in ("from", "to")
                 if p[f"{end}_dataset"] == dataset and column in p[f"{end}_columns"]]
        out = self._retire(fields, joins, [])
        d = self.datasets[dataset]
        names = {i.split(".", 1)[1] for i in fields}
        edited = {
            **d,
            "primary_key": [] if column in d["primary_key"] else d["primary_key"],
            "unique_keys": [k for k in d["unique_keys"] if column not in k],
            "time_field": None if d["time_field"] in names else d["time_field"],
        }
        if edited != d:
            self.datasets[dataset] = edited
            out.append(NodeChange(id=dataset, kind="Dataset", payload=edited))
        return out

    def remove_dataset(self, dataset: str) -> list[Change]:
        fields = [i for i, p in self.fields.items() if p["dataset"] == dataset]
        joins = [i for i, p in self.relationships.items()
                 if dataset in (p["from_dataset"], p["to_dataset"])]
        return self._retire(fields, joins, [dataset])

    def _retire(self, fields: list[str], joins: list[str], datasets: list[str]) -> list[Change]:
        gone = {*fields, *datasets}
        metrics: list[str] = []
        while found := [i for i, refs in self.metrics.items()
                        if i not in metrics and gone & {r for part in refs for r in part}]:
            metrics += found
            gone |= set(found)
        out: list[Change] = []
        for kind, ids, pool in (("Dataset", datasets, self.datasets), ("Field", fields, self.fields),
                                ("Relationship", joins, self.relationships),
                                ("MetricBinding", metrics, self.metrics)):
            for i in dict.fromkeys(ids):
                if i in pool:
                    del pool[i]
                    out.append(RetireChange(id=i, kind=kind))
        return out


def modeled_columns(nodes: list[Node], source_id: str) -> dict[str, dict[str, str]]:
    """Table -> the columns that the live model reads -> the live type ("" when no plain field
    gives one)."""
    model = _Model(nodes, source_id)
    out: dict[str, dict[str, str]] = {}
    for name, d in model.datasets.items():
        plain = model.plain(name)
        out.setdefault(d["table"], {}).update(
            {c: model.fields[plain[c][0]]["type"] if c in plain else "" for c in model.columns(name)}
        )
    return out


def _also(changes: list[Change]) -> str:
    """The other things that a removal takes with it, for the detail text."""
    names = {"MetricBinding": "metric", "Relationship": "join", "Field": "field"}
    others = [f"the {names[c.kind]} {c.id}" for c in changes[1:]
              if isinstance(c, RetireChange) and c.kind in names]
    if not others:
        return ""
    shown = ", ".join(others[:6]) + (f", and {len(others) - 6} more" if len(others) > 6 else "")
    return f" It also retires {shown}."


def find(nodes: list[Node], catalog: Catalog, memory: Memory, rejected: set[str]) -> list[Finding]:
    """Every difference that a person must decide. ``memory`` already includes ``catalog``."""
    model = _Model(nodes, catalog.source_id)
    now = {t.table: {c.name: c for c in t.columns} for t in catalog.tables}
    out: list[Finding] = []
    for name in sorted(model.datasets):
        table = model.datasets[name]["table"]
        if table not in now:
            changes = model.remove_dataset(name)
            out.append(Finding(
                "removed_table", f"Table removed: {table}",
                f"The source no longer has it. Approve to retire {name}.{_also(changes)}",
                {"dataset": name}, changes))
            continue
        out += _columns(model, name, now[table], memory, rejected)
    known = {d["table"] for d in model.datasets.values()}
    for table in sorted(now.keys() - known):
        if memory.tables[table].first_seen == memory.checked_at and memory.is_new(memory.checked_at):
            out.append(Finding("new_table", f"New table: {table}",
                               "Run discovery on the model page to add it.", {"table": table}))
    return _joined(out)


def _columns(model: _Model, name: str, now: dict, memory: Memory, rejected: set[str]) -> list[Finding]:
    """The findings on the columns of one dataset."""
    table = model.datasets[name]["table"]
    seen = memory.tables[table].columns
    needed = model.columns(name)
    gone = sorted(needed - now.keys())
    added = [c for c in now if c not in needed and memory.is_new(seen[c].first_seen)
             and seen[c].type is not None and IDENTIFIER.match(c)]
    out: list[Finding] = []
    pairs = {g: [a for a in added if g in seen and seen[a].first_seen > seen[g].last_seen
                 and _alike(seen[g], seen[a])] for g in gone}
    for g, matches in pairs.items():
        # Two possible matches are no evidence for either one.
        if len(matches) != 1 or sum(matches[0] in m for m in pairs.values()) != 1:
            continue
        a = matches[0]
        fields = model.plain(name).get(g, [])
        if fields:
            main = NodeChange(id=fields[0], kind="Field",
                              payload={**model.fields[fields[0]], "column": a})
            if change_key(main) in rejected:
                continue  # a person said that this is not a rename
        changes = model.rename(name, g, a)
        added.remove(a)
        gone.remove(g)
        out.append(Finding(
            "renamed_column", f"Column renamed? {name}: {g} → {a}",
            f"{g} is gone, and the new column {a} has the same type and similar values. Approve to "
            f"read {a} in its place. The metrics and reports that use it stay.",
            {"dataset": name, "column": a, "old_column": g}, changes))
    for g in gone:
        changes = model.remove_column(name, g)
        if changes:
            out.append(Finding(
                "removed_column", f"Column removed: {name}.{g}",
                f"The source no longer has it. Approve to retire it.{_also(changes)}",
                {"dataset": name, "column": g}, changes))
    for a in added:
        payload = FieldPayload(name=a, dataset=name, column=a, type=seen[a].type,
                               dimension=DimensionSpec())
        if f"{name}.{a}" in model.fields:
            continue  # the name belongs to a field that reads another column
        out.append(Finding(
            "new_column", f"New column: {a}", "Approve it to make a new breakdown available.",
            {"column": a, "dataset": name},
            [NodeChange(id=f"{name}.{a}", kind="Field", payload=payload.model_dump(mode="json"))]))
    for column, ids in sorted(model.plain(name).items()):
        if column not in now or column not in seen:
            continue
        new, known = seen[column].type, seen[column].known_type
        stale = [i for i in ids if model.fields[i]["type"] != new]
        if new == known or not stale:
            continue
        if new is None:
            out.append(Finding(
                "changed_type", f"Type changed: {name}.{column}",
                f"The new type {now[column].source_type} is one that Folio cannot read. "
                "Change the column in the source, or retire the metrics that use it.",
                {"dataset": name, "column": column}))
            continue
        changes = []
        for i in stale:
            old = model.fields[i]["type"]
            model.fields[i]["type"] = new
            changes.append(NodeChange(id=i, kind="Field", payload=dict(model.fields[i])))
        out.append(Finding(
            "changed_type", f"Type changed: {name}.{column}",
            f"It was {old}, and it is now {new}. Approve to use the new type.",
            {"dataset": name, "column": column}, changes))
    return out


def _joined(findings: list[Finding]) -> list[Finding]:
    """Findings that change one node become one finding: two proposals for one node would each
    undo the other. The later payload already holds the earlier edit."""
    out: list[Finding] = []
    for f in findings:
        ids = {c.id for c in f.changes}
        touching = [o for o in out if ids & {c.id for c in o.changes}]
        if not touching:
            out.append(f)
            continue
        first, *rest = touching
        for other in [*rest, f]:
            merged = {c.id: c for c in first.changes}
            for c in other.changes:
                if not isinstance(merged.get(c.id), RetireChange):
                    merged[c.id] = c
            first.changes = list(merged.values())
            first.title += f"; {other.title}"
            first.detail += f" {other.detail}"
        out = [o for o in out if not any(o is r for r in rest)]
    return out
