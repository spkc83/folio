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
    part_problem,
    to_changes,
    with_relationship_keys,
    within_limit,
)
from living_reports.engine.paths import join_path
from living_reports.engine.expressions import parse_expression
from living_reports.semantic.kinds import MetricBindingPayload, RelationshipPayload, SourcePayload
from living_reports.sources.base import Catalog, TableInfo

from .conftest import _col


@pytest.fixture
def registry():
    from folio_graph import SQLiteBackend
    from living_reports.semantic.graph import FolioGraph

    return FolioGraph(SQLiteBackend()).graph.registry


def _change(changes, node_id):
    return next(c for c in changes if c.id == node_id)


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


def test_a_ratio_with_an_average_is_dropped(catalog, draft):
    # "Average order value per shipment" of a real run divided an average by a count.
    draft.metrics.append(DraftMetric(name="lowest_loss", label="Lowest loss", format="currency",
                                     agg="min", field="orders.loss_amount"))
    draft.ratios = [_ratio("rate_per_order", "fraud_rate", "order_count"),
                    _ratio("orders_per_low", "order_count", "lowest_loss"),
                    _ratio("loss_per_dealer", "fraud_loss", "dealer_count")]
    changes, dropped = to_changes(draft, catalog, SourcePayload(name="test"))
    assert [c.id for c in changes if c.payload.get("ratio")] == ["loss_per_dealer"]
    assert Dropped(name="rate_per_order", kind="MetricBinding", reason=(
        "its metric fraud_rate is an average; both parts of a ratio must be a sum or a count")) in dropped
    assert Dropped(name="orders_per_low", kind="MetricBinding", reason=(
        "its metric lowest_loss is a minimum; both parts of a ratio must be a sum or a count")) in dropped


@pytest.mark.parametrize("sql, kind", [
    ("SUM(orders.loss_amount)", None),
    ("COUNT(DISTINCT orders.dealer_id)", None),
    ("SUM(orders.loss_amount) FILTER (WHERE orders.is_fraud = 1)", None),
    ("AVG(orders.loss_amount)", "an average"),
    ("MAX(orders.loss_amount) FILTER (WHERE orders.is_fraud = 1)", "a maximum"),
    ("MEDIAN(orders.loss_amount)", "another formula"),
])
def test_an_expression_is_a_part_of_a_ratio_when_it_is_a_sum_or_a_count(catalog, draft, sql, kind):
    changes, _ = to_changes(draft, catalog, SourcePayload(name="test"))
    part = MetricBindingPayload(name="x", label="X", format="number",
                                expression=parse_expression(
                                    sql, "orders", model_from_changes(changes)))
    problem = part_problem("x", part)
    assert problem is None if kind is None else problem.startswith(f"its metric x is {kind};")


def test_a_ratio_is_no_part_of_a_ratio():
    part = MetricBindingPayload(name="x", label="X", format="number",
                                ratio={"numerator": "a", "denominator": "b"})
    assert part_problem("x", part).startswith("its metric x is a ratio;")


def test_the_limit_keeps_joined_tables_then_larger_ones():
    tables = [TableInfo(schema_name="main", name=f"t{i}", row_count=99 if i == 3 else 10,
                        columns=[_col("amount", "decimal", 5)]) for i in range(5)]
    link = RelationshipCandidate(name="l", from_dataset="t1", to_dataset="t4",
                                 from_columns=["amount"], to_columns=["amount"], confidence=0.6,
                                 origin="name")
    kept, dropped = within_limit(tables, [link], 3)
    assert [t.name for t in kept] == ["t1", "t4", "t3"]
    assert dropped == [Dropped(name=n, kind="Dataset",
                               reason="not read: LR_DISCOVERY_MAX_TABLES is 3 tables")
                       for n in ("t0", "t2")]
    assert within_limit(tables, [], 5)[1] == []
