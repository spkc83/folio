"""Claims and labels that do not hide what the data shows.

A turn in between, a period that the data does not fill, the main story of a two-way table, a
change that shows only in the evidence drawer, and the reason that code wrote a section.
"""
from datetime import date

from living_reports.engine import Query, TimeRange
from living_reports.harness.builder import AskContext, _kicker, draft_reason, series_line
from living_reports.harness.claims import check, claims_for, readable
from living_reports.metrics.runner import to_facts
from living_reports.reports.payload import periods
from living_reports.spec.models import Line
from tests.living_reports.test_claims import MONTH, by_kind, result

RATE = {"discount_rate": {"label": "Discount rate", "format": "percent", "agg": "ratio",
                          "definition": "", "better": "lower"}}
REGION, FORMAT = "stores.region", "stores.store_format"
NAMES = {REGION: "Region", FORMAT: "Store format"}


def _named(r):
    r.labels.update(NAMES)
    return r


def _monthly(values):
    query = Query(metrics=["discount_rate"], time=TimeRange(grain="month"))
    rows = [[f"2025-{m:02d}-01", v] for m, v in enumerate(values, start=1)]
    main = result([MONTH, "discount_rate"], rows, [MONTH], meta=RATE)
    facts = to_facts(main, "q1")
    return claims_for(query, "q1", {"q1": main}, facts), facts


def test_a_change_names_a_turn_in_between():
    out, facts = _monthly([0.10, 0.08, 0.13])
    known = out.facts(facts)
    (change,) = by_kind(out.claims, "change")
    assert readable(change.text, known) == (
        "Discount rate rose sharply from 10.00% in Jan 2025 to 13.00% in Mar 2025 (+30.0%), "
        "a change for the worse, after a low of 8.00% in Feb 2025")
    assert change.word is None  # "rose sharply" alone hides the low: the writer cites the claim
    assert check(change, known)
    # New data with no low in between: the stored claim no longer holds.
    moved = dict(known)
    moved[change.params["turn"]] = moved[change.params["turn"]].model_copy(update={"value": 0.11})
    assert not check(change, moved)


def test_a_small_dip_is_no_turn():
    out, facts = _monthly([0.100, 0.099, 0.13])  # -1% is within the flat line
    (change,) = by_kind(out.claims, "change")
    assert "after a" not in readable(change.text, out.facts(facts))


def test_a_trend_counts_the_steps_after_the_first_period():
    out, facts = _monthly([0.100, 0.101, 0.13])
    (trend,) = by_kind(out.claims, "trend")
    assert readable(trend.text, out.facts(facts)).startswith(
        "Discount rate rose in 1 of the 2 months after Jan 2025 and was flat in the other: ")


def _pairs_case():
    """Discount rate by region and store format: every Outlet pair near 23%, the others near 11%."""
    pairs = [("South", "Outlet", 0.2322), ("North", "Outlet", 0.2303), ("West", "Flagship", 0.1122),
             ("North", "Standard", 0.1104), ("North", "Flagship", 0.1090)]
    query = Query(metrics=["discount_rate"], dimensions=[REGION, FORMAT])
    main = result([REGION, FORMAT, "discount_rate"], [list(r) for r in pairs], [REGION, FORMAT], meta=RATE)
    total = result(["discount_rate"], [[0.1386]], [], meta=RATE)
    by_region = result([REGION, "discount_rate"], [["South", 0.15], ["North", 0.14], ["West", 0.13]],
                       [REGION], meta=RATE)
    by_format = result([FORMAT, "discount_rate"],
                       [["Outlet", 0.2304], ["Standard", 0.1104], ["Flagship", 0.1100]], [FORMAT], meta=RATE)
    results = {k: _named(r) for k, r in
               {"q1": main, "q1_total": total, "q1_by0": by_region, "q1_by1": by_format}.items()}
    facts = [*to_facts(main, "q1"), *to_facts(total, "q1_total"), *to_facts(by_region, "q1_by0"),
             *to_facts(by_format, "q1_by1")]
    return query, results, facts


def test_a_two_way_table_leads_with_the_dimension_that_splits_it():
    query, results, facts = _pairs_case()
    out = claims_for(query, "q1", results, facts)
    known = out.facts(facts)
    first, second = (readable(c.text, known) for c in out.claims[:2])
    assert first == "Outlet had the highest discount rate of the 3 store formats (23.04%)"
    assert second == "Outlet's discount rate (23.04%) was 2.1× Flagship's (11.00%)"
    assert all(check(c, known) for c in out.claims)


def test_the_total_of_a_breakdown_has_a_subject_and_a_period():
    query, results, facts = _pairs_case()
    query = query.model_copy(update={"time": TimeRange(start=date(2025, 1, 1), end=date(2026, 1, 1))})
    out = claims_for(query, "q1", results, facts)
    (value,) = by_kind(out.claims, "value")
    assert readable(value.text, out.facts(facts)) == (
        "Total discount rate across all region and store format pairs was 13.86% in 2025")


def test_a_period_that_the_data_does_not_fill_compares_the_same_months():
    months = [f"2025-{m:02d}-01" for m in range(1, 12)]  # the data ends in November
    cur, prev = periods(date(2025, 1, 1), date(2026, 1, 1), months)
    assert cur == (date(2025, 1, 1), date(2025, 12, 1))
    assert prev == (date(2024, 1, 1), date(2024, 12, 1))
    full = periods(date(2025, 1, 1), date(2026, 1, 1), [*months, "2025-12-01"])
    assert full == ((date(2025, 1, 1), date(2026, 1, 1)), (date(2024, 1, 1), date(2025, 1, 1)))


def test_the_kicker_says_where_the_data_ends():
    query = Query(metrics=["discount_rate"], time=TimeRange(start=date(2025, 1, 1), end=date(2026, 1, 1)))
    months = result([MONTH, "discount_rate"], [[f"2025-{m:02d}-01", 0.1] for m in range(1, 12)],
                    [MONTH], meta=RATE)
    main = result(["discount_rate"], [[0.1]], [], meta=RATE)
    assert _kicker(query, {"q1": main, "q1_months": months}, "q1") == (
        "Discount rate, Jan 2025 – Dec 2025 (data to Nov 2025)")


def test_a_cited_change_of_the_total_gets_a_line_under_the_bars():
    query = Query(metrics=["discount_rate"], dimensions=[REGION])
    out, facts = _monthly([0.10, 0.08, 0.13])
    claims = {c.id: c for c in out.claims}
    (change,) = by_kind(out.claims, "change")
    results = {"q1": result([REGION, "discount_rate"], [["South", 0.1]], [REGION], meta=RATE),
               "q1_months": result([MONTH, "discount_rate"], [["2025-01-01", 0.1]], [MONTH], meta=RATE)}
    assert series_line(query, "q1", results, [f"{{claim:{change.id}}}."], claims) == [
        Line(query_ref="q1_months", title="Discount rate by month")]
    assert series_line(query, "q1", results, ["No change cited."], claims) == []


def test_code_text_says_why_the_drafts_failed(store):
    ctx = AskContext(store=store, reports=None, source_id="duckdb_demo")
    ctx.drafts, ctx.draft_notes = ["code_check"], [["long_sentence: the sentence that starts"]]
    assert draft_reason(ctx) == "style"
    ctx.drafts, ctx.draft_notes = ["code_check"], [["raw_number at sections.s1.blocks.0"]]
    assert draft_reason(ctx) == "claims"
    ctx.drafts = ["code_check", "judge"]
    assert draft_reason(ctx) == "judge"
    ctx.drafts = ["invalid_json"]
    assert draft_reason(ctx) == "format"
