"""Retiring a node goes through a proposal, and a node in use cannot retire alone."""
import pytest

from folio_graph import GraphError, NodeChange, Proposal, RetireChange


def propose(store, node_id):
    node = store.graph.slice().node(node_id)
    return store.graph.propose(RetireChange(id=node_id, kind=node.kind), "sync", "gone")


def test_a_retire_proposal_changes_nothing_until_it_is_confirmed(store):
    p = propose(store, "dealer_count")
    assert store.graph.slice().node("dealer_count") is not None
    store.graph.confirm(p.id, "omar")
    assert store.graph.slice().node("dealer_count") is None
    assert "dealer_count" not in store.graph.model().metric_versions
    assert store.graph.proposal(p.id).status == "confirmed"


def test_the_history_before_the_retire_stays_readable(store):
    before = store.now()
    store.graph.confirm(propose(store, "dealer_count").id, "omar")
    assert "dealer_count" in store.graph.model(valid_at=before, known_at=before).metric_versions


def test_a_field_that_a_metric_uses_cannot_retire(store):
    p = propose(store, "orders.loss_amount")
    with pytest.raises(GraphError, match="fraud_loss uses orders.loss_amount"):
        store.graph.confirm(p.id, "omar")
    assert store.graph.slice().node("orders.loss_amount") is not None
    assert store.graph.proposal(p.id).status == "pending"


def test_a_join_column_and_a_time_field_cannot_retire(store):
    assert store.graph.blockers("orders.dealer_id") == ["orders_dealer"]
    assert store.graph.blockers("orders.order_created_date") == ["orders"]


def test_a_dataset_is_blocked_by_its_fields(store):
    assert "dealers.region" in store.graph.blockers("dealers")


def test_a_report_does_not_block_a_retire(store):
    store.graph.put("report:r1", "Report", {"title": "T", "tier": "team", "author": "ana"})
    store.graph.link("uses", "report:r1", "dealer_count")
    assert store.graph.blockers("dealer_count") == []


def test_a_retired_id_can_come_back_as_a_new_version(store):
    old = store.graph.slice().node("dealer_count")
    store.graph.confirm(propose(store, "dealer_count").id, "omar")
    node = store.graph.put("dealer_count", "MetricBinding", old.payload)
    assert node.version == old.version + 1


def test_a_node_that_is_not_live_cannot_be_proposed_for_retire(store):
    with pytest.raises(GraphError, match="nope is not live"):
        store.graph.propose(RetireChange(id="nope", kind="Field"), "sync", "gone")


def test_both_change_types_survive_storage(store):
    p = propose(store, "dealer_count")
    assert isinstance(Proposal.model_validate_json(p.model_dump_json()).change, RetireChange)
    node = store.graph.slice().node("dealer_count")
    q = store.graph.propose(NodeChange(id=node.id, kind=node.kind, payload=node.payload), "a", "b")
    assert isinstance(store.graph.proposal(q.id).change, NodeChange)
    assert q.base_version == node.version
