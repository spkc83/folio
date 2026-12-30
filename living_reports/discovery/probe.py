"""Measurements before a draft, and probes after it.

Before: ``measure_keys`` finds keys, 0/1 flags and snapshot tables, ``choose_joins`` picks one
parent for each column by its values, and ``join_options`` lists the tables that a model may
choose from for a column that has none.

After: each proposed relationship and metric runs once on the real data (spec 7.3).

A relationship's ``to`` side must be unique: one statement counts its rows and its
distinct keys. Its values must match too: a second statement counts the distinct keys of the
``from`` side that the ``to`` side holds. A metric compiles through the engine (which runs the read-only check) and
runs once with ``limit=1``. Every statement goes through ``check_select`` or ``compile``
and then through the source's read-only ``run`` with a row cap and a timeout. The measurements
run before there is a model to check against, so they quote names from the catalog.
"""
from collections.abc import Iterable, Sequence
from typing import Literal, NamedTuple

from pydantic import BaseModel
from sqlglot import exp
from sqlglot.errors import SqlglotError

from folio_graph import NodeChange
from living_reports.discovery.candidates import (
    ParentOption,
    RelationshipCandidate,
    comparable,
    declared_key,
    is_unique,
    named_tables,
    tables_by_id_name,
    with_unique_names,
)
from living_reports.discovery.draft import TIME_TYPES, dataset_tables, mappable
from living_reports.discovery.propose import part_problem
from living_reports.discovery.words import MEASURES, Words, split
from living_reports.engine import OutOfScope, Query, QueryRejected
from living_reports.engine.check import check_select
from living_reports.engine.compile import compile
from living_reports.metrics.runner import format_value
from living_reports.semantic.kinds import RelationshipPayload
from living_reports.semantic.model import SemanticModel
from living_reports.sources import Source, SourceError, SourceTimeout, rows_of
from living_reports.sources.arrow import normalize
from living_reports.sources.base import Catalog, ColumnInfo, TableInfo

PROBE_TIMEOUT_S = 20
# An estimate of a unique column can be a third off on a small table. A column whose estimate
# is at least this share of the rows gets the exact count.
KEY_ESTIMATE = 0.5
# The share of the many side's keys that the one side holds.
MATCH_MIN = 0.5
MATCH_GOOD = 0.95
# A flag has two values. An estimate above this is no flag, so its column is not counted.
FLAG_ESTIMATE = 10
# A snapshot table holds at least this share of all identifiers x dates.
SNAPSHOT_DENSITY = 0.5
# With only two identifiers or two dates, rows that never repeat have a density of 0.5 too. So
# each identifier and each date must have this many rows on average.
SNAPSHOT_REPEAT = 1.5
# The last word of an identifier's name.
ID_WORDS = {"id", "key", "code", "no", "sk"}
# A column with fewer values matches the key of almost any table by chance.
OPTION_MIN_VALUES = 3
# A column of one of these kinds, or with one of these last words, never refers to a table.
NO_REFERENCE_KINDS = {*MEASURES, "technical", "calendar"}
NO_REFERENCE_WORDS = {"status", "flag"}
# The confidence of a table that only holds the values.
OPTION = 0.2
HIERARCHY = {"parent", "manager", "supervisor", "boss", "reports"}


class Probe(BaseModel):
    target: str
    kind: Literal["uniqueness", "metric"]
    status: Literal["pass", "fail"]
    detail: str
    value: str | None = None
    # The share of the many side's keys that the one side holds. None: not measured.
    match: float | None = None
    # A model suggested this join, so "confirm all" leaves it out.
    suggested: bool = False
    sql: str


def _near_unique(table: TableInfo) -> list[str]:
    """The columns that can be an undeclared key, by the estimates of the catalog."""
    rows = table.row_count
    if not rows:
        return []
    return [
        c.name for c in table.columns
        if mappable(c) and c.distinct_count is not None and not declared_key(table, c)
        and c.distinct_count >= KEY_ESTIMATE * rows
    ]


def _ref(table: TableInfo) -> exp.Table:
    return exp.table_(table.name, db=table.schema_name, quoted=True)


def _col(name: str) -> exp.Column:
    return exp.column(name, quoted=True)


def _count(this: exp.Expression, distinct: bool = False) -> exp.Count:
    return exp.Count(this=exp.Distinct(expressions=[this]) if distinct else this)


def _key_sql(table: TableInfo, columns: list[str], dialect: str) -> str:
    counts = [exp.alias_(exp.Count(this=exp.Star()), "n")]
    for i, name in enumerate(columns):
        counts.append(exp.alias_(_count(_col(name)), f"c{i}"))
        counts.append(exp.alias_(_count(_col(name), distinct=True), f"d{i}"))
    return exp.select(*counts).from_(_ref(table)).sql(dialect=dialect)


def _one_row(source: Source, sql: str) -> tuple | None:
    """The one row of a measurement. ``None``: the source failed or did not answer in time."""
    try:
        return rows_of(source.run(sql, (), limit=1, timeout_s=PROBE_TIMEOUT_S))[0]
    except SourceError:
        return None


def _can_be_flag(column: ColumnInfo) -> bool:
    """A boolean is no flag: neither DuckDB nor Postgres can average it."""
    return (mappable(column) and column.type in ("integer", "decimal")
            and (column.distinct_count is None or column.distinct_count <= FLAG_ESTIMATE))


def _identifiers(table: TableInfo) -> list[str]:
    """The columns that can name the things of a snapshot table: an identifier by its name or
    in a declared key, that is not already unique by itself."""
    keyed = {c for key in (table.primary_key, *table.unique_keys,
                           *(fk.columns for fk in table.foreign_keys)) for c in key}
    return [c.name for c in table.columns
            if mappable(c) and c.type in ("string", "integer") and not is_unique(table, c)
            and (c.name in keyed or ID_WORDS.intersection(split(c.name)[-1:]))]


def _measure_sql(table: TableInfo, flags: list[str], ranges: list[str], ids: list[str],
                 times: list[exp.Expression], dialect: str) -> str:
    """The rows; for each flag its zeros, ones and values; for each range its minimum and
    maximum; the distinct ids and times."""
    counts: list[exp.Expression] = [exp.Count(this=exp.Star())]
    for name in flags:
        counts += [_count(exp.case().when(_col(name).eq(v), exp.Literal.number(1)))
                   for v in (0, 1)]
        counts.append(_count(_col(name)))
    counts += [f(this=_col(name)) for name in ranges for f in (exp.Min, exp.Max)]
    counts += [_count(e, distinct=True) for e in (*map(_col, ids), *times)]
    return exp.select(*(exp.alias_(c, f"n{i}") for i, c in enumerate(counts))).from_(
        _ref(table)).sql(dialect=dialect)


def _pair_sql(table: TableInfo, pairs: list[tuple[str, exp.Expression]], dialect: str) -> str:
    counts = [_count(exp.Tuple(expressions=[_col(i), t.copy()]), distinct=True)
              for i, t in pairs]
    return exp.select(*(exp.alias_(c, f"p{i}") for i, c in enumerate(counts))).from_(
        _ref(table)).sql(dialect=dialect)


def _measure_values(table: TableInfo, source: Source) -> TableInfo:
    """``table`` with the flag mark of each column, the minimum and maximum of a numeric column
    where the catalog has none (Postgres), and the identifier and date of a snapshot table.

    A timestamp is tried as it is and by its day, because a nightly load can stamp each row
    with its own second. A column that is unique by itself makes every pair unique, so it is
    never part of a snapshot.
    """
    flags = [c.name for c in table.columns if _can_be_flag(c)]
    ranges = [c.name for c in table.columns if mappable(c) and c.type in ("integer", "decimal")
              and (c.min is None or c.max is None)]
    ids = _identifiers(table)
    times: list[tuple[str, exp.Expression]] = []
    for c in table.columns if ids else ():
        if mappable(c) and c.type in TIME_TYPES:
            times.append((c.name, _col(c.name)))
            if c.type == "datetime":
                times.append((c.name, exp.cast(_col(c.name), "date")))
    ids = ids if times else []

    def marked(found: dict[str, dict], snapshot: Sequence[str] = ()) -> TableInfo:
        return table.model_copy(update={"snapshot": list(snapshot), "columns": [
            c.model_copy(update={"flag": False, **found.get(c.name, {})})
            for c in table.columns]})

    if table.row_count == 0 or not (flags or ranges or ids):
        return marked({})
    row = _one_row(source, _measure_sql(table, flags, ranges, ids, [t for _, t in times],
                                        source.dialect))
    if row is None:
        return marked({name: {"flag": None} for name in flags})
    n, *counts = row
    found: dict[str, dict] = {name: {} for name in (*flags, *ranges)}
    for i, name in enumerate(flags):
        zeros, ones, values = counts[3 * i:3 * i + 3]
        found[name]["flag"] = bool(zeros and ones and zeros + ones == values)
    limits = counts[3 * len(flags):]
    for i, name in enumerate(ranges):
        low, high = limits[2 * i:2 * i + 2]
        if low is not None:
            found[name] |= {"min": str(low), "max": str(high)}
    sizes = limits[2 * len(ranges):]
    dense = [
        (n / (a * b), i, name, time)
        for i, a in zip(ids, sizes) for (name, time), b in zip(times, sizes[len(ids):])
        if a and b and n <= a * b and n >= SNAPSHOT_DENSITY * a * b
        and n >= SNAPSHOT_REPEAT * max(a, b)
    ]
    if not dense:
        return marked(found)
    unique = _one_row(source, _pair_sql(table, [(i, t) for _, i, _, t in dense], source.dialect))
    pairs = [d for d, distinct in zip(dense, unique or ()) if distinct == n]
    if not pairs:
        return marked(found)
    _, identifier, name, _ = max(pairs, key=lambda d: d[0])
    return marked(found, [identifier, name])


def measure_keys(catalog: Catalog, source: Source) -> Catalog:
    """The tables that can be datasets, with exact marks: unique and flag for each column, and
    the identifier and date of a snapshot table.

    One statement for the keys of each table, only for columns whose estimate is near the row
    count, and one for the flags, the missing ranges and the snapshot test. A second snapshot statement runs only
    for a table that is dense enough. A column that cannot be counted in time is not a key:
    the run goes on without its joins. The catalog can be the source's own kept copy, so this
    returns a new one.
    """
    tables = []
    for table in dataset_tables(catalog).values():
        columns = _near_unique(table)
        unique: set[str] = set()
        if columns and (row := _one_row(source, _key_sql(table, columns, source.dialect))):
            n, *counts = row
            unique = {c for i, c in enumerate(columns)
                      if n and counts[2 * i] == counts[2 * i + 1] == n}
        table = table.model_copy(update={"columns": [
            c.model_copy(update={"unique": declared_key(table, c) or c.name in unique})
            for c in table.columns]})
        tables.append(_measure_values(table, source))
    return catalog.model_copy(update={"tables": tables})


class _Held(NamedTuple):
    """How a key holds the values of a column: the share, and the size of the key."""

    share: float
    keys: int


Key = tuple[TableInfo, str]


def _held_sql(table: TableInfo, column: str, keys: Sequence[Key], dialect: str) -> str:
    """The distinct values of ``column``; then for each key its size and the values it holds."""
    values = (exp.select(exp.alias_(_col(column), "v")).distinct().from_(_ref(table))
              .where(_col(column).is_(exp.null()).not_()))
    counts = [exp.select(exp.Count(this=exp.Star())).from_("vals")]
    for target, key in keys:
        one = exp.select(_col(key)).from_(_ref(target)).where(_col(key).is_(exp.null()).not_())
        counts.append(exp.select(_count(_col(key))).from_(_ref(target)))
        counts.append(exp.select(exp.Count(this=exp.Star())).from_("vals")
                      .where(exp.column("v").isin(query=one)))
    # MATERIALIZED: the column is read once, not once for each key.
    return (exp.select(*(exp.alias_(c.subquery(), f"n{i}") for i, c in enumerate(counts)))
            .with_("vals", as_=values, materialized=True).sql(dialect=dialect))


def _held(table: TableInfo, column: str, keys: Sequence[Key], source: Source
          ) -> tuple[int, list[_Held | None]]:
    """The number of distinct values of ``column``, and what each key holds of them, from one
    statement.

    One key that cannot be read must not hide the others, so after an error each key gets its
    own statement. After a timeout it does not: that would wait once for each key. ``None``:
    not measured.
    """
    try:
        n, *counts = rows_of(source.run(_held_sql(table, column, keys, source.dialect), (),
                                        limit=1, timeout_s=PROBE_TIMEOUT_S))[0]
    except SourceTimeout:
        return 0, [None] * len(keys)
    except SourceError:
        if len(keys) == 1:
            return 0, [None]
        alone = [_held(table, column, [k], source) for k in keys]
        return max(n for n, _ in alone), [held for _, (held,) in alone]
    return n, [_Held(m / n if n else 0.0, size) for size, m in zip(counts[::2], counts[1::2])]


def choose_joins(
    catalog: Catalog, candidates: list[RelationshipCandidate], source: Source,
    picks: dict[tuple[str, str], str] | None = None,
) -> list[RelationshipCandidate]:
    """The declared joins, and at most one parent for each other column (spec 4.6).

    ``picks`` holds the parent that a person gave to a (table, column). It wins when it is one
    of the tables that passed. Else code chooses:

    - A key must hold 95% of the values. The smallest such key wins; on a tie the table that
      the column names, then the wider table. A table that holds fewer of the values than a
      table that the column names never wins over it: a 1:1 extension of ``student`` is no
      parent. ``also`` names the other tables that passed.
    - Two tables that share a key get one direction: to the table with more keys, and on a tie
      to the wider one.
    - When no key passes, the table that the column names is kept from 50%. It is also kept
      when its values could not be compared (a timeout or an error): the name is the only
      evidence then, the probe after the draft warns, and a person decides.
    - A column with no values gets no join.
    """
    tables = {t.name: t for t in catalog.tables}
    by_id_name = tables_by_id_name(catalog)
    declared = [c for c in candidates if c.origin == "declared"]
    ends = {(c.from_dataset, *c.from_columns, c.to_dataset, *c.to_columns) for c in declared}
    parents = {(c.from_dataset, x) for c in declared for x in c.from_columns}

    def reverse(c: RelationshipCandidate) -> tuple[str, ...]:
        return (c.to_dataset, *c.to_columns, c.from_dataset, *c.from_columns)

    groups: dict[tuple[str, str], list[RelationshipCandidate]] = {}
    for c in candidates:
        column = (c.from_dataset, c.from_columns[0])
        if c.origin != "declared" and column not in parents and reverse(c) not in ends:
            groups.setdefault(column, []).append(c)

    strong: list[RelationshipCandidate] = []
    weak: list[RelationshipCandidate] = []
    for (name, column), group in groups.items():
        table = tables[name]
        named = {t.name for t in named_tables(column, by_id_name)} - {name}
        width = {c.to_dataset: len(tables[c.to_dataset].columns) for c in group}
        n, held = _held(table, column, [(tables[c.to_dataset], c.to_columns[0]) for c in group],
                        source)
        by_name = [c for c in group if c.to_dataset in named]
        shares = {c.name: h for c, h in zip(group, held)}
        good = [c for c in group if (h := shares[c.name]) and h.share >= MATCH_GOOD]
        if not good:
            share = {c.name: h.share if (h := shares[c.name]) else MATCH_MIN for c in by_name}
            best = max(by_name, key=lambda c: share[c.name], default=None)
            if best and share[best.name] >= MATCH_MIN:
                weak.append(best)
            continue
        if is_unique(table, table.column(column)):
            size = (n, len(table.columns), name)
            good = [c for c in good
                    if (shares[c.name].keys, width[c.to_dataset], c.to_dataset) > size]
        best = max((shares[c.name].share for c in good if c.to_dataset in named), default=0.0)
        good.sort(key=lambda c: (
            shares[c.name].share < best, shares[c.name].keys,
            c.to_dataset not in named, -width[c.to_dataset], c.to_dataset, -c.confidence, c.name))
        if good:
            keys: dict[str, int] = {}
            for c in good:
                keys.setdefault(c.to_dataset, shares[c.name].keys)
            picked = (picks or {}).get((name, column))
            first = next((c for c in good if c.to_dataset == picked), good[0])
            strong.append(first.model_copy(update={
                "also": [t for t in keys if t != first.to_dataset],
                "options": [ParentOption(table=t, keys=k) for t, k in keys.items()]
                           if len(keys) > 1 else []}))
    chosen = {c.name: c for c in declared}
    for c in (*strong, *weak):
        if reverse(c) not in ends:
            ends.add((c.from_dataset, *c.from_columns, c.to_dataset, *c.to_columns))
            chosen[c.name] = c
    return [chosen[c.name] for c in candidates if c.name in chosen]


def _is_reference(column: ColumnInfo, words: Words) -> bool:
    """The column can refer to a row of a table: it is no measure, date, flag or status."""
    if not mappable(column) or column.type not in ("string", "integer") or column.flag:
        return False
    kind = words.kind(column.name) or words.kind(column.comment or "")
    return (kind not in NO_REFERENCE_KINDS
            and not NO_REFERENCE_WORDS.intersection(split(column.name)[-1:]))


def _option_keys(catalog: Catalog, words: Words) -> list[tuple[TableInfo, ColumnInfo]]:
    """One key for each table with two or more rows: its primary key, else the first unique
    column that is named like an identifier."""
    out = []
    for t in catalog.tables:
        if t.row_count is not None and t.row_count < 2:
            continue
        keys = [c for c in t.columns if mappable(c) and is_unique(t, c)
                and (t.primary_key == [c.name] or not words.is_technical(c.name)
                     and ID_WORDS.intersection(split(c.name)[-1:]))]
        if keys:
            out.append((t, min(keys, key=lambda c: t.primary_key != [c.name])))
    return out


def join_options(
    catalog: Catalog, joins: Iterable[RelationshipCandidate], words: Words, source: Source
) -> dict[tuple[str, str], list[RelationshipCandidate]]:
    """For each column with no join: the tables whose key holds at least 95% of its values, the
    smallest first (spec 4.5). A model picks one of them or none.

    A measure, date, flag, status or technical column has no options, and neither has a key of
    its own table. A table is an option for its own column only when the name has a word for a
    hierarchy (``reports_to``). A check that fails or times out gives no options.
    """
    joins = list(joins)
    joined = {(c.from_dataset, x) for c in joins for x in c.from_columns}
    keys = _option_keys(catalog, words)
    found: list[tuple[tuple[str, str], RelationshipCandidate]] = []
    for table in catalog.tables:
        for column in table.columns:
            if ((table.name, column.name) in joined or is_unique(table, column)
                    or not _is_reference(column, words)
                    or (column.distinct_count or OPTION_MIN_VALUES) < OPTION_MIN_VALUES):
                continue
            own = HIERARCHY.intersection(split(column.name))
            targets = [(t, k.name) for t, k in keys
                       if comparable(column, k) and (t is not table or own)]
            if not targets:
                continue
            n, held = _held(table, column.name, targets, source)
            passed = [(h.keys, t.name, key) for (t, key), h in zip(targets, held)
                      if h and n >= OPTION_MIN_VALUES and h.share >= MATCH_GOOD]
            found += [
                ((table.name, column.name), RelationshipCandidate(
                    name=f"{table.name}_{to}", from_dataset=table.name, to_dataset=to,
                    from_columns=[column.name], to_columns=[key],
                    confidence=OPTION, origin="model"))
                for _, to, key in sorted(passed)
            ]
    named = with_unique_names((c for _, c in found), {c.name for c in joins})
    out: dict[tuple[str, str], list[RelationshipCandidate]] = {}
    for (column, _), candidate in zip(found, named):
        out.setdefault(column, []).append(candidate)
    return out


def _uniqueness_sql(dataset: str, columns: list[str], model: SemanticModel, dialect: str) -> str:
    to = model.dataset(dataset)
    cols = [exp.column(c) for c in columns]
    key = cols[0] if len(cols) == 1 else exp.Tuple(expressions=cols)
    # COUNT(key) skips NULL keys, which never match a join, so they are not duplicates.
    rows = exp.Count(this=cols[0].copy() if len(cols) == 1 else exp.Star())
    select = exp.select(
        exp.alias_(rows, "n"),
        exp.alias_(exp.Count(this=exp.Distinct(expressions=[key])), "d"),
    ).from_(exp.to_table(to.table))
    return check_select(select, model, dialect).sql(dialect=dialect)


def duplicate_keys(
    dataset: str, columns: list[str], model: SemanticModel, source: Source
) -> int | None:
    """How many rows repeat a key of ``dataset``. ``None``: the count could not be made."""
    try:
        sql = _uniqueness_sql(dataset, columns, model, source.dialect)
        n, d = rows_of(source.run(sql, (), limit=1, timeout_s=PROBE_TIMEOUT_S))[0]
    except (QueryRejected, SqlglotError, KeyError, SourceError):
        return None
    return n - d


def _match_sql(rel: RelationshipPayload, model: SemanticModel, dialect: str) -> str:
    """The distinct keys of the many side, and how many of them the one side holds. A key
    with a NULL part never joins, so it does not count."""
    names = [f"k{i}" for i in range(len(rel.to_columns))]

    def keys(dataset: str, columns: list[str]) -> exp.Select:
        return (
            exp.select(*(exp.alias_(exp.column(c), k) for c, k in zip(columns, names)))
            .distinct()
            .from_(exp.to_table(model.dataset(dataset).table))
            .where(*(exp.column(c).is_(exp.null()).not_() for c in columns))
        )

    select = (
        exp.select(
            exp.alias_(exp.Count(this=exp.column("k0", "many")), "n"),
            exp.alias_(exp.Count(this=exp.column("k0", "one")), "m"),
        )
        .from_(keys(rel.from_dataset, rel.from_columns).subquery("many"))
        .join(
            keys(rel.to_dataset, rel.to_columns).subquery("one"),
            on=exp.and_(*(exp.column(k, "many").eq(exp.column(k, "one")) for k in names)),
            join_type="left",
        )
    )
    return check_select(select, model, dialect).sql(dialect=dialect)


def probe_relationship(rel: RelationshipPayload, model: SemanticModel, source: Source) -> Probe:
    """The ``to`` side is unique, and it holds the values of the ``from`` side."""
    keys = f"{rel.to_dataset}.{','.join(rel.to_columns)}"

    def fail(detail: str, sql: str = "", match: float | None = None) -> Probe:
        return Probe(target=rel.name, kind="uniqueness", status="fail", detail=detail, sql=sql,
                     match=match)

    try:
        sql = _uniqueness_sql(rel.to_dataset, rel.to_columns, model, source.dialect)
        match_sql = _match_sql(rel, model, source.dialect)
    except QueryRejected as error:
        return fail(error.reason)
    except (SqlglotError, KeyError) as error:
        return fail(f"The probe for {keys} cannot be built: {error}")
    try:
        table = source.run(sql, (), limit=1, timeout_s=PROBE_TIMEOUT_S)
    except SourceError as error:
        return fail(str(error), sql)
    n, d = rows_of(table)[0]
    if n != d:
        return fail(f"{keys} has {n - d:,} duplicate keys", sql)
    sql = f"{sql};\n{match_sql}"
    detail = f"{keys} is unique over {n:,} rows"
    many = f"{rel.from_dataset}.{','.join(rel.from_columns)}"

    def passed(text: str, match: float | None = None) -> Probe:
        return Probe(target=rel.name, kind="uniqueness", status="pass",
                     detail=f"{detail}; {text}", sql=sql, match=match)

    try:
        values, matched = rows_of(
            source.run(match_sql, (), limit=1, timeout_s=PROBE_TIMEOUT_S))[0]
    except SourceTimeout:
        # A large many side is no evidence against the join, so a person decides.
        return passed(f"Warning: the values of {many} were not checked in {PROBE_TIMEOUT_S} s.")
    except SourceError as error:
        return fail(str(error), sql)
    if not values:
        return passed(f"{many} has no values to check")
    # Rounded down, so 99.9% never reads as a full match.
    share = f"{100 * matched // values}% of {many} match"
    if matched < MATCH_MIN * values:
        return fail(f"{detail}, but only {share} ({matched:,} of {values:,} values)", sql,
                    matched / values)
    if matched < MATCH_GOOD * values:
        return passed(f"{share}. Warning: {values - matched:,} of {values:,} values of {many} "
                      f"are not in {rel.to_dataset}.", matched / values)
    return passed(share, matched / values)


def probe_metric(metric_id: str, model: SemanticModel, source: Source) -> Probe:
    sql = ""
    try:
        compiled = compile(Query(metrics=[metric_id]), model, source.dialect)
        sql = compiled.sql
        table = normalize(
            source.run(compiled.sql, compiled.params, limit=1, timeout_s=PROBE_TIMEOUT_S)
        )
    except OutOfScope as error:
        # The reason is the sentence for a reader; the detail names the cause (the join path).
        detail = error.reason if error.detail == error.reason else f"{error.reason} ({error.detail})"
        return Probe(target=metric_id, kind="metric", status="fail", detail=detail, sql=sql)
    except (QueryRejected, SourceError) as error:
        return Probe(target=metric_id, kind="metric", status="fail", detail=str(error), sql=sql)
    rows = rows_of(table)
    metric = model.metric(metric_id)
    value = format_value(rows[0][0] if rows else None, metric.format)
    return Probe(target=metric_id, kind="metric", status="pass",
                 detail=f"{metric.label}: {value}", value=value, sql=sql)


def probe_changes(
    changes: list[NodeChange], model: SemanticModel, source: Source,
    notes: dict[str, str] | None = None, suggested: set[str] | None = None,
) -> dict[str, Probe]:
    """A probe per relationship and metric change, keyed by change id.

    Metrics are probed on the model without the relationships that failed, so a metric
    that needs a failed relationship fails with "No join path". A ratio fails with its parts,
    and it fails before any statement when a part is no sum or count.
    ``notes`` holds a sentence for the detail of a passed probe, by change id. ``suggested``
    holds the relationships that a model picked: a person confirms each of them alone.
    """
    probes: dict[str, Probe] = {}
    for c in changes:
        if c.kind == "Relationship":
            probe = probe_relationship(RelationshipPayload(**c.payload), model, source)
            probes[c.id] = probe.model_copy(update={"suggested": c.id in (suggested or ())})
    failed = {k for k, p in probes.items() if p.status == "fail"}
    if failed:
        model = model.model_copy(
            update={"relationships": [r for r in model.relationships if r.name not in failed]}
        )
    metrics = {m.id: m for m in model.metrics}
    parts = {c.id: list(c.payload["ratio"].values()) for c in changes
             if c.kind == "MetricBinding" and c.payload.get("ratio")}
    for c in changes:
        if c.kind == "MetricBinding":
            problem = next(filter(None, (part_problem(p, metrics[p]) for p in parts.get(c.id, ())
                                         if p in metrics)), None)
            probes[c.id] = (
                Probe(target=c.id, kind="metric", status="fail", detail=problem, sql="")
                if problem else probe_metric(c.id, model, source))
    for metric_id, names in parts.items():  # no part is a ratio here, so one pass is enough
        broken = next((p for p in names if p in probes and probes[p].status == "fail"), None)
        if broken and probes[metric_id].status == "pass":
            probes[metric_id] = probes[metric_id].model_copy(update={
                "status": "fail", "value": None, "detail": f"its metric {broken} failed its check"})
    for i, probe in probes.items():
        if probe.status == "pass" and (note := (notes or {}).get(i)):
            probes[i] = probe.model_copy(update={
                "detail": f"{probe.detail.removesuffix('.')}. {note}"})
    return probes
