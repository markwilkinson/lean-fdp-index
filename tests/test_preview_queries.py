import json

from lean_fdp_index import preview_queries


def test_load_preview_queries_returns_empty_when_env_var_unset(monkeypatch):
    monkeypatch.delenv("LEAN_FDP_INDEX_PREVIEW_QUERIES", raising=False)
    assert preview_queries.load_preview_queries() == []


def test_load_preview_queries_returns_empty_when_file_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("LEAN_FDP_INDEX_PREVIEW_QUERIES", str(tmp_path / "nope.json"))
    assert preview_queries.load_preview_queries() == []


def test_load_preview_queries_returns_empty_on_bad_json(monkeypatch, tmp_path):
    f = tmp_path / "queries.json"
    f.write_text("not json")
    monkeypatch.setenv("LEAN_FDP_INDEX_PREVIEW_QUERIES", str(f))
    assert preview_queries.load_preview_queries() == []


def test_load_preview_queries_skips_incomplete_entries(monkeypatch, tmp_path):
    f = tmp_path / "queries.json"
    f.write_text(json.dumps([
        {"id": "l1", "label": "L1", "sparql": "SELECT * WHERE { ?s ?p ?o }"},
        {"id": "missing-sparql", "label": "Bad"},
        "not even a dict",
    ]))
    monkeypatch.setenv("LEAN_FDP_INDEX_PREVIEW_QUERIES", str(f))

    result = preview_queries.load_preview_queries()

    assert len(result) == 1
    assert result[0]["id"] == "l1"


def test_sparql_results_to_csv_basic():
    results = {
        "head": {"vars": ["resource", "title"]},
        "results": {
            "bindings": [
                {"resource": {"value": "https://x/1"}, "title": {"value": "A"}},
                {"resource": {"value": "https://x/2"}, "title": {"value": "B"}},
            ]
        },
    }

    csv_text = preview_queries.sparql_results_to_csv(results)

    assert csv_text.splitlines() == ["resource,title", "https://x/1,A", "https://x/2,B"]


def test_sparql_results_to_csv_handles_unbound_optional_vars():
    results = {
        "head": {"vars": ["resource", "logo"]},
        "results": {"bindings": [{"resource": {"value": "https://x/1"}}]},
    }

    csv_text = preview_queries.sparql_results_to_csv(results)

    assert csv_text.splitlines() == ["resource,logo", "https://x/1,"]
