import pytest
from pydantic import ValidationError

from living_reports.discovery.draft import DiscoveryDraft, DraftDataset, DraftMetric


def test_draft_metric_rules():
    with pytest.raises(ValidationError):
        DraftMetric(name="x", label="X", format="count", agg="sum")
    DraftMetric(name="x", label="X", format="count", agg="count", dataset="orders")
    with pytest.raises(ValidationError):
        DraftMetric(name="Bad Name", label="X", format="count", agg="count", dataset="orders")


def test_a_draft_with_only_datasets_validates():
    d = DiscoveryDraft.model_validate({"datasets": [{"name": "orders"}]})
    assert d.ratios == [] and d.datasets[0].description == "" and d.datasets[0].field_synonyms == []


def test_a_draft_holds_a_large_warehouse():
    d = DiscoveryDraft(datasets=[DraftDataset(name=f"t{i}") for i in range(70)])
    assert len(d.datasets) == 70


def test_no_draft_item_can_hold_a_target():
    assert '"target"' not in str(DiscoveryDraft.model_json_schema()).replace("'", '"')
