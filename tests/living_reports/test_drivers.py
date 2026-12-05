"""The driver scan on orders with a planted cause: fraud rises in West Web orders from July 2025."""
import duckdb
import pytest

from living_reports.engine import Query
from living_reports.harness import drivers
from living_reports.harness.builder import AskContext
from living_reports.reports.store import ReportStore
from tests.living_reports.conftest import ORDERS_SQL

# i * 6 hours after 2024-01-01: i = 2188 is 2025-07-01. Region West is (i % 7) % 2 = 1 (dealers
# D1, D3, D5); channel Web is i % 3 = 1. Half of those orders are fraud from July 2025.
PLANTED = "(i >= 2188 AND i < 2950 AND (i % 7) % 2 = 1 AND i % 3 = 1 AND i % 2 = 0)"
SQL = (ORDERS_SQL
       .replace("CASE WHEN i % 20 = 0 THEN 1 ELSE 0 END::TINYINT AS is_fraud",
                f"CASE WHEN i % 20 = 0 OR {PLANTED} THEN 1 ELSE 0 END::TINYINT AS is_fraud")
       .replace("WHEN i % 20 = 0 THEN 'identity_theft' ELSE 'none' END AS fraud_type",
                f"WHEN i % 20 = 0 OR {PLANTED} THEN 'identity_theft' ELSE 'none' END AS fraud_type")
       .replace("CASE WHEN i % 20 = 0 THEN 50.0 ELSE 0.0 END AS loss_amount",
                f"CASE WHEN i % 20 = 0 OR {PLANTED} THEN 50.0 ELSE 0.0 END AS loss_amount"))
SMALL = ["orders.sales_channel", "orders.fraud_type", "orders.payment_method", "orders.tenure_band",
         "dealers.region"]
RISE = Query(metrics=["fraud_rate"], time={"start": "2025-01-01", "end": "2025-12-01", "grain": "month"})


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    path = tmp_path / "orders.parquet"
    duckdb.sql(f"COPY ({SQL}) TO '{path}' (FORMAT PARQUET)")
    monkeypatch.setenv("LR_SOURCE_PATH", str(path))
    monkeypatch.setenv("LR_DATA_DIR", str(tmp_path / "lr"))
    from living_reports.semantic.demo import seed_demo
    from living_reports.sources.build import build_demo_source
    from living_reports.sources.registry import reset_sources
    from living_reports.store import get_store, reset_store
    reset_sources()
    reset_store()
    store = get_store()
    seed_demo(store.graph)
    build_demo_source(2)
    return AskContext(store=store, reports=ReportStore(store), source_id="duckdb_demo")


def test_the_scan_finds_the_member_and_the_member_inside_it(ctx):
    model = ctx.store.graph.model()
    found, ran = drivers.scan(RISE, ctx, model, SMALL, [])
    assert ran > 0
    first, second = found[:2]
    # Region West first (or channel Web): the other one is inside it.
    pair = {first.member, second.member}
    assert pair == {"West", "Web"}, [f.note for f in found]
    assert first.query.metrics == ["fraud_rate"] and first.query.time.grain == "month"
    assert "of the change of Fraud rate" in first.note and "from 2025-07-01" in first.note
    inner = second.query.filters[-1]
    assert inner.member in ("dealers.region", "orders.sales_channel") and inner.values == [first.member]
    # The scan looks back one question period (11 months) for the window before the change.
    assert str(first.query.time.start) == "2024-02-01" and str(first.query.time.end) == "2025-12-01"


def test_the_parts_of_the_change_add_up_to_the_change(ctx):
    model = ctx.store.graph.model()
    scan = drivers._Scan(RISE, ctx, model, SMALL, [])
    time = scan.series_time()
    window = scan.window(time)
    assert window is not None and not window.spike and str(window.split)[:10] == "2025-07-01"
    split = scan.split("fraud_rate", "dealers.region", [], time, window)
    whole = scan.split("fraud_rate", "orders.payment_method", [], time, window)
    assert split.total == pytest.approx(whole.total, rel=1e-9)  # the same change, two ways
    west = next(r for r in split.rows if r[0] == "West")
    assert west[1] / split.total > 0.9  # West gives the change


def test_a_dimension_of_the_events_only_is_not_a_driver(ctx):
    # Fraud type sorts the fraud orders: each member's fraud rate is 0% or 100%. The model has
    # no count of fraud orders, so code skips the dimension in place of reading 100% rates.
    model = ctx.store.graph.model()
    scan = drivers._Scan(RISE, ctx, model, ["orders.fraud_type"], [])
    time = scan.series_time()
    assert scan.split("fraud_rate", "orders.fraud_type", [], time, scan.window(time)) is None
    assert drivers.count_metric("fraud_rate", model) is None
    assert drivers.weight_metric("fraud_rate", model) == "order_count"


def test_a_related_metric_that_moves_is_a_finding_and_one_that_tracks_is_not(ctx, monkeypatch):
    model = ctx.store.graph.model()
    # The order count per day is flat (February is only shorter), so there is no change window.
    flat = Query(metrics=["order_count"], time={"start": "2025-01-01", "end": "2025-12-01", "grain": "month"})
    assert drivers.scan(flat, ctx, model, [], ["fraud_loss", "order_value"])[0] == []
    west = Query(metrics=["fraud_rate"], filters=[{"member": "dealers.region", "op": "eq", "values": ["West"]}],
                 time={"start": "2025-01-01", "end": "2025-12-01", "grain": "month"})
    # Fraud loss is 50 for each fraud order: it moves with the fraud rate and only restates it.
    found, _ = drivers.scan(west, ctx, model, [], ["fraud_loss"])
    assert all(f.query.metrics != ["fraud_loss"] for f in found)
    monkeypatch.setattr(drivers, "TRACKS", 0.0)
    found, _ = drivers.scan(west, ctx, model, [], ["fraud_loss"])
    assert found[-1].query.metrics == ["fraud_loss"] and "Fraud loss moved +" in found[-1].note


def test_a_question_with_no_period_compares_the_member_with_the_others(ctx):
    model = ctx.store.graph.model()
    west = Query(metrics=["order_count"], filters=[{"member": "dealers.region", "op": "eq", "values": ["West"]}])
    found, _ = drivers.scan(west, ctx, model, SMALL, ["fraud_rate"])
    assert len(found) == 1 and found[0].query.dimensions == ["dealers.region"]
    assert found[0].query.filters == [] and "Region = West" in found[0].note
    assert "Fraud rate for Region = West" in found[0].note
    assert "against the mean of the other members" in found[0].note


def test_a_gap_in_a_sum_only_shows_the_size_of_the_member(ctx):
    # West has fewer orders, so its fraud loss is smaller: that is no cause of anything.
    model = ctx.store.graph.model()
    west = Query(metrics=["order_count"], filters=[{"member": "dealers.region", "op": "eq", "values": ["West"]}])
    found, _ = drivers.scan(west, ctx, model, SMALL, ["fraud_loss", "order_value"])
    assert all("against the mean of the other members" not in f.note for f in found)


def test_the_related_metrics_of_a_count_include_the_other_counts_and_sums(ctx):
    from living_reports.harness.agent import related_metrics
    model = ctx.store.graph.model()
    assert set(related_metrics("order_count", model)) == {"fraud_loss", "fraud_rate", "order_value"}
    assert related_metrics("fraud_rate", model) == []  # no other rate on the dataset


def test_code_writes_a_supporting_section_that_cites_the_driver(ctx):
    from living_reports.harness.builder import build_section
    model = ctx.store.graph.model()
    found, _ = drivers.scan(RISE, ctx, model, SMALL, [])
    report = build_section("Why did fraud rise?", found[0].query, "why", [], None, ctx,
                           narrate=False, focus=(found[0].member,))
    section = report.spec.sections[0]
    assert section.narration == "code" and section.review.reason is None
    cited = [c for c in report.spec.claims.values() if f"{{claim:{c.id}}}" in section.blocks[0].text]
    assert any(found[0].member in c.segment.values() for c in cited)


# --- Rules on a series that the test writes (the scan's queries return it) ---

def _series(values: dict[str, float], metric: str = "order_count"):
    from living_reports.metrics.runner import Result
    rows = [[k, v] for k, v in values.items()]
    return Result.model_construct(columns=["orders.order_date:month", metric], rows=rows,
                                  row_count=len(rows), metric_meta={}, dimensions=[], labels={})


def _months(start: str, values: list[float]) -> dict[str, float]:
    from datetime import date
    y, m = int(start[:4]), int(start[5:7])
    out = {}
    for v in values:
        out[date(y, m, 1)] = v
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _window_of(ctx, monkeypatch, query, values):
    scan = drivers._Scan(query, ctx, ctx.store.graph.model(), [], [])

    def run(q):  # the months of the series that the scan asks for
        t = q.time
        return _series({k: v for k, v in values.items()
                        if (t.start is None or k >= t.start) and (t.end is None or k < t.end)})
    monkeypatch.setattr(scan, "run", run)
    monkeypatch.setattr(scan, "daily", {"order_count": False})
    return scan.window(scan.series_time())


def test_the_change_must_start_in_the_question_period(ctx, monkeypatch):
    # A large rise in January 2025 and a fall from September 2025. "The second half of 2025"
    # asks about the fall: the January rise is only the window before it.
    values = _months("2024-01-01", [100] * 12 + [200] * 8 + [150] * 4)
    h2 = Query(metrics=["order_count"], time={"start": "2025-07-01", "end": "2026-01-01", "grain": "month"})
    window = _window_of(ctx, monkeypatch, h2, values)
    assert str(window.split) == "2025-09-01" and not window.spike


def test_the_series_of_a_question_period_has_an_equal_period_before_it(ctx, monkeypatch):
    model = ctx.store.graph.model()
    h2 = Query(metrics=["order_count"], time={"start": "2025-07-01", "end": "2026-01-01", "grain": "month"})
    scan = drivers._Scan(h2, ctx, model, [], [])
    monkeypatch.setattr(scan, "daily", {"order_count": True})
    time = scan.series_time()
    assert (str(time.start), str(time.end), time.grain) == ("2025-01-01", "2026-01-01", "month")
    quarters = Query(metrics=["order_count"], time={"start": "2025-01-01", "end": "2026-01-01", "grain": "quarter"})
    scan = drivers._Scan(quarters, ctx, model, [], [])
    monkeypatch.setattr(scan, "daily", {"order_count": True})
    time = scan.series_time()
    assert (str(time.start), time.grain) == ("2023-07-01", "quarter")  # 6 quarters before
    # A question about one month still gets a base: six months before it.
    august = Query(metrics=["order_count"], time={"start": "2025-08-01", "end": "2025-09-01", "grain": "month"})
    scan = drivers._Scan(august, ctx, model, [], [])
    monkeypatch.setattr(scan, "daily", {"order_count": True})
    assert str(scan.series_time().start) == "2025-02-01"


def test_a_one_month_spike_gets_a_window(ctx, monkeypatch):
    values = _months("2024-01-01", [100] * 19 + [400] + [100] * 4)
    august = Query(metrics=["order_count"], time={"start": "2025-08-01", "end": "2025-09-01", "grain": "month"})
    window = _window_of(ctx, monkeypatch, august, values)
    assert window is not None and str(window.split) == "2025-08-01"


def test_without_a_start_the_change_is_in_the_latest_half(ctx, monkeypatch):
    # The largest shift is in the first half of the series (month 4); the one in month 18 wins.
    values = _months("2024-01-01", [100] * 3 + [300] * 14 + [360] * 7)
    window = _window_of(ctx, monkeypatch, Query(metrics=["order_count"], time={"grain": "month"}), values)
    assert str(window.split) == "2025-06-01"


def test_a_spike_in_one_period_wins_over_a_smaller_level_shift(ctx, monkeypatch):
    values = _months("2024-01-01", [100] * 19 + [400] + [100] * 4)
    window = _window_of(ctx, monkeypatch, Query(metrics=["order_count"], time={"grain": "month"}), values)
    assert window.spike and str(window.split) == "2025-08-01"
    assert window.after == "in the period 2025-08-01"


def test_monthly_snapshot_rows_are_not_compared_per_day(ctx, monkeypatch):
    # Employee-months: one row date in each month. At quarter grain a quarter has 3 such days.
    from living_reports.engine.query import TimeRange
    model = ctx.store.graph.model()
    q = Query(metrics=["order_count"], time={"start": "2025-01-01", "end": "2026-01-01", "grain": "quarter"})
    scan = drivers._Scan(q, ctx, model, [], [])
    monthly = _series(_months("2024-01-01", [10] * 24))
    monkeypatch.setattr(scan, "run", lambda query: monthly)
    assert not scan.per_day("order_count", TimeRange(grain="quarter"))
    assert drivers._Scan(q, ctx, model, [], []).per_day("order_count", TimeRange(grain="quarter"))  # daily orders


def test_the_last_month_of_a_snapshot_is_complete(ctx, monkeypatch):
    from datetime import date
    model = ctx.store.graph.model()
    q = Query(metrics=["order_count"], time={"start": "2025-01-01", "end": "2026-01-01", "grain": "month"})
    snapshot = drivers._Scan(q, ctx, model, [], [], last=date(2025, 11, 1))
    monkeypatch.setattr(snapshot, "daily", {"order_count": False})
    assert str(snapshot.series_time().end) == "2026-01-01"
    events = drivers._Scan(q, ctx, model, [], [], last=date(2025, 11, 1))
    monkeypatch.setattr(events, "daily", {"order_count": True})
    assert str(events.series_time().end) == "2025-11-01"  # 1 of 30 days of November
    quarters = Query(metrics=["order_count"], time={"start": "2025-01-01", "end": "2026-01-01", "grain": "quarter"})
    snapshot = drivers._Scan(quarters, ctx, model, [], [], last=date(2025, 11, 1))
    monkeypatch.setattr(snapshot, "daily", {"order_count": False})
    assert str(snapshot.series_time().end) == "2025-10-01"  # Q4 has October and November only


@pytest.mark.parametrize("part, driver", [(0.7, True), (0.6, False)])
def test_a_driver_exceeds_its_share_of_the_base_by_25_points(ctx, monkeypatch, part, driver):
    # Web has 40% of the base. A part of 70% of the change is 30 points over: a driver.
    # A part of 60% is 20 points over: not a driver.
    model = ctx.store.graph.model()
    scan = drivers._Scan(RISE, ctx, model, ["orders.sales_channel"], [])
    rows = [("Web", part, 0.4, 1.0, 2.0), ("Phone", 1 - part, 0.6, 1.0, 1.5)]
    monkeypatch.setattr(scan, "split", lambda *a: drivers._Split("fraud_rate", rows, 1.0, 1.0))
    window = drivers._Window("2025-07-01", False)
    assert (scan.driver([], None, window, set()) is not None) is driver


def test_a_related_metric_that_moves_less_than_15_percent_is_no_finding(ctx):
    model = ctx.store.graph.model()
    found, _ = drivers.scan(RISE, ctx, model, [], ["order_value"])
    assert found == []


def test_a_distinct_count_is_not_split_by_member(ctx, monkeypatch):
    # A dealer with orders in two channels counts once in the whole: the parts do not add up.
    # (The demo's dealer count has no time field, so the test marks the order count as distinct.)
    model = ctx.store.graph.model()
    assert drivers.is_distinct("dealer_count", model) and not drivers.is_distinct("order_count", model)
    scan = drivers._Scan(Query(metrics=["order_count"], time={"grain": "month"}), ctx, model, [], [])
    time, window = scan.series_time(), drivers._Window("2025-07-01", False)
    assert scan.split("order_count", "orders.sales_channel", [], time, window) is not None
    monkeypatch.setattr(drivers, "is_distinct", lambda metric, model: metric == "order_count")
    assert scan.split("order_count", "orders.sales_channel", [], time, window) is None


def test_a_dimension_of_the_events_is_a_finding_next_to_the_driver_of_the_base(ctx, monkeypatch):
    # With a count of the fraud events (fraud loss is 50 for each one), fraud type sorts the
    # events. A new type has a share of the base near 0, so it must not replace West or Web.
    monkeypatch.setattr(drivers, "count_metric",
                        lambda metric, model: "fraud_loss" if metric == "fraud_rate" else None)
    model = ctx.store.graph.model()
    found, _ = drivers.scan(RISE, ctx, model, SMALL, [])
    assert {found[0].member, found[2].member} == {"West", "Web"}, [f.note for f in found]
    assert found[1].query.dimensions == ["orders.fraud_type"] and found[1].member == "identity_theft"
    assert found[1].query.metrics == ["fraud_loss"]
