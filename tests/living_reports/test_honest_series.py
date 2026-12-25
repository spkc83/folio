"""Claims and labels that do not hide what the data shows.

A turn in between, a period that the data does not fill, the main story of a two-way table, a
change that the section's chart does not draw, and the reason that code wrote a section.
"""
from datetime import date

from living_reports.engine import Query, TimeRange
from living_reports.harness.builder import AskContext, _kicker, draft_reason, drawn_facts, series_blocks
from living_reports.harness.claims import check, claims_for, readable
from living_reports.metrics.runner import to_facts
from living_reports.reports.payload import periods
from living_reports.spec.models import Series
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
        "Overall discount rate across all region and store format pairs was 13.86% in 2025")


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


def test_the_kicker_says_where_the_data_starts_and_ends():
    # "Revenue from 2023 to 2025" with data from Jan 2024 to Nov 2025: the rows cover less.
    query = Query(metrics=["discount_rate"], time=TimeRange(start=date(2023, 1, 1), end=date(2026, 1, 1)))
    rows = [[f"{y}-{m:02d}-01", 0.1] for y in (2024, 2025) for m in range(1, 13)][:-1]
    months = result([MONTH, "discount_rate"], rows, [MONTH], meta=RATE)
    main = result(["discount_rate"], [[0.1]], [], meta=RATE)
    assert _kicker(query, {"q1": main, "q1_months": months}, "q1") == (
        "Discount rate, Jan 2023 – Dec 2025 (data from Jan 2024 to Nov 2025)")
    only_start = query.model_copy(update={"time": TimeRange(start=date(2023, 1, 1), end=date(2025, 12, 1))})
    assert _kicker(only_start, {"q1": main, "q1_months": months}, "q1") == (
        "Discount rate, Jan 2023 – Nov 2025 (data from Jan 2024)")


def test_a_cited_change_of_the_total_gets_a_line_under_the_bars():
    out, facts = _monthly([0.10, 0.08, 0.13])
    claims = {c.id: c for c in out.claims}
    known = out.facts(facts)
    (change,) = by_kind(out.claims, "change")
    series = [c for c in out.claims if c.evidence.series and c.kind in ("change", "trend", "peak")]
    text = " ".join(f"{{claim:{c.id}}}." for c in series)
    bars = result([REGION, "discount_rate"], [["South", 0.1]], [REGION], meta=RATE)
    (line,) = series_blocks([text], claims, drawn_facts(bars, "q1"), known)
    assert line.form == "line" and line.title == "Discount rate by month"
    assert set(line.claims) == {c.id for c in series}
    assert series_blocks(["No change cited."], claims, drawn_facts(bars, "q1"), known) == []


def test_a_monthly_trend_cites_the_rows_that_the_line_chart_draws():
    """In a section by month, the change reads the chart's own points: no second chart."""
    out, facts = _monthly([0.10, 0.08, 0.13])
    (change,) = by_kind(out.claims, "change")
    points = [p.fact for p in change.evidence.series]
    assert points == ["q1.discount_rate.2025-01-01", "q1.discount_rate.2025-02-01", "q1.discount_rate.2025-03-01"]
    main = result([MONTH, "discount_rate"], [[f"2025-{m:02d}-01", 0.1] for m in (1, 2, 3)], [MONTH], meta=RATE)
    claims = {c.id: c for c in out.claims}
    assert series_blocks([f"{{claim:{change.id}}}."], claims, drawn_facts(main, "q1"), {}) == []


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


def test_a_shorter_series_shares_the_line_that_holds_its_points():
    """A change over Q1-Q3 and a trend over Q1 to Oct-Nov read one quarterly line."""
    from living_reports.spec.models import Claim, Evidence, SeriesPoint

    def claim(cid, kind, keys, params):
        series = [SeriesPoint(label=k, fact=f"q1.derived.discount_rate.quarter.all.{k}") for k in keys]
        return Claim(id=cid, kind=kind, text="", facts=[], query_ref="q1", params=params,
                     evidence=Evidence(series=series))

    change = claim("q1.change", "change", ["2025-Q1", "2025-Q2", "2025-Q3"], {"subject": "Discount rate"})
    trend = claim("q1.trend", "trend", ["2025-Q1", "2025-Q2", "2025-Q3", "2025-Q4"], {"subject": "Discount rate"})
    claims = {c.id: c for c in (change, trend)}
    (line,) = series_blocks(["{claim:q1.change}. {claim:q1.trend}."], claims, set(), {})
    # The longest series draws the points; the grain comes from the fact ids, not the params.
    assert line == Series(claims=["q1.trend", "q1.change"], title="Discount rate by quarter")


def test_a_claim_on_one_dimension_of_a_pair_table_gets_bars():
    """"Outlet had the highest discount rate of the 3 store formats" reads q1_by1, not the pairs."""
    from living_reports.spec.models import Claim, Evidence, EvidenceRow

    rows = [EvidenceRow(label=f, fact=f"q1_by1.discount_rate.{f}", highlight=f == "Outlet")
            for f in ("Outlet", "Standard", "Flagship")]
    claim = Claim(id="q1.extreme.max.by1", kind="extreme", text="", facts=["q1_by1.discount_rate.Outlet"],
                  query_ref="q1", evidence=Evidence(by="Store format", rows=rows))
    pairs = result([REGION, FORMAT, "discount_rate"], [["South", "Outlet", 0.23]], [REGION, FORMAT], meta=RATE)
    from living_reports.metrics.runner import Fact
    facts = {"q1_by1.discount_rate.Outlet": Fact(id="q1_by1.discount_rate.Outlet", label="Discount rate · Outlet",
                                                 value=0.23, formatted="23.04%", query_hash="h", source_id="s")}
    (bars,) = series_blocks(["{claim:q1.extreme.max.by1}."], {claim.id: claim}, drawn_facts(pairs, "q1"), facts)
    assert bars == Series(claims=[claim.id], title="Discount rate by store format", form="bars")
    # A rank on the drawn rows needs no second chart.
    drawn = {r.fact for r in rows}
    assert series_blocks(["{claim:q1.extreme.max.by1}."], {claim.id: claim}, drawn, facts) == []


def test_a_supporting_chart_with_a_missing_point_does_not_block_the_save():
    """After a refresh, a point can be gone; the claim is stale, and the spec still validates."""
    from living_reports.spec.models import Claim, Evidence, Prose, ReportSpec, Section, SeriesPoint
    from living_reports.spec.validate import validate_spec

    claim = Claim(id="q1.change", kind="change", text="", facts=[], query_ref="q1",
                  evidence=Evidence(series=[SeriesPoint(label="Jul 2025", fact="q1.derived.x.month.all.2025-07")]))
    spec = ReportSpec(title="T", objective="status", claims={claim.id: claim}, sections=[Section(
        id="s1", heading="H", intent="", blocks=[Prose(text="{claim:q1.change}."),
                                                  Series(claims=["q1.change"], title="X by month")])])
    assert [i.code for i in validate_spec(spec, {}, {})] == []
    gone = spec.model_copy(update={"claims": {}})
    assert "unknown_claim" in [i.code for i in validate_spec(gone, {}, {})]


def test_comparisons_on_one_breakdown_share_one_bar_chart():
    """The highest and the lowest store format read different rows of the same breakdown."""
    from living_reports.spec.models import Claim, Evidence, EvidenceRow

    def claim(cid, rows, top):
        return Claim(id=cid, kind="extreme", text="", facts=[f"q1_by1.discount_rate.{top}"], query_ref="q1",
                     evidence=Evidence(by="Store format", rows=[
                         EvidenceRow(label=r, fact=f"q1_by1.discount_rate.{r}", highlight=r == top) for r in rows]))

    high = claim("q1.max", ["Outlet", "Standard"], "Outlet")
    low = claim("q1.min", ["Standard", "Flagship"], "Flagship")
    (bars,) = series_blocks(["{claim:q1.max} {claim:q1.min}"], {"q1.max": high, "q1.min": low}, set(), {})
    assert bars.form == "bars" and bars.claims == ["q1.max", "q1.min"]


def test_a_filtered_monthly_trend_cites_the_chart_rows():
    """"Discount rate by month" for Flagship: the filter is in the segment, not in the rows."""
    query = Query(metrics=["discount_rate"], time=TimeRange(grain="month"),
                  filters=[{"member": FORMAT, "op": "eq", "values": ["Flagship"]}])
    main = result([MONTH, "discount_rate"], [[f"2025-{m:02d}-01", v] for m, v in ((1, 0.10), (2, 0.08), (3, 0.13))],
                  [MONTH], meta=RATE)
    facts = to_facts(main, "q1")
    out = claims_for(query, "q1", {"q1": main}, facts)
    (change,) = by_kind(out.claims, "change")
    assert [p.fact for p in change.evidence.series] == [f.id for f in facts]
    assert series_blocks([f"{{claim:{change.id}}}."], {change.id: change}, drawn_facts(main, "q1"), {}) == []


def test_the_main_chart_draws_its_first_metric_only():
    both = {**RATE, "discounts": {"label": "Discounts", "format": "currency", "agg": "sum", "definition": ""}}
    main = result([MONTH, "discount_rate", "discounts"], [["2025-01-01", 0.1, 5.0]], [MONTH], meta=both)
    assert drawn_facts(main, "q1") == {f.id for f in to_facts(main, "q1") if f.metric == "discount_rate"}


def test_a_target_on_the_total_gets_no_bars():
    """The value and the target show in the working line; two bars "Gross margin" and "Target" add nothing."""
    from living_reports.spec.models import Claim, Evidence, EvidenceRow

    target = Claim(id="q1.target", kind="target", text="", facts=["q1_total.gross_margin", "q1.derived.gross_margin.target"],
                   query_ref="q1", evidence=Evidence(rows=[
                       EvidenceRow(label="Gross margin", fact="q1_total.gross_margin", highlight=True),
                       EvidenceRow(label="Target", fact="q1.derived.gross_margin.target")]))
    assert series_blocks(["{claim:q1.target}."], {target.id: target}, set(), {}) == []
