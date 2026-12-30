"""Keep what a person confirmed when a new draft arrives.

The rule of the context engine: the machine never changes a meaning that a person
confirmed. A draft from discovery can update a catalog fact (a key, a type) and can fill a
meaning that is empty. Everything else stays as it is live. A document that a person
imports is that person's statement, so it can change each key that it states.
"""
import json
from collections.abc import Iterable

from folio_graph import NodeChange, Proposal
from living_reports.reports.lineage import SYSTEM

FORMULA = ("measure", "ratio", "expression")
# A person's yes or no, and names that identify the node: a draft never fills them.
_NEVER_FILL = ("certified", "name", "dataset", "column", "table", "source_id", "role", *FORMULA)
RENAMED = "renamed to "


def _empty(value) -> bool:
    return value is None or value == "" or value == []


def _unique_keys(live: dict, draft: dict, primary: list[str]) -> list[list[str]]:
    """The live keys and the drafted ones. A replaced primary key stays a unique key, because
    a confirmed join can need it. ``discovery.run`` takes out a kept key that has duplicates."""
    keys = [k for k in (live.get("primary_key"), *(live.get("unique_keys") or [])) if k]
    keys += [k for k in draft.get("unique_keys") or [] if k not in keys]
    return [k for k in keys if k != primary]


def merge(
    kind: str, live: dict, draft: dict, unstated: set[str] | None = None
) -> tuple[dict, bool]:
    """The payload to propose over ``live``, and whether a different formula was left out.

    ``unstated`` is ``None`` for a draft of the machine. For a document it holds the keys
    that the document does not state: those keep their live value.
    """
    if unstated is not None:
        out = {**draft, **{k: live[k] for k in unstated if k in live}}
        if kind == "Dataset":
            out["unique_keys"] = _unique_keys(live, draft, out["primary_key"])
        return out, False
    out = dict(live)
    for key, value in draft.items():
        if key not in _NEVER_FILL and _empty(live.get(key)) and not _empty(value):
            out[key] = value
    if kind == "Source":
        out.update(draft)
    elif kind == "Dataset":
        out["primary_key"] = draft["primary_key"] or live["primary_key"]
        out["unique_keys"] = _unique_keys(live, draft, out["primary_key"])
    elif kind == "Field" and live.get("expression") is None:
        out["type"] = draft["type"]
    kept = kind == "MetricBinding" and _formula(live) != _formula(draft)
    return out, kept


def _formula(payload: dict) -> str:
    return json.dumps([payload.get(k) for k in FORMULA], sort_keys=True)


def _ends(p: dict) -> tuple:
    return (p["from_dataset"], p["to_dataset"], tuple(p["from_columns"]), tuple(p["to_columns"]))


def same_thing(change: NodeChange) -> tuple | None:
    """Equal for two changes that are one join or one formula under two names. ``None``: the id
    of the change is its only name."""
    if change.kind == "Relationship":
        return change.kind, _ends(change.payload)
    return (change.kind, _formula(change.payload)) if change.kind == "MetricBinding" else None


def align(
    changes: list[NodeChange], live, held: Iterable[NodeChange] = ()
) -> tuple[list[NodeChange], list[tuple[str, str, str]], dict[str, str]]:
    """Drafted changes under the names that the live model uses for the same things.

    Discovery names a thing after the catalog. The live model can use another name for it: a
    dataset imported as ``Sale``, a field whose column was renamed, a metric with the same
    formula. Without this step a rerun adds each of them a second time. ``held`` are pending
    joins and metrics whose names count too. Returns the changes, the dropped ones as ``(id,
    kind, reason)``, and the new id of each drafted id that stays.
    """
    nodes = {n.id: n for n in live.nodes()}

    def of(kind: str) -> list:
        return [n for n in nodes.values() if n.kind == kind]

    # Two sources can each have a table ``main.sales``.
    by_table = {(n.payload["source_id"], n.payload["table"]): n.id for n in of("Dataset")}
    by_column = {
        (n.payload["dataset"], n.payload["column"]): n
        for n in of("Field")
        if n.payload.get("expression") is None
    }
    by_ends = {_ends(n.payload): n.id for n in of("Relationship")}
    by_formula = {_formula(n.payload): n.id for n in of("MetricBinding")}
    for c in held:
        if c.kind == "Relationship":
            by_ends.setdefault(_ends(c.payload), c.id)
        elif c.kind == "MetricBinding":
            by_formula.setdefault(_formula(c.payload), c.id)
    datasets: dict[str, str] = {}
    members: dict[str, str] = {}
    gone: dict[str, str] = {}
    out: list[tuple[str, NodeChange]] = []  # the drafted id, and the change

    def drop(c: NodeChange, reason: str) -> None:
        gone[c.id] = reason
        dropped.append((c.id, c.kind, reason))

    dropped: list[tuple[str, str, str]] = []
    for c in changes:
        if c.kind != "Dataset":
            continue
        name = by_table.get((c.payload["source_id"], c.payload["table"]), c.id)
        datasets[c.id] = name
        node = nodes.get(name)
        if node is not None and node.kind == "Dataset" and node.payload["table"] != c.payload["table"]:
            gone[c.id] = f"{name} already reads {node.payload['table']}"
    for c in changes:
        if c.kind != "Field" or c.payload["dataset"] in gone:
            continue
        dataset, column = datasets.get(c.payload["dataset"], c.payload["dataset"]), c.payload["column"]
        same = by_column.get((dataset, column))
        members[c.id] = same.id if same is not None else f"{dataset}.{c.payload['name']}"
        node = nodes.get(members[c.id])
        if same is None and node is not None and node.kind == "Field":
            reads = "a computed column" if node.payload.get("expression") else node.payload["column"]
            gone[c.id] = f"{node.id} already reads {reads}"

    def member(ref: str | None) -> str | None:
        return members.get(ref, ref) if ref else ref

    for c in changes:
        p = dict(c.payload)
        if c.kind == "Dataset":
            refs = [c.id]
            new_id = p["name"] = datasets[c.id]
            if p.get("time_field"):
                p["time_field"] = member(f"{c.id}.{p['time_field']}").split(".", 1)[1]
        elif c.kind == "Field":
            refs = [p["dataset"], c.id]
            new_id = members.get(c.id, c.id)
            p["dataset"], p["name"] = new_id.split(".", 1)
        elif c.kind == "Relationship":
            refs = [p["from_dataset"], p["to_dataset"]]
            for end in ("from_dataset", "to_dataset"):
                p[end] = datasets.get(p[end], p[end])
            new_id = p["name"] = by_ends.get(_ends(p), c.id)
        elif c.kind == "MetricBinding" and p.get("measure"):
            m = dict(p["measure"])
            flt = m.get("filter")
            refs = [x for x in (m.get("dataset"), m.get("field"), flt and flt["member"]) if x]
            refs += [r.split(".")[0] for r in refs]
            m["field"], m["dataset"] = member(m.get("field")), datasets.get(m.get("dataset"), m.get("dataset"))
            if flt:
                m["filter"] = {**flt, "member": member(flt["member"])}
            p["measure"] = m
            new_id = p["name"] = by_formula.get(_formula(p), c.id)
        elif c.kind == "MetricBinding" and p.get("ratio"):
            refs = [p["ratio"]["numerator"], p["ratio"]["denominator"]]
            p["ratio"] = {k: members.get(v, v) for k, v in p["ratio"].items()}
            new_id = p["name"] = by_formula.get(_formula(p), c.id)
        else:
            refs, new_id = [], c.id
        why = next((gone[r] for r in refs if r in gone), None)
        if why is not None:
            drop(c, why)
            continue
        if c.kind == "MetricBinding":
            members[c.id] = new_id  # a ratio names its parts by metric id
        out.append((c.id, NodeChange(id=new_id, kind=c.kind, payload=p)))
    # Two drafted items can be one live thing (two names for one formula): the first stays.
    unique: dict[str, NodeChange] = {}
    renamed: dict[str, str] = {}
    for drafted, c in out:
        if c.id not in unique:
            unique[c.id], renamed[drafted] = c, c.id
    return list(unique.values()), dropped, renamed


def rejected_proposals(graph) -> list[Proposal]:
    """What a person rejected. A rename and a replaced item are not rejections."""
    return [
        p for p in graph.backend.proposals("rejected")
        if p.decided_by != SYSTEM and not (p.note or "").startswith(RENAMED)
    ]


def rejected_changes(graph) -> list:
    """The changes that a person rejected."""
    return [p.change for p in rejected_proposals(graph)]


def rejected_payloads(graph) -> set[str]:
    """The key of each change that a person rejected."""
    return {change_key(c) for c in rejected_changes(graph)}


def change_key(change) -> str:
    return change.model_dump_json() if not isinstance(change, NodeChange) else json.dumps(
        [change.id, change.kind, change.payload], sort_keys=True
    )
