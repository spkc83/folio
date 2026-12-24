from datetime import datetime

import pytest

from living_reports.discovery.candidates import RelationshipCandidate
from living_reports.discovery.draft import (
    DiscoveryDraft,
    DraftDataset,
    DraftMetric,
    DraftRatio,
    DraftRelationship,
    DraftSynonyms,
)
from living_reports.discovery.preview import model_from_changes
from living_reports.discovery.propose import (
    Dropped,
    draft_catalog,
    draft_model,
    to_changes,
    with_relationship_keys,
)
from living_reports.engine.paths import join_path
from living_reports.harness.llm import InvalidModelOutput
from living_reports.semantic.kinds import RelationshipPayload, SourcePayload
from living_reports.sources.base import Catalog, TableInfo

from .conftest import _col


@pytest.fixture
def registry():
    from folio_graph import SQLiteBackend
    from living_reports.semantic.graph import FolioGraph

    return FolioGraph(SQLiteBackend()).graph.registry


def _change(changes, node_id):
    return next(c for c in changes if c.id == node_id)


def test_draft_model_uses_structured_output(fake_llm, catalog, draft):
    fake_llm.push(draft.model_dump())
    assert draft_model(catalog, [], "small", "t1") == draft
    schema = fake_llm.schemas[-1]
    assert schema["properties"]["datasets"]["items"]["properties"]["name"]["enum"] == [
        "dealers", "orders"]
    assert "<catalog>" in fake_llm.prompts[-1]


def test_changes_are_in_confirmation_order(catalog, draft, registry):
    changes, dropped = to_changes(draft, catalog, SourcePayload(name="test"))
    kinds = [c.kind for c in changes]
    n_fields = 7 + 2  # orders without blob_col, dealers
    assert kinds == ["Source", "Dataset", "Dataset", *["Field"] * n_fields, "Relationship",
                     *["MetricBinding"] * 4]
    assert [c.id for c in changes if c.kind == "Dataset"] == ["dealers", "orders"]
    orders = _change(changes, "orders").payload
    assert orders["time_field"] == "order_created_date"
    assert orders["primary_key"] == ["order_id"] and orders["table"] == "main.orders"
    assert _change(changes, "orders.order_created_date").payload["dimension"] == {"is_time": True}
    assert _change(changes, "orders.sales_channel").payload["dimension"] == {"is_time": False}
    assert _change(changes, "orders.loss_amount").payload["dimension"] is None
    assert _change(changes, "orders.loss_amount").payload["label"] == "Loss amount"
    fraud_loss = _change(changes, "fraud_loss").payload
    assert fraud_loss["measure"] == {"agg": "sum", "field": "orders.loss_amount",
                                     "dataset": None, "filter": None}
    assert fraud_loss["certified"] is True and fraud_loss["synonyms"] == ["loss"]
    for change in changes:
        assert registry.validate(change) == change.payload
    assert dropped == [Dropped(name="orders.blob_col", kind="Field", reason="unsupported type BLOB")]


def test_unmapped_columns_are_dropped_not_proposed(catalog, draft):
    changes, dropped = to_changes(draft, catalog, SourcePayload(name="test"))
    assert all(c.id != "orders.blob_col" for c in changes)
    assert Dropped(name="orders.blob_col", kind="Field", reason="unsupported type BLOB") in dropped


def test_a_dataset_the_draft_omits_is_not_proposed(catalog, draft):
    draft.datasets = [d for d in draft.datasets if d.name == "orders"]
    draft.relationships = []
    draft.metrics = [m for m in draft.metrics if m.name != "dealer_count"]
    changes, dropped = to_changes(draft, catalog, SourcePayload(name="test"))
    assert not any(c.id.startswith("dealers") for c in changes)
    assert [d.name for d in dropped] == ["orders.blob_col"]


def test_bad_relationship_is_dropped(catalog, draft):
    draft.relationships = [
        DraftRelationship(name="to_ghost", from_dataset="orders", to_dataset="ghost",
                          from_columns=["dealer_id"], to_columns=["dealer_id"], confidence=0.5),
        DraftRelationship(name="uneven", from_dataset="orders", to_dataset="dealers",
                          from_columns=["dealer_id", "region"], to_columns=["dealer_id"],
                          confidence=0.5),
        DraftRelationship(name="no_column", from_dataset="orders", to_dataset="dealers",
                          from_columns=["nope"], to_columns=["dealer_id"], confidence=0.5),
    ]
    changes, dropped = to_changes(draft, catalog, SourcePayload(name="test"))
    reasons = {d.name: d.reason for d in dropped}
    assert reasons["to_ghost"] == "unknown dataset ghost"
    assert "differ in length" in reasons["uneven"]
    assert reasons["no_column"] == "unknown column orders.nope"
    assert not any(c.kind == "Relationship" for c in changes)


def test_metric_id_collision_is_dropped(catalog, draft):
    draft.metrics.append(DraftMetric(name="orders", label="Orders", format="count", agg="count",
                                     dataset="orders"))
    changes, dropped = to_changes(draft, catalog, SourcePayload(name="test"))
    assert Dropped(name="orders", kind="MetricBinding", reason="name collides with Dataset") in dropped
    assert [c.kind for c in changes if c.id == "orders"] == ["Dataset"]


def test_metric_on_an_unknown_field_is_dropped(catalog, draft):
    draft.metrics.append(DraftMetric(name="ghost_sum", label="Ghost", format="number", agg="sum",
                                     field="orders.ghost"))
    _, dropped = to_changes(draft, catalog, SourcePayload(name="test"))
    assert Dropped(name="ghost_sum", kind="MetricBinding",
                   reason="unknown field orders.ghost") in dropped


def _ratio(name, numerator, denominator, **kw):
    return DraftRatio(name=name, label=name, format="percent", numerator=numerator,
                      denominator=denominator, **kw)


def test_ratios_synonyms_and_descriptions_become_changes(catalog, draft, registry):
    draft.metrics[0].better = "lower"
    draft.ratios = [_ratio("loss_per_order", "fraud_loss", "order_count", better="lower",
                           synonyms=["average loss"])]
    draft.datasets[0].description = "One row per order."
    draft.datasets[0].field_synonyms = [
        DraftSynonyms(field="orders.sales_channel", synonyms=["channel", " ", "channel"]),
        DraftSynonyms(field="orders.ghost", synonyms=["x"])]
    changes, dropped = to_changes(draft, catalog, SourcePayload(name="test"))
    ratio = _change(changes, "loss_per_order").payload
    assert ratio["ratio"] == {"numerator": "fraud_loss", "denominator": "order_count"}
    assert (ratio["better"], ratio["target"], ratio["synonyms"]) == ("lower", None, ["average loss"])
    assert changes[-1].id == "loss_per_order"  # after the metrics that it uses
    assert _change(changes, "fraud_loss").payload["better"] == "lower"
    assert _change(changes, "orders").payload["description"] == "One row per order."
    assert _change(changes, "orders.sales_channel").payload["synonyms"] == ["channel"]
    assert Dropped(name="orders.ghost", kind="Field", reason="unknown field orders.ghost") in dropped
    for change in changes:
        assert registry.validate(change) == change.payload


def test_wrong_ratios_are_dropped_with_a_reason(catalog, draft):
    draft.metrics.append(DraftMetric(name="ghost_sum", label="Ghost", format="number", agg="sum",
                                     field="orders.ghost"))
    draft.ratios = [_ratio("of_unknown", "nope", "order_count"),
                    _ratio("of_dropped", "ghost_sum", "order_count"),
                    _ratio("one", "order_count", "order_count"),
                    _ratio("own", "own", "order_count"),
                    _ratio("orders", "fraud_loss", "order_count")]
    changes, dropped = to_changes(draft, catalog, SourcePayload(name="test"))
    reasons = {d.name: d.reason for d in dropped}
    assert reasons["of_unknown"] == "its metric nope is not in the draft"
    assert reasons["of_dropped"] == "its metric ghost_sum was dropped"
    assert reasons["one"] == reasons["own"] == "a ratio of a metric with itself"
    assert reasons["orders"] == "name collides with Dataset"
    assert not any(c.payload.get("ratio") for c in changes)


def _joins(*columns):
    """A sales table that joins stores on each of ``columns``, and the draft that says so."""
    tables = [
        TableInfo(schema_name="main", name="sales", row_count=9,
                  columns=[_col(c, "string", 9) for c in columns]),
        TableInfo(schema_name="main", name="stores", row_count=9, primary_key=["store_id"],
                  columns=[_col("store_id", "string", 9)]),
    ]
    draft = DiscoveryDraft(
        datasets=[DraftDataset(name="sales"), DraftDataset(name="stores")],
        relationships=[DraftRelationship(
            name=f"a_{i}", from_dataset="sales", to_dataset="stores", from_columns=[c],
            to_columns=["store_id"], confidence=0.5) for i, c in enumerate(columns)])
    return draft, Catalog(source_id="test", dialect="duckdb", taken_at=datetime(2026, 1, 1),
                          tables=tables)


def _named(changes):
    return {c.payload["from_columns"][0]: (c.id, c.payload["role"])
            for c in changes if c.kind == "Relationship"}


def test_the_engine_takes_the_exact_join_not_the_role_played_one():
    # The model named the ship join first in the alphabet; the engine breaks ties by name.
    draft, catalog = _joins("ship_store_id", "store_id")
    changes, _ = to_changes(draft, catalog, SourcePayload(name="test"))
    assert _named(changes) == {"store_id": ("a_1", None), "ship_store_id": ("a_1_ship", "ship")}
    model = model_from_changes(with_relationship_keys(changes))
    assert [j.relationship.from_columns for j in join_path(model, "sales", "stores")] == [
        ["store_id"]]


def test_a_new_role_played_join_sorts_after_a_live_exact_join():
    draft, catalog = _joins("ship_store_id")
    live = RelationshipPayload(name="z_store", from_dataset="sales", to_dataset="stores",
                               from_columns=["store_id"], to_columns=["store_id"])
    changes, _ = to_changes(draft, catalog, SourcePayload(name="test"), [live])
    assert _named(changes) == {"ship_store_id": ("z_store_ship", "ship")}


def test_roles_only_when_two_joins_meet():
    source = SourcePayload(name="test")
    assert _named(to_changes(*_joins("ship_store_id"), source)[0]) == {
        "ship_store_id": ("a_0", None)}
    assert _named(to_changes(*_joins("ship_store_id", "bill_store_id"), source)[0]) == {
        "ship_store_id": ("a_0", "ship"), "bill_store_id": ("a_1", "bill")}


def test_the_same_join_twice_is_dropped_once():
    changes, dropped = to_changes(*_joins("store_id", "store_id"), SourcePayload(name="test"))
    assert _named(changes) == {"store_id": ("a_0", None)}
    assert Dropped(name="a_1", kind="Relationship", reason="the same join as a_0") in dropped


def test_a_join_name_that_is_no_identifier_does_not_lose_the_join():
    # A 7B model wrote "drivers.depots" for every join of a real run, and each one was dropped.
    draft, catalog = _joins("store_id")
    draft.relationships[0].name = "sales.stores"
    assert _named(to_changes(draft, catalog, SourcePayload(name="test"))[0]) == {
        "store_id": ("sales_stores", None)}


def test_two_joins_with_one_name_both_stay():
    draft, catalog = _joins("ship_store_id", "bill_store_id")
    for r in draft.relationships:
        r.name = "sales_stores"
    named = _named(to_changes(draft, catalog, SourcePayload(name="test"))[0])
    assert named == {"ship_store_id": ("sales_stores", "ship"),
                     "bill_store_id": ("sales_stores_bill_store_id", "bill")}


def test_a_join_from_the_one_side_is_turned_around():
    draft, catalog = _joins("store_id")
    [r] = draft.relationships
    r.from_dataset, r.to_dataset = r.to_dataset, r.from_dataset
    [join] = [c.payload for c in to_changes(draft, catalog, SourcePayload(name="test"))[0]
              if c.kind == "Relationship"]
    assert (join["from_dataset"], join["to_dataset"]) == ("sales", "stores")


# Batches ----------------------------------------------------------------------------


def _many(n, **rows):
    return Catalog(source_id="test", dialect="duckdb", taken_at=datetime(2026, 1, 1), tables=[
        TableInfo(schema_name="main", name=f"t{i:02}", row_count=rows.get(f"t{i:02}", 10),
                  columns=[_col("amount", "decimal", 5)]) for i in range(n)])


def _link(a, b):
    return RelationshipCandidate(name=f"{a}_{b}", from_dataset=a, to_dataset=b,
                                 from_columns=["amount"], to_columns=["amount"],
                                 confidence=0.6, origin="name")


def _reply(*names, metrics=(), ratios=(), relationships=()):
    return DiscoveryDraft(datasets=[DraftDataset(name=n) for n in names], metrics=list(metrics),
                          ratios=list(ratios), relationships=list(relationships)).model_dump()


def _revenue(table):
    return DraftMetric(name="revenue", label="Revenue", format="currency", agg="sum",
                       field=f"{table}.amount")


def _names(schema):
    return schema["properties"]["datasets"]["items"]["properties"]["name"]["enum"]


def test_twenty_tables_make_one_call(fake_llm):
    fake_llm.push(_reply("t00"))
    draft, dropped = draft_catalog(_many(20), [], "small", "t1", 100)
    assert len(fake_llm.prompts) == 1 and dropped == []
    assert [d.name for d in draft.datasets] == ["t00"]


def test_joined_tables_share_a_batch(fake_llm):
    fake_llm.push(_reply("t00"), _reply("t01"))
    draft_catalog(_many(25), [_link("t03", "t24")], "small", "t1", 100)
    seen = [set(_names(s)) for s in fake_llm.schemas]
    assert [len(s) for s in seen] == [20, 5]
    assert any({"t03", "t24"} <= s for s in seen)


def test_a_large_group_is_split_and_its_cut_joins_come_from_the_candidates(fake_llm):
    links = [_link("t00", f"t{i:02}") for i in range(1, 25)]
    fake_llm.push(_reply("t00", "t01"), _reply("t20", "t21"))
    draft, _ = draft_catalog(_many(25), links, "small", "t1", 100)
    assert [len(_names(s)) for s in fake_llm.schemas] == [20, 5]
    # t22 was not chosen, and t00_t01 was in one batch, where the model left it out.
    assert [r.name for r in draft.relationships] == ["t00_t20", "t00_t21"]


def test_equal_names_in_two_batches_are_told_apart(fake_llm):
    def orders(table):
        return DraftMetric(name="orders", label="Orders", format="count", agg="count", dataset=table)

    share = [_ratio("average", "revenue", "orders")]
    fake_llm.push(_reply("t00", metrics=[_revenue("t00"), orders("t00")], ratios=share),
                  _reply("t20", metrics=[_revenue("t20"), orders("t20")], ratios=share))
    draft, _ = draft_catalog(_many(25), [], "small", "t1", 100)
    assert [(m.name, m.label) for m in draft.metrics] == [
        ("revenue", "Revenue"), ("orders", "Orders"),
        ("revenue_t20", "Revenue (t20)"), ("orders_t20", "Orders (t20)")]
    assert [(r.name, r.numerator, r.denominator) for r in draft.ratios] == [
        ("average", "revenue", "orders"), ("average_t20", "revenue_t20", "orders_t20")]


def test_tables_past_the_limit_are_listed(fake_llm):
    fake_llm.push(_reply("t00"))
    _, dropped = draft_catalog(_many(5, t03=99), [_link("t01", "t04")], "small", "t1", 3)
    assert _names(fake_llm.schemas[0]) == ["t01", "t03", "t04"]
    assert dropped == [Dropped(name=n, kind="Dataset",
                               reason="not read: LR_DISCOVERY_MAX_TABLES is 3 tables")
                       for n in ("t00", "t02")]


def test_a_failed_batch_keeps_the_other_batches(fake_llm):
    fake_llm.push("no", "no", "no", _reply("t20"))
    draft, dropped = draft_catalog(_many(25), [], "small", "t1", 100)
    assert [d.name for d in draft.datasets] == ["t20"]
    assert [d.name for d in dropped] == [f"t{i:02}" for i in range(20)]
    assert dropped[0].reason == "the model gave no valid draft for this group of tables"


def test_all_batches_failed_raises(fake_llm):
    fake_llm.push(*["no"] * 6)
    with pytest.raises(InvalidModelOutput):
        draft_catalog(_many(25), [], "small", "t1", 100)


def test_the_prompt_forbids_a_target(fake_llm, catalog, draft):
    fake_llm.push(draft.model_dump())
    draft_model(catalog, [], "small", "t1")
    assert "Never propose a target" in fake_llm.prompts[-1]
