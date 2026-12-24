"""Probes: each proposed relationship and metric runs once on the real data (spec 7.3).

A relationship's ``to`` side must be unique: one statement counts its rows and its
distinct keys. Its values must match too: a second statement counts the distinct keys of the
``from`` side that the ``to`` side holds. A metric compiles through the engine (which runs the read-only check) and
runs once with ``limit=1``. Every statement goes through ``check_select`` or ``compile``
and then through the source's read-only ``run`` with a row cap and a timeout. The exact key
check runs before there is a model to check against, so it quotes names from the catalog.
"""
from typing import Literal

from pydantic import BaseModel
from sqlglot import exp
from sqlglot.errors import SqlglotError

from folio_graph import NodeChange
from living_reports.discovery.candidates import declared_key
from living_reports.discovery.draft import dataset_tables, mappable
from living_reports.engine import OutOfScope, Query, QueryRejected
from living_reports.engine.check import check_select
from living_reports.engine.compile import compile
from living_reports.metrics.runner import format_value
from living_reports.semantic.kinds import RelationshipPayload
from living_reports.semantic.model import SemanticModel
from living_reports.sources import Source, SourceError, SourceTimeout, rows_of
from living_reports.sources.arrow import normalize
from living_reports.sources.base import Catalog, TableInfo

PROBE_TIMEOUT_S = 20
# An estimate of a unique column can be a third off on a small table. A column whose estimate
# is at least this share of the rows gets the exact count.
KEY_ESTIMATE = 0.5
# The share of the many side's keys that the one side holds.
MATCH_MIN = 0.5
MATCH_GOOD = 0.95


class Probe(BaseModel):
    target: str
    kind: Literal["uniqueness", "metric"]
    status: Literal["pass", "fail"]
    detail: str
    value: str | None = None
    # The share of the many side's keys that the one side holds. None: not measured.
    match: float | None = None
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


def _key_sql(table: TableInfo, columns: list[str], dialect: str) -> str:
    counts = [exp.alias_(exp.Count(this=exp.Star()), "n")]
    for i, name in enumerate(columns):
        column = exp.column(name, quoted=True)
        counts.append(exp.alias_(exp.Count(this=column), f"c{i}"))
        counts.append(
            exp.alias_(exp.Count(this=exp.Distinct(expressions=[column.copy()])), f"d{i}"))
    ref = exp.table_(table.name, db=table.schema_name, quoted=True)
    return exp.select(*counts).from_(ref).sql(dialect=dialect)


def measure_keys(catalog: Catalog, source: Source) -> Catalog:
    """The tables that can be datasets, each column marked unique or not by an exact count.

    One statement for each table, only for columns whose estimate is near the row count. A
    column that cannot be counted in time is not a key: the run goes on without its joins.
    The catalog can be the source's own kept copy, so this returns a new one.
    """
    tables = []
    for table in dataset_tables(catalog).values():
        columns = _near_unique(table)
        unique: set[str] = set()
        if columns:
            try:
                result = source.run(_key_sql(table, columns, source.dialect), (), limit=1,
                                    timeout_s=PROBE_TIMEOUT_S)
                n, *counts = rows_of(result)[0]
                unique = {c for i, c in enumerate(columns)
                          if n and counts[2 * i] == counts[2 * i + 1] == n}
            except SourceError:
                pass
        marked = [c.model_copy(update={"unique": declared_key(table, c) or c.name in unique})
                  for c in table.columns]
        tables.append(table.model_copy(update={"columns": marked}))
    return catalog.model_copy(update={"tables": tables})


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
    by_code: set[str] | None = None,
) -> dict[str, Probe]:
    """A probe per relationship and metric change, keyed by change id.

    Metrics are probed on the model without the relationships that failed, so a metric
    that needs a failed relationship fails with "No join path". A ratio fails with its parts.
    ``by_code`` holds the relationships that no model proposed. Their only evidence is the
    data, so a match below ``MATCH_GOOD``, or none measured, is a failure and not a warning.
    """
    probes: dict[str, Probe] = {}
    for c in changes:
        if c.kind == "Relationship":
            probe = probe_relationship(RelationshipPayload(**c.payload), model, source)
            if c.id in (by_code or ()) and probe.status == "pass":
                good = probe.match is not None and probe.match >= MATCH_GOOD
                probe = probe.model_copy(update={
                    "status": "pass" if good else "fail",
                    "detail": f"{probe.detail}. The model left out this join; Folio added it."
                    if good else probe.detail})
            probes[c.id] = probe
    failed = {k for k, p in probes.items() if p.status == "fail"}
    if failed:
        model = model.model_copy(
            update={"relationships": [r for r in model.relationships if r.name not in failed]}
        )
    for c in changes:
        if c.kind == "MetricBinding":
            probes[c.id] = probe_metric(c.id, model, source)
    ratios = [c for c in changes if c.kind == "MetricBinding" and c.payload.get("ratio")]
    while broken := [
        (c.id, part) for c in ratios if probes[c.id].status == "pass"
        for part in c.payload["ratio"].values()
        if part in probes and probes[part].status == "fail"
    ]:  # again until nothing changes: an imported ratio can use another ratio
        for metric_id, part in broken:
            probes[metric_id] = probes[metric_id].model_copy(update={
                "status": "fail", "value": None, "detail": f"its metric {part} failed its check"})
    return probes
