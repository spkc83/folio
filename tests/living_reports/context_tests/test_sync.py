"""A source changes, a check finds it, a person decides. On a real DuckDB file."""
import json
import os
import shutil

import duckdb
import pytest
from fastapi.testclient import TestClient

from folio_graph import NodeChange, RetireChange
from living_reports.api.app import create_app
from living_reports.context.sync import remember, source_changes, sync, sync_all
from living_reports.discovery.confirm import confirm_proposals
from living_reports.discovery.run import discover
from living_reports.reports.changes import confirm_proposal, open_changes, reject_proposal
from living_reports.sources import SourceError

from ..discovery_tests.conftest import (  # noqa: F401 - fixtures
    OWNER,
    context,
    empty_store,
    keyed_file,
    make_draft,
    write_keyed_file,
)


@pytest.fixture
def built(empty_store):  # noqa: F811
    discover("test", context(empty_store), draft=make_draft())
    assert confirm_proposals(None, "omar", empty_store).failed == []
    remember("test", empty_store)
    return empty_store


@pytest.fixture
def alter(keyed_file, tmp_path):  # noqa: F811
    """Change the source file the way a nightly load does: a new file replaces the old one."""

    def run(*statements):
        new = tmp_path / "next.duckdb"
        shutil.copy(keyed_file, new)
        with duckdb.connect(str(new)) as conn:
            for sql in statements:
                conn.execute(sql)
        os.replace(new, keyed_file)

    return run


def check(store):
    return sync("test", context(store))


def titles(run):
    return [f.title for f in run.found]


def decide(store, title, reject=False):
    found = next(c for c in source_changes(store) if c.title == title)
    proposal = store.graph.proposal(found.proposal_id)
    if reject:
        return reject_proposal(proposal, "omar", "no", store)
    return confirm_proposal(proposal, "omar", store, lambda: context(store))


def live(store, node_id):
    node = store.graph.slice().node(node_id)
    return node and node.payload


def value(store, metric):
    from living_reports.engine import Query
    from living_reports.metrics.runner import run_query, to_facts

    query = Query(metrics=[metric], dimensions=["dealers.region"])
    return [f.formatted for f in to_facts(run_query(query, "test", store), "q")]


def test_no_change_gives_no_finding(built):
    run = check(built)
    assert run.found == [] and not run.baseline and built.graph.pending() == []


def test_the_first_look_is_a_baseline(empty_store):  # noqa: F811
    assert check(empty_store).baseline


def test_a_new_column_is_proposed_once(built, alter):
    alter("ALTER TABLE orders ADD COLUMN promo VARCHAR DEFAULT 'none'")
    assert titles(check(built)) == ["New column: promo"]
    again = check(built)
    assert again.found == [] and again.still_open == 1
    decide(built, "New column: promo")
    assert live(built, "orders.promo")["column"] == "promo"
    assert check(built).still_open == 0


def test_a_column_that_a_person_left_out_is_not_new(built):
    built.graph.graph.retire("orders.order_value", "omar")
    assert check(built).found == []


def test_a_new_table_is_a_card_with_no_proposal(built, alter):
    alter("CREATE TABLE returns AS SELECT 1 AS return_id")
    assert titles(check(built)) == ["New table: main.returns"]
    assert check(built).found == []
    card = next(i for i in open_changes(context(built)) if i.kind == "new_table")
    assert card.status == "open" and card.proposal_id is None
    alter("DROP TABLE returns")
    check(built)
    assert next(i for i in open_changes(context(built)) if i.kind == "new_table").status == "done"


def test_a_changed_type_stays_open_until_it_is_accepted(built, alter):
    alter("ALTER TABLE orders ALTER num_items TYPE DOUBLE")
    assert titles(check(built)) == ["Type changed: orders.num_items"]
    assert check(built).still_open == 1
    decide(built, "Type changed: orders.num_items")
    assert live(built, "orders.num_items")["type"] == "decimal"
    assert check(built).still_open == 0


def test_a_renamed_metric_column_keeps_the_field_the_metric_and_the_values(built, alter):
    before = value(built, "fraud_loss")
    alter("ALTER TABLE orders RENAME loss_amount TO net_loss")
    title = "Column renamed? orders: loss_amount → net_loss"
    assert titles(check(built)) == [title]
    decide(built, title)
    assert live(built, "orders.loss_amount")["column"] == "net_loss"
    assert live(built, "orders.net_loss") is None
    assert value(built, "fraud_loss") == before
    assert check(built).found == []


def test_a_renamed_key_moves_the_join_and_the_key_together(built, alter):
    before = value(built, "fraud_loss")
    alter("CREATE TABLE d2 AS SELECT dealer_id AS partner_id, region FROM dealers",
          "DROP TABLE dealers", "ALTER TABLE d2 RENAME TO dealers")
    title = "Column renamed? dealers: dealer_id → partner_id"
    assert titles(check(built)) == [title]
    decide(built, title)
    assert live(built, "orders_dealer")["to_columns"] == ["partner_id"]
    assert live(built, "orders_dealer")["from_columns"] == ["dealer_id"]
    assert live(built, "dealers")["primary_key"] == ["partner_id"]
    assert value(built, "fraud_loss") == before


def test_a_refused_rename_becomes_a_removal_and_a_new_column(built, alter):
    alter("ALTER TABLE orders RENAME loss_amount TO net_loss")
    check(built)
    decide(built, "Column renamed? orders: loss_amount → net_loss", reject=True)
    assert set(titles(check(built))) == {"Column removed: orders.loss_amount", "New column: net_loss"}


def test_two_possible_names_are_no_guess(built, alter):
    alter("ALTER TABLE orders RENAME loss_amount TO net_loss",
          "ALTER TABLE orders ADD COLUMN gross_loss DOUBLE", "UPDATE orders SET gross_loss = net_loss")
    assert "Column removed: orders.loss_amount" in titles(check(built))


def test_a_removed_column_retires_what_needs_it(built, alter):
    built.graph.put("loss_per_order", "MetricBinding", {
        "name": "loss_per_order", "label": "Loss per order", "format": "currency",
        "ratio": {"numerator": "fraud_loss", "denominator": "order_count"}})
    before = built.now()
    alter("ALTER TABLE orders DROP loss_amount")
    check(built)
    [found] = source_changes(built)
    assert "the metric fraud_loss, the metric loss_per_order" in found.detail
    assert "Retires the metric loss_per_order" in found.effects
    decide(built, "Column removed: orders.loss_amount")
    assert set(built.graph.model().metric_versions) == {"fraud_rate", "order_count", "dealer_count"}
    assert "fraud_loss" in built.graph.model(before, before).metric_versions


def test_a_removed_time_column_clears_the_time_field(built, alter):
    alter("ALTER TABLE orders DROP order_created_date")
    check(built)
    decide(built, "Column removed: orders.order_created_date")
    assert live(built, "orders")["time_field"] is None
    assert built.graph.model().metric("order_count")


def test_a_removed_table_retires_its_dataset(built, alter):
    alter("DROP TABLE dealers")
    assert titles(check(built)) == ["Table removed: main.dealers"]
    decide(built, "Table removed: main.dealers")
    model = built.graph.model()
    assert [d.name for d in model.datasets] == ["orders"] and model.relationships == []
    assert "dealer_count" not in model.metric_versions
    assert check(built).found == []


def test_a_column_that_comes_back_withdraws_the_finding(built, alter, keyed_file, tmp_path):  # noqa: F811
    keep = tmp_path / "keep.duckdb"
    shutil.copy(keyed_file, keep)
    alter("ALTER TABLE orders DROP loss_amount")
    check(built)
    os.replace(keep, keyed_file)
    os.utime(keyed_file)
    run = check(built)
    assert run.withdrawn == 1 and built.graph.pending() == [] and source_changes(built) == []
    assert all(i.status == "done" for i in open_changes(context(built)))
    alter("ALTER TABLE orders DROP loss_amount")
    assert titles(check(built)) == ["Column removed: orders.loss_amount"]  # withdrawn is not rejected


def test_a_source_with_no_tables_never_retires_the_model(built, alter):
    alter("DROP TABLE orders", "DROP TABLE dealers")
    with pytest.raises(SourceError, match="shows no tables"):
        check(built)
    assert built.graph.pending() == []


def test_an_edit_after_the_check_is_not_undone(built, alter):
    alter("ALTER TABLE orders RENAME loss_amount TO net_loss")
    check(built)
    built.graph.put("orders.loss_amount", "Field",
                    {**live(built, "orders.loss_amount"), "label": "Loss"}, by="omar")
    from folio_graph import GraphError
    with pytest.raises(GraphError, match="changed after this was proposed"):
        decide(built, "Column renamed? orders: loss_amount → net_loss")
    check(built)  # the next check proposes it again on the new version
    decide(built, "Column renamed? orders: loss_amount → net_loss")
    assert (live(built, "orders.loss_amount")["label"], live(built, "orders.loss_amount")["column"]) \
        == ("Loss", "net_loss")


def test_a_group_is_all_or_nothing(built, alter, monkeypatch):
    alter("ALTER TABLE orders DROP loss_amount")
    check(built)
    real, count = built.graph.confirm, []

    def fail_second(pid, by):
        count.append(pid)
        if len(count) == 2:
            raise RuntimeError("stop")
        return real(pid, by)

    monkeypatch.setattr(built.graph, "confirm", fail_second)
    with pytest.raises(RuntimeError):
        decide(built, "Column removed: orders.loss_amount")
    assert "fraud_loss" in built.graph.model().metric_versions
    assert len(built.graph.pending()) == 2


def test_two_renames_that_change_one_join_are_one_decision(built, alter):
    before = value(built, "fraud_loss")
    alter("CREATE TABLE d2 AS SELECT dealer_id AS partner_id, region FROM dealers",
          "DROP TABLE dealers", "ALTER TABLE d2 RENAME TO dealers",
          "ALTER TABLE orders RENAME dealer_id TO sold_by")
    run = check(built)
    assert len(run.found) == 1
    decide(built, run.found[0].title)
    assert live(built, "orders_dealer")["from_columns"] == ["sold_by"]
    assert live(built, "orders_dealer")["to_columns"] == ["partner_id"]
    assert value(built, "fraud_loss") == before


def test_a_person_cannot_join_a_finding_by_its_reason(built, alter):
    alter("ALTER TABLE orders DROP loss_amount")
    check(built)
    pending = built.graph.pending()
    mine = built.graph.propose(
        NodeChange(id="order_count", kind="MetricBinding",
                   payload={**live(built, "order_count"), "label": "Mine"}), "ana", pending[0].reason)
    decide(built, "Column removed: orders.loss_amount")
    assert built.graph.proposal(mine.id).status == "pending"
    assert isinstance(pending[0].change, RetireChange)


def test_the_timer_checks_modeled_sources_and_survives_a_failure(built, alter, monkeypatch):
    alter("ALTER TABLE orders ADD COLUMN promo VARCHAR DEFAULT 'none'")
    sync_all(built)
    assert [c.title for c in source_changes(built)] == ["New column: promo"]
    monkeypatch.setattr("living_reports.context.sync.sync", lambda *a: 1 / 0)
    sync_all(built)


def test_discovery_after_a_rename_does_not_add_the_column_twice(built, alter):
    alter("ALTER TABLE orders RENAME loss_amount TO net_loss")
    check(built)
    decide(built, "Column renamed? orders: loss_amount → net_loss")
    draft = make_draft()
    draft.metrics[0].field = "orders.net_loss"
    run = discover("test", context(built), draft=draft)
    assert run.proposal_ids == []


# With a report ---------------------------------------------------------------------------

ROUTED = {"objective": "why", "query": {"metrics": ["fraud_loss"], "dimensions": ["dealers.region"]},
          "clarify": None, "assumptions": [], "out_of_scope": None}
WORDS = {"title": "Loss", "heading": "Regions",
         "paragraphs": ["Loss reached {fact:q1_total.fraud_loss}."], "action": None}


@pytest.fixture
def client(built):
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def report(client, fake_llm):
    fake_llm.push(ROUTED, WORDS)
    return client.post("/api/ask", json={"question": "Fraud loss by region?"}).json()["report_id"]


def _facts(client, report):
    return {k: f["formatted"] for k, f in client.get(f"/api/reports/{report}").json()["facts"].items()}


def test_a_report_keeps_its_values_through_a_rename(client, report, built, alter, fake_llm):
    before = _facts(client, report)
    alter("ALTER TABLE orders RENAME loss_amount TO net_loss")
    run = client.post("/api/model/sync", json={"source_id": "test"}, headers=OWNER).json()
    assert [f["kind"] for f in run["found"]] == ["renamed_column"]
    [change] = client.get("/api/model/source-changes").json()
    assert change["affected_reports"] == [report]
    assert change["effects"] == ["orders.loss_amount reads net_loss in place of loss_amount"]
    fake_llm.push({"claims": []})
    r = client.post(f"/api/graph/proposals/{change['proposal_id']}/confirm", headers=OWNER)
    assert r.status_code == 200, r.text
    assert _facts(client, report) == before
    [item] = client.get("/api/changes").json()
    assert item["status"] == "done" and item["attention"] == []


def test_a_report_on_a_retired_metric_stays_readable_and_needs_attention(client, report, built, alter):
    before = _facts(client, report)
    alter("ALTER TABLE orders DROP loss_amount")
    client.post("/api/model/sync", json={"source_id": "test"}, headers=OWNER)
    [change] = client.get("/api/model/source-changes").json()
    r = client.post(f"/api/graph/proposals/{change['proposal_id']}/confirm", headers=OWNER)
    assert r.status_code == 200, r.text
    assert _facts(client, report) == before
    [item] = client.get("/api/changes").json()
    assert item["attention"] == [report]
    for path in ("/api/vocabulary", "/api/home", "/api/reports", "/api/model/proposals", "/api/digest"):
        assert client.get(path).status_code in (200, 404), path


def test_only_an_owner_can_check_a_source(client):
    assert client.post("/api/model/sync", json={"source_id": "test"}).status_code == 403
    assert client.post("/api/model/sync", json={"source_id": "x"}, headers=OWNER).status_code == 404


def test_a_rejected_finding_closes_its_card(client, built, alter):
    alter("ALTER TABLE orders DROP loss_amount")
    client.post("/api/model/sync", json={"source_id": "test"}, headers=OWNER)
    [change] = client.get("/api/model/source-changes").json()
    r = client.post(f"/api/graph/proposals/{change['proposal_id']}/reject", json={"reason": "wait"},
                    headers=OWNER)
    assert r.status_code == 200
    assert client.get("/api/model/source-changes").json() == []
    assert [i["status"] for i in client.get("/api/changes").json()] == ["done"]
    run = client.post("/api/model/sync", json={"source_id": "test"}, headers=OWNER).json()
    assert run["found"] == [] and run["rejected_before"] == 1
    assert json.dumps(run)
