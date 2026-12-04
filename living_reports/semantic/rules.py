"""Rules across nodes that one payload cannot check alone.

A payload model checks its own fields. These rules need other nodes: the type of the field a
metric adds up, the metrics a ratio names, the names of the other metrics. ``FolioGraph``
runs them when it confirms a model node, and refuses the change when a problem names that
node. A problem that names only other nodes does not block it, so an older problem in a
stored graph never blocks every later change.

Each rule holds whatever the order of confirmation (discovery confirms datasets before
fields, fields before metrics): a rule that needs a node that is not there yet does not run.
"""
from dataclasses import dataclass

from living_reports.semantic.model import SemanticModel

NUMBER_TYPES = ("integer", "decimal")
TIME_TYPES = ("date", "datetime")
# The types each aggregate can read. count and count_distinct read any type.
_AGG_TYPES = {"sum": NUMBER_TYPES, "avg": NUMBER_TYPES, "min": NUMBER_TYPES + TIME_TYPES,
              "max": NUMBER_TYPES + TIME_TYPES}


@dataclass(frozen=True)
class Problem:
    ids: tuple[str, ...]  # the node ids the problem names
    text: str


def _types(model: SemanticModel) -> list[Problem]:
    members = model.members
    out = []
    for metric in model.metrics:
        m = metric.measure
        allowed = _AGG_TYPES.get(m.agg) if m else None
        field = members.get(m.field) if m and m.field else None
        if allowed and field and field.type not in allowed:
            out.append(Problem((metric.id, field.id),
                               f"{metric.id} uses {m.agg} on {field.id}, a {field.type} field"))
    for field in members.values():
        if field.dimension and field.dimension.is_time and field.type not in TIME_TYPES:
            out.append(Problem((field.id,), f"{field.id} is a time dimension but a {field.type} field"))
    for dataset in model.datasets:
        field = members.get(f"{dataset.name}.{dataset.time_field}") if dataset.time_field else None
        if field and field.type not in TIME_TYPES:
            out.append(Problem((dataset.name, field.id),
                               f"The time field of {dataset.name} is {field.id}, a {field.type} field"))
    return out


def _cycles(model: SemanticModel) -> list[Problem]:
    parts = {m.id: (m.ratio.numerator, m.ratio.denominator) for m in model.metrics if m.ratio}
    out = []
    for start in parts:
        stack, seen = [(start, (start,))], set()
        while stack:
            at, path = stack.pop()
            for nxt in parts.get(at, ()):
                if nxt == start:
                    out.append(Problem(path, f"{start} refers to itself through {' / '.join(path)}"))
                    stack.clear()
                    break
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append((nxt, (*path, nxt)))
    return out


def _key(name: str) -> str:
    """A name as the router compares it: lower case, one space between words."""
    return " ".join(name.split()).lower()


def _names(model: SemanticModel) -> list[Problem]:
    """A name (label or synonym) must point to one metric: the router matches metrics by name."""
    owners: dict[str, set[str]] = {}
    for metric in model.metrics:
        for name in (metric.label, *metric.synonyms):
            if _key(name):
                owners.setdefault(_key(name), set()).add(metric.id)
    for field in model.members.values():
        if field.dimension is None:
            continue
        for name in (field.label, *field.synonyms):
            if _key(name) in owners:
                owners[_key(name)].add(field.id)
    return [Problem(tuple(sorted(ids)), f'The name "{name}" belongs to {", ".join(sorted(ids))}')
            for name, ids in owners.items() if len(ids) > 1]


def problems(model: SemanticModel) -> list[Problem]:
    return [*_types(model), *_cycles(model), *_names(model)]
