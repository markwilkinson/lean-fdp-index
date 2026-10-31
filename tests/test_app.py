from unittest.mock import Mock

import pytest

from lean_fdp_index.app import create_app
from lean_fdp_index.qc import DataServiceCheck, QcReport, Verdict
from lean_fdp_index.registry import RegistryEntry


@pytest.fixture
def client():
    store = Mock()
    app = create_app(store, api_key="test-key")
    app.testing = True
    return app.test_client()


def test_ping_requires_no_auth(client, mocker):
    """Matches the FAIR Data Point reference implementation's own Index ping
    endpoint exactly (POST /, {clientUrl}, no auth, 204) - deliberately the only
    registration route, deliberately open, so anything already built to ping a
    reference-implementation Index can point here unmodified."""
    report = QcReport(verdict=Verdict.ACCEPT, reason="ok")
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=[]),
    )

    r = client.post("/", json={"clientUrl": "https://example.org/1"})

    assert r.status_code == 204


def test_ping_missing_client_url_is_bad_request(client):
    r = client.post("/", json={})
    assert r.status_code == 400


def test_ping_non_url_client_url_is_bad_request(client):
    r = client.post("/", json={"clientUrl": "not-a-url"})
    assert r.status_code == 400


def test_ping_non_string_client_url_is_bad_request(client):
    r = client.post("/", json={"clientUrl": 12345})
    assert r.status_code == 400


def test_ping_accept_returns_204_with_empty_body(client, mocker):
    report = QcReport(verdict=Verdict.ACCEPT, reason="ok", triple_count=5)
    mock_ingest = mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=[]),
    )

    r = client.post("/", json={"clientUrl": "https://example.org/1"})

    assert r.status_code == 204
    assert r.data == b""
    mock_ingest.assert_called_once_with("https://example.org/1", "https://example.org/1", mocker.ANY)


def test_ping_accept_with_warning_also_returns_204(client, mocker):
    """Warnings land on the registry entry itself (visible via GET /entries) - the
    ping response has no body to report them in, matching upstream."""
    report = QcReport(
        verdict=Verdict.ACCEPT_WITH_WARNING,
        reason="1 of 1 DataService(s) dead",
        dataservice_checks=[DataServiceCheck("https://x/ds", [], "endpointURL", "https://x/ds", False, "HTTP 404")],
        warnings=["DataService https://x/ds is dead: HTTP 404"],
    )
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=[]),
    )

    r = client.post("/", json={"clientUrl": "https://example.org/1"})

    assert r.status_code == 204
    assert r.data == b""


def test_ping_reject_returns_400_with_reason(client, mocker):
    report = QcReport(verdict=Verdict.REJECT, reason="empty harvest")
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=[]),
    )

    r = client.post("/", json={"clientUrl": "https://example.org/1"})

    assert r.status_code == 400
    assert r.get_json()["error"] == "empty harvest"


def test_ping_fetch_error_returns_400_with_error(client, mocker):
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error="could not retrieve RDF: connection refused", report=None, discovered=[]),
    )

    r = client.post("/", json={"clientUrl": "https://dead.example/"})

    assert r.status_code == 400
    assert r.get_json()["error"] == "could not retrieve RDF: connection refused"


def test_index_page_serves_html(client):
    r = client.get("/")

    assert r.status_code == 200
    assert "text/html" in r.content_type
    assert b"<!DOCTYPE html>" in r.data


def test_openapi_spec_is_served(client):
    r = client.get("/openapi.yaml")

    assert r.status_code == 200
    assert "yaml" in r.content_type
    assert b"openapi: 3.0.3" in r.data


def test_list_entries_returns_page_envelope_with_total(client, mocker):
    entries = [
        RegistryEntry(
            uri="https://example.org/a", url="https://example.org/a", title="Apple",
            resource_type="Catalog", status="accepted",
        ),
        RegistryEntry(uri="https://example.org/b", url="https://example.org/b", title=None, status="accepted"),
    ]
    mock_list = mocker.patch("lean_fdp_index.app.registry.list_entries", return_value=entries)
    mocker.patch("lean_fdp_index.app.registry.count_entries", return_value=137)

    r = client.get("/entries?limit=2&offset=10")

    assert r.status_code == 200
    body = r.get_json()
    assert body["total"] == 137
    assert body["limit"] == 2
    assert body["offset"] == 10
    assert [e["uri"] for e in body["entries"]] == ["https://example.org/a", "https://example.org/b"]
    assert body["entries"][0]["title"] == "Apple"
    assert body["entries"][0]["type"] == "Catalog"
    assert body["entries"][1]["title"] is None
    assert body["entries"][1]["type"] is None
    mock_list.assert_called_once_with(mocker.ANY, limit=2, offset=10, sort="title", order="asc")


def test_list_entries_defaults_to_first_page(client, mocker):
    mocker.patch("lean_fdp_index.app.registry.list_entries", return_value=[])
    mocker.patch("lean_fdp_index.app.registry.count_entries", return_value=0)

    r = client.get("/entries")

    assert r.get_json()["limit"] == 50
    assert r.get_json()["offset"] == 0


def test_list_entries_rejects_bad_pagination_params(client):
    assert client.get("/entries?limit=notanumber").status_code == 400
    assert client.get("/entries?limit=0").status_code == 400
    assert client.get("/entries?offset=-1").status_code == 400


def test_list_entries_passes_sort_and_order_through(client, mocker):
    mock_list = mocker.patch("lean_fdp_index.app.registry.list_entries", return_value=[])
    mocker.patch("lean_fdp_index.app.registry.count_entries", return_value=0)

    r = client.get("/entries?sort=type&order=desc")

    assert r.status_code == 200
    mock_list.assert_called_once_with(mocker.ANY, limit=50, offset=0, sort="type", order="desc")


def test_preview_queries_empty_by_default(client):
    r = client.get("/preview-queries")
    assert r.status_code == 200
    assert r.get_json() == []


def test_preview_queries_lists_configured_queries(monkeypatch, tmp_path):
    import json
    f = tmp_path / "queries.json"
    f.write_text(json.dumps([{"id": "l1", "label": "L1", "sparql": "SELECT * WHERE { ?s ?p ?o }"}]))
    monkeypatch.setenv("LEAN_FDP_INDEX_PREVIEW_QUERIES", str(f))
    app = create_app(Mock(), api_key="test-key")
    app.testing = True

    r = app.test_client().get("/preview-queries")

    assert r.get_json() == [{"id": "l1", "label": "L1"}]


def test_run_preview_query_returns_csv(monkeypatch, tmp_path):
    import json
    f = tmp_path / "queries.json"
    f.write_text(json.dumps([{"id": "l1", "label": "L1", "sparql": "SELECT ?s WHERE { ?s ?p ?o }"}]))
    monkeypatch.setenv("LEAN_FDP_INDEX_PREVIEW_QUERIES", str(f))
    store = Mock()
    store.sparql_select.return_value = {
        "head": {"vars": ["s"]},
        "results": {"bindings": [{"s": {"value": "https://x/1"}}]},
    }
    app = create_app(store, api_key="test-key")
    app.testing = True

    r = app.test_client().get("/preview-queries/l1/run")

    assert r.status_code == 200
    assert r.content_type.startswith("text/csv")
    assert r.get_data(as_text=True).splitlines() == ["s", "https://x/1"]
    store.sparql_select.assert_called_once_with("SELECT ?s WHERE { ?s ?p ?o }")


def test_run_preview_query_unknown_id_is_404(client):
    r = client.get("/preview-queries/nope/run")
    assert r.status_code == 404


def test_list_entries_rejects_unknown_sort(client, mocker):
    mocker.patch("lean_fdp_index.app.registry.list_entries", side_effect=ValueError("unknown sort key: 'bogus'"))

    r = client.get("/entries?sort=bogus")

    assert r.status_code == 400
    assert "bogus" in r.get_json()["error"]


def test_recheck_route_no_longer_exists(client):
    """No separate recheck endpoint - re-POSTing the same clientUrl to / does the
    same thing (decision #13's extension: 'one way to do things'). Only
    /entries/delete still needs a key; a failed ping intentionally leaves the
    registry untouched, same as before - only the cron's recheck-all does the
    failure-count/auto-delete bookkeeping now."""
    r = client.post("/entries/recheck", json={"uri": "https://example.org/1"})
    assert r.status_code == 404


def test_delete_requires_auth(client):
    r = client.post("/entries/delete", json={"uri": "https://example.org/1"})
    assert r.status_code == 401


def test_delete_requires_uri(client):
    r = client.post("/entries/delete", json={}, headers={"Authorization": "Bearer test-key"})
    assert r.status_code == 400


def test_delete_removes_graph_and_registry_entry():
    store = Mock()
    app = create_app(store, api_key="test-key")
    app.testing = True
    client = app.test_client()

    r = client.post(
        "/entries/delete",
        json={"uri": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.status_code == 200
    assert r.get_json()["status"] == "deleted"
    store.delete_graph.assert_called_once_with("https://example.org/1")
