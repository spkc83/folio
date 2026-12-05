"""The value index: exact matches of the question's words, near spellings, and the size cap."""
import pytest
import pyarrow as pa

from living_reports.engine import Query
from living_reports.harness import decide, values
from living_reports.harness.values import (
    checked_values,
    exact_index_values,
    exact_matches,
    ngrams,
    pick,
    shortlist,
    value_index,
)

INDEX = pa.table({
    "member": ["stores.name"] * 4 + ["stores.region"] * 2,
    "value": ["Leeds Central", "Leeds North", "York", "2024", "North", "South"],
})
INDEX = INDEX.append_column("low", pa.compute.utf8_lower(INDEX.column("value")))


def test_ngrams_are_one_to_four_words_in_lower_case():
    grams = ngrams("Sales in Leeds Central store")
    assert "leeds central" in grams and "sales in leeds central" in grams
    assert "sales in leeds central store" not in grams


def test_exact_matches_join_the_question_words_and_skip_numbers():
    found = exact_matches("Revenue for leeds central in the north in 2024", INDEX)
    assert found == {"stores.name": ["Leeds Central"], "stores.region": ["North"]}


def test_a_near_spelling_gives_a_shortlist_best_first():
    assert shortlist("stores.region", "Nort", INDEX) == ["North"]
    assert shortlist("stores.name", "Leeds", INDEX) == ["Leeds North", "Leeds Central"]
    assert shortlist("stores.name", "Paris", INDEX) == []


def test_an_exact_value_ignores_case():
    assert exact_index_values("stores.region", "SOUTH", INDEX) == ["South"]
    assert exact_index_values("stores.region", "Sout", INDEX) == []


def test_the_index_reads_each_dimension_and_skips_a_large_one(store2, monkeypatch):
    model = store2.graph.model()
    index = value_index(["dealers.region", "orders.order_id"], "duckdb_demo", model)
    regions = index.filter(pa.compute.equal(index.column("member"), "dealers.region"))
    assert sorted(regions.column("value").to_pylist()) == ["East", "West"]
    # 3,000 order ids are more than the cap of this test, so the dimension has no index.
    monkeypatch.setattr(values, "MAX_INDEX_VALUES", 100)
    values._cache.clear()
    index = value_index(["dealers.region", "orders.order_id"], "duckdb_demo", model)
    assert set(index.column("member").to_pylist()) == {"dealers.region"}


# --- the value check on a query's filters and the decision model's pick ---------------------


class _Model:
    members = {}


def q(*values, member="stores.name"):
    return Query(metrics=["revenue"], filters=[{"member": member, "op": "eq", "values": list(values)}])


def test_one_near_value_is_read_as_that_value_with_a_note():
    query, notes, options = checked_values(q("Nort", member="stores.region"), INDEX, "", _Model(), "t")
    assert query.filters[0].values == ["North"] and notes == ['Read "Nort" as North.'] and options == []


def test_an_exact_value_keeps_its_stored_spelling_with_no_note():
    query, notes, _ = checked_values(q("york"), INDEX, "", _Model(), "t")
    assert query.filters[0].values == ["York"] and notes == []


def test_two_near_values_with_no_pick_give_clarify_options(monkeypatch):
    monkeypatch.delenv("LR_DECIDE_MODEL", raising=False)
    query, notes, options = checked_values(q("Leeds"), INDEX, "Revenue for Leeds", _Model(), "t")
    assert [v for v, _ in options] == ["Leeds North", "Leeds Central"]
    assert options[1][1].filters[0].values == ["Leeds Central"]


def test_the_decision_model_picks_one_value(monkeypatch):
    monkeypatch.setattr(decide, "ask", lambda state, qs, role, turn: {"value": decide.Answer(
        choice="v1", probabilities={"v0": 0.2, "v1": 0.7, "none": 0.1})})
    query, notes, options = checked_values(q("Leeds"), INDEX, "Revenue for Leeds Central", _Model(), "t")
    assert query.filters[0].values == ["Leeds Central"] and options == []


@pytest.mark.parametrize("probabilities", [{"v0": 0.4, "v1": 0.3, "none": 0.3},
                                           {"v0": 0.1, "v1": 0.1, "none": 0.8}])
def test_a_weak_pick_or_none_is_no_pick(monkeypatch, probabilities):
    top = max(probabilities, key=probabilities.get)
    monkeypatch.setattr(decide, "ask", lambda state, qs, role, turn: {"value": decide.Answer(
        choice=top, probabilities=probabilities)})
    assert pick("Revenue for Leeds", "Store", "Leeds", ["Leeds North", "Leeds Central"], "t") is None


def test_no_near_value_leaves_the_filter_as_it_is():
    query, notes, options = checked_values(q("Paris"), INDEX, "", _Model(), "t")
    assert query.filters[0].values == ["Paris"] and notes == [] and options == []


def test_the_router_reads_a_misspelled_value(store2, fake_llm, monkeypatch):
    from living_reports.harness.router import route
    monkeypatch.setenv("LR_SMALL_MODEL", "ollama/small")
    monkeypatch.setenv("LR_ROUTE_MODE", "model")
    monkeypatch.delenv("LR_DECIDE_MODEL", raising=False)
    fake_llm.push({"objective": "status", "query": {
        "metrics": ["order_count"], "filters": [{"member": "region", "op": "eq", "values": ["Wst"]}]},
        "clarify": None, "assumptions": [], "out_of_scope": None})
    routed = route("Orders in the Wst region", store2, "duckdb_demo", "t")
    assert routed.query.filters[0].values == ["West"]
    assert 'Read "Wst" as West.' in [a.text for a in routed.assumptions]
