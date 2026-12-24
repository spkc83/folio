"""What Folio has seen in each source: its tables and columns, with their statistics.

The live graph says what is modeled. It does not say which other tables and columns a person
left out on purpose, and it holds no statistics of a column that is gone. This memory does,
so a check reports only what is new and can recognize a renamed column.
"""
from datetime import datetime

from pydantic import BaseModel

from living_reports.sources.base import Catalog, ColumnInfo


class SeenColumn(BaseModel):
    type: str | None
    # The type that the model was last known to agree with. It stays until a person accepts
    # the new type, so a type change stays open across checks.
    known_type: str | None
    null_rate: float | None = None
    distinct_count: int | None = None
    min: str | None = None
    max: str | None = None
    samples: list[str] = []
    first_seen: datetime
    last_seen: datetime


class SeenTable(BaseModel):
    first_seen: datetime
    columns: dict[str, SeenColumn] = {}


class Memory(BaseModel):
    """``started_at`` is the first look: what was there then is not new."""

    source_id: str
    started_at: datetime
    checked_at: datetime
    tables: dict[str, SeenTable] = {}

    def is_new(self, first_seen: datetime) -> bool:
        return first_seen > self.started_at


def _seen(info: ColumnInfo, old: SeenColumn | None, now: datetime, live: str) -> SeenColumn:
    return SeenColumn(
        type=info.type, known_type=old.known_type if old else live or info.type,
        null_rate=info.null_rate, distinct_count=info.distinct_count, min=info.min, max=info.max,
        samples=info.samples, first_seen=old.first_seen if old else now, last_seen=now,
    )


def look(old: Memory | None, catalog: Catalog, now: datetime, modeled: dict[str, dict[str, str]]) -> Memory:
    """The memory after ``catalog``. ``modeled`` maps a table to its modeled columns and the
    live type of each: what is gone stays in memory only while the model still reads it."""
    tables: dict[str, SeenTable] = {}
    for info in catalog.tables:
        before = old.tables.get(info.table) if old else None
        known = before.columns if before else {}
        live = modeled.get(info.table, {})
        columns = {c.name: _seen(c, known.get(c.name), now, live.get(c.name, "")) for c in info.columns}
        for name, column in columns.items():
            if live.get(name) == column.type:
                column.known_type = column.type
        columns |= {n: c for n, c in known.items() if n not in columns and n in live}
        tables[info.table] = SeenTable(first_seen=before.first_seen if before else now, columns=columns)
    for name, table in (old.tables if old else {}).items():
        if name not in tables and name in modeled:
            tables[name] = table
    return Memory(source_id=catalog.source_id, started_at=old.started_at if old else now,
                  checked_at=now, tables=tables)


def load(store, source_id: str) -> Memory | None:
    row = store.row("SELECT payload FROM catalog_memory WHERE source_id = ?", (source_id,))
    return Memory.model_validate_json(row[0]) if row else None


def save(store, memory: Memory) -> None:
    store.execute("INSERT OR REPLACE INTO catalog_memory VALUES (?, ?)",
                  (memory.source_id, memory.model_dump_json()))
