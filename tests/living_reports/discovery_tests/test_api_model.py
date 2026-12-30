import pytest
from fastapi.testclient import TestClient

from living_reports.api.app import create_app
from living_reports.store import get_store

from .conftest import AUTHOR, OWNER, context, use_source

ROUTED = {"objective": "why",
          "query": {"metrics": ["fraud_loss"], "dimensions": ["orders.sales_channel"]},
          "clarify": None, "assumptions": [], "out_of_scope": None}
WORDS = {"title": "Loss by channel", "heading": "Channels",
         "paragraphs": ["Loss reached {fact:q1_total.fraud_loss}."], "action": None}
N_PROPOSED = 32


@pytest.fixture
def client(monkeypatch, tmp_path, keyed_file):
    use_source(monkeypatch, tmp_path, keyed_file)
    with TestClient(create_app()) as c:
        yield c


def _discover(draft):
    """A discovery run with a fixed draft, so that a test knows each proposal."""
    from living_reports.discovery.run import discover

    return discover("test", context(get_store()), draft=draft).model_dump()


def _pid(client, node_id):
    views = client.get("/api/model/proposals").json()
    return next(v["proposal"]["id"] for v in views if v["node_id"] == node_id)


def test_the_app_seeds_no_demo_model_without_the_demo_source(client):
    assert get_store().graph.slice().node("duckdb_demo") is None


def test_discover_needs_an_owner(client, draft):
    r = client.post("/api/model/discover", json={"source_id": "test"}, headers=AUTHOR)
    assert r.status_code == 403 and r.json()["detail"] == "Only an owner can change the model."
    assert len(_discover(draft)["proposal_ids"]) == N_PROPOSED


def test_discover_unknown_source_is_404(client):
    r = client.post("/api/model/discover", json={"source_id": "ghost"}, headers=OWNER)
    assert r.status_code == 404


@pytest.mark.parametrize("replies", [(None,) * 20, ("not json",) * 20])
def test_discover_without_a_useful_model_still_proposes(client, fake_llm, replies):
    fake_llm.push(*replies)
    r = client.post("/api/model/discover", json={"source_id": "test"}, headers=OWNER)
    assert r.status_code == 200, r.text
    assert r.json()["proposal_ids"]
    assert r.json()["note"].startswith("Names were not improved")


def _run_with_words(words):
    """The last discovery run of the source, with these unknown words."""
    import json

    store = get_store()
    payload = {"by": "discovery",
               "unknown_words": [{"word": w, "columns": c} for w, c in words.items()]}
    store.execute("INSERT INTO discovery_runs VALUES ('r1', 'test', '2026-01-01', ?)",
                  (json.dumps(payload),))


def test_an_owner_answers_an_open_word(client):
    _run_with_words({"zed": ["a.zed"], "teu": ["a.teu", "b.teu"]})
    url = "/api/model/words"
    words = client.get(url, params={"source_id": "test"}, headers=AUTHOR)
    assert words.json() == [{"word": "teu", "columns": ["a.teu", "b.teu"]},
                            {"word": "zed", "columns": ["a.zed"]}]
    body = {"word": "teu", "role": "quantity"}
    r = client.post(url, json=body, headers=AUTHOR)
    assert r.status_code == 403 and r.json()["detail"] == "Only an owner can change the model."
    r = client.post(url, json=body, headers=OWNER)
    assert r.status_code == 200 and r.json() == body
    left = client.get(url, params={"source_id": "test"}).json()
    assert [w["word"] for w in left] == ["zed"]


def test_an_owner_lists_and_removes_an_answer(client):
    client.post("/api/model/words", json={"word": "teu", "role": "quantity"}, headers=OWNER)
    url = "/api/model/words/answers"
    listed = client.get(url, headers=AUTHOR).json()
    assert [(a["word"], a["role"], a["by"]) for a in listed] == [("teu", "quantity", "omar")]
    assert listed[0]["at"]
    forget, body = "/api/model/words/forget", {"word": "teu"}
    assert client.post(forget, json=body, headers=AUTHOR).status_code == 403
    assert len(client.get(url).json()) == 1
    assert client.post(forget, json=body, headers=OWNER).status_code == 200
    assert client.get(url).json() == []


def _run_with_choice(*columns):
    """The last discovery run of the source, with these columns and two tables to choose from."""
    import json

    payload = {"by": "discovery", "parent_choices": [
        {"table": "pay", "column": c, "options": [{"table": "employee", "keys": 20},
                                                  {"table": "person", "keys": 60}]}
        for c in columns]}
    get_store().execute("INSERT INTO discovery_runs VALUES ('r1', 'test', '2026-01-01', ?)",
                        (json.dumps(payload),))


def test_an_owner_answers_changes_and_removes_a_parent(client):
    _run_with_choice("a_id", "b_id")
    url, at = "/api/model/parents", {"source_id": "test"}
    columns = [{"table": "pay", "column": c} for c in ("a_id", "b_id")]
    [asked] = client.get(url, params=at, headers=AUTHOR).json()["open"]
    assert asked["columns"] == columns and asked["choice"] == "employee"
    assert asked["options"][1] == {"table": "person", "keys": 60}
    body = {**at, "columns": columns, "parent": "person"}
    r = client.post(url, json=body, headers=AUTHOR)
    assert r.status_code == 403 and r.json()["detail"] == "Only an owner can change the model."
    assert client.post(url, json=body, headers=OWNER).status_code == 200
    now = client.get(url, params=at).json()
    assert now["open"] == []
    assert [(a["answer"], a["by"], len(a["columns"])) for a in now["answered"]] == [
        ("person", "omar", 2)]
    forget = {**at, "columns": columns}
    assert client.post(f"{url}/forget", json=forget, headers=AUTHOR).status_code == 403
    assert client.post(f"{url}/forget", json=forget, headers=OWNER).status_code == 200
    now = client.get(url, params=at).json()
    assert len(now["open"]) == 1 and now["answered"] == []


def test_a_bad_parent_answer_is_422_and_an_unknown_source_is_404(client):
    _run_with_choice("a_id")
    url, column = "/api/model/parents", {"table": "pay", "column": "a_id"}
    for columns, parent in (([column], "ghost"), ([], "person"),
                            ([{**column, "column": "zed"}], "person")):
        r = client.post(url, headers=OWNER,
                        json={"source_id": "test", "columns": columns, "parent": parent})
        assert r.status_code == 422, r.text
    assert client.get(url, params={"source_id": "ghost"}).status_code == 404
    assert client.post(url, headers=OWNER, json={
        "source_id": "ghost", "columns": [column], "parent": "person"}).status_code == 404


def test_a_bad_word_answer_is_422_and_an_unknown_source_is_404(client):
    for body in ({"word": "teu", "role": "weight"}, {"word": " ", "role": "money"}):
        assert client.post("/api/model/words", json=body, headers=OWNER).status_code == 422
    assert client.get("/api/model/words", params={"source_id": "ghost"}).status_code == 404


def test_proposals_list_and_single_confirm_conflict(client, draft):
    _discover(draft)
    views = client.get("/api/model/proposals", headers=AUTHOR).json()
    assert len(views) == N_PROPOSED
    assert sum(1 for v in views if v["probe"]) == 5
    pid = _pid(client, "fraud_loss")
    r = client.post("/api/model/proposals/confirm", json={"ids": [pid]}, headers=OWNER)
    assert r.status_code == 409 and r.json() == {"detail": "Confirm orders.loss_amount first"}


def test_confirm_needs_an_owner(client, draft):
    _discover(draft)
    r = client.post("/api/model/proposals/confirm", json={"ids": None}, headers=AUTHOR)
    assert r.status_code == 403
    assert len(client.get("/api/model/proposals").json()) == N_PROPOSED


def test_confirm_all_then_ask_answers_from_the_new_model(client, fake_llm, draft):
    from living_reports.sources.registry import active_source

    _discover(draft)
    r = client.post("/api/model/proposals/confirm", json={"ids": None}, headers=OWNER)
    assert r.status_code == 200 and r.json()["failed"] == []
    assert len(r.json()["confirmed"]) == N_PROPOSED
    assert client.get("/api/model/proposals").json() == []
    assert active_source(get_store()) == "test"
    fake_llm.push(ROUTED, WORDS)
    answer = client.post("/api/ask", json={"question": "Where is the fraud loss?"}).json()
    assert answer["kind"] == "report", answer
    report = client.get(f"/api/reports/{answer['report_id']}").json()
    assert report["facts"]["q1_total.fraud_loss"]["formatted"] == "$7.5K"


def test_rename_and_reject_endpoints(client, draft):
    _discover(draft)
    pid = _pid(client, "orders.sales_channel")
    r = client.post(f"/api/model/proposals/{pid}/rename", json={"label": "Channel"}, headers=AUTHOR)
    assert r.status_code == 403
    r = client.post(f"/api/model/proposals/{pid}/rename", json={"label": "Channel"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["change"]["payload"]["label"] == "Channel"
    r = client.post(f"/api/model/proposals/{_pid(client, 'orders')}/rename",
                    json={"label": "X"}, headers=OWNER)
    assert r.status_code == 422
    rel = _pid(client, "orders_dealer")
    r = client.post(f"/api/model/proposals/{rel}/reject", json={"reason": "no"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    r = client.post(f"/api/model/proposals/{rel}/reject", json={"reason": "no"}, headers=OWNER)
    assert r.status_code == 409
    assert client.post("/api/model/proposals/nope/rename", json={"label": "X"},
                       headers=OWNER).status_code == 404


def test_certify_endpoint(client, draft):
    from living_reports.engine.expressions import parse_expression

    _discover(draft)
    client.post("/api/model/proposals/confirm", json={"ids": None}, headers=OWNER)
    r = client.post("/api/model/metrics/fraud_loss/certify", headers=OWNER)
    assert r.status_code == 422
    store = get_store()
    expr = parse_expression("sum(orders.loss_amount)", "orders", store.graph.model())
    store.graph.put("net_expr", "MetricBinding", {
        "name": "net_expr", "label": "Net", "format": "currency", "certified": False,
        "expression": expr.model_dump(mode="json")})
    assert client.post("/api/model/metrics/net_expr/certify", headers=AUTHOR).status_code == 403
    r = client.post("/api/model/metrics/net_expr/certify", headers=OWNER)
    assert r.status_code == 200 and r.json() == {"id": "net_expr", "version": 2, "certified": True}


@pytest.mark.parametrize("kind", ["Source", "Dataset", "Relationship"])
def test_the_graph_proposal_allowlist_still_refuses_mapping_kinds(client, kind):
    r = client.post("/api/graph/proposals", json={
        "kind": kind, "payload": {"name": "x"}, "reason": "r"}, headers=OWNER)
    assert r.status_code == 422 and "cannot be proposed here" in r.json()["detail"]


def _fixture_export():
    """The Ossie export of the discovery fixture model (the draft, confirmed)."""
    from living_reports.discovery.preview import model_from_changes
    from living_reports.discovery.propose import to_changes
    from living_reports.semantic.kinds import SourcePayload
    from living_reports.semantic.ossie import export_model

    from .conftest import make_catalog, make_draft

    changes, _ = to_changes(make_draft(), make_catalog(), SourcePayload(name="test"))
    return export_model(model_from_changes(changes))


def test_export_endpoint(client, draft):
    import yaml

    assert client.get("/api/model/export").status_code == 404  # nothing confirmed yet
    _discover(draft)
    client.post("/api/model/proposals/confirm", json={"ids": None}, headers=OWNER)
    r = client.get("/api/model/export", headers=AUTHOR)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/yaml")
    assert 'filename="test.ossie.yaml"' in r.headers["content-disposition"]
    doc = yaml.safe_load(r.text)
    assert doc["name"] == "test" and doc["version"] == "0.2.0.dev0"
    assert client.get("/api/model/export?source_id=ghost").status_code == 404


def test_import_endpoint_proposes_and_probes(client):
    r = client.post("/api/model/import", json={"source_id": "test", "document": _fixture_export()},
                    headers=OWNER)
    assert r.status_code == 200, r.text
    body = r.json()
    # source, 2 datasets, 7 orders fields + 2 dealers fields, 1 relationship, 4 metrics
    assert len(body["run"]["proposal_ids"]) == 17 and body["dropped"] == []
    views = client.get("/api/model/proposals").json()
    loss = next(v for v in views if v["node_id"] == "fraud_loss")
    assert loss["probe"]["value"] == "$7.5K"
    # Four eyes: the importer is the proposer, so the importer cannot confirm the import.
    assert loss["proposal"]["proposed_by"] == "omar"
    assert loss["proposal"]["reason"] == f"import:{body['run']['id']} (by omar)"
    assert loss["run_id"] == body["run"]["id"]
    r = client.post("/api/model/proposals/confirm", json={"ids": None}, headers=OWNER)
    failed = r.json()["failed"]
    assert len(failed) == 17 and {why for _, why in failed} == {
        "The person who proposed a change cannot decide on it."}


def test_import_drops_what_fails_its_probe(client):
    import json

    import yaml

    doc = yaml.safe_load(_fixture_export())
    loss = next(m for m in doc["metrics"] if m["name"] == "fraud_loss")
    data = json.loads(loss["custom_extensions"][0]["data"])
    data["measure"]["field"] = "orders.fraud_type"  # a sum over text fails on the data
    loss["custom_extensions"][0]["data"] = json.dumps(data)
    body = client.post("/api/model/import", json={"source_id": "test",
                                                  "document": yaml.safe_dump(doc)},
                       headers=OWNER).json()
    assert [d["name"] for d in body["dropped"]] == ["fraud_loss"]
    assert "fraud_loss" not in {v["node_id"] for v in client.get("/api/model/proposals").json()}


def test_import_bad_version_is_422(client):
    text = _fixture_export().replace("version: 0.2.0.dev0", "version: '1.0'")
    r = client.post("/api/model/import", json={"source_id": "test", "document": text},
                    headers=OWNER)
    assert r.status_code == 422 and "0.2" in r.json()["detail"]


def test_import_size_limit(client):
    r = client.post("/api/model/import", json={"source_id": "test", "document": "#" * 1_000_001},
                    headers=OWNER)
    assert r.status_code == 422 and "1 MB" in r.json()["detail"]


def test_import_needs_an_owner(client):
    r = client.post("/api/model/import", json={"source_id": "test", "document": _fixture_export()},
                    headers=AUTHOR)
    assert r.status_code == 403
    assert client.get("/api/model/proposals").json() == []


def test_import_unknown_source_is_404(client):
    r = client.post("/api/model/import", json={"source_id": "ghost", "document": "x"},
                    headers=OWNER)
    assert r.status_code == 404


@pytest.fixture
def demo_client(orders_file):
    with TestClient(create_app()) as c:
        yield c


def test_model_confirm_refuses_a_definition_change(demo_client):
    from ..conftest import friendly_payload

    p = demo_client.post("/api/graph/proposals", json={
        "node_id": "fraud_loss", "kind": "MetricBinding", "payload": friendly_payload(get_store()),
        "reason": "Exclude friendly fraud."}, headers=AUTHOR).json()
    r = demo_client.post("/api/model/proposals/confirm", json={"ids": [p["id"]]}, headers=OWNER)
    assert r.status_code == 409 and r.json() == {"detail": "Not a model proposal"}
    r = demo_client.post(f"/api/model/proposals/{p['id']}/rename", json={"label": "X"},
                         headers=OWNER)
    assert r.status_code == 422
    assert get_store().graph.proposal(p["id"]).status == "pending"


def test_both_routes_confirm_through_one_helper(demo_client, monkeypatch):
    from living_reports.reports import changes

    from ..conftest import friendly_payload

    seen = []
    real = changes.confirm_proposal

    def spy(proposal, by, store, context):
        seen.append(proposal.id)
        return real(proposal, by, store, context)

    monkeypatch.setattr(changes, "confirm_proposal", spy)
    p = demo_client.post("/api/graph/proposals", json={
        "node_id": "fraud_loss", "kind": "MetricBinding", "payload": friendly_payload(get_store()),
        "reason": "Exclude friendly fraud."}, headers=AUTHOR).json()
    r = demo_client.post(f"/api/graph/proposals/{p['id']}/confirm", headers=OWNER)
    assert r.status_code == 200 and seen == [p["id"]]


def test_the_renamer_cannot_confirm_over_the_api(client, draft):
    _discover(draft)
    pid = _pid(client, "orders.sales_channel")
    new = client.post(f"/api/model/proposals/{pid}/rename", json={"label": "Channel"},
                      headers=OWNER).json()
    r = client.post("/api/model/proposals/confirm", json={"ids": [new["id"]]}, headers=OWNER)
    assert r.status_code == 409
    assert r.json()["detail"] == "The person who proposed a change cannot decide on it."


def test_import_refreshes_a_cached_catalog_first(client):
    from living_reports.sources.registry import source_for

    source = source_for("test")
    calls = []
    source.refresh = lambda: calls.append("refresh")
    r = client.post("/api/model/import", json={"source_id": "test", "document": _fixture_export()},
                    headers=OWNER)
    assert r.status_code == 200 and calls == ["refresh"]


def test_reject_refuses_a_definition_change(demo_client):
    from ..conftest import friendly_payload

    p = demo_client.post("/api/graph/proposals", json={
        "node_id": "fraud_loss", "kind": "MetricBinding", "payload": friendly_payload(get_store()),
        "reason": "Exclude friendly fraud."}, headers=AUTHOR).json()
    r = demo_client.post(f"/api/model/proposals/{p['id']}/reject", json={"reason": "no"},
                         headers=OWNER)
    assert r.status_code == 409 and r.json() == {"detail": "Not a model proposal"}
    assert get_store().graph.proposal(p["id"]).status == "pending"


def test_unknown_ids_are_404(client):
    for url, body in (("/api/model/proposals/confirm", {"ids": ["nope"]}),
                      ("/api/model/proposals/nope/reject", {"reason": "x"}),
                      ("/api/model/proposals/nope/rename", {"label": "x"})):
        assert client.post(url, json=body, headers=OWNER).status_code == 404, url


def test_export_filename_is_safe(client, monkeypatch):
    from living_reports.api import routes_model

    assert routes_model.attachment_name('a"b\r\nc;d') == 'a_b__c_d.ossie.yaml'


def _imported_then_renamed_by_ana(client):
    from living_reports.discovery.confirm import rename_proposal

    body = client.post("/api/model/import", json={"source_id": "test",
                                                  "document": _fixture_export()},
                       headers=OWNER).json()
    assert body["dropped"] == []
    return rename_proposal(_pid(client, "orders.sales_channel"), "Channel", "ana", get_store())


@pytest.mark.parametrize("action", ["confirm", "reject"])
def test_the_graph_route_enforces_the_lineage(client, action):
    new = _imported_then_renamed_by_ana(client)
    body = {} if action == "confirm" else {"reason": "mine"}
    r = client.post(f"/api/graph/proposals/{new.id}/{action}", json=body, headers=OWNER)
    assert r.status_code == 403
    assert r.json()["detail"] == "The person who proposed a change cannot decide on it."
    assert get_store().graph.proposal(new.id).status == "pending"


def test_the_model_reject_enforces_the_lineage(client):
    new = _imported_then_renamed_by_ana(client)
    r = client.post(f"/api/model/proposals/{new.id}/reject", json={"reason": "mine"},
                    headers=OWNER)
    assert r.status_code == 403
    assert get_store().graph.proposal(new.id).status == "pending"


def test_the_shared_helpers_enforce_the_lineage(client):
    from living_reports.reports.changes import confirm_proposal, reject_proposal
    from living_reports.reports.signoff import Forbidden

    new = _imported_then_renamed_by_ana(client)
    store = get_store()
    with pytest.raises(Forbidden):
        confirm_proposal(new, "omar", store, lambda: None)
    with pytest.raises(Forbidden):
        reject_proposal(new, "omar", "mine", store)
    assert store.graph.proposal(new.id).status == "pending"


def test_a_second_owner_confirms_what_omar_imported(client):
    """The demo has two owners, so the four-eyes rule leaves a path to confirm."""
    client.post("/api/model/import", json={"source_id": "test", "document": _fixture_export()},
                headers=OWNER)
    pid = _pid(client, "orders.sales_channel")
    r = client.post("/api/model/proposals/confirm", json={"ids": None},
                    headers={"X-LR-User": "priya"})
    assert r.status_code == 200, r.text
    assert r.json()["failed"] == []
    assert get_store().graph.proposal(pid).status == "confirmed"
