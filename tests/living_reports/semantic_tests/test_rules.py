"""Rules across nodes (semantic/rules.py): the graph refuses a model node that breaks one."""
import pytest

from folio_graph import GraphError
from living_reports.engine import OutOfScope, Query
from living_reports.engine.compile import compile as compile_query
from living_reports.semantic.kinds import DatasetPayload, DimensionSpec, Measure, MetricBindingPayload, Ratio

from .conftest import field, fraud_loss, orders_dataset, source


@pytest.fixture
def model_fg(fg):
    fg.put("duckdb_demo", "Source", source())
    fg.put("orders", "Dataset", orders_dataset())
    fg.put("orders.order_created_date", "Field",
           field("order_created_date", "datetime", DimensionSpec(is_time=True)))
    fg.put("orders.region", "Field", field("region", dimension=DimensionSpec()))
    fg.put("orders.loss_amount", "Field", field("loss_amount", "decimal"))
    fg.put("fraud_loss", "MetricBinding", fraud_loss())
    return fg


def metric(name: str, label: str, **form) -> MetricBindingPayload:
    return MetricBindingPayload(name=name, label=label, format="number", **form)


def test_sum_of_a_text_field_is_refused(model_fg):
    with pytest.raises(GraphError, match="uses sum on orders.region, a string field"):
        model_fg.put("bad", "MetricBinding", metric("bad", "Bad", measure=Measure(agg="sum", field="orders.region")))
    assert "bad" not in {m.id for m in model_fg.model().metrics}


def test_count_distinct_of_a_text_field_is_allowed(model_fg):
    model_fg.put("regions", "MetricBinding",
                 metric("regions", "Regions", measure=Measure(agg="count_distinct", field="orders.region")))
    assert "regions" in {m.id for m in model_fg.model().metrics}


def test_retyping_a_summed_field_is_refused_and_rolled_back(model_fg):
    with pytest.raises(GraphError, match="fraud_loss uses sum on orders.loss_amount"):
        model_fg.put("orders.loss_amount", "Field", field("loss_amount", "string"))
    assert model_fg.model().field("orders.loss_amount").type == "decimal"


def test_a_time_dimension_must_be_a_date(model_fg):
    with pytest.raises(GraphError, match="time dimension but a string field"):
        model_fg.put("orders.region", "Field", field("region", dimension=DimensionSpec(is_time=True)))


def test_a_dataset_time_field_must_be_a_date(model_fg):
    bad = orders_dataset().model_copy(update={"time_field": "region"})
    with pytest.raises(GraphError, match="time field of orders is orders.region"):
        model_fg.put("orders", "Dataset", bad)


def test_a_ratio_cycle_is_refused(model_fg):
    model_fg.put("a", "MetricBinding", metric("a", "A", ratio=Ratio(numerator="fraud_loss", denominator="fraud_loss")))
    model_fg.put("b", "MetricBinding", metric("b", "B", ratio=Ratio(numerator="a", denominator="fraud_loss")))
    with pytest.raises(GraphError, match="refers to itself"):
        model_fg.put("a", "MetricBinding", metric("a", "A", ratio=Ratio(numerator="b", denominator="fraud_loss")))


def test_a_metric_name_must_point_to_one_metric(model_fg):
    with pytest.raises(GraphError, match='"fraud loss" belongs to'):
        model_fg.put("loss2", "MetricBinding",
                     metric("loss2", "Fraud Loss", measure=Measure(agg="sum", field="orders.loss_amount")))
    with pytest.raises(GraphError, match='"region" belongs to'):
        model_fg.put("loss3", "MetricBinding",
                     metric("loss3", "Loss three", synonyms=["Region"],
                            measure=Measure(agg="sum", field="orders.loss_amount")))


def test_an_older_problem_elsewhere_does_not_block_a_change(model_fg, monkeypatch):
    """Only a problem that names the new node blocks it."""
    from living_reports.semantic import rules

    real = rules.problems
    monkeypatch.setattr(rules, "problems", lambda m: [*real(m), rules.Problem(("someone_else",), "old")])
    model_fg.put("regions", "MetricBinding",
                 metric("regions", "Regions", measure=Measure(agg="count_distinct", field="orders.region")))
    assert "regions" in {m.id for m in model_fg.model().metrics}


def test_a_time_range_needs_a_date_field(model_fg):
    model = model_fg.model()
    with pytest.raises(OutOfScope, match="Region is not a date"):
        compile_query(Query(metrics=["fraud_loss"], time={"field": "orders.region", "grain": "month"}), model)


def test_a_missing_time_field_is_out_of_scope_not_a_crash(fg):
    fg.put("duckdb_demo", "Source", source())
    fg.put("orders", "Dataset", DatasetPayload(**{**orders_dataset().model_dump(), "time_field": "nope"}))
    fg.put("orders.loss_amount", "Field", field("loss_amount", "decimal"))
    fg.put("fraud_loss", "MetricBinding", fraud_loss())
    with pytest.raises(OutOfScope, match="orders has no time field"):
        compile_query(Query(metrics=["fraud_loss"], time={"start": "2025-01-01", "end": "2026-01-01"}), fg.model())


@pytest.mark.parametrize("agg,ftype", [("avg", "string"), ("min", "string"), ("max", "boolean"),
                                       ("sum", "date"), ("avg", "datetime"), ("sum", "boolean")])
def test_an_aggregate_refuses_a_field_type_it_cannot_read(model_fg, agg, ftype):
    model_fg.put("orders.x", "Field", field("x", ftype))
    with pytest.raises(GraphError, match=f"uses {agg} on orders.x, a {ftype} field"):
        model_fg.put("m", "MetricBinding", metric("m", "M", measure=Measure(agg=agg, field="orders.x")))


def test_min_and_max_read_a_date(model_fg):
    model_fg.put("first_order", "MetricBinding",
                 metric("first_order", "First order", measure=Measure(agg="min", field="orders.order_created_date")))
    model_fg.put("last_order", "MetricBinding",
                 metric("last_order", "Last order", measure=Measure(agg="max", field="orders.order_created_date")))
    assert {"first_order", "last_order"} <= {m.id for m in model_fg.model().metrics}


def test_an_integer_is_not_a_time_type(model_fg):
    with pytest.raises(GraphError, match="time dimension but a integer field"):
        model_fg.put("orders.year", "Field", field("year", "integer", DimensionSpec(is_time=True)))


def test_a_ratio_of_itself_is_refused(model_fg):
    with pytest.raises(GraphError, match="s refers to itself through s"):
        model_fg.put("s", "MetricBinding", metric("s", "S", ratio=Ratio(numerator="s", denominator="s")))


def test_names_compare_by_words_not_spacing(model_fg):
    with pytest.raises(GraphError, match='"fraud loss" belongs to'):
        model_fg.put("l2", "MetricBinding",
                     metric("l2", "  Fraud   loss ", measure=Measure(agg="sum", field="orders.loss_amount")))


def test_empty_synonyms_are_not_names(model_fg):
    for mid in ("l5", "l6"):
        model_fg.put(mid, "MetricBinding", metric(mid, mid.upper(), synonyms=["", " "],
                                                  measure=Measure(agg="sum", field="orders.loss_amount")))
    assert {"l5", "l6"} <= {m.id for m in model_fg.model().metrics}


def test_a_dimension_synonym_cannot_be_a_metric_name(model_fg):
    with pytest.raises(GraphError, match='"fraud loss" belongs to'):
        model_fg.put("orders.region", "Field",
                     field("region", dimension=DimensionSpec()).model_copy(update={"synonyms": ["Fraud loss"]}))


def test_a_dated_change_is_checked_when_it_starts(model_fg, clock):
    from datetime import datetime
    later = datetime(2024, 6, 1)
    with pytest.raises(GraphError, match="uses sum on orders.loss_amount"):
        model_fg.put("orders.loss_amount", "Field", field("loss_amount", "string"), valid_from=later)


def test_an_older_break_elsewhere_does_not_block_a_change(model_fg, clock):
    """A retired field that a metric still names breaks the projection; other changes go on."""
    from datetime import datetime
    model_fg.put("orders.x", "Field", field("x", "decimal"))
    model_fg.put("mx", "MetricBinding", metric("mx", "Mx", measure=Measure(agg="sum", field="orders.x")))
    clock.set(datetime(2024, 2, 1))
    model_fg.graph.retire("orders.x", "test")
    model_fg.put("orders.y", "Field", field("y", "decimal"))
    model_fg.put("my", "MetricBinding", metric("my", "My", measure=Measure(agg="sum", field="orders.y")))
    assert model_fg.slice().node("my") is not None


def test_a_refused_successor_leaves_the_old_node(model_fg):
    from folio_graph import NodeChange
    clash = metric("fl2", "Fraud loss", measure=Measure(agg="sum", field="orders.loss_amount"))
    with pytest.raises(GraphError):
        model_fg.graph.supersede("fraud_loss", NodeChange(id="fl2", kind="MetricBinding",
                                                          payload=clash.model_dump(mode="json")), "test", "rename")
    live = model_fg.slice()
    assert live.node("fl2") is None and live.node("fraud_loss") is not None


def test_the_default_time_field_must_be_a_date_at_compile(model_fg):
    """A graph stored before the rules can hold a text time field; compile refuses it."""
    model = model_fg.model()
    orders = model.dataset("orders").model_copy(update={"time_field": "region"})
    model = model.model_copy(update={"datasets": [orders, *(d for d in model.datasets if d.name != "orders")]})
    with pytest.raises(OutOfScope, match="Region is not a date"):
        compile_query(Query(metrics=["fraud_loss"], time={"start": "2025-01-01", "end": "2026-01-01"}), model)
