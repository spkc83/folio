"""Word tokens, in the text of reports from before the story check (test_story.py).

The writer wrote its own sentence, and code wrote each finding word.

"North had the {word:<id>} return rate at {fact:<id>}" renders "North had the highest return
rate at 6.08%". The model never types "highest", "below", or "rose": code takes each from a
claim, so the word is true for the data. Code also checks that the sentence holds the claim's
own value, names the claim's member and no other member, and does not negate the word.
"""
import pytest

from living_reports.harness.builder import AskContext, answer, free_words
from living_reports.harness.claims import cited_claims, claims_for, render_claims, word_of
from living_reports.reports.store import ReportStore
from living_reports.spec.models import Claim
from living_reports.spec.validate import check_text, check_word_tokens, check_words
from tests.living_reports.test_claims import by_kind, region_case, series_case

# --- the word of each claim kind ------------------------------------------------------------


def _claims(case):
    query, results, facts = case
    out = claims_for(query, next(iter(results)), results, facts)
    return out.claims, out.facts(facts)


def test_an_extreme_claim_gives_highest_or_lowest():
    claims, _ = _claims(region_case())
    words = {c.params["which"]: c.word for c in by_kind(claims, "extreme")}
    assert words == {"max": "highest", "min": "lowest"}


def test_a_middle_rank_gives_its_place():
    claims, _ = _claims(region_case())
    (east,) = [c for c in by_kind(claims, "rank") if c.params["member"] == "East"]
    assert east.word == "2nd highest"


def test_a_change_has_no_word():
    # "rose sharply from 9.11% to 13.18%" names no periods: the writer cites the whole claim.
    claims, _ = _claims(series_case())
    assert all(c.word is None for c in by_kind(claims, "change"))


def test_a_target_gives_below_or_above():
    claims, facts = _claims(region_case())
    (south,) = [c for c in by_kind(claims, "extreme") if c.params["which"] == "max"]
    (west,) = [c for c in by_kind(claims, "extreme") if c.params["which"] == "min"]
    high, low = south.params["fact"], west.params["fact"]
    params = {"subject": "Fraud loss", "fact": low, "target": high, "better": "lower"}
    assert word_of("target", params, facts) == "below"
    assert word_of("target", {**params, "fact": high, "target": low}, facts) == "above"
    assert word_of("target", {**params, "target": low}, facts) == "at"


def test_a_value_claim_has_no_word():
    claims, _ = _claims(region_case())
    assert all(c.word is None for c in by_kind(claims, "value"))


def test_a_claim_names_its_member():
    claims, _ = _claims(region_case())
    (south,) = [c for c in by_kind(claims, "extreme") if c.params["which"] == "max"]
    assert "South" in south.about


# --- the checks of a word token -------------------------------------------------------------


@pytest.fixture
def regions():
    claims, facts = _claims(region_case())
    by_id = {c.id: c for c in claims}
    top = next(c for c in by_kind(claims, "extreme") if c.params["which"] == "max")
    low = next(c for c in by_kind(claims, "extreme") if c.params["which"] == "min")
    return by_id, facts, top, low


def test_a_sentence_with_the_value_and_the_member_passes(regions):
    by_id, facts, top, low = regions
    text = (f"South had the {{word:{top.id}}} fraud loss at {{fact:{top.params['fact']}}}, "
            f"and West the {{word:{low.id}}} at {{fact:{low.params['fact']}}}.")
    assert check_word_tokens(text, "p", by_id) == []
    assert check_text(text, "p", facts, by_id) == []
    assert check_words(text, "p") == []  # the words come from tokens, not from the model


def test_a_word_without_its_value_is_rejected(regions):
    by_id, _, top, _ = regions
    (issue,) = check_word_tokens(f"South had the {{word:{top.id}}} fraud loss.", "p", by_id)
    assert issue.code == "word_without_value"


def test_a_word_next_to_another_member_is_rejected(regions):
    """"West had the highest fraud loss at $15.84M": the value is South's, the name is West."""
    by_id, _, top, _ = regions
    text = f"West had the {{word:{top.id}}} fraud loss at {{fact:{top.params['fact']}}}."
    codes = {i.code for i in check_word_tokens(text, "p", by_id)}
    assert codes == {"word_wrong_member"}


def test_a_word_must_name_its_member(regions):
    by_id, _, top, _ = regions
    text = f"The {{word:{top.id}}} fraud loss was {{fact:{top.params['fact']}}}."
    (issue,) = check_word_tokens(text, "p", by_id)
    assert issue.code == "word_wrong_member" and "South" in issue.message


def test_a_negated_word_is_rejected(regions):
    by_id, _, top, _ = regions
    text = f"South did not have the {{word:{top.id}}} fraud loss ({{fact:{top.params['fact']}}})."
    (issue,) = check_word_tokens(text, "p", by_id)
    assert issue.code == "negated_word"


def test_a_claim_with_no_word_cannot_give_one(regions):
    by_id, _, _, _ = regions
    value = next(c for c in by_id.values() if c.kind == "value")
    (issue,) = check_word_tokens(f"It was {{word:{value.id}}}.", "p", by_id)
    assert issue.code == "no_word"


def test_an_unknown_word_token_is_rejected(regions):
    by_id, facts, _, _ = regions
    (issue,) = check_text("It was {word:q9.nothing}.", "p", facts, by_id)
    assert issue.code == "unknown_claim"


# --- rendering and counting -----------------------------------------------------------------


def test_render_writes_the_word(regions):
    by_id, _, top, _ = regions
    assert render_claims(f"South had the {{word:{top.id}}} loss.", by_id) == "South had the highest loss."


def test_a_word_token_cites_its_claim(regions):
    from living_reports.spec.models import Prose, Section
    _, _, top, _ = regions
    section = Section(id="s1", heading="Loss", intent="why", blocks=[Prose(text=f"South had the {{word:{top.id}}} loss.")])
    assert cited_claims(section) == [top.id]


def test_the_judge_sees_a_word_token_as_a_cited_word():
    assert free_words(["South had the {word:a} loss at {fact:x}."]) == \
        "South had the [cited word] loss at [value]."


def test_a_word_token_is_not_allowed_in_a_title(regions):
    from living_reports.spec.validate import _plain
    by_id, facts, top, _ = regions
    codes = {i.code for i in _plain(f"The {{word:{top.id}}} region", "title", facts, by_id, True)}
    assert "token_in_title" in codes


# --- the writer -----------------------------------------------------------------------------

LOSS_BY_CHANNEL = {"metrics": ["fraud_loss"], "dimensions": ["orders.sales_channel"]}


def routed(query):
    return {"objective": "why", "query": query, "clarify": None, "assumptions": [], "out_of_scope": None}


@pytest.fixture
def ctx(store2):
    return AskContext(store=store2, reports=ReportStore(store2), source_id="duckdb_demo")


def _section_claims(ctx):
    from living_reports.engine import Query
    from living_reports.harness.builder import run_section
    query = Query(**LOSS_BY_CHANNEL)
    results, facts = run_section(query, "q1", ctx)
    out = claims_for(query, "q1", results, facts, "Where?")
    return out.claims


def test_claim_model_defaults_keep_old_reports_valid():
    old = Claim.model_validate({"id": "q1.value.x", "kind": "value", "text": "t", "facts": [], "query_ref": "q1"})
    assert old.word is None and old.about == []


def test_a_trend_gives_its_steps_as_one_word():
    """West by full half-year: $2.1M, $2.3M, $2.2M (the partial Jul–Nov 2025 is left out)."""
    claims, _ = _claims(series_case())
    (trend,) = by_kind(claims, "trend")
    assert trend.word == "went up and down"
    assert trend.text.startswith("Fraud loss for West went up and down:")


def test_a_trend_word_needs_one_of_its_points(regions):
    claims, facts = _claims(series_case())
    (trend,) = by_kind(claims, "trend")
    by_id = {c.id: c for c in claims}
    first, last = trend.params["points"][0], trend.params["points"][-1]
    ok = f"Fraud loss for West {{word:{trend.id}}}, from {{fact:{first}}} to {{fact:{last}}}."
    assert check_word_tokens(ok, "p", by_id) == []
    (issue,) = check_word_tokens(f"Fraud loss for West {{word:{trend.id}}}.", "p", by_id)
    assert issue.code == "word_without_value"


# --- a claim token inside a sentence --------------------------------------------------------


def _series_claim():
    claims, _ = _claims(series_case())
    (trend,) = by_kind(claims, "trend")
    return trend


def test_a_claim_after_a_lead_in_starts_in_lower_case():
    """"Over time, {claim:…}" renders "Over time, fraud loss for West went up and down", not
    "Over time, Fraud loss for West…"."""
    trend = _series_claim()
    text = render_claims(f"Over time, {{claim:{trend.id}}}.", {trend.id: trend})
    assert text.startswith("Over time, fraud loss for West went up and down:")


def test_a_claim_that_starts_a_sentence_keeps_its_capital():
    trend = _series_claim()
    claims = {trend.id: trend}
    assert render_claims(f"{{claim:{trend.id}}}.", claims).startswith("Fraud loss for West")
    assert render_claims(f"In short. {{claim:{trend.id}}}.", claims).startswith("In short. Fraud loss")


def test_a_claim_that_starts_with_a_member_name_keeps_its_capital(regions):
    by_id, _, top, _ = regions
    text = render_claims(f"Across regions, {{claim:{top.id}}}.", by_id)
    assert text.startswith("Across regions, South had the highest")


def test_lower_case_leaves_an_acronym_alone():
    from living_reports.harness.claims import inline_text
    assert inline_text("AOV was {fact:x}", "value") == "AOV was {fact:x}"
    assert inline_text("Revenue was {fact:x}", "value") == "revenue was {fact:x}"
    assert inline_text("North had the highest revenue", "extreme") == "North had the highest revenue"




# --- a section that its filters narrow ------------------------------------------------------
# A drill-down "Gross margin by Store format for Click & collect, East" had only code-written
# text: each true sentence was rejected because it did not repeat "Click & collect" and "East".

HEADING = "Gross margin by store format for Click & collect in East"


def _claim(cid, about, fixed=(), by="Store format"):
    return Claim.model_validate({
        "id": cid, "kind": "extreme", "text": "t", "facts": [], "query_ref": cid.split(".")[0],
        "params": {"fact": f"{cid}.v"}, "word": "highest", "about": about, "fixed": list(fixed),
        "evidence": {"by": by}})


@pytest.fixture
def narrowed():
    claims = [_claim("q4.top", ["Click & collect", "East", "Standard"], ["Click & collect", "East"]),
              _claim("q4.low", ["Click & collect", "East", "Outlet"], ["Click & collect", "East"]),
              _claim("q2.top", ["Store"], by="Channel")]
    return {c.id: c for c in claims}


STANDARD = "Standard had the {word:q4.top} gross margin among store formats at {fact:q4.top.v}."


def test_a_heading_that_names_the_filter_covers_its_sentences(narrowed):
    assert check_word_tokens(STANDARD, "p", narrowed, HEADING) == []


def test_a_filter_that_the_heading_leaves_out_must_be_in_the_sentence(narrowed):
    """Without it, "Standard had the highest gross margin" reads as a result for all the data."""
    (issue,) = check_word_tokens(STANDARD, "p", narrowed, "Gross margin for Click & collect")
    assert issue.code == "word_wrong_member"
    assert "East" in issue.message and "Click & collect" not in issue.message
    full = STANDARD.replace("Standard had", "In East, Standard had")
    assert check_word_tokens(full, "p", narrowed, "Gross margin for Click & collect") == []


def test_a_heading_does_not_replace_the_name_of_the_breakdown_member(narrowed):
    text = "The {word:q4.top} gross margin was {fact:q4.top.v}."
    (issue,) = check_word_tokens(text, "p", narrowed, f"Standard: {HEADING}")
    assert issue.code == "word_wrong_member" and "Standard" in issue.message


def test_another_member_is_still_rejected_in_a_narrowed_section(narrowed):
    text = "Outlet had the {word:q4.top} gross margin at {fact:q4.top.v}."
    (issue,) = check_word_tokens(text, "p", narrowed, HEADING)
    assert issue.code == "word_wrong_member" and "names Outlet" in issue.message


def test_the_label_of_a_breakdown_does_not_name_a_member(narrowed):
    """The channel "Store" is not named by "store formats"; "Store" alone still names it."""
    assert check_word_tokens(STANDARD, "p", narrowed, HEADING) == []
    text = "In Store, Standard had the {word:q4.top} gross margin at {fact:q4.top.v}."
    (issue,) = check_word_tokens(text, "p", narrowed, HEADING)
    assert "names Store" in issue.message


def test_the_label_of_a_breakdown_does_not_name_the_filter_in_a_heading():
    claims = {"q4.top": _claim("q4.top", ["Store", "Standard"], ["Store"])}
    (issue,) = check_word_tokens(STANDARD, "p", claims, "Gross margin by store format")
    assert issue.code == "word_wrong_member" and "Store" in issue.message
    assert check_word_tokens(STANDARD, "p", claims, "Store gross margin by store format") == []


NARROWED = {"metrics": ["fraud_loss"], "dimensions": ["orders.sales_channel"],
            "filters": [{"member": "dealers.region", "op": "eq", "values": ["West"]}]}


def _narrowed_low(ctx):
    from living_reports.engine import Query
    from living_reports.harness.builder import run_section
    query = Query(**NARROWED)
    results, facts = run_section(query, "q1", ctx)
    claims = claims_for(query, "q1", results, facts, "Where?").claims
    return next(c for c in by_kind(claims, "extreme") if c.params["which"] == "min")


def _draft(low, heading):
    text = f"{low.params['member']} had the {{word:{low.id}}} loss at {{fact:{low.params['fact']}}}."
    return {"title": "Loss", "heading": heading, "action": None, "paragraphs": [text]}


def test_a_claim_knows_the_values_that_the_filters_fix(ctx):
    low = _narrowed_low(ctx)
    assert low.fixed == ["West"]
    assert low.about == ["West", low.params["member"]]


def test_a_narrowed_section_is_written_by_the_model(ctx, fake_llm):
    low = _narrowed_low(ctx)
    fake_llm.push(routed(NARROWED), _draft(low, "Fraud loss in West"))
    section = ctx.reports.get(answer("Where?", None, ctx).report_id).spec.sections[0]
    assert section.narration == "model"
    assert "covers only: West" in fake_llm.prompts[1]


def test_a_rewrite_counts_the_filter_in_the_heading(ctx, fake_llm):
    from living_reports.harness.commands import rewrite_section
    low = _narrowed_low(ctx)
    draft = _draft(low, "Fraud loss in West")
    fake_llm.push(routed(NARROWED), draft)
    report = ctx.reports.get(answer("Where?", None, ctx).report_id)
    new = {"paragraphs": [draft["paragraphs"][0].replace(" had ", " showed ")]}
    fake_llm.push(new)
    saved = rewrite_section(report, "s1", "regenerate", ctx)
    assert saved is not None and any("showed" in getattr(b, "text", "") for b in saved.spec.sections[0].blocks)


def test_the_note_on_a_finding_word_in_a_heading_asks_for_no_token():
    # A title or a heading cannot hold a token, so the note must not ask for one.
    (issue,) = check_words("Gross margin fell.", "p")
    assert '"fell"' in issue.message and "plain label" in issue.message
    assert "{word:" not in issue.message and "{claim:" not in issue.message
