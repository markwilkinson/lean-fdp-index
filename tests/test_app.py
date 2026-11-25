from unittest.mock import Mock

import pytest

from lean_fdp_index import champion_qc
from lean_fdp_index.app import create_app
from lean_fdp_index.qc import QcReport, Verdict
from lean_fdp_index.registry import RegistryEntry


@pytest.fixture
def client(mocker):
    """Patches threading.Thread so POST /'s background registration (decision #19)
    runs synchronously inline instead of on a real thread - keeps tests
    deterministic (no sleeps/joins needed) while still exercising the real
    Thread(...).start() call site, not bypassing it."""
    def fake_thread(target, args=(), kwargs=None, daemon=None):
        thread = Mock()
        thread.start.side_effect = lambda: target(*args, **(kwargs or {}))
        return thread

    mocker.patch("lean_fdp_index.app.threading.Thread", side_effect=fake_thread)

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


def test_ping_runs_registration_on_a_background_thread(client, mocker):
    """Locks in the actual async mechanism (decision #19), not just the outcome -
    the request thread must not be the one calling ingest()."""
    mock_thread_cls = mocker.patch("lean_fdp_index.app.threading.Thread")
    mocker.patch("lean_fdp_index.app.ingest_module.ingest")

    r = client.post("/", json={"clientUrl": "https://example.org/1"})

    assert r.status_code == 204
    assert mock_thread_cls.call_args.kwargs["daemon"] is False
    mock_thread_cls.return_value.start.assert_called_once()


def test_ping_reject_still_returns_204_not_the_reason(client, mocker):
    """Decision #19: the request thread never learns the outcome - a rejection
    deep inside the background ingest() no longer surfaces here at all, only via
    GET /failures."""
    report = QcReport(verdict=Verdict.REJECT, reason="empty harvest")
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=[]),
    )

    r = client.post("/", json={"clientUrl": "https://example.org/1"})

    assert r.status_code == 204
    assert r.data == b""


def test_ping_fetch_error_still_returns_204(client, mocker):
    mocker.patch(
        "lean_fdp_index.app.ingest_module.ingest",
        return_value=Mock(error="could not retrieve RDF: connection refused", report=None, discovered=[]),
    )

    r = client.post("/", json={"clientUrl": "https://dead.example/"})

    assert r.status_code == 204


def test_ping_background_crash_is_failure_logged(client, mocker):
    """A genuine bug (not a QC rejection - ingest() raising) must still land
    somewhere visible instead of vanishing into an unwatched background thread."""
    mocker.patch("lean_fdp_index.app.ingest_module.ingest", side_effect=RuntimeError("boom"))
    mock_log = mocker.patch("lean_fdp_index.app.failure_log.log_failure")

    r = client.post("/", json={"clientUrl": "https://example.org/1"})

    assert r.status_code == 204
    mock_log.assert_called_once()
    assert mock_log.call_args.args[0] == "https://example.org/1"
    assert "boom" in mock_log.call_args.args[1]


def test_list_failures_defaults_to_20(client, mocker):
    mock_read = mocker.patch("lean_fdp_index.app.failure_log.read_recent", return_value=[])

    r = client.get("/failures")

    assert r.status_code == 200
    assert r.get_json() == []
    mock_read.assert_called_once_with(20)


def test_list_failures_respects_limit(client, mocker):
    mock_read = mocker.patch(
        "lean_fdp_index.app.failure_log.read_recent",
        return_value=[{"url": "https://x/1", "date": "2026-10-31T00:00:00", "reason": "dead"}],
    )

    r = client.get("/failures?limit=5")

    assert r.status_code == 200
    assert r.get_json() == [{"url": "https://x/1", "date": "2026-10-31T00:00:00", "reason": "dead"}]
    mock_read.assert_called_once_with(5)


def test_list_failures_rejects_bad_limit(client):
    assert client.get("/failures?limit=notanumber").status_code == 400
    assert client.get("/failures?limit=0").status_code == 400


def test_index_page_serves_html(client):
    r = client.get("/")

    assert r.status_code == 200
    assert "text/html" in r.content_type
    assert b"<!DOCTYPE html>" in r.data


def test_index_page_has_no_branding_by_default(client):
    r = client.get("/")

    assert b"<!--BRANDING_LOGO-->" not in r.data
    assert b"<!--BRANDING_FOOTER-->" not in r.data
    assert b'class="project-logo"' not in r.data  # the CSS rule for it is always present, no <img> should be


def test_index_page_has_no_champion_qc_by_default(client):
    r = client.get("/")

    assert b"<!--CHAMPION_QC_FOOTER-->" not in r.data
    assert b"const CHAMPION_ALGORITHM_ENDPOINT = null;" in r.data


def test_index_page_injects_configured_champion_qc(mocker):
    mocker.patch(
        "lean_fdp_index.app.champion_qc.load_qc_config",
        return_value=champion_qc.ChampionQcConfig(
            algorithm_endpoint="https://champion.example/assess/algorithm/d/abc123",
            landing_page="https://champion.example/algorithms/abc123",
            conditions=[],
        ),
    )
    app = create_app(Mock(), api_key="test-key")
    app.testing = True

    r = app.test_client().get("/")

    assert b"Quality Control via the FAIR Champion Benchmark" in r.data
    assert b'href="https://champion.example/algorithms/abc123"' in r.data
    assert b'const CHAMPION_ALGORITHM_ENDPOINT = "https://champion.example/assess/algorithm/d/abc123";' in r.data
    assert b"<!--CHAMPION_QC_FOOTER-->" not in r.data


def test_index_page_injects_configured_branding(mocker):
    mocker.patch(
        "lean_fdp_index.app.branding.load_branding",
        return_value={"logo_html": '<img src="/assets/logo.png" class="project-logo">', "footer_html": "<p>Grant XYZ</p>"},
    )
    app = create_app(Mock(), api_key="test-key")
    app.testing = True

    r = app.test_client().get("/")

    assert b'<img src="/assets/logo.png" class="project-logo">' in r.data
    assert b"<p>Grant XYZ</p>" in r.data
    assert b"<!--BRANDING_LOGO-->" not in r.data
    assert b"<!--BRANDING_FOOTER-->" not in r.data


def test_assets_route_serves_file(tmp_path, mocker):
    (tmp_path / "logo.png").write_bytes(b"fake-image-bytes")
    mocker.patch.dict("os.environ", {"LEAN_FDP_INDEX_ASSETS_DIR": str(tmp_path)})
    app = create_app(Mock(), api_key="test-key")
    app.testing = True

    r = app.test_client().get("/assets/logo.png")

    assert r.status_code == 200
    assert r.data == b"fake-image-bytes"


def test_assets_route_404s_when_dir_missing(mocker):
    mocker.patch.dict("os.environ", {"LEAN_FDP_INDEX_ASSETS_DIR": "/no/such/dir"})
    app = create_app(Mock(), api_key="test-key")
    app.testing = True

    r = app.test_client().get("/assets/logo.png")

    assert r.status_code == 404


def test_assets_route_404s_for_missing_file(tmp_path, mocker):
    mocker.patch.dict("os.environ", {"LEAN_FDP_INDEX_ASSETS_DIR": str(tmp_path)})
    app = create_app(Mock(), api_key="test-key")
    app.testing = True

    r = app.test_client().get("/assets/nope.png")

    assert r.status_code == 404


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
    mock_list.assert_called_once_with(mocker.ANY, limit=2, offset=10, sort="title", order="asc", q=None)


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
    mock_list.assert_called_once_with(mocker.ANY, limit=50, offset=0, sort="type", order="desc", q=None)


def test_list_entries_passes_search_query_through(client, mocker):
    mock_list = mocker.patch("lean_fdp_index.app.registry.list_entries", return_value=[])
    mock_count = mocker.patch("lean_fdp_index.app.registry.count_entries", return_value=0)

    r = client.get("/entries?q=beacon")

    assert r.status_code == 200
    mock_list.assert_called_once_with(mocker.ANY, limit=50, offset=0, sort="title", order="asc", q="beacon")
    mock_count.assert_called_once_with(mocker.ANY, q="beacon")


def test_list_entries_blank_query_is_treated_as_no_search(client, mocker):
    mock_list = mocker.patch("lean_fdp_index.app.registry.list_entries", return_value=[])
    mocker.patch("lean_fdp_index.app.registry.count_entries", return_value=0)

    r = client.get("/entries?q=")

    assert r.status_code == 200
    mock_list.assert_called_once_with(mocker.ANY, limit=50, offset=0, sort="title", order="asc", q=None)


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
