from unittest.mock import Mock

from lean_fdp_index import champion_qc, fetch, ingest, qc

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

# A Catalog whose dcat:dataset points at a URI with NO triples of its own in this
# document - a reference-implementation-style pointer, not a bundle.
CATALOG_WITH_POINTER = """
@prefix dcat: <http://www.w3.org/ns/dcat#> .
@prefix dct: <http://purl.org/dc/terms/> .

<https://example.org/catalog/1> a dcat:Catalog ;
    dct:title "Test Catalog" ;
    dcat:dataset <https://example.org/dataset/1> .
"""

DATASET_DOCUMENT = """
@prefix dcat: <http://www.w3.org/ns/dcat#> .
@prefix dct: <http://purl.org/dc/terms/> .

<https://example.org/dataset/1> a dcat:Dataset ;
    dct:title "Test Dataset" .
"""

# The fetched address (http://1.2.3.4:7070/) describes a different resource entirely -
# a real pattern (w3id.org persistent identifiers) covered by decision #16.
ISDEFINEDBY_TURTLE = """
@prefix dcat: <http://www.w3.org/ns/dcat#> .
@prefix dct: <http://purl.org/dc/terms/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix fdp: <https://w3id.org/fdp/fdp-o#> .

<https://w3id.org/real-pid> a dcat:Resource, dcat:DataService, fdp:FAIRDataPoint ;
    dct:title "Real FDP" ;
    rdfs:isDefinedBy <http://1.2.3.4:7070/> .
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
    assert result.resource_type == "Catalog"
    called_uris = [call.args[0] for call in store.put_graph.call_args_list]
    assert called_uris == ["https://example.org/catalog/1", "https://example.org/service/1"]


def test_description_is_extracted_and_passed_to_registry(mocker):
    turtle = TURTLE.replace(
        'dct:title "Test Catalog" ;',
        'dct:title "Test Catalog" ;\n    dct:description "A catalog of example data." ;',
    )
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(turtle, "turtle"))
    store = _mock_store()
    mock_upsert = mocker.patch("lean_fdp_index.ingest.registry.upsert_on_success")

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    assert result.description == "A catalog of example data."
    mock_upsert.assert_any_call(
        store, "https://example.org/catalog/1", "https://example.org/catalog/1",
        mocker.ANY, mocker.ANY, title="Test Catalog", resource_type="Catalog",
        description="A catalog of example data.",
    )


def test_isdefinedby_fallback_resolves_identity_and_warns(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(ISDEFINEDBY_TURTLE, "turtle"))
    store = _mock_store()
    checker = lambda u: (True, "HTTP 200")

    result = ingest.ingest("http://1.2.3.4:7070/", "http://1.2.3.4:7070/", store, checker)

    assert result.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    assert any("isDefinedBy" in w for w in result.report.warnings)
    called_uris = [call.args[0] for call in store.put_graph.call_args_list]
    assert called_uris[0] == "https://w3id.org/real-pid"
    stored_turtle = store.put_graph.call_args_list[0].args[1]
    assert "isDefinedBy" in stored_turtle


def test_bundled_entity_resource_type_is_captured(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(TURTLE, "turtle"))
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    assert len(result.discovered) == 1
    assert result.discovered[0].resource_type == "DataService"


def test_fdp_root_falls_back_to_fdp_fairdatapoint_label(mocker):
    """A real reference-implementation FDP root is typically typed fdp:FAIRDataPoint,
    not any of the 4 core DCAT types - confirmed live against the real Duchenne FDP."""
    fdp_doc = """
    @prefix dct: <http://purl.org/dc/terms/> .
    @prefix fdp: <https://w3id.org/fdp/fdp-o#> .

    <https://example.org/fdp> a fdp:FAIRDataPoint ;
        dct:title "Example FDP" .
    """
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(fdp_doc, "turtle"))
    store = _mock_store()

    result = ingest.ingest("https://example.org/fdp", "https://example.org/fdp", store)

    assert result.resource_type == "FAIRDataPoint"


def test_bundled_dataservice_is_split_into_its_own_graph(mocker):
    """The DataService in TURTLE is already described inline (bundled) - no extra
    fetch needed, but it still gets its own named graph + registry entry (decision #1/
    #3, revised 2026-10-30), duplicating its slice of the data."""
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(TURTLE, "turtle"))
    store = _mock_store()
    checker = lambda u: (True, "HTTP 200")

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store, checker)

    assert len(result.discovered) == 1
    assert result.discovered[0].uri == "https://example.org/service/1"
    assert result.discovered[0].title == "Test Service"

    service_call = next(c for c in store.put_graph.call_args_list if c.args[0] == "https://example.org/service/1")
    assert "Test Service" in service_call.args[1]
    # Catalog's own stored document is unreduced - still contains the full original,
    # including the now-also-split-out service.
    catalog_call = next(c for c in store.put_graph.call_args_list if c.args[0] == "https://example.org/catalog/1")
    assert "service/1" in catalog_call.args[1]


def test_accept_with_warning_still_loads_into_store(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(TURTLE, "turtle"))
    store = _mock_store()
    checker = lambda u: (False, "connection refused")

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store, checker)

    assert result.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    assert store.put_graph.call_count == 2


def test_pointer_to_undescribed_uri_is_fetched_separately(mocker):
    fetches = {
        "https://example.org/catalog/1": (CATALOG_WITH_POINTER, "turtle"),
        "https://example.org/dataset/1": (DATASET_DOCUMENT, "turtle"),
    }
    mock_fetch = mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", side_effect=lambda u: fetches[u])
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    assert mock_fetch.call_count == 2
    mock_fetch.assert_any_call("https://example.org/catalog/1")
    mock_fetch.assert_any_call("https://example.org/dataset/1")

    called_uris = {c.args[0] for c in store.put_graph.call_args_list}
    assert called_uris == {"https://example.org/catalog/1", "https://example.org/dataset/1"}

    assert len(result.discovered) == 1
    assert result.discovered[0].uri == "https://example.org/dataset/1"
    assert result.discovered[0].verdict == qc.Verdict.ACCEPT

    # The cross-document link is normalized the same way as an in-document one -
    # decision #3's dct:hasPart convention, now also applied across traversal fetches.
    catalog_call = next(c for c in store.put_graph.call_args_list if c.args[0] == "https://example.org/catalog/1")
    assert "hasPart" in catalog_call.args[1]


def test_traversal_skips_a_failed_child_without_failing_the_parent(mocker):
    fetches = {"https://example.org/catalog/1": (CATALOG_WITH_POINTER, "turtle")}
    mocker.patch(
        "lean_fdp_index.ingest.fetch.fetch_rdf",
        side_effect=lambda u: fetches[u] if u in fetches else (_ for _ in ()).throw(
            fetch.FetchError("could not retrieve RDF: connection refused")
        ),
    )
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    # Not REJECT - the parent itself is fine; it gets a warning noting that one of its
    # own discovered sub-resources didn't make it in (see ingest()'s parent-notification
    # logic), not a rejection of its own.
    assert result.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    assert any("1 discovered sub-resource" in w for w in result.report.warnings)
    assert len(result.discovered) == 1
    assert result.discovered[0].uri == "https://example.org/dataset/1"
    assert result.discovered[0].verdict == qc.Verdict.REJECT
    assert "connection refused" in result.discovered[0].reason


def test_severe_failure_never_touches_store(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(TURTLE, "turtle"))
    mock_log = mocker.patch("lean_fdp_index.ingest.failure_log.log_failure")
    store = _mock_store()

    result = ingest.ingest("https://not-in-the-graph.example/", "https://example.org/catalog/1", store)

    assert result.verdict == qc.Verdict.REJECT
    store.put_graph.assert_not_called()
    mock_log.assert_called_once()
    assert mock_log.call_args.args[0] == "https://example.org/catalog/1"


def test_fetch_error_is_rejected_without_touching_store(mocker):
    mocker.patch(
        "lean_fdp_index.ingest.fetch.fetch_rdf",
        side_effect=fetch.FetchError("could not retrieve RDF: connection refused"),
    )
    mock_log = mocker.patch("lean_fdp_index.ingest.failure_log.log_failure")
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://dead.example/", store)

    assert result.verdict == qc.Verdict.REJECT
    assert result.error is not None
    store.put_graph.assert_not_called()
    mock_log.assert_called_once_with("https://dead.example/", result.error, mocker.ANY)


def test_unparseable_rdf_is_rejected(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=("this is not valid turtle {{{", "turtle"))
    mock_log = mocker.patch("lean_fdp_index.ingest.failure_log.log_failure")
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    assert result.verdict == qc.Verdict.REJECT
    assert "unparseable" in result.error
    store.put_graph.assert_not_called()
    mock_log.assert_called_once_with("https://example.org/catalog/1", result.error, mocker.ANY)


def test_traversal_discovered_child_failure_is_also_logged(mocker):
    """The rolling failure log must capture rejections no matter where they happen -
    a direct registration, or a sub-resource that only turned up via traversal."""
    fetches = {"https://example.org/catalog/1": (CATALOG_WITH_POINTER, "turtle")}
    mocker.patch(
        "lean_fdp_index.ingest.fetch.fetch_rdf",
        side_effect=lambda u: fetches[u] if u in fetches else (_ for _ in ()).throw(
            fetch.FetchError("could not retrieve RDF: connection refused")
        ),
    )
    mock_log = mocker.patch("lean_fdp_index.ingest.failure_log.log_failure")
    store = _mock_store()

    ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    mock_log.assert_called_once()
    assert mock_log.call_args.args[0] == "https://example.org/dataset/1"
    assert "connection refused" in mock_log.call_args.args[1]


def test_champion_mandatory_failure_rejects_the_entity(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(TURTLE, "turtle"))
    mocker.patch("lean_fdp_index.ingest.champion_qc.load_qc_config", return_value=mocker.sentinel.config)
    mocker.patch(
        "lean_fdp_index.ingest.champion_qc.run_champion_qc",
        return_value=champion_qc.ChampionQcResult(
            verdict_override=qc.Verdict.REJECT, warning="C1 failed: no title (guidance: https://x/g)"
        ),
    )
    mock_log = mocker.patch("lean_fdp_index.ingest.failure_log.log_failure")
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    assert result.verdict == qc.Verdict.REJECT
    store.put_graph.assert_not_called()
    mock_log.assert_called_once_with(
        "https://example.org/catalog/1", "C1 failed: no title (guidance: https://x/g)", mocker.ANY
    )


def test_champion_warn_failure_accepts_with_warning(mocker):
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", return_value=(TURTLE, "turtle"))
    mocker.patch("lean_fdp_index.ingest.champion_qc.load_qc_config", return_value=mocker.sentinel.config)
    mocker.patch(
        "lean_fdp_index.ingest.champion_qc.run_champion_qc",
        return_value=champion_qc.ChampionQcResult(warning="C2 failed: dead endpoint (guidance: https://x/g)"),
    )
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    assert result.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    assert "C2 failed: dead endpoint (guidance: https://x/g)" in result.report.warnings


def test_rejected_discovered_child_leaves_a_notice_on_the_parent(mocker):
    """A mandatory Champion rejection on a traversal-discovered child must not reject
    (or silently hide from) the parent that discovered it - the parent still registers,
    but picks up a warning noting that something it pointed at didn't make it in, since
    fire-and-forget registration gives the publisher no other way to find out."""
    fetches = {
        "https://example.org/catalog/1": (CATALOG_WITH_POINTER, "turtle"),
        "https://example.org/dataset/1": (DATASET_DOCUMENT, "turtle"),
    }
    mocker.patch("lean_fdp_index.ingest.fetch.fetch_rdf", side_effect=lambda u: fetches[u])
    mocker.patch("lean_fdp_index.ingest.champion_qc.load_qc_config", return_value=mocker.sentinel.config)

    def fake_champion(graph, uri, config, timeout=60):
        if uri == "https://example.org/dataset/1":
            return champion_qc.ChampionQcResult(verdict_override=qc.Verdict.REJECT, warning="C1 failed: no title")
        return champion_qc.ChampionQcResult()

    mocker.patch("lean_fdp_index.ingest.champion_qc.run_champion_qc", side_effect=fake_champion)
    store = _mock_store()

    result = ingest.ingest("https://example.org/catalog/1", "https://example.org/catalog/1", store)

    assert result.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    assert any("1 discovered sub-resource" in w for w in result.report.warnings)
    assert result.discovered[0].verdict == qc.Verdict.REJECT
    assert result.discovered[0].reason == "C1 failed: no title"
    # The parent's own registry row is upserted twice here - once early, once again
    # with the notice - both using the real upsert_on_success, not a second mechanism.
    assert store.put_graph.call_count == 1  # only the parent's own graph, not the rejected child's
