from unittest.mock import Mock

import pytest

from lean_fdp_index.app import create_app
from lean_fdp_index.ingest import EntityResult
from lean_fdp_index.qc import DataServiceCheck, QcReport, Verdict
from lean_fdp_index.registry import RegistryEntry


@pytest.fixture
def client():
    store = Mock()
    app = create_app(store, api_key="test-key")
    app.testing = True
    return app.test_client()


def test_missing_auth_is_rejected(client):
    r = client.post("/entries", json={"uri": "https://example.org/1", "url": "https://example.org/1"})
    assert r.status_code == 401


def test_wrong_key_is_rejected(client):
    r = client.post(
        "/entries",
        json={"uri": "https://example.org/1", "url": "https://example.org/1"},
        headers={"Authorization": "Bearer wrong-key"},
    )
    assert r.status_code == 401


def test_missing_fields_is_bad_request(client):
    r = client.post("/entries", json={"uri": "https://example.org/1"}, headers={"Authorization": "Bearer test-key"})
    assert r.status_code == 400


def test_accept_returns_201(client, mocker):
    """ingest() owns its own registry writes now (for itself and anything it
    discovers) - the route itself no longer touches the registry directly."""
    report = QcReport(verdict=Verdict.ACCEPT, reason="ok", triple_count=5)
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=[]),
    )

    r = client.post(
        "/entries",
        json={"uri": "https://example.org/1", "url": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.status_code == 201
    assert r.get_json()["verdict"] == "accept"
    assert r.get_json()["discovered"] == 0


def test_accept_reports_discovered_entity_count(client, mocker):
    report = QcReport(verdict=Verdict.ACCEPT, reason="ok", triple_count=5)
    discovered = [
        EntityResult(uri="https://x/a", url="https://x/a", verdict=Verdict.ACCEPT),
        EntityResult(uri="https://x/b", url="https://x/b", verdict=Verdict.ACCEPT_WITH_WARNING),
        EntityResult(uri="https://x/c", url="https://x/c", verdict=Verdict.ACCEPT),
    ]
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=discovered),
    )

    r = client.post(
        "/entries",
        json={"uri": "https://example.org/1", "url": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.get_json()["discovered"] == 3
    assert r.get_json()["discovery_failures"] == []


def test_accept_separates_discovery_failures_from_discovered_count(client, mocker):
    """A dead/unreachable traversal target (e.g. a stale pointer in the source FDP's
    own data, like the real Duchenne FDP's dangling dataservice/ URIs found live)
    shouldn't silently inflate the discovered count or disappear without a trace."""
    report = QcReport(verdict=Verdict.ACCEPT, reason="ok", triple_count=5)
    discovered = [
        EntityResult(uri="https://x/a", url="https://x/a", verdict=Verdict.ACCEPT),
        EntityResult(
            uri="https://x/dead", url="https://x/dead", verdict=Verdict.REJECT, reason="HTTP 404"
        ),
    ]
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=discovered),
    )

    r = client.post(
        "/entries",
        json={"uri": "https://example.org/1", "url": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    body = r.get_json()
    assert body["discovered"] == 1
    assert body["discovery_failures"] == [{"uri": "https://x/dead", "reason": "HTTP 404"}]


def test_reject_returns_422(client, mocker):
    report = QcReport(verdict=Verdict.REJECT, reason="empty harvest")
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=[]),
    )

    r = client.post(
        "/entries",
        json={"uri": "https://example.org/1", "url": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.status_code == 422
    assert r.get_json()["verdict"] == "reject"


def test_accept_with_warning_returns_201_with_warnings_listed(client, mocker):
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

    r = client.post(
        "/entries",
        json={"uri": "https://example.org/1", "url": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.status_code == 201
    body = r.get_json()
    assert body["verdict"] == "accept_with_warning"
    assert len(body["warnings"]) == 1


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
            resource_type="Catalog", status="accept",
        ),
        RegistryEntry(uri="https://example.org/b", url="https://example.org/b", title=None, status="reject"),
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
    mock_list.assert_called_once_with(mocker.ANY, limit=2, offset=10)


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


def test_recheck_requires_auth(client):
    r = client.post("/entries/recheck", json={"uri": "https://example.org/1"})
    assert r.status_code == 401


def test_recheck_unregistered_uri_is_not_found(client, mocker):
    mocker.patch("lean_fdp_index.app.registry.get_entry", return_value=None)

    r = client.post(
        "/entries/recheck",
        json={"uri": "https://missing.example/"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.status_code == 404


def test_recheck_triggers_scheduler_and_returns_action(client, mocker):
    entry = RegistryEntry(uri="https://example.org/1", url="https://example.org/1")
    mocker.patch("lean_fdp_index.app.registry.get_entry", return_value=entry)
    mock_recheck = mocker.patch("lean_fdp_index.app.scheduler.recheck_entry", return_value="kept")

    r = client.post(
        "/entries/recheck",
        json={"uri": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.status_code == 200
    assert r.get_json()["action"] == "kept"
    mock_recheck.assert_called_once()
    assert mock_recheck.call_args.args[0] is entry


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
