"""The driver scan: where a change sits, and which related metric moved with it.

The agent loop asks a model to find the cause of a change, one query per step. A small model
often stops at the first breakdown, so a cause one or two levels down (Junior staff inside
Engineering) or in a related metric (the discount rate behind a margin) stays hidden. Code can
search this space exactly and cheaply, so it does: the model then reads the findings and
chooses what to keep.

1. Change window. Code runs the routed query's first metric as a monthly or quarterly series
   to the end of the question's period. When the question gives a start, the series also has an
   equally long stretch before it, and the split is in the question's period. Else the series
   starts at the start of the data, and the split is in the latest half of the series. Code
   finds the largest level shift (the mean before and after a split period) or the largest
   one-period spike.
2. Breakdown. For each small dimension, code splits the change between the two windows into
   one part per member. The parts add up to the whole change. A distinct count (stores, cards)
   has no such parts: code does not split it. For a rate, a member's part is
   its after-window numerator over the whole after-window base, minus the same for the before
   window; for a sum or a count, it is the member's mean per day after, minus before. A
   member whose part of the change is larger than its share of the base is a driver. Code then
   fixes the best member and looks one level deeper. A dimension that only sorts the counted
   events (the leave reason: each member's attrition rate is 0% or 100%) has no base of its
   own: for it, code splits the event count (leavers) in place of the rate, as a finding of its
   own next to the base dimensions.
3. Related metrics. In the driver's segment, code compares the two windows for each related
   metric. A metric that moves by itself, not only together with the changed metric, is a
   cause candidate.

A question with no period can ask about a gap, not a change ("Why do Outlet stores miss the
margin target?"). For it, code first compares the member that the filters fix with the other
members, for each related rate or average. A sum or a count only shows the size of a member.

Example (HR demo): "Why did Engineering attrition rise in 2025?" Engineering attrition by month
shifts up from April 2025. Job level = Junior gives about 90% of the rise with about a third of
the employee-months, so code adds the query "attrition rate by job level, Engineering, by
month": its claims state that Junior attrition rose.

Each query runs through the certified query engine, at most ``MAX_SCAN_QUERIES`` in one scan.
The computations run in DuckDB on the small aggregated results.
"""
from dataclasses import dataclass
from datetime import date, timedelta

import duckdb
import pyarrow as pa

from living_reports.engine import OutOfScope, Query, QueryRejected
from living_reports.engine.compile import compile
from living_reports.engine.query import TimeRange, is_time_column
from living_reports.harness.claims import segment_of
from living_reports.metrics.runner import Result, run_query
from living_reports.semantic.model import SemanticModel

MIN_PERIODS = 4  # a series shorter than this shows no change window
MIN_LOOKBACK = 6  # periods before the question's start, at least (a one-month question needs a base)
MIN_SHIFT = 0.03  # a relative move of the metric below this is no change
MIN_EXCESS = 0.25  # a driver's part of the change is this much larger than its share of the base
MIN_RELATED = 0.15  # a related metric moves (or differs) at least this much, relative
TRACKS = 0.25  # a related metric within this part of the metric's own move only restates it
SPIKE_OVER_LEVEL = 1.5  # a one-period spike wins over a level shift when it is this much larger
MAX_FINDINGS = 3
MAX_SCAN_QUERIES = 48  # queries in one scan; the scan stops when it reaches this number


@dataclass
class Finding:
    """A query for the loop to run, and the note that says why code chose it."""

    query: Query
    note: str
    strength: float = 0.0  # for a related metric: the size of its relative move
    member: str | None = None  # for a breakdown: the member that drives the change


@dataclass
class _Window:
    split: object  # the first period of the after window (a date or a timestamp)
    spike: bool  # True: the after window is the split period only

    @property
    def before(self) -> str:
        return f"before {str(self.split)[:10]}"

    @property
    def after(self) -> str:
        return f"in the period {str(self.split)[:10]}" if self.spike else f"from {str(self.split)[:10]}"

    def cases(self, column: str) -> tuple[str, str]:
        """SQL conditions on ``column`` for the after and the before window (parameter $split)."""
        after = f"{column} = $split" if self.spike else f"{column} >= $split"
        return after, f"{column} < $split"


def _table(result: Result) -> pa.Table:
    columns = list(zip(*result.rows)) if result.rows else [[] for _ in result.columns]
    return pa.Table.from_arrays([pa.array(list(c)) for c in columns], names=result.columns)


def _sql(sql: str, result: Result, params: dict | None = None) -> list[tuple]:
    """``sql`` on the rows of ``result`` (the table ``r``)."""
    con = duckdb.connect()
    try:
        con.register("r", _table(result))
        return con.execute(sql, params or {}).fetchall()
    finally:
        con.close()


def _time_column(result: Result) -> str:
    return next(c for c in result.columns if is_time_column(c))


def _days(column: str, grain: str) -> str:
    """SQL: the days in the period that starts at ``column``. A sum or a count of daily events
    is compared per day: February has about 10% fewer orders than March only because it is
    shorter. A count of monthly snapshot rows (employee-months) is not."""
    return f"date_diff('day', {column}::DATE, ({column}::DATE + INTERVAL 1 {grain.upper()})::DATE)"


def _home(measure, model: SemanticModel) -> str | None:
    if measure.dataset:
        return measure.dataset
    return model.field(measure.field).dataset if measure.field in model.members else None


def is_rate(metric_id: str, model: SemanticModel) -> bool:
    metric = model.metric(metric_id)
    return metric.ratio is not None or (metric.measure is not None and metric.measure.agg == "avg")


def is_distinct(metric_id: str, model: SemanticModel) -> bool:
    """True for a distinct count: an entity in two members counts once in the whole."""
    metric = model.metric(metric_id)
    return metric.measure is not None and metric.measure.agg == "count_distinct"


def weight_metric(metric_id: str, model: SemanticModel) -> str | None:
    """The base that a rate averages over: a ratio's denominator, or for an average the row
    count of its dataset. ``None`` for a sum or a count."""
    metric = model.metric(metric_id)
    if metric.ratio is not None:
        return metric.ratio.denominator
    if metric.measure is None or metric.measure.agg != "avg":
        return None
    home = _home(metric.measure, model)
    return next((m.id for m in model.metrics
                 if m.measure is not None and m.measure.agg == "count" and m.measure.filter is None
                 and _home(m.measure, model) == home), None)


def count_metric(metric_id: str, model: SemanticModel) -> str | None:
    """The events that a rate counts: a ratio's numerator, or for an average the sum of the
    same field ("leavers" for the attrition rate)."""
    metric = model.metric(metric_id)
    if metric.ratio is not None:
        return metric.ratio.numerator
    if metric.measure is None or metric.measure.agg != "avg":
        return None
    m = metric.measure
    return next((x.id for x in model.metrics
                 if x.measure is not None and x.measure.agg == "sum" and x.measure.field == m.field
                 and x.measure.filter == m.filter), None)


@dataclass
class _Split:
    """The parts of a change by the members of one dimension."""

    metric: str
    rows: list[tuple]  # (member, part, share, before value, after value), largest part first
    total: float  # the change of the whole
    level: float  # the value of the whole before


class _Scan:
    def __init__(self, query: Query, ctx, model: SemanticModel, small: list[str], related: list[str],
                 last: date | None = None):
        self.ctx, self.model, self.small, self.related, self.last = ctx, model, small, related, last
        self.lead = query
        self.metric = query.metrics[0]
        self.queries = 0
        self.daily: dict[str, bool] = {}

    def run(self, query: Query) -> Result | None:
        if self.queries >= MAX_SCAN_QUERIES:
            return None
        try:
            compile(query, self.model)
            self.queries += 1
            result = run_query(query, self.ctx.source_id, self.ctx.store)
        except (OutOfScope, QueryRejected, ValueError):
            return None
        return result if result.row_count else None

    @staticmethod
    def q(metrics: list[str], dims: list[str], filters, time: TimeRange | None) -> Query:
        return Query(metrics=list(dict.fromkeys(metrics)), dimensions=dims, filters=filters, time=time)

    def series_time(self) -> TimeRange:
        """The series that the scan reads, by month (by quarter when the question uses quarters).

        Without a start, the series starts at the start of the data. With a start, it starts one
        question period earlier, and at least ``MIN_LOOKBACK`` periods earlier: "the second half
        of 2025" reads January to December 2025, and the split is in July to December; "August
        2025" reads February to August 2025. A last period with only part of its days is left out.
        A monthly snapshot (one day in each month) covers its whole month: its last month is
        complete, but a quarter with only two of its months is not."""
        t = self.lead.time
        grain = "quarter" if t and t.grain == "quarter" else "month"
        end = t.end if t else None
        if self.last is not None:
            # A monthly snapshot dated on the first covers its whole month.
            final = self.last if self.is_daily(self.metric) else \
                (self.last.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
            start = final.replace(day=1)
            if grain == "quarter":
                start = start.replace(month=3 * ((start.month - 1) // 3) + 1)
            if (final + timedelta(days=1)).day != 1 or (
                    grain == "quarter" and (final + timedelta(days=1)).month not in (1, 4, 7, 10)):
                end = min(end, start) if end else start
        begin = None
        if t is not None and t.start is not None:
            stop = t.end or (self.last + timedelta(days=1) if self.last else None)
            if stop is not None and stop > t.start:
                months = (stop.year - t.start.year) * 12 + stop.month - t.start.month
                months = max(months, MIN_LOOKBACK * (3 if grain == "quarter" else 1))
                total = t.start.year * 12 + t.start.month - 1 - months
                begin = date(total // 12, total % 12 + 1, 1)
        return TimeRange(field=t.field if t else None, start=begin, end=end, grain=grain)

    def is_daily(self, metric: str) -> bool:
        """True when the rows of ``metric`` (for a rate, of its base) fall on many days of a
        month: daily events, not monthly snapshots. Code compares the number of days with rows
        with the number of months with rows, over all the data."""
        base = weight_metric(metric, self.model) or count_metric(metric, self.model) \
            if is_rate(metric, self.model) else metric
        if base is None:
            return True
        if base not in self.daily:
            days = self.run(self.q([base], [], [], TimeRange(grain="day")))
            months = self.run(self.q([base], [], [], TimeRange(grain="month")))
            self.daily[base] = bool(days and months and days.row_count > 2 * months.row_count)
        return self.daily[base]

    def per_day(self, metric: str, time: TimeRange) -> bool:
        """True for a sum or a count of daily events: code compares it per day, because
        February has about 10% fewer orders than March only because it is shorter. A count of
        monthly snapshot rows (employee-months) is compared per period."""
        return not is_rate(metric, self.model) and self.is_daily(metric)

    def fmt(self, metric: str, value) -> str:
        if value is None:
            return "no value"
        return f"{value:.2%}" if self.model.metric(metric).format == "percent" else f"{value:,.4g}"

    # 1. The change window
    def window(self, time: TimeRange) -> _Window | None:
        result = self.run(self.q([self.metric], [], self.lead.filters, time))
        if result is None or result.row_count < MIN_PERIODS:
            return None
        tcol = _time_column(result)
        per = f" / {_days(f'"{tcol}"', time.grain)}" if self.per_day(self.metric, time) else ""
        start = self.lead.time.start if self.lead.time else None
        after_start = "t::DATE >= $start" if start is not None else "i > total / 2"
        params = {"start": start} if start is not None else {}
        rows = _sql(f"""
            WITH s AS (SELECT "{tcol}" AS t, "{self.metric}"::DOUBLE{per} AS v FROM r
                       WHERE "{self.metric}" IS NOT NULL),
            n AS (SELECT t, v, row_number() OVER (ORDER BY t) AS i, count(*) OVER () AS total FROM s),
            -- splits in the question's period (else in the latest half of the series), with at
            -- least two periods before
            cand AS (SELECT * FROM n WHERE i >= 3 AND {after_start}),
            level AS (SELECT a.t AS split, false AS spike,
                        abs(avg(b.v) FILTER (WHERE b.t >= a.t) - avg(b.v) FILTER (WHERE b.t < a.t)) AS score,
                        avg(b.v) FILTER (WHERE b.t < a.t) AS base
                      FROM cand a, n b GROUP BY a.t),
            spike AS (SELECT a.t AS split, true AS spike, abs(a.v - avg(b.v)) AS score, avg(b.v) AS base
                      FROM cand a, n b WHERE b.t < a.t GROUP BY a.t, a.v),
            best AS (SELECT * FROM level ORDER BY score DESC LIMIT 1),
            top AS (SELECT * FROM spike ORDER BY score DESC LIMIT 1)
            SELECT split, spike, score, base FROM top
            WHERE score > {SPIKE_OVER_LEVEL} * (SELECT score FROM best)
            UNION ALL SELECT split, spike, score, base FROM best
            LIMIT 1""", result, params)
        if not rows:
            return None
        split, spike, score, base = rows[0]
        if base is None or score is None or score < MIN_SHIFT * max(abs(base), 1e-12):
            return None
        return _Window(split, bool(spike))

    # 2. Breakdown by each small dimension
    def split(self, metric: str, dim: str, filters, time: TimeRange, window: _Window) -> _Split | None:
        if is_distinct(metric, self.model):
            return None  # its parts do not add up to the whole
        rate = is_rate(metric, self.model)
        weight = weight_metric(metric, self.model) if rate else None
        result = self.run(self.q([metric, *([weight] if weight else [])], [dim], filters, time))
        if result is None:
            return None
        after, before = window.cases("t")
        w = f'"{weight}"::DOUBLE' if weight else "1.0"
        if rate:  # parts of the whole rate; share = the member's part of the base
            part, share = "na / all_wa - nb / all_wb", "wa / all_wa"
            vb, va, level = "nb / nullif(wb, 0)", "na / nullif(wa, 0)", "all_nb / all_wb"
        else:  # a sum or a count: per day (daily events) or per period; share = the part before
            part, share = "na / periods_a - nb / periods_b", "nb / nullif(all_nb, 0)"
            vb, va, level = "nb / periods_b", "na / periods_a", "all_nb / periods_b"
        rows = _sql(f"""
            WITH x AS (SELECT "{dim}" AS member, "{_time_column(result)}" AS t,
                              "{metric}"::DOUBLE AS v, {w} AS w FROM r WHERE "{metric}" IS NOT NULL),
            -- A member with no rows in a window counts 0 there: a new member can be the cause.
            m AS (SELECT member,
                    coalesce(sum(v * w) FILTER (WHERE {after}), 0) AS na,
                    coalesce(sum(w) FILTER (WHERE {after}), 0) AS wa,
                    coalesce(sum(v * w) FILTER (WHERE {before}), 0) AS nb,
                    coalesce(sum(w) FILTER (WHERE {before}), 0) AS wb
                  FROM x GROUP BY member),
            d AS (SELECT DISTINCT t, {_days("t", time.grain) if self.per_day(metric, time) else "1"} AS days FROM x),
            p AS (SELECT (SELECT sum(days) FROM d WHERE {after}) AS periods_a,
                         (SELECT sum(days) FROM d WHERE {before}) AS periods_b,
                         bool_and(v = 0 OR v = 1) AS outcome FROM x),
            tot AS (SELECT sum(na) AS all_na, sum(nb) AS all_nb,
                           nullif(sum(wa), 0) AS all_wa, nullif(sum(wb), 0) AS all_wb FROM m)
            SELECT member, {part}, {share}, {vb}, {va}, {level}, outcome
            FROM m, p, tot
            WHERE member IS NOT NULL AND periods_a > 0 AND periods_b > 0
            ORDER BY abs({part}) DESC""", result, {"split": window.split})
        if len(rows) < 2:
            return None
        if rate and rows[0][6]:
            # Each member's rate is 0% or 100%: the dimension sorts the events. Split their count.
            events = count_metric(metric, self.model)
            return self.split(events, dim, filters, time, window) if events and events != metric else None
        parts = [r[:5] for r in rows]
        return _Split(metric, parts, sum(r[1] for r in parts if r[1] is not None), rows[0][5] or 0.0)

    def driver(self, filters, time: TimeRange, window: _Window, skip: set[str], events: bool = False):
        """The member whose part of the change most exceeds its share of the base:
        (metric, dimension, member, note), or ``None``.

        With ``events`` False, only the dimensions that split the base (department, region).
        With ``events`` True, only the dimensions that sort the counted events (leave reason,
        fraud type): a new event type has a share near 0, so it must not compete with a
        segment of the base, and it is no segment to look inside."""
        best = None
        for dim in self.small:
            if dim in skip:
                continue
            found = self.split(self.metric, dim, filters, time, window)
            if found is None or abs(found.total) < MIN_SHIFT * max(abs(found.level), 1e-12):
                continue
            if (found.metric != self.metric) != events:
                continue
            for member, part, share, vb, va in found.rows:
                if part is None or share is None or part * found.total <= 0:
                    continue
                excess = part / found.total - share
                if excess >= MIN_EXCESS and (best is None or excess > best[0]):
                    best = (excess, found.metric, dim, member, min(part / found.total, 1.0), share, vb, va)
        if best is None:
            return None
        _, metric, dim, member, frac, share, vb, va = best
        label = self.model.members[dim].label
        note = (f"{label} = {member} gives {frac:.0%} of the change of {self.model.metric(metric).label} "
                f"with {share:.0%} of the base: {self.fmt(metric, vb)} {window.before}, "
                f"{self.fmt(metric, va)} {window.after}.")
        return metric, dim, str(member), note

    # 3. Related metrics
    def means(self, metric: str, filters, time: TimeRange, window: _Window) -> tuple | None:
        """The mean of ``metric`` before and after: per period for a rate, per day for a sum or a count."""
        result = self.run(self.q([metric], [], filters, time))
        if result is None:
            return None
        tcol = f'"{_time_column(result)}"'
        after, before = window.cases(tcol)
        v = f'"{metric}"::DOUBLE' + (f" / {_days(tcol, time.grain)}" if self.per_day(metric, time) else "")
        b, a = _sql(f"""SELECT avg({v}) FILTER (WHERE {before}), avg({v}) FILTER (WHERE {after}) FROM r""",
                    result, {"split": window.split})[0]
        return None if b is None or a is None or b == 0 else (b, a)

    def related_move(self, filters, time: TimeRange, window: _Window) -> Finding | None:
        own = self.means(self.metric, filters, time, window)
        if own is None:
            return None
        own_move = own[1] / own[0] - 1
        best = None
        for metric in self.related:
            means = self.means(metric, filters, time, window)
            if means is None:
                continue
            move = means[1] / means[0] - 1
            if abs(move) < MIN_RELATED or abs(move - own_move) <= TRACKS * abs(own_move):
                continue  # too small, or it only restates the metric's own move
            if best is None or abs(move) > abs(best[1]):
                best = (metric, move, means)
        if best is None:
            return None
        metric, move, (b, a) = best
        return Finding(self.q([metric], [], filters, time),
                       f"{self.model.metric(metric).label} moved {move:+.0%}: {self.fmt(metric, b)} "
                       f"{window.before}, {self.fmt(metric, a)} {window.after} "
                       f"({self.model.metric(self.metric).label} {own_move:+.0%}).", abs(move))

    def related_gap(self) -> Finding | None:
        """A gap, not a change: the member that the filters fix against the other members, for
        each related rate or average. A sum or a count only shows the size of the member."""
        time = self.lead.time
        plain = time.model_copy(update={"grain": None}) if time and (time.start or time.end) else None
        fixed = {d: v for d, v in segment_of(self.lead).items() if d in self.small}
        if not fixed:
            return None
        dim, member = next(iter(fixed.items()))
        rest = [f for f in self.lead.filters if getattr(f, "member", None) != dim]
        best = None
        for metric in self.related:
            if not is_rate(metric, self.model):
                continue
            result = self.run(self.q([metric], [dim], rest, plain))
            if result is None or result.row_count < 2:
                continue
            one, others = _sql(f"""SELECT max("{metric}"::DOUBLE) FILTER (WHERE "{dim}" = $member),
                                          avg("{metric}"::DOUBLE) FILTER (WHERE "{dim}" <> $member)
                                   FROM r""", result, {"member": member})[0]
            if one is None or not others:
                continue
            gap = one / others - 1
            if abs(gap) >= MIN_RELATED and (best is None or abs(gap) > abs(best[1])):
                best = (metric, gap, one, others)
        if best is None:
            return None
        metric, gap, one, others = best
        return Finding(self.q([metric], [dim], rest, plain),
                       f"{self.model.metric(metric).label} for {self.model.members[dim].label} = "
                       f"{member} is {self.fmt(metric, one)}, {gap:+.0%} against the mean of the "
                       f"other members ({self.fmt(metric, others)}).")

    def change(self) -> list[Finding]:
        time = self.series_time()
        window = self.window(time)
        if window is None:
            return []
        fixed = set(segment_of(self.lead))
        filters = list(self.lead.filters)
        # In this order, cut to MAX_FINDINGS: where in the base, which events, what moved with
        # it, and where inside the first segment.
        level = deeper = None
        found = self.driver(filters, time, window, fixed)
        if found is not None:
            metric, dim, member, note = found
            level = Finding(self.q([metric], [dim], filters, time), note, member=member)
            filters = [*filters, {"member": dim, "op": "eq", "values": [member]}]
            inner = self.driver(filters, time, window, fixed | {dim})
            if inner is not None:
                metric2, dim2, member2, note2 = inner
                deeper = Finding(self.q([metric2], [dim2], filters, time),
                                 f"Inside {self.model.members[dim].label} = {member}: {note2}",
                                 member=member2)
        events = self.driver(list(self.lead.filters), time, window, fixed, events=True)
        sorted_by = None
        if events is not None:
            metric, dim, member, note = events
            sorted_by = Finding(self.q([metric], [dim], list(self.lead.filters), time), note, member=member)
        # A related metric in the driver's segment and in the question's own segment: the
        # larger move. A flow (new hires) can explain a whole count but no single member.
        segments = [filters] + ([list(self.lead.filters)] if filters != list(self.lead.filters) else [])
        moves = [m for m in (self.related_move(f, time, window) for f in segments) if m is not None]
        related = max(moves, key=lambda m: m.strength) if moves else None
        return [f for f in (level, sorted_by, related, deeper) if f is not None]


def scan(query: Query, ctx, model: SemanticModel, small: list[str], related: list[str],
         last: date | None = None) -> tuple[list[Finding], int]:
    """At most ``MAX_FINDINGS`` queries that show where the change of ``query`` sits and what
    moved with it, and the number of queries that the scan ran. ``small`` lists the dimensions
    with few values; ``related`` the metrics to compare; ``last`` the last day of the data."""
    if not query.metrics:
        return [], 0
    s = _Scan(query, ctx, model, small, related, last)
    found: list[Finding] = []
    if query.time is None:  # no period: the question can ask about a gap
        gap = s.related_gap()
        found = [gap] if gap else []
    if not found:
        found = s.change()
    return found[:MAX_FINDINGS], s.queries
