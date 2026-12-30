"""An owner says which table a column points to: the questions, the answers, and the next run."""
import json

import duckdb
import pytest

from living_reports.discovery.confirm import confirm_proposals
from living_reports.discovery.draft import DiscoveryDraft, DraftDataset, DraftRelationship
from living_reports.discovery.parents import (
    TableColumn,
    answer_parent,
    forget_parent,
    picks,
    questions,
)
from living_reports.discovery.run import discover
from living_reports.store import Store, get_store

from .conftest import context, use_source

EMPLOYEE, PERSON, ENTITY = ("employee", 20), ("person", 60), ("entity", 100)


@pytest.fixture
def store():
    s = Store()
    yield s
    s.close()


def _run(store, run_id, at, choices, source_id="test"):
    payload = {"by": "discovery", "parent_choices": [
        {"table": t, "column": c, "options": [{"table": o, "keys": k} for o, k in options]}
        for (t, c), options in choices.items()]}
    store.execute("INSERT INTO discovery_runs VALUES (?, ?, ?, ?)",
                  (run_id, source_id, at, json.dumps(payload)))


def _at(*names):
    return [TableColumn(table=t, column=c) for t, c in (n.split(".") for n in names)]


def _shown(found):
    return [([f"{c.table}.{c.column}" for c in q.columns], q.choice, q.answer) for q in found]


def _live(store):
    return store.graph.slice()


def test_one_question_covers_the_same_tables_and_the_same_choice(store):
    _run(store, "r1", "2026-01-01", {
        ("a", "x"): [PERSON, ENTITY],
        ("b", "x"): [EMPLOYEE, PERSON, ENTITY],
        ("c", "x"): [EMPLOYEE, ENTITY, PERSON],  # the same tables in another order
        ("d", "x"): [ENTITY, PERSON],  # the same tables as a.x, but another choice
    })
    found = questions(store, "test")
    assert _shown(found.open) == [
        (["b.x", "c.x"], "employee", None), (["a.x"], "person", None), (["d.x"], "entity", None)]
    assert found.answered == []
    assert [(o.table, o.keys) for o in found.open[0].options] == [EMPLOYEE, PERSON, ENTITY]


def test_an_answer_for_a_part_of_the_columns_leaves_one_question(store):
    _run(store, "r1", "2026-01-01", {(t, "x"): [EMPLOYEE, PERSON] for t in "abc"})
    answer_parent(store, "test", _at("a.x", "c.x"), "person", "omar")
    found = questions(store, "test")
    assert _shown(found.open) == [(["b.x"], "employee", None)]
    assert _shown(found.answered) == [(["a.x", "c.x"], "employee", "person")]
    assert found.answered[0].by == "omar" and found.answered[0].at
    assert picks(store, _live(store), "test") == {("a", "x"): "person", ("c", "x"): "person"}


def test_the_choice_of_folio_is_an_answer_too(store):
    _run(store, "r1", "2026-01-01", {("a", "x"): [EMPLOYEE, PERSON]})
    answer_parent(store, "test", _at("a.x"), "employee", "omar")
    assert questions(store, "test").open == []


def test_an_answer_whose_table_is_no_option_now_opens_the_question_again(store):
    _run(store, "r1", "2026-01-01", {("a", "x"): [EMPLOYEE, PERSON, ENTITY]})
    answer_parent(store, "test", _at("a.x"), "employee", "omar")
    _run(store, "r2", "2026-01-02", {("a", "x"): [PERSON, ENTITY]})
    found = questions(store, "test")
    assert _shown(found.open) == [(["a.x"], "person", None)]
    assert _shown(found.answered) == [(["a.x"], "person", "employee")]


def test_an_answer_stays_in_the_list_when_the_column_has_no_choice_now(store):
    _run(store, "r1", "2026-01-01", {("a", "x"): [EMPLOYEE, PERSON]})
    answer_parent(store, "test", _at("a.x"), "person", "omar")
    _run(store, "r2", "2026-01-02", {})
    found = questions(store, "test")
    assert found.open == [] and _shown(found.answered) == [(["a.x"], None, "person")]
    forget_parent(store, "test", _at("a.x"))
    forget_parent(store, "test", _at("a.x"))  # a second time changes nothing
    assert questions(store, "test").answered == []


def test_an_answer_belongs_to_one_source_and_a_later_one_replaces_it(store):
    for source in ("test", "second"):
        _run(store, source, "2026-01-01", {("a", "x"): [EMPLOYEE, PERSON]}, source)
    answer_parent(store, "test", _at("a.x"), "employee", "omar")
    answer_parent(store, "test", _at("a.x"), "person", "priya")
    assert [(q.answer, q.by) for q in questions(store, "test").answered] == [("person", "priya")]
    assert len(questions(store, "second").open) == 1
    assert picks(store, _live(store), "second") == {}


@pytest.mark.parametrize("columns, parent", [
    ([], "person"), (["a.x"], "ghost"), (["a.x", "a.zed"], "person")])
def test_a_bad_answer_is_refused_and_stores_nothing(store, columns, parent):
    _run(store, "r1", "2026-01-01", {("a", "x"): [EMPLOYEE, PERSON]})
    with pytest.raises(ValueError):
        answer_parent(store, "test", _at(*columns), parent, "omar")
    assert picks(store, _live(store), "test") == {}


def test_no_run_and_an_older_run_have_no_questions(store):
    assert questions(store, "test").open == []
    store.execute("INSERT INTO discovery_runs VALUES ('r', 'test', '2026-01-01', ?)",
                  (json.dumps({"by": "discovery"}),))
    assert questions(store, "test").open == []


# The next run --------------------------------------------------------------------------

TABLES = {
    "entity": "SELECT i AS entity_id, 'x' || i AS kind FROM range(100) t(i)",
    "person": "SELECT i AS entity_id, 'p' || i AS label FROM range(60) t(i)",
    "employee": "SELECT i AS entity_id, 'e' || i AS label FROM range(20) t(i)",
    "pay": "SELECT i % 20 AS entity_id, 5.0 AS amount, DATE '2025-01-01' + CAST(i % 90 AS INT) "
           "AS paid_on FROM range(3000) t(i)",
}
PAY = _at("pay.entity_id")


@pytest.fixture
def firm(tmp_path, monkeypatch):
    from living_reports.harness import llm

    def absent(prompt, **kwargs):
        raise llm.ModelUnavailable("no model")

    monkeypatch.setattr(llm, "_generate", absent)
    path = tmp_path / "firm.duckdb"
    with duckdb.connect(str(path)) as conn:
        for name, sql in TABLES.items():
            conn.execute(f"CREATE TABLE {name} AS {sql}")
    use_source(monkeypatch, tmp_path, path)
    return get_store()


def _parents(store, dataset="pay"):
    return {p.change.payload["to_dataset"]: p for p in store.graph.pending()
            if p.change.kind == "Relationship" and p.change.payload["from_dataset"] == dataset}


def _open(store, table="pay"):
    return [q for q in questions(store, "test").open if table in {c.table for c in q.columns}]


def test_the_next_run_takes_the_answer_and_withdraws_the_other_parent(firm):
    discover("test", context(firm))
    old = _parents(firm)["employee"]
    [asked] = _open(firm)
    assert [(o.table, o.keys) for o in asked.options] == [EMPLOYEE, PERSON, ENTITY]
    answer_parent(firm, "test", PAY, "person", "omar")
    run = discover("test", context(firm))
    assert set(_parents(firm)) == {"person"} and _open(firm) == []
    assert firm.graph.proposal(old.id).note == f"replaced by run {run.id}"
    assert confirm_proposals(None, "omar", firm).failed == []
    # The confirmed join stays as it is, and the run is stable.
    again = discover("test", context(firm))
    assert again.proposal_ids == [] and _parents(firm) == {} and _open(firm) == []


def test_a_run_with_no_answer_keeps_the_choice_and_the_question(firm):
    discover("test", context(firm))
    assert discover("test", context(firm)).proposal_ids == []
    assert set(_parents(firm)) == {"employee"} and len(_open(firm)) == 1


def test_a_rejected_answer_lets_code_choose_and_asks_again(firm):
    discover("test", context(firm))
    answer_parent(firm, "test", PAY, "person", "omar")
    discover("test", context(firm))
    firm.graph.reject(_parents(firm)["person"].id, "omar", "wrong")
    discover("test", context(firm))
    assert set(_parents(firm)) == {"employee"}
    [asked] = _open(firm)
    assert [o.table for o in asked.options] == ["employee", "entity"]


def test_a_confirmed_parent_closes_the_question_and_wins_over_an_answer(firm):
    discover("test", context(firm))
    confirm_proposals(None, "omar", firm)
    assert _open(firm) == []  # before the next run too
    answer_parent(firm, "test", PAY, "person", "omar")
    run = discover("test", context(firm))
    assert run.proposal_ids == [] and _parents(firm) == {} and _open(firm) == []


def test_a_removed_answer_does_not_add_a_second_parent_to_a_confirmed_join(firm):
    discover("test", context(firm))
    answer_parent(firm, "test", PAY, "person", "omar")
    discover("test", context(firm))
    confirm_proposals(None, "omar", firm)
    forget_parent(firm, "test", PAY)
    assert discover("test", context(firm)).proposal_ids == []
    assert _parents(firm) == {} and _open(firm) == []


def test_an_answer_works_for_a_table_with_another_live_name(firm):
    firm.graph.put("test", "Source", {"name": "test", "dialect": "duckdb", "supports_as_of": False},
                   by="ana")
    for name, table in (("Payment", "pay"), ("Human", "person")):
        firm.graph.put(name, "Dataset", {
            "name": name, "source_id": "test", "table": f"main.{table}", "primary_key": [],
            "unique_keys": [], "time_field": None, "description": ""}, by="ana")
    discover("test", context(firm))
    answer_parent(firm, "test", PAY, "person", "omar")
    discover("test", context(firm))
    assert set(_parents(firm, "Payment")) == {"Human"}
    confirm_proposals(None, "omar", firm)
    assert _open(firm) == []
    assert discover("test", context(firm)).proposal_ids == []


def _draft(*parents):
    return DiscoveryDraft(
        datasets=[DraftDataset(name=t) for t in TABLES],
        relationships=[DraftRelationship(
            name=f"pay_{t}", from_dataset="pay", to_dataset=t, from_columns=["entity_id"],
            to_columns=["entity_id"], confidence=0.9) for t in parents])


def test_two_parents_of_one_draft_both_stay(firm):
    for _ in range(2):
        discover("test", context(firm), draft=_draft("person", "entity"))
        assert set(_parents(firm)) == {"person", "entity"}


def test_a_join_that_a_person_proposed_is_not_withdrawn(firm):
    discover("test", context(firm), draft=_draft("entity"), by="ana")
    discover("test", context(firm))
    assert set(_parents(firm)) == {"entity", "employee"}


# After a save, and before the next run ------------------------------------------------------

def test_a_saved_answer_holds_back_the_join_that_it_contradicts(firm):
    discover("test", context(firm))
    old = _parents(firm)["employee"]
    answer_parent(firm, "test", PAY, "person", "omar")
    done = confirm_proposals(None, "omar", firm)
    # "Number of employees" counts the same column, so it waits for its new name too.
    assert done.failed == [] and len(done.answered) == 2 and old.id in done.answered
    assert _live(firm).node("number_of_employees") is None
    [(pid, why)] = confirm_proposals([old.id], "omar", firm).failed
    assert pid == old.id and why == (
        "An owner chose person for pay.entity_id. Run discovery again to get that join, "
        "or remove the answer")
    assert set(_parents(firm)) == {"employee"}
    # The way out that the sentence names: the next run proposes the answer, and it confirms.
    discover("test", context(firm))
    done = confirm_proposals(None, "omar", firm)
    assert done.failed == [] and done.answered == []
    assert [n.payload["to_dataset"] for n in _live(firm).nodes("Relationship")
            if n.payload["from_dataset"] == "pay"] == ["person"]
    assert _live(firm).node("number_of_persons").payload["label"] == "Number of persons"
    assert _live(firm).node("number_of_employees") is None


def test_a_ratio_waits_with_the_count_that_it_uses(firm):
    from folio_graph import NodeChange

    discover("test", context(firm))
    count = next(p.change for p in firm.graph.pending() if p.change.id == "number_of_employees")
    ratio = firm.graph.propose(NodeChange(id="amount_per_employee", kind="MetricBinding", payload={
        **count.payload, "name": "amount_per_employee", "label": "Amount per employee",
        "measure": None, "ratio": {"numerator": "total_amount",
                                   "denominator": "number_of_employees"}}),
        by="discovery", reason="discovery:r1")
    answer_parent(firm, "test", PAY, "person", "omar")
    done = confirm_proposals(None, "omar", firm)
    assert done.failed == [] and ratio.id in done.answered and len(done.answered) == 3


def test_the_graph_route_does_not_confirm_a_contradicted_join(firm):
    from folio_graph import GraphError
    from living_reports.reports.changes import confirm_proposal

    discover("test", context(firm))
    answer_parent(firm, "test", PAY, "person", "omar")
    with pytest.raises(GraphError, match="An owner chose person"):
        confirm_proposal(_parents(firm)["employee"], "omar", firm, lambda: context(firm))


def test_an_answer_that_agrees_or_is_removed_holds_nothing_back(firm):
    discover("test", context(firm))
    answer_parent(firm, "test", PAY, "person", "omar")
    forget_parent(firm, "test", PAY)
    answer_parent(firm, "test", PAY, "employee", "omar")
    done = confirm_proposals(None, "omar", firm)
    assert done.failed == [] and done.answered == [] and _parents(firm) == {}


def test_an_answer_does_not_hold_back_a_join_that_a_person_proposed(firm):
    discover("test", context(firm), draft=_draft("entity"), by="ana")
    discover("test", context(firm))
    answer_parent(firm, "test", PAY, "person", "omar")
    done = confirm_proposals(None, "omar", firm)
    assert set(_parents(firm)) == {"employee"}  # the join of ana is confirmed
    assert _parents(firm)["employee"].id in done.answered


def test_a_table_whose_join_was_rejected_after_the_run_is_no_option(firm):
    discover("test", context(firm))
    firm.graph.reject(_parents(firm)["employee"].id, "omar", "wrong")
    [asked] = _open(firm)
    assert [o.table for o in asked.options] == ["person", "entity"] and asked.choice == "person"
    with pytest.raises(ValueError):
        answer_parent(firm, "test", PAY, "employee", "omar")
    discover("test", context(firm))  # the run makes the choice that the question showed
    assert set(_parents(firm)) == {"person"}


def test_a_rejected_answer_opens_the_question_and_holds_nothing_back(firm):
    discover("test", context(firm))
    answer_parent(firm, "test", PAY, "person", "omar")
    discover("test", context(firm))
    firm.graph.reject(_parents(firm)["person"].id, "omar", "wrong")
    assert [q.choice for q in _open(firm)] == ["employee"]
    discover("test", context(firm))
    done = confirm_proposals(None, "omar", firm)
    assert done.failed == [] and done.answered == [] and _parents(firm) == {}


def test_one_table_that_is_left_after_a_rejection_asks_nothing(firm):
    _run(firm, "r1", "2026-01-01", {("a", "x"): [EMPLOYEE]})
    assert questions(firm, "test").open == []


# What a new draft must not withdraw -----------------------------------------------------

def _joins(*ends):
    return DiscoveryDraft(
        datasets=[DraftDataset(name=t) for t in TABLES],
        relationships=[DraftRelationship(
            name=f"{a}_{x}_{b}", from_dataset=a, to_dataset=b, from_columns=[x],
            to_columns=["entity_id"], confidence=0.9) for a, x, b in ends])


def test_a_moved_join_leaves_the_join_of_another_column_of_the_table(firm, tmp_path):
    with duckdb.connect(str(tmp_path / "firm.duckdb")) as conn:
        conn.execute("ALTER TABLE pay ADD COLUMN boss_id BIGINT")
        conn.execute("UPDATE pay SET boss_id = entity_id")
    discover("test", context(firm), draft=_joins(
        ("pay", "entity_id", "employee"), ("pay", "boss_id", "entity")))
    discover("test", context(firm), draft=_joins(("pay", "entity_id", "person")))
    assert set(_parents(firm)) == {"person", "entity"}


def test_an_import_withdraws_no_join_of_discovery(firm):
    from folio_graph import NodeChange
    from living_reports.discovery.run import propose_changes

    discover("test", context(firm))
    old = _parents(firm)["employee"].change
    other = NodeChange(id="pay_person", kind="Relationship", payload={
        **old.payload, "name": "pay_person", "to_dataset": "person"})
    rest = [p.change for p in firm.graph.pending()
            if p.change.kind in ("Source", "Dataset", "Field")]
    propose_changes([*rest, other], "test", context(firm), by="ana", reason_prefix="import",
                    unstated={})
    assert set(_parents(firm)) == {"employee", "person"}
