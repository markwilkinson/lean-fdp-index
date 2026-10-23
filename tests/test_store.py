import os

import pytest

from requests.auth import HTTPDigestAuth

from frugal_fdp_index.store import VirtuosoError, VirtuosoStore


class FakeResponse:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text


def test_put_graph_sends_turtle_to_graph_crud_endpoint(mocker):
    mock_put = mocker.patch("frugal_fdp_index.store.requests.put", return_value=FakeResponse(201))
    store = VirtuosoStore("http://localhost:8890", auth=("dba", "secret"))

    store.put_graph("https://example.org/catalog/1", "<a> <b> <c> .")

    mock_put.assert_called_once()
    args, kwargs = mock_put.call_args
    assert args[0] == "http://localhost:8890/sparql-graph-crud-auth"
    assert kwargs["params"] == {"graph-uri": "https://example.org/catalog/1"}
    assert isinstance(kwargs["auth"], HTTPDigestAuth)
    assert kwargs["auth"].username == "dba"
    assert kwargs["auth"].password == "secret"
    assert kwargs["headers"]["Content-Type"] == "text/turtle"


def test_put_graph_raises_on_unexpected_status(mocker):
    mocker.patch("frugal_fdp_index.store.requests.put", return_value=FakeResponse(500, "boom"))
    store = VirtuosoStore("http://localhost:8890")

    with pytest.raises(VirtuosoError):
        store.put_graph("https://example.org/catalog/1", "<a> <b> <c> .")


def test_delete_graph_treats_404_as_success(mocker):
    mocker.patch("frugal_fdp_index.store.requests.delete", return_value=FakeResponse(404))
    store = VirtuosoStore("http://localhost:8890")

    store.delete_graph("https://example.org/catalog/1")  # should not raise


def test_sparql_select_hits_public_endpoint_with_json_format(mocker):
    mock_get = mocker.patch(
        "frugal_fdp_index.store.requests.get",
        return_value=type("R", (), {"status_code": 200, "json": lambda self: {"results": {}}})(),
    )
    store = VirtuosoStore("http://localhost:8890")

    store.sparql_select("SELECT * WHERE { ?s ?p ?o }")

    args, kwargs = mock_get.call_args
    assert args[0] == "http://localhost:8890/sparql"
    assert kwargs["params"]["format"] == "application/sparql-results+json"


@pytest.mark.integration
def test_against_real_virtuoso():
    base_url = os.environ.get("FRUGAL_FDP_INDEX_TEST_VIRTUOSO_URL")
    if not base_url:
        pytest.skip("set FRUGAL_FDP_INDEX_TEST_VIRTUOSO_URL to run against a real Virtuoso instance")

    store = VirtuosoStore(base_url, auth=("dba", os.environ.get("FRUGAL_FDP_INDEX_TEST_VIRTUOSO_PASSWORD", "dba")))
    graph_uri = "https://example.org/frugal-fdp-index-test/smoke-test"
    store.put_graph(graph_uri, f"<{graph_uri}> <http://purl.org/dc/terms/title> \"smoke test\" .")

    result = store.sparql_select(f"SELECT * WHERE {{ GRAPH <{graph_uri}> {{ ?s ?p ?o }} }}")
    assert result["results"]["bindings"]

    store.delete_graph(graph_uri)
