"""Relationship candidates from a catalog: declared foreign keys, then name matches.

A name match is a hint, never a fact. ``probe.choose_joins`` compares the values and keeps
at most one parent for each column. Names are compared by their words, so ``CustomerID``
and ``customer_id`` are equal.
"""
from collections.abc import Iterable
from itertools import chain, count
from typing import Literal

from pydantic import BaseModel

from living_reports.discovery.words import MEASURES, Words, load_words, split
from living_reports.sources.base import Catalog, ColumnInfo, TableInfo

DECLARED = 1.0
NAME_MATCH = 0.6
SUFFIX_MATCH = 0.4


class ParentOption(BaseModel):
    """A table whose key holds the values of a column, and the size of that key."""

    table: str
    keys: int


class RelationshipCandidate(BaseModel):
    name: str
    from_dataset: str
    to_dataset: str
    from_columns: list[str]
    to_columns: list[str]
    confidence: float
    origin: Literal["declared", "name", "model"]
    # Other tables whose key also holds the values, so that a person can change the join.
    also: list[str] = []
    # All the tables that passed, the choice of code first. Empty when only one did.
    options: list[ParentOption] = []


def is_unique(table: TableInfo, column: ColumnInfo) -> bool:
    """A declared key, or a column that the exact check found unique. The estimated distinct
    count is no evidence: a unique column of 120 rows can have an estimate of 121."""
    return declared_key(table, column) or column.unique is True


def declared_key(table: TableInfo, column: ColumnInfo) -> bool:
    return table.primary_key == [column.name] or [column.name] in table.unique_keys


def comparable(a: ColumnInfo, b: ColumnInfo) -> bool:
    """The database can compare the two columns with ``=`` and no cast."""
    def family(c: ColumnInfo) -> str | None:
        if c.source_type.upper().startswith("UUID"):
            return "uuid"
        return {"integer": "number", "decimal": "number", "date": "time",
                "datetime": "time"}.get(c.type, c.type)

    return family(a) is not None and family(a) == family(b)


def _snake(name: str) -> str:
    """``CustomerID`` -> ``customer_id``."""
    return "_".join(split(name)) or name.lower()


def _id_names(table: str) -> set[str]:
    """The names that another table gives to this table's key: ``store_id`` for ``stores``."""
    name = _snake(table)
    stems = {name, name.removesuffix("s"), name.removesuffix("es")}
    if name.endswith("ies"):
        stems.add(f"{name[:-3]}y")
    return {f"{stem}_id" for stem in stems if stem}


def _suffixes(column: str) -> list[str]:
    """``ship_store_id`` -> ``store_id``. One word is no suffix: ``id`` or ``name`` would
    match a column of almost every table."""
    words = column.split("_")
    return ["_".join(words[i:]) for i in range(1, len(words) - 1)]


def join_role(from_columns: list[str], to_dataset: str, to_columns: list[str]) -> str | None:
    """What the many side calls this join: ``ship`` for ``ship_store_id`` -> ``store_id``.

    ``None`` when each column has the name of the key itself, or names the table of the key.
    A column with an unrelated name is its own role.
    """
    for column, key in zip(from_columns, to_columns):
        name, names = _snake(column), {_snake(key)} | _id_names(to_dataset)
        if name in names:
            continue
        roles = [name.removesuffix(f"_{n}") for n in sorted(names - {"id"}, key=len, reverse=True)
                 if name.endswith(f"_{n}")]
        return next((r for r in roles if r), column)
    return None


def tables_by_id_name(catalog: Catalog) -> dict[str, list[TableInfo]]:
    """``<table>_id`` (singular or plural) -> the tables of that name that have a key."""
    out: dict[str, list[TableInfo]] = {}
    for t in catalog.tables:
        if any(is_unique(t, c) for c in t.columns):
            for name in _id_names(t.name):
                out.setdefault(name, []).append(t)
    return out


def named_tables(column: str, by_id_name: dict[str, list[TableInfo]]) -> list[TableInfo]:
    """The table that a column names: ``vendor`` for ``vendor_id`` and ``ship_vendor_id``.

    The longest table name wins, so ``sales_order_id`` names ``sales_order`` and not
    ``order``. More than one table only for names such as ``store`` and ``stores``.
    """
    name = _snake(column)
    return next((by_id_name[n] for n in (name, *_suffixes(name)) if n in by_id_name), [])


def with_unique_names(joins: Iterable[RelationshipCandidate], taken: Iterable[str] = ()
                      ) -> list[RelationshipCandidate]:
    """Each join with a name of its own: first the plain name, then with its columns."""
    used, out = set(taken), []
    for c in joins:
        longer = f"{c.name}_{'_'.join(c.from_columns)}"
        longest = f"{longer}_{'_'.join(c.to_columns)}"
        names = chain([c.name, longer, longest], (f"{longest}_{i}" for i in count(2)))
        name = next(n for n in names if n not in used)
        used.add(name)
        out.append(c.model_copy(update={"name": name}))
    return out


def relationship_candidates(
    catalog: Catalog, words: Words | None = None
) -> list[RelationshipCandidate]:
    """Declared keys first (confidence 1.0), then equal names and columns that name a table
    (0.6), then names that only end that way (0.4), by name within each.

    A column of a declared key gets no name match: the database said what it refers to. A
    column with only technical words (``seq_no``) gets none either, because small numbers
    match any key by chance. Nor does a measure: a copied ``list_price`` refers to nothing.
    """
    words = words or load_words()
    datasets = {t.table: t.name for t in catalog.tables}
    found: list[RelationshipCandidate] = []
    declared: set[tuple[str, str]] = set()
    for table in catalog.tables:
        for fk in table.foreign_keys:
            to = datasets.get(fk.to_table)
            if to is None:
                continue
            declared |= {(table.name, column) for column in fk.columns}
            found.append(RelationshipCandidate(
                name=f"{table.name}_{to}", from_dataset=table.name, to_dataset=to,
                from_columns=list(fk.columns), to_columns=list(fk.to_columns),
                confidence=DECLARED, origin="declared",
            ))

    # Indexes built once, so a match is a lookup and the work grows with the columns.
    same: dict[str, list[tuple[TableInfo, ColumnInfo]]] = {}
    ident: dict[str, list[tuple[TableInfo, ColumnInfo]]] = {}
    for t in catalog.tables:
        for c in t.columns:
            if is_unique(t, c):
                same.setdefault(_snake(c.name), []).append((t, c))
                if _snake(c.name) == "id":
                    for name in _id_names(t.name):
                        ident.setdefault(name, []).append((t, c))
    by_id_name = tables_by_id_name(catalog)
    matched: set[tuple[str, str, str, str]] = set()

    def match(table: TableInfo, column: ColumnInfo, confidence: float,
              keys: Iterable[tuple[TableInfo, ColumnInfo]]) -> None:
        for target, key in keys:
            join = (table.name, column.name, target.name, key.name)
            if target is table or join in matched or not comparable(column, key):
                continue
            matched.add(join)
            found.append(RelationshipCandidate(
                name=f"{table.name}_{target.name}", from_dataset=table.name,
                to_dataset=target.name, from_columns=[column.name], to_columns=[key.name],
                confidence=confidence, origin="name",
            ))

    columns = [
        (t, c, _snake(c.name)) for t in catalog.tables for c in t.columns
        if (t.name, c.name) not in declared and not words.is_technical(c.name)
        and words.kind(c.name) not in MEASURES
    ]
    # All equal names first, so the equal name gets the plain relationship name.
    for table, column, name in columns:
        if name != "id":  # a table's own id names that table, not another one
            match(table, column, NAME_MATCH, [*same.get(name, []), *ident.get(name, [])])
    for table, column, name in columns:
        for key in _suffixes(name):
            match(table, column, SUFFIX_MATCH, [*same.get(key, []), *ident.get(key, [])])
        named = named_tables(column.name, by_id_name)
        if all(t is not table for t in named):  # else the column is the table's own key
            match(table, column, NAME_MATCH if name in by_id_name else SUFFIX_MATCH,
                  [(t, c) for t in named for c in t.columns
                   if is_unique(t, c) and "id" in split(c.name)])
    return sorted(with_unique_names(found), key=lambda c: (-c.confidence, c.name))
