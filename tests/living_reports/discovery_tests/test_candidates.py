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


def _ends(found):
    return [(c.from_dataset, *c.from_columns, c.to_dataset, *c.to_columns) for c in found]


def test_camel_case_names_match_by_their_words(catalog):
    catalog.tables = [_sales("ShipStoreID", "store_id"), _stores("StoreID")]
    found = relationship_candidates(catalog)
    assert [(c.from_columns, c.to_columns, c.confidence) for c in found] == [
        (["store_id"], ["StoreID"], 0.6), (["ShipStoreID"], ["StoreID"], 0.4)]


@pytest.mark.parametrize("column, confidence", [
    ("store_id", 0.6), ("StoreID", 0.6), ("ship_store_id", 0.4)])
def test_a_column_that_names_a_table_points_at_its_key(catalog, column, confidence):
    catalog.tables = [_sales(column), _stores("entity_id")]
    found = relationship_candidates(catalog)
    assert _ends(found) == [("sales", column, "stores", "entity_id")]
    assert found[0].confidence == confidence and found[0].origin == "name"


def test_a_column_names_the_longest_table_name(catalog):
    def table(name):
        return TableInfo(schema_name="main", name=name, row_count=9, primary_key=["entity_id"],
                         columns=[_col("entity_id", "string", 9)])

    catalog.tables = [_sales("sales_order_id"), table("order"), table("sales_order")]
    # The two tables share a key, so they are candidates for each other too.
    assert [e for e in _ends(relationship_candidates(catalog)) if e[0] == "sales"] == [
        ("sales", "sales_order_id", "sales_order", "entity_id")]


def test_a_plural_in_ies_or_es_names_its_table(catalog):
    tables = [TableInfo(schema_name="main", name=n, row_count=9, primary_key=["code_id"],
                        columns=[_col("code_id", "string", 9)]) for n in ("categories", "boxes")]
    catalog.tables = [_sales("category_id", "box_id"), *tables]
    assert {e[:3] for e in _ends(relationship_candidates(catalog)) if e[0] == "sales"} == {
        ("sales", "category_id", "categories"), ("sales", "box_id", "boxes")}


def test_technical_words_are_no_candidate(catalog):
    catalog.tables = [_sales("seq_no", "row_number"), _stores("seq_no"), _stores("row_number")]
    catalog.tables[2].name = "rows"
    assert relationship_candidates(catalog) == []


def test_columns_that_cannot_be_compared_are_no_candidate(catalog):
    catalog.tables = [_sales("store_id"), _stores()]
    catalog.tables[0].columns[0].type = "integer"
    assert relationship_candidates(catalog) == []


def test_a_column_of_a_declared_key_gets_no_name_match(catalog):
    from living_reports.sources.base import ForeignKey

    units = TableInfo(schema_name="main", name="units", row_count=9, primary_key=["org_id", "unit"],
                      columns=[_col("org_id", "string", 3), _col("unit", "string", 3)])
    orgs = _stores("org_id").model_copy(update={"name": "orgs"})
    sales = _sales("org_id", "unit")
    sales.foreign_keys = [ForeignKey(columns=["org_id", "unit"], to_table="main.units",
                                     to_columns=["org_id", "unit"])]
    catalog.tables = [sales, units, orgs]
    assert _ends(relationship_candidates(catalog)) == [
        ("sales", "org_id", "unit", "units", "org_id", "unit"),
        ("units", "org_id", "orgs", "org_id")]


def test_each_candidate_has_a_name_of_its_own(catalog):
    stores = _stores("store_id")
    stores.columns.append(_col("old_store_id", "string", 9, unique=True))
    catalog.tables = [_sales("store_id", "old_store_id", "ship_store_id"), stores]
    names = [c.name for c in relationship_candidates(catalog)]
    assert len(names) > 3 and len(names) == len(set(names))


@pytest.mark.parametrize("column, dataset, key, role", [
    ("vendor_id", "vendor", "entity_id", None),
    ("ship_vendor_id", "vendor", "entity_id", "ship"),
    ("ShipStoreID", "Stores", "StoreID", "ship"),
])
def test_join_role_reads_words_and_table_names(column, dataset, key, role):
    assert join_role([column], dataset, [key]) == role
