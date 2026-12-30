"""What a run keeps, marks and closes: suggested joins, the words of a model, older proposals."""
import json

import duckdb
import pytest

from living_reports.discovery.confirm import confirm_proposals, rename_proposal
from living_reports.discovery.draft import (
    DiscoveryDraft,
    DraftDataset,
    DraftMetric,
    DraftRatio,
    DraftRelationship,
)
from living_reports.discovery.run import discover
from living_reports.store import get_store

from .conftest import context, use_source

TABLES = {
    "customers": "SELECT r + 1 AS customer_id, 'C' || r AS customer_name FROM range(50) x(r)",
    "couriers": "SELECT r + 1 AS courier_id, 'K' || r AS courier_name FROM range(9) x(r)",
    "deliveries": "SELECT r + 1 AS delivery_id, r % 50 + 1 AS recipient, r % 9 + 1 AS handled_by, "
                  "CASE WHEN r % 7 = 0 THEN 1 ELSE 0 END AS is_late, 5.0 + r % 30 AS charge, "
                  "DATE '2025-01-01' + CAST(r % 200 AS INT) AS delivered_on FROM range(3000) x(r)",
    "student": "SELECT i AS student_id, i % 4 AS grade_level FROM range(500) t(i)",
    "student_profile": "SELECT i AS student_id, 'b' || i AS bio FROM range(480) t(i)",
    "payment": "SELECT i % 500 AS student_id, 5.0 AS amount, DATE '2025-01-01' + CAST(i % 90 AS INT)"
               " AS paid_on FROM range(3000) t(i)",
}


@pytest.fixture
def shop(tmp_path, monkeypatch):
    path = tmp_path / "shop.duckdb"
    with duckdb.connect(str(path)) as conn:
        for name, sql in TABLES.items():
            conn.execute(f"CREATE TABLE {name} AS {sql}")
    use_source(monkeypatch, tmp_path, path)
    return get_store()


@pytest.fixture
def model(monkeypatch):
    """``model(words={...}, joins={...}, ratios=[...])``: the answers of a stand-in model."""
    from living_reports.harness import llm
    from living_reports.harness.providers import LLMResponse

    said = {"words": {}, "joins": {}, "ratios": []}

    def generate(prompt, **kwargs):
        if prompt.startswith("You improve"):
            out = {"metrics": [{"name": n, **w} for n, w in said["words"].items()
                               if f"\n- {n}: " in prompt]}
        elif prompt.startswith("You choose"):
            out = {"ratios": said["ratios"]}
        else:
            out = {"table": next((t for c, t in said["joins"].items()
                                  if f"\nColumn: {c} (" in prompt), "none")}
        return LLMResponse(json.dumps(out), "fake", "openai", 10, 10)

    monkeypatch.setattr(llm, "_generate", generate)
    return said.update


@pytest.fixture
def suggest(monkeypatch):
    """The join suggestions of the model, which are off by default."""
    monkeypatch.setenv("LR_DISCOVERY_SUGGEST_JOINS", "true")


@pytest.fixture
def no_model(monkeypatch):
    from living_reports.harness import llm

    def absent(prompt, **kwargs):
        raise llm.ModelUnavailable("no model")

    monkeypatch.setattr(llm, "_generate", absent)


def pending(store, kind):
    return {p.change.id: p for p in store.graph.pending() if p.change.kind == kind}


def probes(store):
    ids = {p.id: p.change.id for p in store.graph.pending()}
    return {ids[i]: json.loads(text) for i, text in store.rows(
        "SELECT proposal_id, payload FROM discovery_probes") if i in ids}


def parents(store, table):
    return {p.change.payload["to_dataset"]: p for p in pending(store, "Relationship").values()
            if p.change.payload["from_dataset"] == table}


def formulas(store):
    return [json.dumps([p.change.payload["measure"], p.change.payload["ratio"]], sort_keys=True)
            for p in pending(store, "MetricBinding").values()]


def test_the_marks_of_a_join_survive_another_live_name(shop, model, suggest):
    shop.graph.put("test", "Source", {"name": "test", "dialect": "duckdb", "supports_as_of": False},
                   by="ana")
    for name, table in (("Delivery", "deliveries"), ("Payment", "payment")):
        shop.graph.put(name, "Dataset", {
            "name": name, "source_id": "test", "table": f"main.{table}", "primary_key": [],
            "unique_keys": [], "time_field": None, "description": ""}, by="ana")
    model(joins={"recipient": "customers", "handled_by": "couriers"})
    discover("test", context(shop))
    found = probes(shop)
    assert {t: found[p.change.id]["suggested"] for t, p in parents(shop, "Delivery").items()} == {
        "customers": True, "couriers": True}
    (to_student,) = parents(shop, "Payment").values()
    assert found[to_student.change.id]["detail"].endswith(
        "These tables also hold the values: student_profile.")
    result = confirm_proposals(None, "omar", shop)
    assert len(result.left_out) == 2
    assert not [n for n in shop.graph.slice().nodes("Relationship")
                if n.payload["from_dataset"] == "Delivery"]


def test_the_probe_says_what_the_model_added(shop, model):
    words = {"definition": "", "better": "none", "synonyms": []}
    model(words={"late_rate": {**words, "label": "Delay rate", "synonyms": ["tardiness"],
                               "better": "higher"},
                 "late_count": {**words, "label": "Late count"},
                 "total_charge": {**words, "label": "Total charges", "better": "higher"}},
          ratios=[{**words, "numerator": "total_charge", "denominator": "number_of_deliveries",
                   "label": "Average basket", "percent": False}])
    discover("test", context(shop))
    found = {k: p["detail"] for k, p in probes(shop).items()}
    # Code set the direction of a late rate, so the answer of the model changed nothing.
    assert found["late_rate"].endswith(". The model added the names: Delay rate, tardiness.")
    assert "The model" not in found["late_count"] + found["number_of_deliveries"]
    assert found["total_charge"].endswith(
        '. The model changed the name from "Total charge" to "Total charges". '
        "The model says that higher is better.")
    assert found["total_charge_per_number_of_deliveries"].endswith(
        ". The model suggested this ratio. The model added the name: Average basket.")


def test_the_probe_names_only_words_that_are_in_the_proposal(shop, model):
    model(words={})
    discover("test", context(shop))
    confirm_proposals(None, "omar", shop)
    model(words={"late_rate": {"label": "Late percentage", "definition": "", "better": "none",
                               "synonyms": ["tardiness"]}})
    discover("test", context(shop))
    (late,) = pending(shop, "MetricBinding").values()
    assert late.change.payload["label"] == "Late rate"
    assert probes(shop)["late_rate"]["detail"].endswith(". The model added the name: tardiness.")


OLD = DiscoveryDraft(
    datasets=[DraftDataset(name="payment", time_field="payment.paid_on"), DraftDataset(name="student")],
    relationships=[DraftRelationship(
        name="pay_student", from_dataset="payment", to_dataset="student",
        from_columns=["student_id"], to_columns=["student_id"], confidence=0.9)],
    metrics=[DraftMetric(name="revenue", label="Revenue", format="currency", agg="sum",
                         field="payment.amount"),
             DraftMetric(name="payments", label="Payments", format="count", agg="count",
                         dataset="payment")])


def test_a_new_draft_closes_the_same_items_under_older_names(shop, no_model):
    discover("test", context(shop), draft=OLD)
    old = pending(shop, "MetricBinding")
    run = discover("test", context(shop))
    names = pending(shop, "MetricBinding")
    assert {"total_amount", "number_of_payments"} <= set(names)
    assert not {"revenue", "payments"} & set(names)
    assert len(formulas(shop)) == len(set(formulas(shop)))
    assert [p.change.id for p in parents(shop, "payment").values()] == ["payment_student"]
    closed = {p.id: p.note for p in shop.graph.backend.proposals("rejected")}
    assert closed[old["revenue"].id] == f"replaced by run {run.id}"
    assert discover("test", context(shop)).proposal_ids == []


def test_a_name_that_a_person_gave_stays(shop, no_model):
    discover("test", context(shop), draft=OLD)
    rename_proposal(pending(shop, "MetricBinding")["revenue"].id, "Tuition", "ana", shop)
    discover("test", context(shop))
    names = pending(shop, "MetricBinding")
    assert names["revenue"].change.payload["label"] == "Tuition"
    assert "total_amount" not in names and "payments" not in names
    assert len(formulas(shop)) == len(set(formulas(shop)))


def test_a_pending_ratio_keeps_its_parts(shop, no_model):
    draft = OLD.model_copy(update={"ratios": [DraftRatio(
        name="per_payment", label="Average payment", format="currency",
        numerator="revenue", denominator="payments")]})
    discover("test", context(shop), draft=draft)
    discover("test", context(shop))
    names = pending(shop, "MetricBinding")
    assert {"revenue", "payments", "per_payment"} <= set(names) and "total_amount" not in names
    assert len(formulas(shop)) == len(set(formulas(shop)))
    assert confirm_proposals(None, "omar", shop).failed == []


def test_the_words_of_the_model_follow_a_name_that_a_person_gave(shop, model):
    discover("test", context(shop), draft=OLD)
    rename_proposal(pending(shop, "MetricBinding")["revenue"].id, "Tuition", "ana", shop)
    model(words={"total_amount": {"label": "", "definition": "", "better": "none",
                                  "synonyms": ["takings"]}})
    discover("test", context(shop))
    assert pending(shop, "MetricBinding")["revenue"].change.payload["synonyms"] == ["takings"]
    assert probes(shop)["revenue"]["detail"].endswith(". The model added the name: takings.")


def test_a_rejected_join_does_not_come_back_under_another_name(shop, no_model):
    discover("test", context(shop), draft=OLD)
    shop.graph.reject(pending(shop, "Relationship")["pay_student"].id, "omar", "wrong")
    run = discover("test", context(shop))
    assert set(parents(shop, "payment")) == {"student_profile"}
    assert run.rejected_before == ["pay_student"]
    # No table is left. Code now calls the first join "payment_student".
    shop.graph.reject(parents(shop, "payment")["student_profile"].id, "omar", "wrong")
    run = discover("test", context(shop))
    assert parents(shop, "payment") == {} and len(run.rejected_before) == 2


def test_two_drafted_names_of_one_formula_both_stay(shop, no_model):
    twice = OLD.model_copy(update={"metrics": [
        *OLD.metrics, OLD.metrics[0].model_copy(update={"name": "takings", "label": "Takings"})]})
    for _ in range(2):
        discover("test", context(shop), draft=twice)
        assert set(pending(shop, "MetricBinding")) == {"revenue", "payments", "takings"}


def test_a_rejected_join_gives_the_next_table_its_chance(shop, no_model):
    discover("test", context(shop))
    first = parents(shop, "payment")["student"]
    shop.graph.reject(first.id, "omar", "wrong table")
    run = discover("test", context(shop))
    assert set(parents(shop, "payment")) == {"student_profile"}
    assert run.rejected_before == [first.change.id]
    counts = [m.change.id for m in pending(shop, "MetricBinding").values()
              if (m.change.payload["measure"] or {}).get("field") == "payment.student_id"]
    assert counts == ["number_of_student_profiles"]
    # Both rejected: no table is left, and the run still names both.
    second = parents(shop, "payment")["student_profile"]
    shop.graph.reject(second.id, "omar", "wrong table")
    run = discover("test", context(shop))
    assert parents(shop, "payment") == {}
    assert set(run.rejected_before) == {first.change.id, second.change.id}
    run = discover("test", context(shop), include_rejected=True)
    assert set(parents(shop, "payment")) == {"student"} and run.rejected_before == []


def test_the_model_suggests_no_join_by_default(shop, model, monkeypatch):
    from living_reports.discovery import run

    def unused(*args):
        raise AssertionError("the value checks serve only the suggestions")

    monkeypatch.setattr(run, "join_options", unused)
    model(joins={"recipient": "customers"})
    assert discover("test", context(shop)).note == ""
    assert parents(shop, "deliveries") == {}


def test_a_rejected_suggestion_is_not_offered_again(shop, model, suggest):
    model(joins={"recipient": "customers"})
    discover("test", context(shop))
    join = parents(shop, "deliveries")["customers"]
    shop.graph.reject(join.id, "omar", "no")
    run = discover("test", context(shop))
    assert parents(shop, "deliveries") == {} and run.rejected_before == [join.change.id]
