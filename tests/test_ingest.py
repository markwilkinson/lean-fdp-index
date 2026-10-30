from unittest.mock import Mock

from lean_fdp_index import fetch, ingest, qc

TURTLE = """
@prefix dcat: <http://www.w3.org/ns/dcat#> .
@prefix dct: <http://purl.org/dc/terms/> .

<https://example.org/catalog/1> a dcat:Catalog ;
    dct:title "Test Catalog" ;
    dcat:service <https://example.org/service/1> .

<https://example.org/service/1> a dcat:DataService ;
    dct:title "Test Service" ;
    dct:type <https://w3id.org/ejp-rd/vocabulary#VPBeacon2_individuals> ;
    dcat:endpointURL <https://example.org/service/1/endpoint> .
"""


def _mock_store():
    store = Mock()
    return store


def test_accept_path_loads_into_store(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(TURTLE, "turtle"))
    store = _mock_store()
    checker = lambda u: (True, "HTTP 200")

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store, checker)

    assert result.verdict == qc.Verdict.ACCEPT
    assert result.title == "Test Catalog"
    store.put_graph.assert_called_once()
    called_uri, called_turtle = store.put_graph.call_args.args
    assert called_uri == "https://example.org/catalog/1"
    assert "service/1" in called_turtle


def test_accept_with_warning_still_loads_into_store(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(TURTLE, "turtle"))
    store = _mock_store()
    checker = lambda u: (False, "connection refused")

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store, checker)

    assert result.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    store.put_graph.assert_called_once()


def test_severe_failure_never_touches_store(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(TURTLE, "turtle"))
    store = _mock_store()

    result = ingest.ingest("https://not-in-the-graph.example/", "https://example.org/catalog/1", store)

    assert result.verdict == qc.Verdict.REJECT
    store.put_graph.assert_not_called()


def test_fetch_error_is_rejected_without_touching_store(mocker):
    mocker.patch(
        "lean_fdp_index.ingest.fetch.fetch_rdf",
        side_effect=fetch.FetchError("could not retrieve RDF: connection refused"),
    )
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://dead.example/", store)

    assert result.verdict == qc.Verdict.REJECT
    assert result.error is not None
    store.put_graph.assert_not_called()


def test_unparseable_rdf_is_rejected(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=("this is not valid turtle {{{", "turtle"))
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    assert result.verdict == qc.Verdict.REJECT
    assert "unparseable" in result.error
    store.put_graph.assert_not_called()
