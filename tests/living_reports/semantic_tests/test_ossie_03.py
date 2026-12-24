"""Import of Ossie 0.3 documents.

``DOCUMENT`` is written by hand. Its shape is the output of ``convert_auto_ontology_to_ossie``
in apache/ossie-converters, commit ba8c7b8, ``nvidia/src/ossie_nvidia_auto_ontology``: each
expression sits under ``nonportable_dialects`` as ANSI_SQL, the ``data`` of an entry in
``nonportable_extensions`` is a mapping (0.2 has a string), a table name has three parts, no
field has a ``dimension`` key, and a SQL attribute is a field with no datatype.
"""
from datetime import datetime

import pytest
import yaml

from living_reports.discovery.merge import merge
from living_reports.discovery.preview import model_from_changes
from living_reports.engine import Query
from living_reports.engine.compile import compile
from living_reports.semantic.kinds import SourcePayload
from living_reports.semantic.ossie import (
    document_to_changes,
    export_model,
    parse_document,
    unstated,
)
from living_reports.sources.base import Catalog, ColumnInfo, TableInfo

DOCUMENT = """
version: 0.3.0.dev0
name: retail
datasets:
- name: sale
  source: retail.main.sales
  description: A sale line
  fields:
  - name: store_id
    expression:
      nonportable_dialects:
      - {dialect: ANSI_SQL, expression: store_id}
    datatype: Integer
  - name: sale_date
    expression:
      nonportable_dialects:
      - {dialect: ANSI_SQL, expression: sale_date}
    datatype: Date
  - name: net_revenue
    expression:
      nonportable_dialects:
      - {dialect: ANSI_SQL, expression: revenue}
    datatype: Float
  - name: gross_profit
    expression:
      nonportable_dialects:
      - {dialect: ANSI_SQL, expression: gross_profit}
  - name: channel
    expression:
      nonportable_dialects:
      - {dialect: ANSI_SQL, expression: channel}
    datatype: String
  - name: receipt
    expression:
      nonportable_dialects:
      - {dialect: ANSI_SQL, expression: receipt}
    datatype: String
  - name: gross_margin
    expression:
      nonportable_dialects:
      - dialect: ANSI_SQL
        expression: SUM("sale".gross_profit) / SUM("sale".revenue)
    nonportable_extensions:
    - vendor_name: NVIDIA_AUTO_ONTOLOGY
      data:
        entity: sql_attribute
        id: m1
        sql_column_is: [s-gross_profit, s-revenue]
        sql_source: manual
        term_id: T1
    description: Gross profit over revenue
- name: store
  source: retail.main.stores
  primary_key: [store_id]
  fields:
  - name: store_id
    expression:
      nonportable_dialects:
      - {dialect: ANSI_SQL, expression: store_id}
    datatype: Integer
  - name: store_format
    expression:
      nonportable_dialects:
      - {dialect: ANSI_SQL, expression: store_format}
    datatype: String
nonportable_extensions:
- vendor_name: NVIDIA_AUTO_ONTOLOGY
  data:
    model_name: retail
    native_document:
      data_layer: {databases: [{id: db, dialect: duckdb}]}
relationships:
- name: sale_store_id_to_store
  from: sale
  to: store
  from_columns: [store_id]
  to_columns: [store_id]
metrics:
- name: total_profit
  expression:
    nonportable_dialects:
    - {dialect: ANSI_SQL, expression: SUM(sale.gross_profit)}
  nonportable_extensions:
  - vendor_name: NVIDIA_AUTO_ONTOLOGY
    data: {entity: custom_analysis, id: c1}
"""


def _table(name, rows, *columns, schema="main"):
    return TableInfo(schema_name=schema, name=name, row_count=rows, columns=[
        ColumnInfo(name=n, source_type=t.upper(), type=t, distinct_count=d) for n, t, d in columns])


def _catalog(*extra):
    return Catalog(source_id="test", dialect="duckdb", taken_at=datetime(2026, 1, 1), tables=[
        _table("sales", 1000, ("store_id", "integer", 40), ("sale_date", "date", 365),
               ("revenue", "decimal", 900), ("gross_profit", "decimal", 900),
               ("channel", "string", 4), ("receipt", "string", 1000)),
        _table("stores", 40, ("store_id", "integer", 40), ("store_format", "string", 3)),
        *extra])


def _import(doc, catalog=None):
    text = doc if isinstance(doc, str) else yaml.safe_dump(doc)
    changes, dropped = document_to_changes(
        parse_document(text), SourcePayload(name="test"), catalog or _catalog())
    return {c.id: c.payload for c in changes}, {d.name: d.reason for d in dropped}


def _with_field(expression, name="extra", dialect="ANSI_SQL", **keys):
    """The document with one more field on ``sale``."""
    doc = yaml.safe_load(DOCUMENT)
    entries = expression if isinstance(expression, list) else [
        {"dialect": dialect, "expression": expression}]
    doc["datasets"][0]["fields"].append(
        {"name": name, "expression": {"nonportable_dialects": entries}, **keys})
    return doc


def test_a_converted_document_imports_whole():
    got, dropped = _import(DOCUMENT)
    assert dropped == {}
    assert got["sale"]["table"] == "main.sales" and got["sale"]["time_field"] == "sale_date"
    assert got["store"]["table"] == "main.stores"
    assert got["sale.net_revenue"]["column"] == "revenue"
    assert got["sale_store_id_to_store"]["to_columns"] == ["store_id"]
    assert got["total_profit"]["expression"]["fields"] == ["sale.gross_profit"]
    assert got["total_profit"]["certified"] is False


def test_other_versions_are_refused_and_an_export_stays_0_2():
    for version in ("0.1.0", "0.4.0", "1.0"):
        with pytest.raises(ValueError, match=r"0\.2 and 0\.3"):
            parse_document(DOCUMENT.replace("0.3.0.dev0", version))
    changes, _ = document_to_changes(
        parse_document(DOCUMENT), SourcePayload(name="test"), _catalog())
    text = export_model(model_from_changes(changes))
    assert yaml.safe_load(text)["version"] == "0.2.0.dev0" and "nonportable" not in text


def test_the_0_3_keys_mean_nothing_in_a_0_2_document():
    with pytest.raises(ValueError, match="sql or a dialects entry"):
        parse_document(DOCUMENT.replace("0.3.0.dev0", "0.2.0.dev0"))


def test_a_mapping_in_an_extension_is_kept_as_text():
    doc = yaml.safe_load(DOCUMENT)
    # YAML reads a date as an object, also as a key; neither may stop the import.
    doc["metrics"][0]["nonportable_extensions"] = [
        {"vendor_name": "folio", "data": {"label": "Profit", datetime(2026, 1, 1): 1,
                                          "at": datetime(2026, 1, 1)}}]
    got, dropped = _import(doc)
    assert dropped == {} and got["total_profit"]["label"] == "Profit"


def test_an_unknown_or_ambiguous_table_drops_the_dataset():
    doc = yaml.safe_load(DOCUMENT)
    doc["datasets"][0]["source"] = "retail.other.sales"
    got, dropped = _import(doc)
    assert dropped["sale"] == "retail.other.sales is not a table of test"
    assert "sale" not in got and "gross_margin" not in got
    doc["datasets"][0]["source"] = "sales"
    _, dropped = _import(doc, _catalog(_table("sales", 1, ("a", "string", 1), schema="old")))
    assert dropped["sale"] == "sales is not a table of test"


def test_the_first_supported_dialect_is_read():
    entries = [{"dialect": "SNOWFLAKE", "expression": "revenue::NUMBER / 10"},
               {"dialect": "DUCKDB", "expression": "revenue / 1000"},
               {"dialect": "POSTGRES", "expression": "revenue / 5"}]
    got, dropped = _import(_with_field(entries, datatype="Decimal"))
    assert dropped == {}
    assert got["sale.extra"]["expression"] == {"sql": "revenue / 1000", "dialect": "duckdb"}
    got, dropped = _import(_with_field(entries[:1]))
    assert "The dialect snowflake is not supported" in dropped["sale.extra"]
    doc = yaml.safe_load(DOCUMENT)
    doc["metrics"][0]["expression"]["nonportable_dialects"] = [
        {"dialect": "SNOWFLAKE", "expression": "SUM(sale.gross_profit)::NUMBER"},
        {"dialect": "DUCKDB", "expression": "MAX(sale.gross_profit)"}]
    assert _import(doc)[0]["total_profit"]["expression"]["sql"] == "MAX(sale.gross_profit)"


def test_a_plain_field_with_no_datatype_takes_the_catalog_type():
    assert _import(DOCUMENT)[0]["sale.gross_profit"]["type"] == "decimal"


def test_a_ratio_field_becomes_an_uncertified_ratio_of_two_expressions():
    doc = yaml.safe_load(DOCUMENT)
    changes, dropped = document_to_changes(
        parse_document(DOCUMENT), SourcePayload(name="test"), _catalog())
    got = {c.id: c.payload for c in changes}
    margin = got["gross_margin"]
    assert margin["ratio"] == {"numerator": "gross_margin_numerator",
                               "denominator": "gross_margin_denominator"}
    assert margin["definition"] == "Gross profit over revenue"
    # The expression names the column revenue; the metric names the field that reads it.
    assert got["gross_margin_denominator"]["expression"]["fields"] == ["sale.net_revenue"]
    assert not any(got[k]["certified"] for k in (
        "gross_margin", "gross_margin_numerator", "gross_margin_denominator"))
    assert "sale.gross_margin" not in got
    sql = compile(Query(metrics=["gross_margin"]), model_from_changes(changes)).sql
    assert "gross_profit" in sql and "revenue" in sql and "net_revenue" not in sql
    fields = doc["datasets"][0]["fields"]
    fields[-1]["expression"]["nonportable_dialects"][0]["expression"] = (
        "(SUM(gross_profit) / NULLIF(SUM(revenue), 0))")
    assert _import(doc)[0]["gross_margin"]["ratio"] == margin["ratio"]


def test_one_aggregate_field_becomes_one_metric_that_no_extension_can_certify():
    doc = _with_field("COUNT(*)", label="Sale lines", nonportable_extensions=[
        {"vendor_name": "folio", "data": {"certified": True, "measure": {
            "agg": "sum", "field": "sale.gross_profit"}}}])
    got, dropped = _import(doc)
    assert dropped == {}
    assert got["extra"]["label"] == "Sale lines" and got["extra"]["certified"] is False
    assert got["extra"]["measure"] is None and got["extra"]["expression"]["dataset"] == "sale"


@pytest.mark.parametrize("name, taken", [
    ("total_profit", "total_profit"), ("store", "store"), ("sale_store_id_to_store", "sale_store_id_to_store"),
    ("gross_margin", "gross_margin")])
def test_a_field_metric_whose_name_is_taken_is_dropped(name, taken):
    before = _import(DOCUMENT)[0]
    got, dropped = _import(_with_field("MAX(revenue)", name=name))
    assert f"name {taken} collides with" in dropped[f"sale.{name}"]
    assert got == before


def test_a_part_whose_name_is_taken_drops_the_whole_ratio():
    doc = yaml.safe_load(DOCUMENT)
    doc["metrics"][0]["name"] = "gross_margin_denominator"
    got, dropped = _import(doc)
    assert "name gross_margin_denominator collides with" in dropped["sale.gross_margin"]
    assert "gross_margin" not in got and "gross_margin_numerator" not in got
    assert got["gross_margin_denominator"]["expression"]["fields"] == ["sale.gross_profit"]


def test_a_column_that_no_field_reads_is_not_taken_for_a_field_of_that_name():
    doc = _with_field("SUM(net_revenue)")  # net_revenue is a field, the column is revenue
    got, dropped = _import(doc)
    assert "extra" not in got and "is not a field of sale" in dropped["sale.extra"]
    _, dropped = _import(_with_field("SUM(store.store_id)"))
    assert "is not a field of sale" in dropped["sale.extra"]


def test_a_text_column_with_few_values_becomes_a_dimension():
    got, _ = _import(DOCUMENT)
    assert got["sale.channel"]["dimension"] == {"is_time": False}
    assert got["store.store_format"]["dimension"] == {"is_time": False}
    assert got["sale.receipt"]["dimension"] is None
    assert got["sale.store_id"]["dimension"] is None  # a number


@pytest.mark.parametrize("distinct, rows, found", [
    (1, 1000, False), (2, 1000, True), (50, 1000, True), (51, 1000, False),
    (5, 10, False), (4, 10, True), (None, 1000, False), (4, None, False)])
def test_the_bounds_of_few_values(distinct, rows, found):
    catalog = _catalog()
    catalog.tables[0].row_count = rows
    catalog.tables[0].column("channel").distinct_count = distinct
    assert (_import(DOCUMENT, catalog)[0]["sale.channel"]["dimension"] is not None) is found


def test_a_0_2_document_gets_no_inferred_dimension():
    text = DOCUMENT.replace("0.3.0.dev0", "0.2.0.dev0").replace(
        "nonportable_dialects", "dialects").replace("nonportable_extensions", "x_extensions")
    got, _ = _import(text)
    assert got["sale.channel"]["dimension"] is None


def test_unstated_covers_an_inferred_dimension_and_a_field_metric():
    keys = unstated(parse_document(DOCUMENT))
    got, _ = _import(DOCUMENT)
    assert "dimension" in keys["sale.channel"]
    assert "sale.gross_margin" not in keys
    assert keys["gross_margin"] == {"label", "format", "synonyms", "better", "target"}
    assert keys["gross_margin_numerator"] == keys["gross_margin"] | {"definition"}
    live = {**got["gross_margin"], "label": "Margin", "better": "higher", "target": 0.4}
    merged, _ = merge("MetricBinding", live, got["gross_margin"], keys["gross_margin"])
    assert merged == live


def test_a_dropped_field_metric_does_not_change_what_the_winner_states():
    before = unstated(parse_document(DOCUMENT))
    for name in ("total_profit", "store"):
        doc = _with_field("MAX(revenue)", name=name, description="Another thing")
        assert unstated(parse_document(yaml.safe_dump(doc)))[name] == before[name]


@pytest.mark.parametrize("sql", [
    "SUM(read_csv('/etc/passwd'))",
    "SUM(revenue) / SUM(getenv('HOME'))",
    "SUM((SELECT 1))",
    "(SELECT SUM(revenue) FROM main.sales)",
    "SUM(revenue) OVER ()",
    "SUM(other.sale.revenue)",
    "SUM(revenue); DROP TABLE sales",
    "getenv('HOME')",
    "read_text('/etc/passwd')",
    "SUM(" + "(" * 3000 + "revenue" + ")" * 3000 + ")",
])
@pytest.mark.parametrize("as_metric", [False, True])
def test_a_malicious_expression_is_dropped(sql, as_metric):
    before = _import(DOCUMENT)[0]
    doc = _with_field(sql, datatype="String")
    if as_metric:
        field = doc["datasets"][0]["fields"].pop()
        doc["metrics"].append({"name": "extra", "expression": field["expression"]})
    unstated(parse_document(yaml.safe_dump(doc)))
    got, dropped = _import(doc)
    assert got == before
    assert list(dropped) == ["extra" if as_metric else "sale.extra"]


def test_the_document_limits_hold():
    with pytest.raises(ValueError, match="alias"):
        parse_document("version: 0.3.0.dev0\nname: x\na: &a [1]\nb: *a\ndatasets: []\n")
    with pytest.raises(ValueError, match="nested too deeply"):
        parse_document("version: 0.3.0.dev0\nnonportable_extensions: " + "[" * 9000 + "]" * 9000)
    with pytest.raises(ValueError, match="larger than 1 MB"):
        parse_document(DOCUMENT + "#" * 1_000_000)
