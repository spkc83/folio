"""Cases that an independent review found. Each one changed an answer or a key with no notice,
or hid a change."""
import json
import shutil

import duckdb
import pytest

from folio_graph import NodeChange
from living_reports.context.sync import source_changes, sync
from living_reports.discovery.confirm import confirm_proposals
from living_reports.discovery.draft import (
    DiscoveryDraft,
    DraftDataset,
    DraftMetric,
    DraftRelationship,
)
from living_reports.discovery.merge import merge
from living_reports.discovery.probe import measure_keys
from living_reports.discovery.propose import with_left_out_joins
from living_reports.discovery.candidates import relationship_candidates
from living_reports.discovery.run import discover
from living_reports.reports.changes import confirm_proposal, reject_proposal
from living_reports.semantic.kinds import SourcePayload
from living_reports.semantic.ossie import document_to_changes, parse_document
from living_reports.sources.registry import reset_sources, source_for
from living_reports.store import get_store

from ..discovery_tests.conftest import context, use_source

TABLES = {
    "sales": "SELECT i AS sale_id, 's' || (i % 12) AS store_id, 's' || ((i * 7 + 3) % 12) AS "
             "ship_store_id, (i % 97) * 1.5 AS amount, 1 + i % 4 AS qty FROM range(2000) t(i)",
    "stores": "SELECT 's' || i AS store_id, i % 3 AS region_id FROM range(12) t(i)",
    "regions": "SELECT i AS region_id, 'Region ' || i AS region_name FROM range(3) t(i)",
}


def _join(name, a, x, b, y):
    return DraftRelationship(name=name, from_dataset=a, from_columns=[x], to_dataset=b,
                             to_columns=[y], confidence=0.9)


@pytest.fixture
def path(tmp_path, monkeypatch):
    file = tmp_path / "shop.duckdb"
    with duckdb.connect(str(file)) as conn:
        for name, sql in TABLES.items():
            conn.execute(f"CREATE TABLE {name} AS {sql}")
    use_source(monkeypatch, tmp_path, file)
    return file


@pytest.fixture
def shop(path):
    store = get_store()
    draft = DiscoveryDraft(
        datasets=[DraftDataset(name="sales"), DraftDataset(name="stores"),
                  DraftDataset(name="regions", dimensions=["regions.region_name"])],
        relationships=[_join("sales_stores", "sales", "store_id", "stores", "store_id"),
                       _join("by_ship", "sales", "ship_store_id", "stores", "store_id"),
                       _join("stores_regions", "stores", "region_id", "regions", "region_id")],
        metrics=[DraftMetric(name="units", label="Units", format="count", agg="sum",
                             field="sales.qty")])
    discover("test", context(store), draft=draft)
    assert confirm_proposals(None, "omar", store).failed == []
    return store


def _alter(path, *statements):
    new = path.with_suffix(".next")
    shutil.copy(path, new)
    with duckdb.connect(str(new)) as conn:
        for sql in statements:
            conn.execute(sql)
    new.replace(path)


def test_a_removed_join_says_which_join_takes_its_place(shop, path):
    _alter(path, "ALTER TABLE sales DROP store_id")
    sync("test", context(shop))
    [found] = source_changes(shop)
    assert ("Warning: questions about sales by stores then use the join sales_stores_ship in place "
            "of sales_stores, so their values can change.") in found.detail
    assert "questions about sales by regions then use the join sales_stores_ship, stores_regions" in found.detail


def test_a_new_join_says_which_path_it_replaces(shop, path):
    _alter(path, "ALTER TABLE sales ADD COLUMN region_id BIGINT", "UPDATE sales SET region_id = sale_id % 3")
    draft = DiscoveryDraft(
        datasets=[DraftDataset(name="sales"), DraftDataset(name="regions")],
        relationships=[_join("sales_regions", "sales", "region_id", "regions", "region_id")])
    discover("test", context(shop), draft=draft)
    join = next(p for p in shop.graph.pending() if p.change.id == "sales_regions")
    payload, = shop.row("SELECT payload FROM discovery_probes WHERE proposal_id = ?", (join.id,))
    assert json.loads(payload)["detail"].endswith(
        "Warning: questions about sales by regions then use this join in place of sales_stores, "
        "stores_regions, so their values can change.")


def test_a_table_of_the_same_name_in_another_source_is_another_dataset(shop, path, monkeypatch, tmp_path):
    graph = shop.graph
    # The live dataset of the first source has a name that is not its table name.
    for old in ("units", "sales_stores", "sales_stores_ship"):
        graph.graph.retire(old, "omar")
    sales = graph.slice().node("sales").payload
    for n in graph.slice().nodes("Field"):
        if n.payload["dataset"] == "sales":
            graph.graph.retire(n.id, "omar")
    graph.graph.retire("sales", "omar")
    graph.put("Sale", "Dataset", {**sales, "name": "Sale", "primary_key": ["sale_id"]}, reason="test")
    other = tmp_path / "other.duckdb"
    with duckdb.connect(str(other)) as conn:
        conn.execute("CREATE TABLE sales (ticket VARCHAR PRIMARY KEY, branch VARCHAR)")
        conn.execute("INSERT INTO sales SELECT 't' || i, 'b' || i % 3 FROM range(50) t(i)")
    monkeypatch.setenv("LR_SOURCES", json.dumps({
        "test": {"kind": "duckdb", "path": str(path)}, "other": {"kind": "duckdb", "path": str(other)}}))
    reset_sources()
    draft = DiscoveryDraft(datasets=[DraftDataset(name="sales")])
    discover("other", context(shop), draft=draft)
    assert confirm_proposals(None, "omar", shop).failed == []
    assert graph.slice().node("Sale").payload["primary_key"] == ["sale_id"]
    assert graph.slice().node("sales").payload["source_id"] == "other"


def test_a_replaced_primary_key_stays_a_unique_key():
    live = {"primary_key": ["store_code"], "unique_keys": []}
    out, _ = merge("Dataset", live, {"primary_key": ["id"], "unique_keys": []})
    assert (out["primary_key"], out["unique_keys"]) == (["id"], [["store_code"]])


def test_the_first_look_reports_a_type_that_the_model_has_wrong(shop, path):
    shop.execute("DELETE FROM catalog_memory")  # a model from before the source check
    _alter(path, "ALTER TABLE sales ALTER qty TYPE VARCHAR")
    run = sync("test", context(shop))
    assert run.baseline and [f.title for f in run.found] == ["Type changed: sales.qty"]


def test_a_rejected_finding_can_come_back(shop, path):
    _alter(path, "ALTER TABLE sales DROP amount")
    sync("test", context(shop))
    [found] = source_changes(shop)
    reject_proposal(shop.graph.proposal(found.proposal_id), "omar", "no", shop)
    assert sync("test", context(shop)).rejected_before == 1 and source_changes(shop) == []
    sync("test", context(shop), include_rejected=True)
    assert sync("test", context(shop)).still_open == 1  # a plain check does not hide it again
    [found] = source_changes(shop)
    confirm_proposal(shop.graph.proposal(found.proposal_id), "omar", shop, lambda: context(shop))
    assert shop.graph.slice().node("sales.amount") is None


def test_a_rejected_rename_that_comes_back_stays(shop, path):
    _alter(path, "ALTER TABLE sales RENAME amount TO net")
    sync("test", context(shop))
    [found] = source_changes(shop)
    reject_proposal(shop.graph.proposal(found.proposal_id), "omar", "no", shop)
    sync("test", context(shop), include_rejected=True)
    assert sync("test", context(shop)).withdrawn == 0
    assert [c.title for c in source_changes(shop)] == ["Column renamed? sales: amount → net"]


def test_every_unique_column_is_measured(path):
    source = source_for("test")
    with duckdb.connect(str(path.with_name("keys.duckdb"))) as conn:
        # The estimates of these unique columns are up to a third off.
        for n in (120, 300, 600, 1000, 5000):
            conn.execute(f"CREATE TABLE t{n} AS SELECT i AS a, i * 1000003 AS b, 'k' || i AS c "
                         f"FROM range({n}) t(i)")
    from living_reports.sources import DuckDBSource

    source = DuckDBSource("test", path.with_name("keys.duckdb"))
    catalog = source.introspect()
    assert any(abs(c.distinct_count - t.row_count) > 0.15 * t.row_count
               for t in catalog.tables for c in t.columns)
    assert all(c.unique for t in measure_keys(catalog, source).tables for c in t.columns)
    source.close()


def test_both_directions_of_a_shared_key_are_tried(tmp_path):
    from living_reports.sources import DuckDBSource

    with duckdb.connect(str(tmp_path / "k.duckdb")) as conn:
        conn.execute("CREATE TABLE orders AS SELECT i AS order_id FROM range(1000) t(i)")
        conn.execute("CREATE TABLE shipments AS SELECT i AS order_id FROM range(400) t(i)")
    source = DuckDBSource("test", tmp_path / "k.duckdb")
    draft = DiscoveryDraft(datasets=[DraftDataset(name="orders"), DraftDataset(name="shipments")])
    found = relationship_candidates(measure_keys(source.introspect(), source))
    assert {e[:2] for e in with_left_out_joins(draft, found, [])[1]} == {
        ("orders", "shipments"), ("shipments", "orders")}
    source.close()


@pytest.mark.parametrize("dialect, sql, kept", [
    ("POSTGRES", "SUM(qty) / COUNT(*)", False),
    ("POSTGRES", "SUM(amount) / COUNT(*)", True),
    ("DUCKDB", "SUM(qty) / COUNT(*)", True),
])
def test_a_whole_number_quotient_of_postgres_is_not_a_ratio(path, dialect, sql, kept):
    fields = [{"name": n, "expression": {"nonportable_dialects": [{"dialect": d, "expression": e}]}}
              for n, d, e in (("qty", "DUCKDB", "qty"), ("amount", "DUCKDB", "amount"), ("x", dialect, sql))]
    doc = parse_document(json.dumps({"version": "0.3.0", "name": "m", "datasets": [
        {"name": "sale", "source": "main.sales", "fields": fields}]}))
    changes, dropped = document_to_changes(doc, SourcePayload(name="test"), source_for("test").introspect())
    assert any(isinstance(c, NodeChange) and c.id == "x" for c in changes) is kept
    assert any("whole numbers" in d.reason for d in dropped) is not kept
