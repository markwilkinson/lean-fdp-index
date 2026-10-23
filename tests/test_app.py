from unittest.mock import Mock

import pytest

from frugal_fdp_index.app import create_app
from frugal_fdp_index.qc import DataServiceCheck, QcReport, Verdict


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


def test_accept_returns_201_and_writes_registry(client, mocker):
    report = QcReport(verdict=Verdict.ACCEPT, reason="ok", triple_count=5)
    mocker.patch("frugal_fdp_index.app.ingest_module.ingest", return_value=Mock(error=None, report=report))
    mock_registry = mocker.patch("frugal_fdp_index.app.registry.upsert_on_success")

    r = client.post(
        "/entries",
        json={"uri": "https://example.org/1", "url": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.status_code == 201
    assert r.get_json()["verdict"] == "accept"
    mock_registry.assert_called_once()
    assert mock_registry.call_args.args[1:3] == ("https://example.org/1", "https://example.org/1")


def test_reject_returns_422_and_does_not_touch_registry(client, mocker):
    report = QcReport(verdict=Verdict.REJECT, reason="empty harvest")
    mocker.patch("frugal_fdp_index.app.ingest_module.ingest", return_value=Mock(error=None, report=report))
    mock_registry = mocker.patch("frugal_fdp_index.app.registry.upsert_on_success")

    r = client.post(
        "/entries",
        json={"uri": "https://example.org/1", "url": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.status_code == 422
    assert r.get_json()["verdict"] == "reject"
    mock_registry.assert_not_called()


def test_accept_with_warning_returns_201_with_warnings_listed(client, mocker):
    report = QcReport(
        verdict=Verdict.ACCEPT_WITH_WARNING,
        reason="1 of 1 DataService(s) dead",
        dataservice_checks=[DataServiceCheck("https://x/ds", [], "endpointURL", "https://x/ds", False, "HTTP 404")],
        warnings=["DataService https://x/ds is dead: HTTP 404"],
    )
    mocker.patch("frugal_fdp_index.app.ingest_module.ingest", return_value=Mock(error=None, report=report))

    r = client.post(
        "/entries",
        json={"uri": "https://example.org/1", "url": "https://example.org/1"},
        headers={"Authorization": "Bearer test-key"},
    )

    assert r.status_code == 201
    body = r.get_json()
    assert body["verdict"] == "accept_with_warning"
    assert len(body["warnings"]) == 1
