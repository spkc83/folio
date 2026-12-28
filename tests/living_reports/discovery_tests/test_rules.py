"""The draft that code makes: which column gives which metric, and what gives none."""
from datetime import datetime

import pytest

from living_reports.discovery.candidates import RelationshipCandidate
from living_reports.discovery.propose import to_changes
from living_reports.discovery.rules import rule_draft
from living_reports.discovery.words import load_words
from living_reports.semantic.kinds import SourcePayload
from living_reports.sources.base import Catalog, ColumnInfo, TableInfo


def col(name, type_="decimal", **kw):
    kw.setdefault("source_type", type_.upper())
    return ColumnInfo(name=name, type=type_, **kw)


def table(name, *columns, **kw):
    return TableInfo(schema_name="main", name=name, columns=list(columns), row_count=1000, **kw)


def join(many, column, one, key=None):
    return RelationshipCandidate(name=f"{many}_{one}", from_dataset=many, to_dataset=one,
                                 from_columns=[column], to_columns=[key or column],
                                 confidence=0.6, origin="name")


def draft(*tables, joins=(), answers=None):
    catalog = Catalog(source_id="src", dialect="duckdb", taken_at=datetime(2026, 1, 1),
                      tables=list(tables))
    made, unknown = rule_draft(catalog, list(joins), load_words(answers))
    changes, dropped = to_changes(made, catalog, SourcePayload(name="src"))
    assert dropped == [], "each item of the draft reaches the graph"
    assert sum(c.kind == "MetricBinding" for c in changes) == len(made.metrics)
    return made, {u.word: u.columns for u in unknown}


def metrics(*tables, **kw):
    return {(m.agg, m.field or m.dataset): m for m in draft(*tables, **kw)[0].metrics}


def test_a_flag_gives_a_rate_and_a_count():
    found = metrics(table("sales", col("is_returned", "integer", flag=True)))
    rate, count = found["avg", "sales.is_returned"], found["sum", "sales.is_returned"]
    assert (rate.name, rate.label, rate.format) == ("returned_rate", "Returned rate", "percent")
    assert (count.name, count.label, count.format) == ("returned_count", "Returned count", "count")


@pytest.mark.parametrize("column, label", [
    ("returned_flag", "Returned"), ("FraudFlag", "Fraud"), ("is_deleted_flag", "Deleted"),
    ("fraud_ind", "Fraud"), ("paid_yn", "Paid"), ("no_show", "No show"),
    ("flag", None), ("row_flag", None), ("is_flag", None), ("row_version", None)])
def test_the_word_flag_at_the_end_is_not_the_meaning_of_a_flag(column, label):
    found = metrics(table("sales", col(column, "integer", flag=True)))
    assert [m.label for m in found.values()] == (
        [f"{label} rate", f"{label} count"] if label else [])


def test_a_join_on_a_name_with_a_preposition_counts_the_other_table():
    found = metrics(table("bills", col("bill_to", "integer")), table("addresses", col("id", "integer")),
                    joins=[join("bills", "bill_to", "addresses", "id")])
    assert found["count_distinct", "bills.bill_to"].label == "Number of addresses (bill to)"
    assert metrics(table("bills", col("bill_to", "integer"))) == {}


def test_a_boolean_is_counted_with_a_filter():
    (m,) = draft(table("sales", col("is_returned", "boolean", flag=False)))[0].metrics
    assert (m.agg, m.dataset, m.field) == ("count", "sales", None)
    assert (m.filter.member, m.filter.op, m.filter.values) == ("sales.is_returned", "eq", [True])


@pytest.mark.parametrize("column, agg, fmt, label", [
    (col("discount"), "sum", "currency", "Total discount"),
    (col("units", "integer"), "sum", "count", "Total units"),
    (col("weight_kg"), "sum", "number", "Total weight kg"),
    (col("total_amt"), "sum", "currency", "Total amount"),
    (col("payment_days", "integer"), "avg", "number", "Average payment days"),
    (col("UnitPrice"), "avg", "currency", "Average unit price"),
    (col("avg_price"), "avg", "currency", "Average price"),
    (col("absence_rate", min="0.0", max="0.4"), "avg", "percent", "Average absence rate"),
    (col("tax_rate", min="0.0", max="21.0"), "avg", "number", "Average tax rate"),
    (col("tax_rate"), "avg", "number", "Average tax rate"),
    (col("credit_score", "integer"), "avg", "number", "Average credit score"),
    # A declared money type decides for a name that nobody knows.
    (col("xyz", source_type="MONEY"), "sum", "currency", "Total xyz"),
    (col("Rate", source_type="money"), "avg", "currency", "Average rate"),
    # Values of at most 1 in a discount are a share of the price.
    (col("discount", min="0", max="0.25"), "avg", "percent", "Average discount"),
    # The comment of the database is stronger than the name.
    (col("xyz", comment="Amount charged to the customer"), "sum", "currency", "Total xyz"),
    (col("order_qty", "integer", comment="Quantity ordered per product."), "sum", "count",
     "Total order quantity"),
])
def test_a_numeric_column(column, agg, fmt, label):
    (m,) = draft(table("t", column))[0].metrics
    assert (m.agg, m.format, m.label) == (agg, fmt, label)


@pytest.mark.parametrize("column", [
    col("order_id", "integer"), col("seq_no", "integer"), col("hired_year", "integer"),
    col("status", "integer"), col("latitude"), col("nr", "integer", unique=True),
])
def test_a_key_a_technical_column_and_a_year_have_no_metric_and_no_question(column):
    made, unknown = draft(table("t", column))
    assert made.metrics == [] and unknown == {}


def test_a_key_or_a_join_column_is_never_summed():
    # The names say "amount" and "quantity", but the columns are a key and a join.
    made, _ = draft(
        table("a", col("amount", "integer"), primary_key=["amount"]),
        table("b", col("quantity", "integer")),
        joins=[join("b", "quantity", "a", "amount")])
    assert [(m.agg, m.field) for m in made.metrics] == [("count_distinct", "b.quantity")]


def test_a_measure_that_happens_to_be_unique_keeps_its_metric():
    assert ("sum", "t.revenue") in metrics(table("t", col("revenue", unique=True)))


def test_an_unknown_word_gives_no_metric_and_the_most_used_word_is_first():
    made, unknown = draft(
        table("a", col("gross_teu"), col("teu"), col("abc")), table("b", col("teu_paid")))
    assert made.metrics == []
    assert unknown == {"teu": ["a.gross_teu", "a.teu", "b.teu_paid"], "abc": ["a.abc"]}
    assert list(unknown) == ["teu", "abc"]


def test_the_answer_of_the_owner_gives_the_metric():
    made, unknown = draft(table("a", col("gross_teu")), answers={"teu": "quantity"})
    assert [(m.agg, m.label) for m in made.metrics] == [("sum", "Total gross teu")]
    assert unknown == {}


def test_the_answer_wins_over_the_comment_and_the_type_but_not_over_a_key():
    made, _ = draft(
        table("a", col("teu", source_type="MONEY", comment="Price of the box")),
        table("b", col("teu", "integer"), primary_key=["teu"]), answers={"teu": "quantity"})
    assert [(m.agg, m.field, m.format) for m in made.metrics] == [("sum", "a.teu", "number")]


@pytest.mark.parametrize("column, agg", [
    # One row for each store and day: what a day earns or costs adds up over the days.
    (col("revenue"), "sum"), (col("sales_amount"), "sum"), (col("NetSales"), "sum"),
    (col("delivery_costs"), "sum"), (col("total_expense"), "sum"),
    # A level is the same money again on the next day.
    (col("salary"), "avg"), (col("balance"), "avg"), (col("stock", "integer"), "avg"),
    (col("amount"), "avg"), (col("inventory_cost"), "avg"), (col("revenue_ytd"), "avg"),
    (col("cumulative_sales"), "avg"), (col("annual_revenue"), "avg"),
    (col("standard_cost"), "avg"), (col("unit_cost"), "avg"), (col("salary_cost"), "avg"),
    (col("sales", comment="Running total of the sales since January"), "avg"),
])
def test_only_money_that_adds_up_over_days_gets_a_sum_in_a_snapshot_table(column, agg):
    found = metrics(table("store_days", col("store_id", "integer"), col("day", "date"), column,
                          snapshot=["store_id", "day"]))
    assert [a for a, field in found if field == f"store_days.{column.name}"] == [agg]


def test_a_snapshot_table_has_averages_and_no_sum_of_money():
    months = table(
        "staff_months", col("staff_id", "integer"), col("month", "date"), col("salary"),
        col("units", "integer"), col("is_leaver", "integer", flag=True),
        col("load_date", "date", null_rate=0.0), snapshot=["staff_id", "month"])
    made, _ = draft(months)
    found = {(m.agg, m.field or m.dataset): m for m in made.metrics}
    assert set(found) == {
        ("count", "staff_months"), ("avg", "staff_months.salary"), ("avg", "staff_months.units"),
        ("avg", "staff_months.is_leaver"), ("sum", "staff_months.is_leaver")}
    rows = found["count", "staff_months"]
    assert rows.label == "Number of staff month records"
    assert rows.definition == "Number of rows of staff months: one for each staff id and month."
    assert made.datasets[0].time_field == "staff_months.month"


def test_the_many_side_of_a_join_counts_its_members():
    found = metrics(
        table("sales", col("store_id", "string"), col("return_store_id", "string"),
              col("packer", "string"), col("sent_by", "string")),
        table("stores", col("store_id", "string"), primary_key=["store_id"]),
        joins=[join("sales", "store_id", "stores"),
               join("sales", "return_store_id", "stores", "store_id"),
               join("sales", "packer", "stores", "store_id"),
               join("sales", "sent_by", "stores", "store_id")])
    assert [found["count_distinct", f"sales.{c}"].label
            for c in ("store_id", "return_store_id", "packer", "sent_by")] == [
        "Number of stores", "Number of return stores", "Number of packers",
        "Number of stores (sent by)"]


def test_a_one_to_one_join_has_no_many_side():
    assert metrics(table("a", col("id", "integer", unique=True)),
                   table("b", col("id", "integer", unique=True)),
                   joins=[join("a", "id", "b")]) == {}


def test_a_table_with_a_date_gets_a_row_count_but_not_for_an_edit_stamp():
    found = metrics(table("sales", col("sold_on", "date")), table("stores", col("city", "string")),
                    table("notes", col("modified_at", "datetime")))
    assert {k: m.label for k, m in found.items()} == {("count", "sales"): "Number of sales"}


@pytest.mark.parametrize("columns, time", [
    ([("created_at", 0.0), ("sold_on", 0.2)], "sold_on"),
    ([("sold_on", 0.2), ("shipped_on", 0.4)], "sold_on"),
    ([("modified_at", 0.0), ("created_at", 0.1)], "created_at"),
    ([("modified_at", 0.0)], "modified_at"),
    ([], None),
])
def test_the_time_field(columns, time):
    made, _ = draft(table("t", col("x", "string"),
                          *(col(n, "datetime", null_rate=r) for n, r in columns)))
    assert made.datasets[0].time_field == (time and f"t.{time}")


def test_dimensions():
    made, _ = draft(table(
        "t", col("region", "string", distinct_count=4), col("name", "string", distinct_count=900),
        col("constant", "string", distinct_count=1), col("not_measured", "string"),
        col("hired_year", "integer", distinct_count=25), col("status", "integer", distinct_count=5),
        col("t_key", "string", distinct_count=9), primary_key=["t_key"]))
    assert made.datasets[0].dimensions == ["t.region", "t.hired_year", "t.status"]


def test_two_tables_with_the_same_column_keep_both_metrics():
    made, _ = draft(table("sales", col("discount")), table("returns", col("discount")))
    assert {m.name: m.label for m in made.metrics} == {
        "total_discount_sales": "Total discount (sales)",
        "total_discount_returns": "Total discount (returns)"}


def test_a_camel_case_table_is_named_in_words():
    made, _ = draft(table("OrderLine", col("Discount")), table("Refund", col("Discount")))
    assert [(m.name, m.label) for m in made.metrics] == [
        ("total_discount_order_line", "Total discount (order line)"),
        ("total_discount_refund", "Total discount (refund)")]


def test_names_differ_from_tables_joins_and_each_other():
    made, _ = draft(
        table("total_cost", col("cost")),
        table("shipments", col("shipment_id", "integer"), col("sent_on", "date")),
        table("invoices", col("shipment_id", "integer")),
        table("t", col("Cost"), col("COST_"), col("a" * 80, source_type="money"),
              col("a" * 81, source_type="money")),
        joins=[join("invoices", "shipment_id", "shipments")])
    names = [m.name for m in made.metrics]
    assert len(names) == len(set(names)) == 7 and "total_cost" not in names
    assert all(len(n) <= 64 for n in names)
    labels = {m.name: m.label for m in made.metrics}
    assert labels["number_of_shipments"] == "Number of shipments"
    assert labels["number_of_shipments_invoices"] == "Number of shipments (invoices)"


def test_every_table_and_every_join_is_in_the_draft():
    made, _ = draft(*(table(f"t{i}", col("id", "integer")) for i in range(30)))
    assert len(made.datasets) == 30 and made.ratios == []


def test_the_same_catalog_gives_the_same_draft(catalog):
    words = load_words()
    assert rule_draft(catalog, [], words) == rule_draft(catalog, [], words)
