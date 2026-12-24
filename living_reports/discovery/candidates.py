"""Relationship candidates from a catalog: declared foreign keys, then name matches.

A name match is a hint for the model and for a person, never a fact. Every relationship
that reaches the graph passes a probe on the real data first: its one side is unique, and
its values match.
"""
from typing import Literal

from pydantic import BaseModel

from living_reports.sources.base import Catalog, ColumnInfo, TableInfo

DECLARED = 1.0
NAME_MATCH = 0.6
SUFFIX_MATCH = 0.4


class RelationshipCandidate(BaseModel):
    name: str
    from_dataset: str
    to_dataset: str
    from_columns: list[str]
    to_columns: list[str]
    confidence: float
    origin: Literal["declared", "name"]


def is_unique(table: TableInfo, column: ColumnInfo) -> bool:
    """A declared key, or a column that the exact check found unique. The estimated distinct
    count is no evidence: a unique column of 120 rows can have an estimate of 121."""
    return declared_key(table, column) or column.unique is True


def declared_key(table: TableInfo, column: ColumnInfo) -> bool:
    return table.primary_key == [column.name] or [column.name] in table.unique_keys


def _id_names(table: str) -> set[str]:
    """The names that another table gives to this table's ``id``."""
    return {f"{stem}_id" for stem in (table, table.removesuffix("s"))}


def _suffixes(column: str) -> list[str]:
    """``ship_store_id`` -> ``store_id``. One word is no suffix: ``id`` or ``name`` would
    match a column of almost every table."""
    words = column.split("_")
    return ["_".join(words[i:]) for i in range(1, len(words) - 1)]


def join_role(from_columns: list[str], to_dataset: str, to_columns: list[str]) -> str | None:
    """What the many side calls this join: ``ship`` for ``ship_store_id`` -> ``store_id``.

    ``None`` when each column has the name of the key itself. A column with an unrelated
    name is its own role.
    """
    for column, key in zip(from_columns, to_columns):
        names = {key} | (_id_names(to_dataset) if key == "id" else set())
        if column in names:
            continue
        roles = [column.removesuffix(f"_{n}") for n in sorted(names - {"id"}, key=len, reverse=True)
                 if column.endswith(f"_{n}")]
        return next((r for r in roles if r), column)
    return None


def _targets(catalog: Catalog) -> tuple[dict[str, list[TableInfo]], dict[str, list[TableInfo]]]:
    """Indexes built once, so a match is a lookup and the work grows with the columns.

    ``same``: column name -> tables whose primary key is that column or that have a unique
    column of that name. ``ident``: ``<table>_id`` (singular or plural) -> tables with a
    unique ``id``.
    """
    same: dict[str, list[TableInfo]] = {}
    ident: dict[str, list[TableInfo]] = {}
    for t in catalog.tables:
        names = [c.name for c in t.columns if is_unique(t, c)]
        for name in names:
            same.setdefault(name, []).append(t)
        if "id" in names:
            for name in _id_names(t.name):
                ident.setdefault(name, []).append(t)
    return same, ident


def relationship_candidates(catalog: Catalog) -> list[RelationshipCandidate]:
    """Declared keys first (confidence 1.0), then equal names (0.6), then names that only end
    with the key's name (0.4), by name within each."""
    names = {t.table: t.name for t in catalog.tables}
    found: dict[str, RelationshipCandidate] = {}
    declared: set[tuple[str, str, tuple[str, ...]]] = set()

    def add(c: RelationshipCandidate) -> None:
        name = c.name if c.name not in found else f"{c.name}_{'_'.join(c.from_columns)}"
        found[name] = c.model_copy(update={"name": name})

    for table in catalog.tables:
        for fk in table.foreign_keys:
            to = names.get(fk.to_table)
            if to is None:
                continue
            declared.add((table.name, to, tuple(fk.columns)))
            add(RelationshipCandidate(
                name=f"{table.name}_{to}", from_dataset=table.name, to_dataset=to,
                from_columns=list(fk.columns), to_columns=list(fk.to_columns),
                confidence=DECLARED, origin="declared",
            ))
    same, ident = _targets(catalog)
    matched: set[tuple[str, str, str]] = set()

    def match(table: TableInfo, column: str, key: str, confidence: float) -> None:
        targets = [(t, [key]) for t in same.get(key, [])]
        targets += [(t, ["id"]) for t in ident.get(key, [])]
        for target, to_columns in targets:
            join = (table.name, target.name, column)
            if target is table or join in matched or (*join[:2], (column,)) in declared:
                continue
            matched.add(join)
            add(RelationshipCandidate(
                name=f"{table.name}_{target.name}", from_dataset=table.name,
                to_dataset=target.name, from_columns=[column], to_columns=to_columns,
                confidence=confidence, origin="name",
            ))

    # All equal names first, so the equal name gets the plain relationship name.
    for table in catalog.tables:
        for column in table.columns:
            if column.name != "id":  # a table's own id names that table, not another one
                match(table, column.name, column.name, NAME_MATCH)
    for table in catalog.tables:
        for column in table.columns:
            for key in _suffixes(column.name):
                match(table, column.name, key, SUFFIX_MATCH)
    return sorted(found.values(), key=lambda c: (-c.confidence, c.name))
