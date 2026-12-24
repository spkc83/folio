"""A rerun keeps what a person confirmed (the rule of the context engine)."""
import pytest

from folio_graph import GraphError
from living_reports.discovery.confirm import confirm_proposals, rename_proposal
from living_reports.discovery.draft import DraftMetric
from living_reports.discovery.merge import merge
from living_reports.discovery.run import discover
from living_reports.reports import changes

from .conftest import context, make_draft, pid_of


@pytest.fixture
def built(empty_store, draft):
    """The drafted model, confirmed, then edited by an owner."""
    discover("test", context(empty_store), draft=draft)
    assert confirm_proposals(None, "omar", empty_store).failed == []
    edit(empty_store, "fraud_rate", label="Fraud share", better="lower", target=0.02,
         synonyms=["fraud pct"], definition="Fraud orders over all orders.")
    edit(empty_store, "orders.sales_channel", label="Channel", synonyms=["route"])
    return empty_store


def edit(store, node_id, **values):
    node = store.graph.slice().node(node_id)
    store.graph.put(node_id, node.kind, {**node.payload, **values}, by="omar", reason="edit")


def payload(store, node_id):
    return store.graph.slice().node(node_id).payload


def pending(store):
    return {p.change.id: p for p in store.graph.pending()}


def test_a_rerun_and_confirm_all_keep_every_edit(built):
    before = {n.id: n.payload for n in built.graph.slice().nodes()}
    run = discover("test", context(built), draft=make_draft())
    assert run.proposal_ids == []
    confirm_proposals(None, "omar", built)
    assert {n.id: n.payload for n in built.graph.slice().nodes()} == before


def test_a_rerun_fills_an_empty_meaning_and_keeps_the_rest(built):
    draft = make_draft()
    draft.metrics[0].better = "lower"
    discover("test", context(built), draft=draft)
    assert set(pending(built)) == {"fraud_loss"}
    assert pending(built)["fraud_loss"].change.payload == {**payload(built, "fraud_loss"), "better": "lower"}


def test_a_different_formula_is_kept_and_reported(built):
    draft = make_draft()
    draft.metrics[0].agg = "avg"
    run = discover("test", context(built), draft=draft)
    assert run.kept == ["fraud_loss"] and pending(built) == {}


def test_the_same_formula_under_a_new_name_is_the_same_metric(built):
    draft = make_draft()
    draft.metrics[0] = DraftMetric(name="total_loss", label="Total loss", format="currency",
                                   agg="sum", field="orders.loss_amount")
    run = discover("test", context(built), draft=draft)
    assert pending(built) == {} and "fraud_loss" in run.skipped


def test_the_same_join_under_a_new_name_is_the_same_relationship(built):
    draft = make_draft()
    draft.relationships[0].name = "orders_dealers"
    discover("test", context(built), draft=draft)
    assert pending(built) == {}


def test_a_field_whose_column_was_renamed_keeps_its_id(built, source):
    # The live field "orders.channel" reads the column sales_channel, as after a rename.
    old = built.graph.slice().node("orders.sales_channel")
    built.graph.graph.retire("orders.sales_channel", "omar")
    built.graph.put("orders.channel", "Field", {**old.payload, "name": "channel"}, by="omar")
    draft = make_draft()
    draft.metrics.append(DraftMetric(name="channels", label="Channels", format="count",
                                     agg="count_distinct", field="orders.sales_channel"))
    discover("test", context(built), draft=draft)
    assert set(pending(built)) == {"channels"}
    assert pending(built)["channels"].change.payload["measure"]["field"] == "orders.channel"


def test_the_catalog_updates_facts_only():
    live = {"name": "a", "dataset": "d", "column": "a", "type": "integer", "label": "My name",
            "dimension": None, "expression": None, "synonyms": ["x"]}
    draft = {**live, "type": "decimal", "label": "A", "synonyms": ["y"]}
    merged, kept = merge("Field", live, draft)
    assert merged == {**live, "type": "decimal"} and not kept


def test_an_empty_catalog_key_never_clears_a_key():
    live = {"primary_key": ["id"], "unique_keys": [["code"]], "time_field": "day", "table": "main.t"}
    draft = {"primary_key": [], "unique_keys": [["sku"], ["id"]], "time_field": None, "table": "main.t"}
    assert merge("Dataset", live, draft)[0] == {**live, "unique_keys": [["code"], ["sku"]]}


def test_a_document_changes_what_it_states_and_nothing_else():
    live = {"label": "Net sales", "format": "currency", "better": "higher", "target": None}
    draft = {"label": "Revenue", "format": "number", "better": None, "target": None}
    merged, _ = merge("MetricBinding", live, draft, unstated={"format", "better", "target"})
    assert merged == {"label": "Revenue", "format": "currency", "better": "higher", "target": None}


def test_a_rejected_item_is_not_proposed_again(empty_store, draft):
    ctx = context(empty_store)
    discover("test", ctx, draft=draft)
    changes.reject_proposal(pending(empty_store)["dealer_count"], "omar", "not useful", empty_store)
    run = discover("test", ctx, draft=make_draft())
    assert run.rejected_before == ["dealer_count"] and "dealer_count" not in pending(empty_store)
    run = discover("test", ctx, draft=make_draft(), include_rejected=True)
    assert "dealer_count" in pending(empty_store) and run.rejected_before == []


def test_a_rerun_keeps_a_pending_rename(empty_store, draft):
    ctx = context(empty_store)
    discover("test", ctx, draft=draft)
    rename_proposal(pid_of(empty_store, "fraud_loss"), "Loss to fraud", "ana", empty_store)
    discover("test", ctx, draft=make_draft())
    held = [p for p in empty_store.graph.pending() if p.change.id == "fraud_loss"]
    assert [p.change.payload["label"] for p in held] == ["Loss to fraud"]


def test_a_newer_run_replaces_its_own_pending_item(empty_store, draft):
    ctx = context(empty_store)
    discover("test", ctx, draft=draft)
    newer = make_draft()
    newer.metrics[0].agg = "avg"
    discover("test", ctx, draft=newer)
    held = [p for p in empty_store.graph.pending() if p.change.id == "fraud_loss"]
    assert [p.change.payload["measure"]["agg"] for p in held] == ["avg"]


def test_an_outdated_proposal_cannot_overwrite_a_newer_edit(built):
    draft = make_draft()
    draft.metrics[0].better = "lower"
    discover("test", context(built), draft=draft)
    edit(built, "fraud_loss", label="Loss", target=None)
    result = confirm_proposals(None, "omar", built)
    assert "changed after this was proposed" in result.failed[0][1]
    assert payload(built, "fraud_loss")["label"] == "Loss"
    with pytest.raises(GraphError, match="changed after"):
        changes.confirm_proposal(pending(built)["fraud_loss"], "omar", built, lambda: context(built))
