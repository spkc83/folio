import duckdb
import pytest

from folio_graph import NodeChange
from living_reports.discovery.draft import DiscoveryDraft, DraftDataset, DraftMetric, DraftRatio
from living_reports.discovery.preview import model_from_changes
from living_reports.discovery.probe import (
    _key_sql,
    _match_sql,
    measure_keys,
    probe_changes,
    probe_metric,
    probe_relationship,
)
from living_reports.discovery.propose import to_changes, with_relationship_keys
from living_reports.engine.check import parse_select
from living_reports.semantic.kinds import FilterSpec, RelationshipPayload, SourcePayload
from living_reports.sources import DuckDBSource, SourceTimeout, TableInfo

REL = RelationshipPayload(name="orders_dealer", from_dataset="orders", to_dataset="dealers",
                          from_columns=["dealer_id"], to_columns=["dealer_id"])


def _model(draft, src):
    changes, _ = to_changes(draft, src.introspect(), SourcePayload(name="test"))
    changes = with_relationship_keys(changes)
    return changes, model_from_changes(changes)


def test_unique_one_side_passes(draft, source):
    _, m = _model(draft, source)
    p = probe_relationship(REL, m, source)
    assert p.status == "pass" and p.kind == "uniqueness" and p.target == "orders_dealer"
    assert p.detail == "dealers.dealer_id is unique over 7 rows; 100% of orders.dealer_id match"
    assert "COUNT(DISTINCT" in p.sql


def test_duplicate_one_side_fails_the_probe(draft, dup_source):
    _, m = _model(draft, dup_source)
    p = probe_relationship(REL, m, dup_source)
    assert p.status == "fail"
    assert p.detail == "dealers.dealer_id has 1 duplicate keys"


def test_metric_probe_runs_once_with_a_limit(draft, source, monkeypatch):
    _, m = _model(draft, source)
    seen = []
    real = source.run

    def spy(sql, params=(), **kw):
        seen.append(kw)
        return real(sql, params, **kw)

    monkeypatch.setattr(source, "run", spy)
    p = probe_metric("order_count", m, source)
    assert (p.status, p.value, p.detail) == ("pass", "3,000", "Orders: 3,000")
    assert seen == [{"limit": 1, "timeout_s": 20}]
    assert p.sql.startswith("SELECT")


def test_metric_probe_values(draft, source):
    _, m = _model(draft, source)
    assert probe_metric("fraud_loss", m, source).value == "$7.5K"
    assert probe_metric("dealer_count", m, source).value == "7"


def test_metric_probe_fails_on_compile(draft, source):
    _, m = _model(draft, source)
    p = probe_metric("ghost", m, source)
    assert p.status == "fail" and p.sql == ""
    assert "The model has no entry for" in p.detail


def test_metric_probe_fails_on_a_source_error(draft, source):
    draft.metrics.append(DraftMetric(name="channel_sum", label="Channel sum", format="number",
                                     agg="sum", field="orders.sales_channel"))
    _, m = _model(draft, source)
    p = probe_metric("channel_sum", m, source)
    assert p.status == "fail" and p.sql


def _region_metric():
    return DraftMetric(name="loss_by_region_only", label="East loss", format="currency",
                       agg="sum", field="orders.loss_amount",
                       filter=FilterSpec(member="dealers.region", op="eq", values=["East"]))


def test_probe_changes_on_good_data_joins(draft, source):
    draft.metrics.append(_region_metric())
    changes, m = _model(draft, source)
    probes = probe_changes(changes, m, source)
    assert probes["orders_dealer"].status == "pass"
    assert probes["loss_by_region_only"].status == "pass"
    assert set(probes) == {"orders_dealer", "fraud_loss", "fraud_rate", "order_count",
                           "dealer_count", "loss_by_region_only"}


def test_probe_changes_drops_metrics_behind_a_failed_relationship(draft, dup_source):
    draft.metrics.append(_region_metric())
    changes, m = _model(draft, dup_source)
    probes = probe_changes(changes, m, dup_source)
    assert probes["orders_dealer"].status == "fail"
    assert probes["dealer_count"].status == "pass"
    assert probes["loss_by_region_only"].status == "fail"
    assert "No join path" in probes["loss_by_region_only"].detail, probes["loss_by_region_only"].detail
    assert not any(isinstance(c, NodeChange) and c.kind == "Field" and c.id in probes
                   for c in changes)


def _two_tables(tmp_path, facts, dims):
    """``fact(a, b)`` and ``dim(a, b)`` with the given rows, joined on both columns."""
    path = tmp_path / "pair.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute(f"CREATE TABLE fact AS SELECT * FROM ({facts}) t(a, b)")
        conn.execute(f"CREATE TABLE dim AS SELECT * FROM ({dims}) t(a, b)")
    src = DuckDBSource("test", path)
    draft = DiscoveryDraft(datasets=[DraftDataset(name="fact"), DraftDataset(name="dim")])
    return src, _model(draft, src)[1]


def _join(*columns):
    return RelationshipPayload(name="fact_dim", from_dataset="fact", to_dataset="dim",
                               from_columns=list(columns), to_columns=list(columns))


@pytest.mark.parametrize("known, status, text", [
    (100, "pass", "dim.a is unique over 100 rows; 100% of fact.a match"),
    (95, "pass", "dim.a is unique over 95 rows; 95% of fact.a match"),
    (94, "pass", "dim.a is unique over 94 rows; 94% of fact.a match. "
                 "Warning: 6 of 100 values of fact.a are not in dim."),
    (50, "pass", "dim.a is unique over 50 rows; 50% of fact.a match. "
                 "Warning: 50 of 100 values of fact.a are not in dim."),
    (49, "fail", "dim.a is unique over 49 rows, but only 49% of fact.a match (49 of 100 values)"),
])
def test_the_share_of_matched_values_decides(tmp_path, known, status, text):
    # Each fact key is on 3 rows, and NULL keys do not count.
    src, m = _two_tables(
        tmp_path,
        "SELECT r % 100, 1 FROM range(300) x(r) UNION ALL SELECT NULL, 1 FROM range(500)",
        f"SELECT r, 1 FROM range({known}) x(r)")
    p = probe_relationship(_join("a"), m, src)
    assert (p.status, p.detail) == (status, text)


def test_an_empty_many_side_passes(tmp_path):
    src, m = _two_tables(tmp_path, "SELECT 1, 1 WHERE false", "SELECT r, 1 FROM range(5) x(r)")
    p = probe_relationship(_join("a"), m, src)
    assert (p.status, p.detail) == (
        "pass", "dim.a is unique over 5 rows; fact.a has no values to check")


def test_a_composite_key_probe(tmp_path):
    # Each column alone matches; one of the four pairs does not.
    src, m = _two_tables(tmp_path, "VALUES (1, 1), (1, 2), (2, 1), (2, 2), (NULL, 1)",
                         "VALUES (1, 1), (1, 2), (2, 1), (3, 2)")
    p = probe_relationship(_join("a", "b"), m, src)
    assert p.status == "pass", p.detail
    assert p.detail == ("dim.a,b is unique over 4 rows; 75% of fact.a,b match. "
                        "Warning: 1 of 4 values of fact.a,b are not in dim.")


def test_a_slow_value_check_keeps_the_join_with_a_warning(draft, source, monkeypatch):
    _, m = _model(draft, source)
    real = source.run

    def slow(sql, params=(), **kw):
        if "JOIN" in sql:
            raise SourceTimeout("test", 20)
        return real(sql, params, **kw)

    monkeypatch.setattr(source, "run", slow)
    p = probe_relationship(REL, m, source)
    assert p.status == "pass"
    assert p.detail.endswith("Warning: the values of orders.dealer_id were not checked in 20 s.")


def test_match_sql_renders_for_postgres(draft, source):
    _, m = _model(draft, source)
    sql = _match_sql(REL, m, "postgres")
    assert "LEFT JOIN" in sql and "SELECT DISTINCT" in sql and "IS NULL" in sql
    parse_select(sql, "postgres")


def _keys(src):
    catalog = measure_keys(src.introspect(), src)
    return {f"{t.name}.{c.name}" for t in catalog.tables for c in t.columns if c.unique}


def test_exact_counts_find_undeclared_keys(tmp_path, monkeypatch):
    # b repeats one value and c has one NULL: near the row count, but no key.
    path = tmp_path / "k.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute("CREATE TABLE t AS SELECT r AS a, greatest(r, 1) AS b, "
                     "nullif(r, 5) AS c, r % 3 AS d FROM range(120) x(r)")
        conn.execute("CREATE TABLE nothing (a INTEGER)")
    src = DuckDBSource("test", path)
    seen = []
    real = src.run
    monkeypatch.setattr(src, "run", lambda sql, *a, **kw: (seen.append((sql, kw)), real(sql, *a, **kw))[1])
    assert _keys(src) == {"t.a"}
    assert len(seen) == 1 and seen[0][1] == {"limit": 1, "timeout_s": 20}
    assert 'COUNT(DISTINCT "a")' in seen[0][0] and '"d"' not in seen[0][0]
    # The source keeps its own catalog as it read it.
    assert src.introspect().table("main.t").column("a").unique is None


def test_a_table_that_cannot_be_counted_has_no_key(tmp_path, monkeypatch):
    path = tmp_path / "k.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute("CREATE TABLE t AS SELECT r AS a FROM range(120) x(r)")
        conn.execute("CREATE TABLE declared (id INTEGER PRIMARY KEY)")
    src = DuckDBSource("test", path)

    def slow(*args, **kw):
        raise SourceTimeout("test", 20)

    monkeypatch.setattr(src, "run", slow)
    assert _keys(src) == {"declared.id"}


def test_the_key_statement_renders_for_postgres():
    table = TableInfo(schema_name="Sales Data", name="order", columns=[])
    assert _key_sql(table, ["Id"], "postgres") == (
        'SELECT COUNT(*) AS n, COUNT("Id") AS c0, COUNT(DISTINCT "Id") AS d0 '
        'FROM "Sales Data"."order"')


def _ratio(name, numerator, denominator):
    return DraftRatio(name=name, label=name, format="percent", numerator=numerator,
                      denominator=denominator)


def test_a_ratio_is_probed(draft, source):
    draft.ratios.append(_ratio("loss_per_order", "fraud_loss", "order_count"))
    changes, m = _model(draft, source)
    probe = probe_changes(changes, m, source)["loss_per_order"]
    assert probe.status == "pass" and probe.value and probe.sql


def test_a_ratio_with_a_failed_part_fails(draft, source, monkeypatch):
    from living_reports.discovery import probe as module

    draft.ratios.append(_ratio("loss_per_order", "fraud_loss", "order_count"))
    changes, m = _model(draft, source)
    real = module.probe_metric

    def one_timeout(metric_id, model, src):
        p = real(metric_id, model, src)
        return p.model_copy(update={"status": "fail"}) if metric_id == "order_count" else p

    monkeypatch.setattr(module, "probe_metric", one_timeout)
    p = probe_changes(changes, m, source)["loss_per_order"]
    assert (p.status, p.value, p.detail) == ("fail", None, "its metric order_count failed its check")


@pytest.mark.parametrize("bad", ["main.dealers; DROP TABLE x", "read_csv('x')"])
def test_probe_sql_goes_through_the_read_only_check(draft, source, bad):
    _, m = _model(draft, source)
    ds = m.dataset("dealers").model_copy(update={"table": bad})
    m2 = m.model_copy(update={"datasets": [ds, m.dataset("orders")]})
    p = probe_relationship(REL, m2, source)
    assert p.status == "fail"
