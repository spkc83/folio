"""Discovery on a generated warehouse of 25 tables that declares no key.

It holds a role-played join (``sales.ship_store_id``), a join with some missing values
(``sales.promo_id``), and a bad join (``region_id`` has the same name in two tables, but
other values). The stand-in model accepts every candidate, so the checks must do the work.
"""
import json
import re

import duckdb
import pytest

from living_reports.discovery.confirm import confirm_proposals
from living_reports.discovery.run import discover
from living_reports.engine import Query
from living_reports.harness.providers import LLMResponse
from living_reports.metrics.runner import run_query
from living_reports.sources.registry import source_for
from living_reports.store import get_store

from .conftest import context, use_source

TABLES = {
    "stores": "SELECT 'S' || r AS store_id, 'City ' || (r % 9) AS city, r % 6 AS region_id "
              "FROM range(120) x(r)",
    "regions": "SELECT r + 500 AS region_id, 'Region ' || r AS region_name FROM range(6) x(r)",
    "products": "SELECT 'P' || r AS id, 'Brand ' || (r % 5) AS brand FROM range(80) x(r)",
    "promotions": "SELECT 'C' || r AS promo_id, r % 3 AS kind FROM range(8) x(r)",
    "sales": "SELECT r AS sale_no, 'S' || (r % 120) AS store_id, 'S' || ((r + 1) % 120) AS "
             "ship_store_id, 'P' || (r % 80) AS product_id, 'C' || (r % 10) AS promo_id, "
             "(r % 7) * 1.5 AS amount FROM range(2000) x(r)",
    **{f"log_{i:02}": f"SELECT r % 4 AS level_{i} FROM range(20) x(r)" for i in range(20)},
}
CANDIDATE = re.compile(r"^- (\w+)\.(\w+) -> (\w+)\.(\w+) \(", re.M)


def _stand_in(calls, joins=True):
    def generate(prompt, **kwargs):
        schema = kwargs["json_schema"]
        names = schema["properties"]["datasets"]["items"]["properties"]["name"]["enum"]
        calls.append(names)
        has_sales = "sales" in names
        draft = {
            "datasets": [{"name": n} for n in names],
            "relationships": [
                {"name": f"j{i}", "from_dataset": a, "to_dataset": b, "from_columns": [x],
                 "to_columns": [y], "confidence": 0.5}
                for i, (a, x, b, y) in enumerate(CANDIDATE.findall(prompt) if joins else [])],
            "metrics": [
                {"name": "revenue", "label": "Revenue", "format": "currency", "agg": "sum",
                 "field": "sales.amount", "better": "higher"},
                {"name": "sale_count", "label": "Sales", "format": "count", "agg": "count",
                 "dataset": "sales"}] if has_sales else [],
            "ratios": [
                {"name": "average_sale", "label": "Average sale", "format": "currency",
                 "numerator": "revenue", "denominator": "sale_count"}] if has_sales else [],
        }
        return LLMResponse(json.dumps(draft), "fake-small", "openai", 100, 20)
    return generate


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    path = tmp_path / "warehouse.duckdb"
    with duckdb.connect(str(path)) as conn:
        for name, sql in TABLES.items():
            conn.execute(f"CREATE TABLE {name} AS {sql}")
    use_source(monkeypatch, tmp_path, path)
    return get_store()


def test_discovery_on_a_warehouse_without_keys(warehouse, monkeypatch):
    from living_reports.harness import llm

    calls = []
    monkeypatch.setattr(llm, "_generate", _stand_in(calls))
    # The reason for the exact check: the estimate for this key is not the row count.
    stores = source_for("test").introspect().table("main.stores")
    assert stores.column("store_id").distinct_count != stores.row_count

    run = discover("test", context(warehouse))

    assert len(TABLES) == 25 and sorted(len(c) for c in calls) == [5, 20]
    assert sorted(n for c in calls for n in c) == sorted(TABLES)
    joins = {
        (p.change.payload["from_dataset"], p.change.payload["from_columns"][0],
         p.change.payload["to_dataset"]): p
        for p in warehouse.graph.pending() if p.change.kind == "Relationship"}
    assert set(joins) == {("sales", "store_id", "stores"), ("sales", "ship_store_id", "stores"),
                          ("sales", "product_id", "products"), ("sales", "promo_id", "promotions")}
    ship = joins["sales", "ship_store_id", "stores"].change.payload
    exact = joins["sales", "store_id", "stores"].change.payload
    assert ship["role"] == "ship" and exact["role"] is None
    assert ship["name"] == f"{exact['name']}_ship"
    details = dict(warehouse.rows(
        "SELECT proposal_id, json_extract(payload, '$.detail') FROM discovery_probes"))
    assert details[joins["sales", "store_id", "stores"].id] == (
        "stores.store_id is unique over 120 rows; 100% of sales.store_id match")
    assert details[joins["sales", "promo_id", "promotions"].id] == (
        "promotions.promo_id is unique over 8 rows; 80% of sales.promo_id match. "
        "Warning: 2 of 10 values of sales.promo_id are not in promotions.")
    assert [d.reason for d in run.dropped] == [
        "regions.region_id is unique over 6 rows, but only 0% of stores.region_id match "
        "(0 of 6 values)"]

    assert confirm_proposals(None, "omar", warehouse).failed == []
    model = warehouse.graph.model()
    assert model.metric("average_sale").ratio.numerator == "revenue"
    # A question by store city takes the store of the sale, not the store that ships it.
    q = Query(metrics=["revenue"], dimensions=["stores.store_id"],
              order=[["stores.store_id", "asc"]], limit=3)
    direct = source_for("test").run(
        "SELECT store_id, sum(amount) AS v FROM main.sales GROUP BY 1 ORDER BY 1 LIMIT 3")
    assert [(r[0], float(r[1])) for r in run_query(q, "test", warehouse).rows] == [
        (a, float(b)) for a, b in zip(*(c.to_pylist() for c in direct.columns))]


def test_a_join_that_the_model_left_out_is_proposed_when_the_data_proves_it(warehouse, monkeypatch):
    from living_reports.harness import llm

    monkeypatch.setattr(llm, "_generate", _stand_in([], joins=False))
    run = discover("test", context(warehouse))
    joins = {p.change.payload["from_columns"][0]: p for p in warehouse.graph.pending()
             if p.change.kind == "Relationship"}
    # promo_id matches for 80% and region_id for 0%: with no model behind them, neither is proposed.
    assert set(joins) == {"store_id", "ship_store_id", "product_id"}
    assert joins["ship_store_id"].change.payload["role"] == "ship"
    detail, = warehouse.row("SELECT json_extract(payload, '$.detail') FROM discovery_probes "
                            "WHERE proposal_id = ?", (joins["store_id"].id,))
    assert detail == ("stores.store_id is unique over 120 rows; 100% of sales.store_id match. "
                      "The model left out this join; Folio added it.")
    assert run.dropped == []
    assert confirm_proposals(None, "omar", warehouse).failed == []

    again = discover("test", context(warehouse))
    assert again.proposal_ids == [] and again.dropped == []


def test_a_rejected_join_is_not_added_again(warehouse, monkeypatch):
    from living_reports.harness import llm

    monkeypatch.setattr(llm, "_generate", _stand_in([], joins=False))
    discover("test", context(warehouse))
    join = next(p for p in warehouse.graph.pending() if p.change.id == "sales_products")
    warehouse.graph.reject(join.id, "omar", "no")
    confirm_proposals(None, "omar", warehouse)
    run = discover("test", context(warehouse))
    assert run.proposal_ids == [] and run.rejected_before == ["sales_products"]
