"""The agent loop with a scripted model: steps, limits, repeats, the code finish, and fallback."""
import pytest

from living_reports.harness import agent, drivers, router
from living_reports.harness.agent import CAUSE, needs_loop
from living_reports.harness.builder import AskContext
from living_reports.harness.ladder import _pipeline, run_ladder
from living_reports.harness.router import RoutedQuestion
from living_reports.reports.store import ReportStore
from living_reports.sandbox.runner import deno_path

WHY = "Why did orders change by region?"
ROUTED = {"objective": "why", "query": {"metrics": ["order_count"], "dimensions": ["region"]},
          "clarify": None, "assumptions": [], "out_of_scope": None}
LOSS = {"metrics": ["fraud_loss"], "dimensions": ["region"]}


def step(action, **kw):
    return {"thought": "", "action": action, "query": None, "find": None, "keep": [], "lead": None, **kw}


def words(fact, title="Orders"):
    return {"title": title, "heading": title, "paragraphs": [f"The total was {{fact:{fact}}}."],
            "action": None}


REAL_SCAN = drivers.scan


@pytest.fixture(autouse=True)
def no_scan(monkeypatch):
    """The loop tests script each model step; the driver scan has its own tests below."""
    monkeypatch.setattr(drivers, "scan", lambda *a, **k: ([], 0))


@pytest.fixture
def ctx(store2, monkeypatch):
    monkeypatch.setenv("LR_SMALL_MODEL", "ollama/small")
    monkeypatch.delenv("LR_FRONTIER_MODEL", raising=False)
    monkeypatch.delenv("LR_DECIDE_MODEL", raising=False)
    monkeypatch.setenv("LR_ROUTE_MODE", "model")
    monkeypatch.setenv("LR_AGENT_LOOP", "1")
    return AskContext(store=store2, reports=ReportStore(store2), source_id="duckdb_demo")


def routed(**kw):
    return RoutedQuestion(objective="why", query={"metrics": ["order_count"]}, **kw)


def test_needs_loop_takes_cause_and_multi_step_questions_only(monkeypatch):
    monkeypatch.setenv("LR_AGENT_LOOP", "1")
    assert needs_loop(routed(), "Why did orders fall?", None, None)
    assert needs_loop(routed(), "What is driving fraud up?", None, None)
    assert needs_loop(routed(multi_step=True), "Orders by region", None, None)
    assert not needs_loop(routed(), "Which channel drives the most orders?", None, None)
    assert not needs_loop(routed(), "Why did orders fall?", "r1", None)  # a follow-up
    assert not needs_loop(RoutedQuestion(objective="why"), "Why did orders fall?", None, None)
    monkeypatch.setenv("LR_AGENT_LOOP", "0")
    assert not needs_loop(routed(), "Why did orders fall?", None, None)


@pytest.mark.parametrize("text", ["What is behind the growth?", "What caused the spike?",
                                  "Explain the drop", "What drove margin down?"])
def test_cause_words(text):
    assert CAUSE.search(text)


def test_the_flag_changes_the_cache_key_only_when_on(monkeypatch):
    monkeypatch.setenv("LR_AGENT_LOOP", "0")
    off = _pipeline()
    monkeypatch.setenv("LR_AGENT_LOOP", "1")
    assert _pipeline() == f"agent-3|{off}"


def test_the_loop_keeps_two_queries_and_puts_the_lead_first(ctx, fake_llm):
    fake_llm.push(
        ROUTED,
        step("query", query=LOSS),
        step("finish", keep=["a0", "a1"], lead="a0"),
        # Code writes the supporting section first (q1, no writer call), then the lead (q2).
        words("q2_total.order_count", "Orders by region"),
    )
    r = run_ladder(WHY, None, ctx)
    assert r.rung == "agent" and r.answer.kind == "report"
    report = ctx.reports.get(r.answer.report_id)
    assert [s.id for s in report.spec.sections] == ["s2", "s1"]
    assert report.spec.title == "Orders by region" and report.spec.objective == "why"
    assert set(report.query_defs) == {"q1", "q2"} and report.version == 1  # saved once
    assert ctx.agent == {"steps": 2, "code_steps": 0, "queries": 2, "kept": 2, "stop": "finish",
                         "fallback": False, "found": 0, "scan_queries": 0}
    # The supporting section has no writer: code wrote it, and no draft failed.
    support = report.spec.sections[1]
    assert support.narration == "code" and support.review.reason is None
    assert len(fake_llm.prompts) == 4  # route, two steps, the lead writer
    # The first step saw the routed query's rows; the lead writer saw the other section's tokens.
    assert "Step a0: query" in fake_llm.prompts[1] and "East" in fake_llm.prompts[1]
    assert "Findings of the other sections (you may use them and list their ids):" in fake_llm.prompts[3]
    assert "{claim:q1." in fake_llm.prompts[3]


def test_the_lead_writer_may_cite_a_claim_of_another_section(ctx, fake_llm):
    fake_llm.push(ROUTED, step("query", query=LOSS), step("finish", keep=["a0", "a1"], lead="a0"),
                  {"title": "Orders", "heading": "Orders",
                   "paragraphs": ["Orders were {fact:q2_total.order_count}. Loss was {fact:q1_total.fraud_loss}."],
                   "action": None})
    r = run_ladder(WHY, None, ctx)
    report = ctx.reports.get(r.answer.report_id)
    assert report.spec.sections[0].narration == "model"
    assert "{fact:q1_total.fraud_loss}" in report.spec.sections[0].blocks[0].text


def test_a_repeated_query_is_refused_and_counts_as_a_step(ctx, fake_llm):
    fake_llm.push(ROUTED, step("query", query=ROUTED["query"]), step("finish", keep=["a0"], lead="a0"),
                  words("q1_total.order_count"))
    r = run_ladder(WHY, None, ctx)
    assert "Already run as step a0" in fake_llm.prompts[2]
    assert r.answer.kind == "report" and ctx.agent["steps"] == 2 and ctx.agent["queries"] == 1


def test_a_query_with_no_rows_is_an_observation(ctx, fake_llm):
    empty = {**LOSS, "filters": [{"member": "region", "op": "eq", "values": ["Nowhere"]}]}
    fake_llm.push(ROUTED, step("query", query=empty), step("finish", keep=["a1"], lead="a1"),
                  words("q1_total.order_count"))
    r = run_ladder(WHY, None, ctx)
    assert "No rows" in fake_llm.prompts[2]
    # a1 has no rows, so code keeps the steps with rows: a0 only.
    report = ctx.reports.get(r.answer.report_id)
    assert set(report.query_defs) == {"q1"} and report.query_defs["q1"]["metrics"] == ["order_count"]


def test_at_the_step_limit_code_finishes_with_every_query_with_rows(ctx, fake_llm):
    finds = [step("find_values", find={"dimension": "region", "text": "west"})] * agent.MAX_STEPS
    fake_llm.push(ROUTED, *finds, words("q1_total.order_count"))
    r = run_ladder(WHY, None, ctx)
    assert r.answer.kind == "report" and ctx.agent["stop"] == "steps"
    assert ctx.agent["steps"] == agent.MAX_STEPS
    assert "Values of Region near 'west': West" in fake_llm.prompts[2]


def test_the_cost_cap_stops_the_loop(ctx, fake_llm, monkeypatch):
    from living_reports.harness.llm import TurnCost
    monkeypatch.setattr(agent, "_cost", lambda ctx: TurnCost(usd=1.0))
    fake_llm.push(ROUTED, words("q1_total.order_count"))
    r = run_ladder(WHY, None, ctx)
    assert r.answer.kind == "report" and ctx.agent["stop"] == "cost" and ctx.agent["steps"] == 0


def test_invalid_output_twice_falls_back_to_the_routed_query(ctx, fake_llm):
    fake_llm.push(ROUTED, *(["not json"] * 6), words("q1_total.order_count"))
    r = run_ladder(WHY, None, ctx)
    assert r.rung == "small_spec" and r.answer.kind == "report"
    assert ctx.agent["stop"] == "invalid" and ctx.agent["fallback"] is True


def test_the_flag_off_keeps_todays_path(ctx, fake_llm, monkeypatch):
    monkeypatch.setenv("LR_AGENT_LOOP", "0")
    fake_llm.push(ROUTED, words("q1_total.order_count"))
    r = run_ladder(WHY, None, ctx)
    assert r.rung == "small_spec" and ctx.agent == {}


def test_the_step_schema_stays_under_the_grammar_limit(ctx):
    from living_reports.harness.llm import GRAMMAR_REPEAT_LIMIT, bound_schema
    from living_reports.harness.router import _route_schema, wire_names
    from living_reports.semantic.projections import vocabulary_of
    vocabulary = vocabulary_of(ctx.store.graph.model())
    schema = bound_schema(agent._schema(_route_schema(vocabulary), list(wire_names(vocabulary)), True))

    def limits(node):
        if isinstance(node, dict):
            yield from (v for k, v in node.items() if k in ("maxLength", "maxItems"))
            for v in node.values():
                yield from limits(v)
        elif isinstance(node, list):
            for v in node:
                yield from limits(v)
    assert max(limits(schema)) < GRAMMAR_REPEAT_LIMIT
    assert schema["properties"]["action"]["enum"] == ["query", "find_values", "code", "finish"]


@pytest.mark.skipif(not deno_path(), reason="Deno is not installed")
def test_a_code_step_runs_several_queries_in_one_model_turn(ctx, fake_llm):
    code = ("for (const m of ['fraud_loss', 'order_count']) {"
            " await tools.metrics_query({metrics: [m], dimensions: ['sales_channel']}); }")
    fake_llm.push(ROUTED, step("code", code=code), step("finish", keep=["a1.1", "a0"], lead="a0"),
                  words("q2_total.order_count"))
    r = run_ladder(WHY, None, ctx)
    assert "Step a1.1: query" in fake_llm.prompts[2] and "Step a1.2: query" in fake_llm.prompts[2]
    assert ctx.agent["code_steps"] == 1 and ctx.agent["queries"] == 3
    report = ctx.reports.get(r.answer.report_id)
    assert report.query_defs["q1"]["metrics"] == ["fraud_loss"]
    assert report.query_defs["q1"]["dimensions"] == ["orders.sales_channel"]


def test_the_eval_checks_each_cited_fact_against_a_new_run(ctx, fake_llm):
    from living_reports.evals.insights import traced_errors
    fake_llm.push(ROUTED, step("query", query=LOSS), step("finish", keep=["a0", "a1"], lead="a0"),
                  words("q2_total.order_count"))
    report = ctx.reports.get(run_ladder(WHY, None, ctx).answer.report_id)
    clean = traced_errors(report, ctx.store)
    assert clean["errors"] == 0 and clean["checked"] >= 2 and clean["untraced"] == 0
    # A planted value in a fact that code computes from the rows (a total) is an error.
    fact = report.facts["q2_total.order_count"]
    report.facts["q2_total.order_count"] = fact.model_copy(update={"value": fact.value + 1})
    assert traced_errors(report, ctx.store)["errors"] == 1


def test_a_long_series_shows_its_first_and_latest_rows(ctx):
    from living_reports.engine import Query
    from living_reports.metrics.runner import run_query
    query = Query(metrics=["order_count"], time={"grain": "week"})
    result = run_query(query, "duckdb_demo", ctx.store)
    assert result.row_count > agent.MAX_ROWS_SHOWN
    text = agent.observe(query, result)
    last = agent.display_value(result.dimensions[0], result.rows[-1][0])
    assert last in text and f"first {agent.HEAD_ROWS} and last" in text
    assert len(text.splitlines()) == agent.MAX_ROWS_SHOWN + 2  # the header and the count line


def test_code_drops_a_limit_that_cuts_off_periods(ctx, fake_llm):
    monthly = {"metrics": ["fraud_loss"], "time": {"grain": "month"}, "limit": 3}
    fake_llm.push(ROUTED, step("query", query=monthly), step("finish", keep=["a1"], lead="a1"),
                  words("q1_total.fraud_loss"))
    report = ctx.reports.get(run_ladder(WHY, None, ctx).answer.report_id)
    assert report.query_defs["q1"].get("limit") is None


def test_at_the_step_limit_code_skips_a_query_that_differs_in_time_only(ctx, fake_llm):
    year = {**ROUTED["query"], "time": {"start": "2024-01-01", "end": "2025-01-01"}}
    fake_llm.push(ROUTED, step("query", query=year), step("query", query=LOSS),
                  *[step("find_values", find={"dimension": "region", "text": "east"})] * (agent.MAX_STEPS - 2),
                  words("q1_total.fraud_loss", "Loss"), words("q2_total.order_count"))
    report = ctx.reports.get(run_ladder(WHY, None, ctx).answer.report_id)
    assert ctx.agent["stop"] == "steps"
    assert sorted(d["metrics"][0] for d in report.query_defs.values()) == ["fraud_loss", "order_count"]


@pytest.mark.parametrize("demo,metric,related", [
    ("retail", "gross_margin", ["return_rate", "discount_rate", "average_sale_value"]),
    ("fraud", "fraud_rate", ["fraud_loss_rate", "decline_rate", "chargeback_rate"]),
    ("hr", "absence_rate", ["attrition_rate", "voluntary_attrition_rate", "average_overtime", "average_salary"]),
])
def test_related_metrics_are_the_other_rates_on_the_same_data(demo, metric, related, tmp_path, monkeypatch):
    from living_reports.demos import get_demo
    from living_reports.sources.registry import reset_sources
    from living_reports.store import get_store, reset_store
    monkeypatch.setenv("LR_DEMO", demo)
    monkeypatch.setenv("LR_DATA_DIR", str(tmp_path / "data"))
    reset_sources()
    reset_store()
    store = get_store()
    get_demo().seed(store.graph)
    assert sorted(agent.related_metrics(metric, store.graph.model())) == sorted(related)


# --- round-1 review: limits, tools, fallbacks, and the choice path ---------------------------


def test_the_limits_are_the_documented_values():
    from living_reports.harness import values
    assert (agent.MAX_STEPS, agent.MAX_KEPT, agent.MAX_QUERIES, agent.MAX_ROWS_SHOWN) == (6, 4, 8, 24)
    assert (values.MAX_INDEX_VALUES, values.SIMILAR, values.MAX_SHORTLIST) == (5000, 0.85, 5)


def test_a_loop_program_may_call_only_the_loop_tools(ctx):
    from living_reports.sandbox.gateway import SandboxContext, dispatch
    sandbox = SandboxContext(store=ctx.store, source_id="duckdb_demo",
                             tools=("metrics_query", "find_values"), max_queries=1)
    assert dispatch("report_add_section", {}, sandbox) == {"error": "Unknown tool: report_add_section"}
    assert dispatch("graph_lookup", {}, sandbox) == {"error": "Unknown tool: graph_lookup"}
    assert "result" in dispatch("metrics_query", {"metrics": ["order_count"]}, sandbox)
    assert "error" in dispatch("metrics_query", {"metrics": ["fraud_loss"]}, sandbox)  # the cap


def test_an_unavailable_model_in_the_loop_falls_back(ctx, fake_llm, monkeypatch):
    from living_reports.harness.llm import ModelUnavailable

    def down(*a, **k):
        raise ModelUnavailable("down")
    monkeypatch.setattr(agent, "call_json", down)
    fake_llm.push(ROUTED, words("q1_total.order_count"))
    r = run_ladder(WHY, None, ctx)
    assert r.rung == "small_spec" and r.answer.kind == "report" and ctx.agent["fallback"] is True


@pytest.mark.parametrize("frontier", [None, "openai/big"])
def test_a_failed_lead_section_gives_no_loop_report(ctx, monkeypatch, frontier):
    from living_reports.harness.builder import AskResult
    if frontier:
        monkeypatch.setenv("LR_FRONTIER_MODEL", frontier)
    calls = []

    def failed(*args, **kw):
        calls.append(kw)
        return AskResult(kind="failed", message="no")
    monkeypatch.setattr(agent, "build_section", failed)
    q = agent.Query(metrics=["order_count"])
    lead = agent._Run("a0", "query", "", q, rows=3)
    assert agent._report(WHY, routed(), [lead], lead, ctx) is None
    # With a larger model to ask, the lead has no code-written fallback: the ladder escalates.
    assert calls[-1]["code_fallback"] is (frontier is None) and calls[-1]["lead"] is False


def test_the_named_lead_is_kept_when_keep_leaves_it_out():
    q1, q2 = agent.Query(metrics=["order_count"]), agent.Query(metrics=["fraud_loss"])
    runs = [agent._Run("a0", "query", "", q1, rows=2), agent._Run("a1", "query", "", q2, rows=2)]
    kept, lead = agent._kept(runs, agent._Step(action="finish", keep=["a1"], lead="a0"))
    assert [r.id for r in kept] == ["a0", "a1"] and lead.id == "a0"


def test_the_lead_keeps_the_routed_assumptions():
    from living_reports.spec.models import Assumption
    r = routed(assumptions=[Assumption(id="a1", text="Orders means placed orders.")])
    texts = [a.text for a in agent._lead_assumptions(r, agent.Query(metrics=["order_count"]))]
    assert texts[0] == "Orders means placed orders."


def test_a_cause_word_inside_a_model_name_is_not_a_cause(monkeypatch):
    from types import SimpleNamespace as NS
    vocab = NS(metrics=[NS(label="Leavers", synonyms=["left"])],
               dimensions=[NS(label="Leave reason", synonyms=[])])
    monkeypatch.setattr(router, "vocabulary_of", lambda model: vocab)
    assert not agent.asks_cause("Show leavers by leave reason.", object())
    assert agent.asks_cause("What is the reason leavers rose?", object())


def test_a_multi_step_report_keeps_the_routed_objective_for_a_name_with_a_cause_word(ctx, monkeypatch):
    from types import SimpleNamespace as NS
    vocab = NS(metrics=[NS(label="Leavers", synonyms=[])], dimensions=[NS(label="Leave reason", synonyms=[])])
    monkeypatch.setattr(router, "vocabulary_of", lambda model: vocab)
    goals = []
    monkeypatch.setattr(agent, "build_section", lambda q, query, goal, *a, **k: goals.append(goal))
    lead = agent._Run("a0", "query", "", query=agent.Query(metrics=["order_count"]))
    r = RoutedQuestion(objective="status", query={"metrics": ["order_count"]}, multi_step=True)
    agent._report("Leavers by leave reason and by department", r, [lead], lead, ctx)
    agent._report("What is the reason leavers rose?", r, [lead], lead, ctx)
    assert goals == ["status", "why"]


def test_a_selected_clarify_option_starts_the_loop(ctx, fake_llm):
    from living_reports.harness.ladder import answer_chosen
    fake_llm.push(step("finish", keep=["a0"], lead="a0"), words("q1_total.order_count"))
    result = answer_chosen(WHY, None, ctx, {"metrics": ["order_count"], "dimensions": ["dealers.region"]})
    assert result.kind == "report" and ctx.agent["stop"] == "finish"


def test_the_router_fills_values_of_a_large_dimension_from_the_index(ctx, fake_llm, monkeypatch):
    from living_reports.harness import router
    seen = {}
    real = router.exact_matches

    def spy(question, index, members=None):
        seen.update(real(question, index, members))
        return real(question, index, members)
    monkeypatch.setattr(router, "MAX_VALUES", 1)  # region now has no value list in the prompt
    monkeypatch.setattr(router, "exact_matches", spy)
    fake_llm.push({**ROUTED, "objective": "status"})
    router.route("Orders in the West region", ctx.store, "duckdb_demo", "t")
    assert any(v == ["West"] for v in seen.values())


def test_the_scan_finds_a_new_channel_and_code_keeps_it(ctx, fake_llm, monkeypatch):
    # The test data has 50 Marketplace orders from 25 December 2025, a channel that is new.
    monkeypatch.setattr(drivers, "scan", REAL_SCAN)
    count = {"metrics": ["order_count"], "time": {"start": "2025-01-01", "grain": "month"}}
    fake_llm.push({**ROUTED, "query": count}, step("finish", keep=["a0"], lead="a0"),
                  words("q2_total.order_count"))
    r = run_ladder("Why did orders jump in December 2025?", None, ctx)
    assert r.rung == "agent" and ctx.agent["found"] >= 1
    assert "Step c1: query" in fake_llm.prompts[1] and "Code's note: Sales channel = Marketplace" in fake_llm.prompts[1]
    report = ctx.reports.get(r.answer.report_id)
    # The model kept only a0: code kept the finding too, and wrote it with no writer call.
    assert report.query_defs["q1"]["dimensions"] == ["orders.sales_channel"]
    support = report.spec.sections[1]
    assert support.narration == "code" and "Marketplace" in support.heading + str(report.spec.claims)


def test_a_routed_query_with_many_dimensions_starts_from_no_breakdown(ctx, fake_llm):
    wide = {"metrics": ["order_count"], "dimensions": ["region", "sales_channel"]}
    fake_llm.push({**ROUTED, "query": wide}, step("finish", keep=["a0"], lead="a0"),
                  words("q1.order_count"))
    report = ctx.reports.get(run_ladder(WHY, None, ctx).answer.report_id)
    assert report.query_defs["q1"].get("dimensions", []) == []


def test_a_code_heading_names_the_filter_values(ctx):
    from living_reports.harness.builder import build_section
    west = agent.Query(metrics=["order_count"], dimensions=["orders.sales_channel"],
                       filters=[{"member": "dealers.region", "op": "eq", "values": ["West"]}])
    report = build_section("Orders", west, "status", [], None, ctx, narrate=False)
    assert report.spec.sections[0].heading == "Orders by Sales channel for West"


def test_a_full_keep_list_keeps_the_named_lead_and_the_first_finding():
    q = [agent.Query(metrics=[m]) for m in ("order_count", "fraud_loss", "fraud_rate", "order_value")]
    runs = [agent._Run(i, "query", "", q[n % 4].model_copy(update={"limit": n + 1}), rows=2)
            for n, i in enumerate(["a0", "c1", "a1", "a2", "a3"])]
    kept, lead = agent._kept(runs, agent._Step(action="finish", keep=["a1", "a2", "a3", "a0"], lead="a0"))
    assert [r.id for r in kept] == ["a1", "a2", "a0", "c1"] and lead.id == "a0"


def test_a_multi_step_question_with_no_cause_word_keeps_its_breakdown(ctx, fake_llm):
    wide = {"metrics": ["order_count"], "dimensions": ["dealers.region", "orders.sales_channel"]}
    fake_llm.push({**ROUTED, "query": wide, "multi_step": True}, step("finish", keep=["a0"], lead="a0"),
                  words("q1_total.order_count"))
    r = run_ladder("Compare orders by region and sales channel, then rank them.", None, ctx)
    assert r.rung == "agent"
    report = ctx.reports.get(r.answer.report_id)
    assert report.query_defs["q1"]["dimensions"] == ["dealers.region", "orders.sales_channel"]


def test_the_scan_runs_for_a_cause_question_only(ctx, fake_llm, monkeypatch):
    calls = []
    monkeypatch.setattr(drivers, "scan", lambda *a, **k: calls.append(a[0]) or ([], 0))
    fake_llm.push({**ROUTED, "multi_step": True}, step("finish", keep=["a0"], lead="a0"),
                  words("q1_total.order_count"))
    run_ladder("Orders by region, then by channel", None, ctx)
    assert calls == []
    fake_llm.push(ROUTED, step("finish", keep=["a0"], lead="a0"), words("q1_total.order_count"))
    run_ladder(WHY, None, ctx)
    assert len(calls) == 1


def test_the_loop_passes_the_driver_member_to_its_section(ctx, monkeypatch):
    seen = []
    monkeypatch.setattr(agent, "build_section", lambda *a, **k: seen.append(k.get("focus")))
    lead = agent._Run("a0", "query", "", query=agent.Query(metrics=["order_count"]))
    found = agent._Run("c1", "query", "", query=agent.Query(metrics=["order_count"], dimensions=["dealers.region"]))
    found.focus = ("West",)
    agent._report(WHY, routed(), [lead, found], lead, ctx)
    assert seen[0] == ("West",)


def test_code_writes_the_claims_about_the_driver_first(ctx):
    from living_reports.harness.builder import build_section
    q = agent.Query(metrics=["order_count"], dimensions=["dealers.region"])
    plain = build_section("Orders", q, "why", [], None, ctx, narrate=False)
    report = plain.spec
    first = report.sections[0].blocks[0].text
    cited = [c for c in report.claims.values() if f"{{claim:{c.id}}}" in first]
    members = {v for c in cited for v in c.segment.values()}
    regions = {v for c in report.claims.values() for v in c.segment.values()}
    rare = next(iter(sorted(regions - members)), None)
    assert rare is not None, "every region is cited already"
    focused = build_section("Orders", q, "why", [], None, ctx, narrate=False, focus=(rare,)).spec
    text = focused.sections[0].blocks[0].text
    cited = [c for c in focused.claims.values() if f"{{claim:{c.id}}}" in text]
    assert any(rare in c.segment.values() for c in cited)
