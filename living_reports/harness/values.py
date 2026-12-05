"""The value index: the values of each dimension, so that code can find the values a question names.

The router prompt lists the values of a small dimension only (``router.MAX_VALUES``). For a
larger dimension, the index holds up to ``MAX_INDEX_VALUES`` values. Code matches the words of
the question against it exactly, and ranks near spellings for a shortlist.

Example (retail demo): "How is the Apparel return rate in the north?" The word "north" joins
the value "North" of ``stores.region``, so the filter uses the stored spelling.
"""
import re
import threading
from datetime import datetime

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
from sqlglot import exp

from living_reports.semantic.model import SemanticModel
from living_reports.sources import SourceError
from living_reports.sources.registry import source_for

MAX_INDEX_VALUES = 5000
MAX_NGRAM = 4  # the longest value, in words, that the exact match finds
SIMILAR = 0.85  # the lowest Jaro-Winkler similarity in a shortlist
MAX_SHORTLIST = 5
_STOP = {"none", "other", "unknown", "all", "any", "yes", "no", "true", "false", "the", "and"}

_lock = threading.Lock()
# (source id, data time, model hash, members) -> the index table: member, value, low.
_cache: dict[tuple[str, datetime, str, tuple[str, ...]], pa.Table] = {}


def _distinct(member: str, source_id: str, model: SemanticModel) -> pa.Table | None:
    """The values of one dimension as a ``member, value`` table, or ``None`` when it has more
    than ``MAX_INDEX_VALUES`` values."""
    from living_reports.harness.router import _table

    table, column = _table(model, member)
    source = source_for(source_id)
    sql = (
        exp.select(column).distinct().from_(table)
        .where(exp.Not(this=exp.Is(this=column.copy(), expression=exp.Null())))
        .limit(MAX_INDEX_VALUES + 1)
        .sql(dialect=source.dialect)
    )
    result = source.run(sql, limit=MAX_INDEX_VALUES + 1)
    if result.num_rows > MAX_INDEX_VALUES:
        return None
    values = pc.cast(result.column(0), pa.string())
    member_column = pc.cast(pa.nulls(len(values), pa.string()).fill_null(member), pa.string())
    return pa.table({"member": member_column, "value": values})


def value_index(members: list[str], source_id: str, model: SemanticModel) -> pa.Table:
    """The index of ``members`` (dimension ids). Built once for each data time and model.

    A dimension with more than ``MAX_INDEX_VALUES`` values gets no rows in the index. A source
    that does not answer gives an empty index."""
    try:
        key = _key(members, source_id, model)
    except SourceError:
        return _empty()
    return _built(key, members, source_id, model)


def _key(members: list[str], source_id: str, model: SemanticModel):
    return (source_id, source_for(source_id).data_time(), model.content_hash, tuple(sorted(members)))


def _empty() -> pa.Table:
    return pa.table({"member": pa.array([], pa.string()), "value": pa.array([], pa.string()),
                     "low": pa.array([], pa.string())})


def _built(key, members: list[str], source_id: str, model: SemanticModel) -> pa.Table:
    with _lock:
        if (cached := _cache.get(key)) is not None:
            return cached
    parts = [_empty().drop_columns(["low"])]
    for member in members:  # one query for each dimension
        try:
            part = _distinct(member, source_id, model)
        except SourceError:
            part = None
        if part is not None:
            parts.append(part)
    table = pa.concat_tables(parts).combine_chunks()
    table = table.append_column("low", pc.utf8_lower(table.column("value")))
    with _lock:
        # An index of older data or an older model is never read again.
        for old in [k for k in _cache if k[:3] != key[:3]]:
            del _cache[old]
        _cache[key] = table
    return table


def _connect(index: pa.Table) -> duckdb.DuckDBPyConnection:
    """A new in-memory connection for each call: a shared connection races across requests."""
    con = duckdb.connect()
    con.register("idx", index)
    return con


def ngrams(question: str) -> list[str]:
    """The word sequences of the question, 1 to ``MAX_NGRAM`` words, in lower case."""
    words = re.findall(r"[\w&'+-]+", question.lower())
    return list(dict.fromkeys(
        " ".join(words[i:i + n]) for n in range(1, MAX_NGRAM + 1) for i in range(len(words) - n + 1)))


def exact_matches(question: str, index: pa.Table, members: set[str] | None = None) -> dict[str, list[str]]:
    """The index values that the question names, by member: one join of its n-grams.
    ``members`` limits the match to these dimensions."""
    if members is not None:
        index = index.filter(pc.is_in(index.column("member"), pa.array(sorted(members), pa.string())))
    grams = pa.table({"low": [g for g in ngrams(question) if g not in _STOP and len(g) > 1]})
    if not grams.num_rows or not index.num_rows:
        return {}
    con = _connect(index)
    con.register("grams", grams)
    rows = con.execute(
        "SELECT i.member, i.value FROM idx i JOIN grams g USING (low) "
        "WHERE NOT regexp_full_match(i.value, '[0-9]+') ORDER BY i.member, i.value"
    ).fetchall()
    found: dict[str, list[str]] = {}
    for member, value in rows:
        found.setdefault(member, []).append(value)
    return found


def exact_index_values(member: str, text: str, index: pa.Table) -> list[str]:
    """The values of ``member`` equal to ``text``, ignoring case."""
    if not index.num_rows or not text.strip():
        return []
    rows = _connect(index).execute(
        "SELECT value FROM idx WHERE member = $member AND low = lower($text) ORDER BY value",
        {"member": member, "text": text.strip()},
    ).fetchall()
    return [r[0] for r in rows]


def shortlist(member: str, text: str, index: pa.Table) -> list[str]:
    """Up to ``MAX_SHORTLIST`` values of ``member`` near ``text``, best first."""
    if not index.num_rows or not text.strip():
        return []
    rows = _connect(index).execute(
        "SELECT value FROM (SELECT value, jaro_winkler_similarity(low, lower($text)) AS s "
        "FROM idx WHERE member = $member) WHERE s >= $floor ORDER BY s DESC, value LIMIT $n",
        {"text": text.strip(), "member": member, "floor": SIMILAR, "n": MAX_SHORTLIST},
    ).fetchall()
    return [r[0] for r in rows]


# --- the values that a query's filters name -----------------------------------------------

_PICK = ("The question names a value of the dimension in the state, with the text in the state. "
         "Which stored value does the question mean? Choose 'none' when no value fits.")
_CHECKED_OPS = ("eq", "ne", "in", "not_in")


def pick(question: str, label: str, text: str, options: list[str], turn_id: str) -> str | None:
    """The decision model's choice among ``options`` (a closed set plus "none"), or ``None``.

    A choice below ``LR_VALUE_PICK_MIN`` counts as "none". Without a decision model: ``None``."""
    from living_reports.config import get_settings
    from living_reports.harness import decide

    criteria = {f"v{i}": value for i, value in enumerate(options[: decide.MAX_OPTIONS - 1])}
    criteria["none"] = "None of these values"
    state = {"question": question, "dimension": label, "text": text}
    answers = decide.ask(state, {"value": decide.choice(_PICK, criteria)}, "decide", turn_id)
    answer = (answers or {}).get("value")
    top = answer.top(1) if answer else []
    if not top or top[0][0] == "none" or top[0][1] < get_settings().value_pick_min:
        return None
    return criteria[top[0][0]]


def checked_values(query, index: pa.Table, question: str, model: SemanticModel, turn_id: str):
    """``query`` with each filter value of an indexed dimension in its stored spelling.

    Returns ``(query, notes, options)``. A value with one near value is read as that value, with
    a note ("Read 'Nort' as North."). With two or more, the decision model picks one; with no
    pick, ``options`` holds ``(value, query)`` for each near value, for a clarify. A value with no near
    value stays: the query then finds no rows and says so."""
    from living_reports.semantic.kinds import FilterSpec

    members = set(pc.unique(index.column("member")).to_pylist()) if index.num_rows else set()
    notes: list[str] = []
    filters = list(query.filters)
    for i, f in enumerate(filters):
        if not isinstance(f, FilterSpec) or f.member not in members or f.op not in _CHECKED_OPS:
            continue
        values = list(f.values)
        for j, value in enumerate(values):
            if not isinstance(value, str):
                continue
            if exact := exact_index_values(f.member, value, index):
                values[j] = exact[0]
                continue
            near = shortlist(f.member, value, index)
            if len(near) > 1:
                label = model.members[f.member].label if f.member in model.members else f.member
                near = [chosen] if (chosen := pick(question, label, value, near, turn_id)) else near
            if len(near) == 1:
                notes.append(f'Read "{value}" as {near[0]}.')
                values[j] = near[0]
            elif near:
                options = []
                for n in near:
                    one = [*filters]
                    one[i] = f.model_copy(update={"values": [*values[:j], n, *values[j + 1:]]})
                    options.append((n, query.model_copy(update={"filters": one})))
                return query, notes, options
        filters[i] = f.model_copy(update={"values": values})
    return query.model_copy(update={"filters": filters}), notes, []
