import pytest

from living_reports.discovery.candidates import (
    RelationshipCandidate,
    join_role,
    relationship_candidates,
)
from living_reports.sources.base import TableInfo

from .conftest import _col


def test_declared_keys_come_first(catalog_with_fk):
    found = relationship_candidates(catalog_with_fk)
    assert found == [
        RelationshipCandidate(
            name="orders_dealers",
            from_dataset="orders",
            to_dataset="dealers",
            from_columns=["dealer_id"],
            to_columns=["dealer_id"],
            confidence=1.0,
            origin="declared",
        )
    ]


def test_name_match_on_a_primary_key(catalog):
    found = relationship_candidates(catalog)
    assert len(found) == 1
    c = found[0]
    assert (c.from_dataset, c.to_dataset, c.from_columns, c.to_columns) == (
        "orders", "dealers", ["dealer_id"], ["dealer_id"])
    assert c.origin == "name" and c.confidence == 0.6


def test_name_match_on_a_unique_column(catalog):
    dealers = catalog.table("main.dealers")
    dealers.primary_key = []
    dealers.column("dealer_id").unique = True
    found = relationship_candidates(catalog)
    assert [(c.from_dataset, c.to_dataset, c.origin) for c in found] == [
        ("orders", "dealers", "name")]


def test_name_match_needs_uniqueness(catalog):
    dealers = catalog.table("main.dealers")
    dealers.primary_key = []
    # The estimate equals the row count, but an estimate is no evidence.
    assert dealers.column("dealer_id").distinct_count == dealers.row_count
    assert relationship_candidates(catalog) == []


def test_no_self_match(catalog):
    catalog.tables = [
        TableInfo(schema_name="main", name="t", row_count=3, primary_key=["k"],
                  columns=[_col("k", "string", 3)])
    ]
    assert relationship_candidates(catalog) == []


def test_an_id_column_matches_only_its_own_table_name(catalog):
    catalog.tables.append(
        TableInfo(schema_name="main", name="channels", row_count=4, primary_key=[],
                  columns=[_col("id", "string", 4, unique=True)])
    )
    dealers = catalog.table("main.dealers")
    dealers.primary_key = []
    dealers.columns[0] = _col("id", "string", 7, unique=True)
    found = relationship_candidates(catalog)
    # orders.dealer_id -> dealers.id; nothing goes to channels.id.
    assert [(c.to_dataset, c.from_columns, c.to_columns) for c in found] == [
        ("dealers", ["dealer_id"], ["id"])]


def test_a_wide_catalog_is_fast(catalog):
    import time

    catalog.tables = [
        TableInfo(schema_name="main", name=f"t{j}", row_count=10,
                  columns=[_col(f"c{i}", "string", 5) for i in range(1000)])
        for j in range(40)
    ]
    start = time.perf_counter()
    assert relationship_candidates(catalog) == []
    assert time.perf_counter() - start < 2


def _stores(key="store_id"):
    return TableInfo(schema_name="main", name="stores", row_count=9, primary_key=[key],
                     columns=[_col(key, "string", 9)])


def _sales(*columns):
    return TableInfo(schema_name="main", name="sales", row_count=50,
                     columns=[_col(c, "string", 9) for c in columns])


def test_a_suffix_match_has_a_lower_confidence(catalog):
    catalog.tables = [_sales("ship_store_id", "store_id"), _stores()]
    found = relationship_candidates(catalog)
    assert [(c.name, c.from_columns, c.confidence, c.origin) for c in found] == [
        ("sales_stores", ["store_id"], 0.6, "name"),
        ("sales_stores_ship_store_id", ["ship_store_id"], 0.4, "name")]


def test_a_suffix_matches_a_table_with_an_id_key(catalog):
    catalog.tables = [_sales("ship_store_id"), _stores("id")]
    found = relationship_candidates(catalog)
    assert [(c.from_columns, c.to_columns, c.confidence) for c in found] == [
        (["ship_store_id"], ["id"], 0.4)]


@pytest.mark.parametrize("key, column", [("id", "order_id"), ("name", "customer_name")])
def test_a_one_word_key_is_no_suffix(catalog, key, column):
    catalog.tables = [_sales(column), _stores(key)]
    assert relationship_candidates(catalog) == []


@pytest.mark.parametrize("columns, dataset, keys, role", [
    (["store_id"], "stores", ["store_id"], None),
    (["store_id"], "stores", ["id"], None),
    (["ship_store_id"], "stores", ["store_id"], "ship"),
    (["ship_store_id"], "stores", ["id"], "ship"),
    (["buyer"], "customers", ["customer_id"], "buyer"),
    (["org", "bill_unit_id"], "units", ["org", "unit_id"], "bill"),
])
def test_join_role(columns, dataset, keys, role):
    assert join_role(columns, dataset, keys) == role
