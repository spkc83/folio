"""A rate over time gets a quarterly series from the engine, so its claims see more than the last months."""
import pytest

from living_reports.engine import Query, TimeRange
from living_reports.harness.builder import AskContext, run_section
from living_reports.reports.store import ReportStore


@pytest.fixture
def ctx(store2):
    return AskContext(store=store2, reports=ReportStore(store2), source_id="duckdb_demo")


def _grain(result):
    return next(c for c in result.columns if ":" in c).rsplit(":", 1)[-1]


def test_a_rate_by_month_gets_a_quarterly_rollup(ctx):
    results, _ = run_section(Query(metrics=["fraud_rate"], time=TimeRange(grain="month")), "q1", ctx)
    assert _grain(results["q1_rollup"]) == "quarter"
    assert "q1_member_rollup" not in results


def test_a_rate_by_member_and_month_gets_a_member_rollup(ctx):
    query = Query(metrics=["fraud_rate"], dimensions=["dealers.region"], time=TimeRange(grain="month"))
    results, _ = run_section(query, "q1", ctx)
    assert _grain(results["q1_rollup"]) == "quarter"
    assert _grain(results["q1_member_rollup"]) == "quarter"
    assert "dealers.region" in results["q1_member_rollup"].columns


def test_an_amount_needs_no_rollup(ctx):
    results, _ = run_section(Query(metrics=["fraud_loss"], time=TimeRange(grain="month")), "q1", ctx)
    assert "q1_rollup" not in results


def test_a_rate_with_no_time_grain_gets_a_quarterly_rollup_for_its_series(ctx):
    results, _ = run_section(Query(metrics=["fraud_rate"], dimensions=["dealers.region"]), "q1", ctx)
    assert _grain(results["q1_rollup"]) == "quarter"
    assert "q1_member_rollup" not in results  # a breakdown with no time has no member series


def test_a_quarterly_rate_point_does_not_claim_to_sum_months(ctx):
    """A rate cannot be summed: its quarterly facts come from the engine's quarterly query."""
    from living_reports.harness.claims import claims_for

    query = Query(metrics=["fraud_rate"], dimensions=["dealers.region"])
    results, facts = run_section(query, "q1", ctx)
    out = claims_for(query, "q1", results, facts)
    quarterly = [f for f in out.derived if f.id.startswith("q1.derived.fraud_rate.quarter.")]
    assert quarterly
    assert all(f.basis.startswith("the quarterly value, computed from the quarter's rows (not a sum)")
               for f in quarterly)
    assert not any("sum of" in (f.basis or "") for f in quarterly)


@pytest.mark.parametrize("query, period", [
    (Query(metrics=["fraud_rate"], dimensions=["dealers.region"]), ("2024-01-01", "2026-01-31")),
    (Query(metrics=["fraud_rate"]), ("2024-01-01", "2026-01-31")),
    (Query(metrics=["fraud_rate"], time=TimeRange(grain="month")), ("2024-01-01", "2026-01-31")),
    (Query(metrics=["fraud_rate"], dimensions=["dealers.region"], time=TimeRange(end="2025-10-01")),
     ("2024-01-01", "2025-09-30")),
    (Query(metrics=["fraud_rate"], dimensions=["dealers.region"], time=TimeRange(start="2024-03-01")),
     ("2024-03-01", "2026-01-31")),
])
def test_a_rate_names_the_period_of_its_values_not_of_its_last_quarters(ctx, query, period):
    """The series of a rate keeps its last six quarters. The value covers all the data, so the
    claim's period and the "What was counted" line must not start at the first of those quarters."""
    from living_reports.harness.brief import month_range
    from living_reports.harness.builder import prepare_section

    results, facts = run_section(query, "q1", ctx)
    months = sorted(str(r[0])[:7] for r in results.get("q1_months", results["q1"]).rows)
    assert (months[0], months[-1]) == (period[0][:7], period[1][:7])  # the data the test expects
    data = prepare_section("How is the fraud rate?", query, "q1", results, facts,
                           ctx.store.graph.model(), ctx)
    value = next(c for c in data.claims.claims if c.id == "q1.value.fraud_rate") \
        if not query.is_time_series else None
    if value is not None:
        assert value.period == period
    assert tuple(d.isoformat() for d in data.claims.period) == period
    assert month_range(*data.claims.period) in data.brief.counted
