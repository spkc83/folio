"""Discovery on a generated warehouse of 26 tables that declares no key.

It holds a role-played join (``sales.ship_store_id``), two joins with some
missing values (``returns.store_id``, ``sales.promo_id``), and a bad join (``region_id`` has the same name in two tables, but
other values). There is no model, so code makes the whole draft.
"""
import duckdb
import pytest

from living_reports.discovery.answers import answer
from living_reports.discovery.confirm import confirm_proposals
from living_reports.discovery.run import discover
from living_reports.engine import Query
from living_reports.metrics.runner import run_query
from living_reports.sources.registry import source_for
from living_reports.store import get_store

from .conftest import context, use_source

TABLES = {
    "returns": "SELECT r AS return_no, 'S' || (r % 150) AS store_id FROM range(900) x(r)",
    "stores": "SELECT 'S' || r AS store_id, 'City ' || (r % 9) AS city, r % 6 AS region_id "
              "FROM range(120) x(r)",
    "regions": "SELECT r + 500 AS region_id, 'Region ' || r AS region_name FROM range(6) x(r)",
    "products": "SELECT 'P' || r AS id, 'Brand ' || (r % 5) AS brand FROM range(80) x(r)",
    "promotions": "SELECT 'C' || r AS promo_id, r % 3 AS kind FROM range(8) x(r)",
    "sales": "SELECT r AS sale_no, 'S' || (r % 120) AS store_id, 'S' || ((r + 1) % 120) AS "
             "ship_store_id, 'P' || (r % 80) AS product_id, 'C' || (r % 10) AS promo_id, "
             "(r % 7) * 1.5 AS amount, 2 + r % 9 AS teu FROM range(2000) x(r)",
    **{f"log_{i:02}": f"SELECT r % 4 AS level_{i} FROM range(20) x(r)" for i in range(20)},
}

@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    path = tmp_path / "warehouse.duckdb"
    with duckdb.connect(str(path)) as conn:
        for name, sql in TABLES.items():
            conn.execute(f"CREATE TABLE {name} AS {sql}")
    use_source(monkeypatch, tmp_path, path)
    return get_store()


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    from living_reports.harness import llm

    def absent(prompt, **kwargs):
        raise llm.ModelUnavailable("no model")

    monkeypatch.setattr(llm, "_generate", absent)


def _joins(store):
    return {
        (p.change.payload["from_dataset"], p.change.payload["from_columns"][0],
         p.change.payload["to_dataset"]): p
        for p in store.graph.pending() if p.change.kind == "Relationship"}


def test_discovery_on_a_warehouse_without_keys_or_a_model(warehouse):
    # The reason for the exact check: the estimate for this key is not the row count.
    stores = source_for("test").introspect().table("main.stores")
    assert stores.column("store_id").distinct_count != stores.row_count

    run = discover("test", context(warehouse))

    assert run.note == "Names were not improved: the model did not answer"
    assert {p.change.id for p in warehouse.graph.pending() if p.change.kind == "Dataset"} == set(TABLES)
    joins = _joins(warehouse)
    # region_id has the same name in two tables, but 0% of its values match. promo_id and
    # store_id both match for 80%: only store_id names its table, so only it gets a warning.
    assert set(joins) == {("sales", "store_id", "stores"), ("sales", "ship_store_id", "stores"),
                          ("sales", "product_id", "products"), ("returns", "store_id", "stores")}
    ship = joins["sales", "ship_store_id", "stores"].change.payload
    exact = joins["sales", "store_id", "stores"].change.payload
    assert ship["role"] == "ship" and exact["role"] is None
    assert ship["name"] == f"{exact['name']}_ship"
    details = dict(warehouse.rows(
        "SELECT proposal_id, json_extract(payload, '$.detail') FROM discovery_probes"))
    assert details[joins["sales", "store_id", "stores"].id] == (
        "stores.store_id is unique over 120 rows; 100% of sales.store_id match")
    assert details[joins["returns", "store_id", "stores"].id] == (
        "stores.store_id is unique over 120 rows; 80% of returns.store_id match. "
        "Warning: 30 of 150 values of returns.store_id are not in stores.")

    assert confirm_proposals(None, "omar", warehouse).failed == []
    model = warehouse.graph.model()
    amount = next(m.id for m in model.metrics
                  if m.measure and m.measure.agg == "sum" and m.measure.field == "sales.amount")
    # A question by store city takes the store of the sale, not the store that ships it.
    q = Query(metrics=[amount], dimensions=["stores.store_id"],
              order=[["stores.store_id", "asc"]], limit=3)
    direct = source_for("test").run(
        "SELECT store_id, sum(amount) AS v FROM main.sales GROUP BY 1 ORDER BY 1 LIMIT 3")
    assert [(r[0], float(r[1])) for r in run_query(q, "test", warehouse).rows] == [
        (a, float(b)) for a, b in zip(*(c.to_pylist() for c in direct.columns))]

    again = discover("test", context(warehouse))
    assert again.proposal_ids == [] and again.dropped == run.dropped


def test_a_rejected_join_is_not_added_again(warehouse):
    discover("test", context(warehouse))
    join = _joins(warehouse)["sales", "product_id", "products"]
    warehouse.graph.reject(join.id, "omar", "no")
    confirm_proposals(None, "omar", warehouse)
    run = discover("test", context(warehouse))
    assert run.proposal_ids == [] and run.rejected_before == [join.change.id]


def test_an_answer_about_a_word_gives_its_metric_in_the_next_run(warehouse):
    def sums():
        return {p.change.payload["measure"]["field"] for p in warehouse.graph.pending()
                if p.change.kind == "MetricBinding" and p.change.payload["measure"]["agg"] == "sum"}

    run = discover("test", context(warehouse))
    assert [(w.word, w.columns) for w in run.unknown_words if w.word == "teu"] == [("teu", ["sales.teu"])]
    assert "sales.teu" not in sums()
    answer(warehouse, "teu", "quantity", "omar")
    run = discover("test", context(warehouse))
    assert "teu" not in {w.word for w in run.unknown_words} and "sales.teu" in sums()
