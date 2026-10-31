import rdflib

from lean_fdp_index import qc
from tests.conftest import (
    EATRIS_CATALOG_URI,
    MIXED_DEAD_CATALOG_URI,
    MIXED_DEAD_DATASERVICE_URI,
    MOLGENIS_MALFORMED_DATASERVICE_URI,
    MOLGENIS_UUID,
    WIKIPATHWAYS_DATASERVICE_URI,
)


def test_empty_graph_is_rejected():
    report = qc.run_qc(rdflib.Graph(), "https://example.org/anything", url_checker=lambda u: (True, "x"))
    assert report.verdict == qc.Verdict.REJECT
    assert "empty" in report.reason


def test_unregistered_uri_is_rejected(load_backup_graph):
    graph = load_backup_graph("d822792e-fcb9-47d6-8c65-8481cf471c22")
    report = qc.run_qc(graph, "https://not-actually-in-this-graph.example/", url_checker=lambda u: (True, "x"))
    assert report.verdict == qc.Verdict.REJECT
    assert "not described" in report.reason


def test_resolve_canonical_uri_returns_input_when_already_described():
    graph = rdflib.Graph()
    graph.add((rdflib.URIRef("https://real.example/fdp"), rdflib.RDF.type, rdflib.URIRef("x:Thing")))
    assert qc.resolve_canonical_uri(graph, "https://real.example/fdp", "https://real.example/fdp") == "https://real.example/fdp"


def test_resolve_canonical_uri_follows_isdefinedby_uriref():
    graph = rdflib.Graph()
    graph.add((
        rdflib.URIRef("https://w3id.org/real-pid"),
        rdflib.RDFS.isDefinedBy,
        rdflib.URIRef("http://1.2.3.4:7070/"),
    ))
    assert qc.resolve_canonical_uri(graph, "http://1.2.3.4:7070", "http://1.2.3.4:7070/") == "https://w3id.org/real-pid"


def test_resolve_canonical_uri_follows_isdefinedby_anyuri_literal():
    """Real-world form seen in the wild (FDP-Index-Proxy's own proxied output) -
    isDefinedBy as an xsd:anyURI-typed literal, not a URIRef."""
    graph = rdflib.Graph()
    graph.add((
        rdflib.URIRef("https://w3id.org/real-pid"),
        rdflib.RDFS.isDefinedBy,
        rdflib.Literal("http://1.2.3.4:7070/", datatype=rdflib.XSD.anyURI),
    ))
    assert qc.resolve_canonical_uri(graph, "http://1.2.3.4:7070", "http://1.2.3.4:7070/") == "https://w3id.org/real-pid"


def test_resolve_canonical_uri_rejects_with_no_isdefinedby_claim():
    graph = rdflib.Graph()
    graph.add((rdflib.URIRef("https://w3id.org/real-pid"), rdflib.RDF.type, rdflib.URIRef("x:Thing")))
    assert qc.resolve_canonical_uri(graph, "http://1.2.3.4:7070", "http://1.2.3.4:7070/") is None


def test_resolve_canonical_uri_rejects_ambiguous_multiple_claims():
    graph = rdflib.Graph()
    graph.add((rdflib.URIRef("https://w3id.org/pid-a"), rdflib.RDFS.isDefinedBy, rdflib.URIRef("http://1.2.3.4:7070/")))
    graph.add((rdflib.URIRef("https://w3id.org/pid-b"), rdflib.RDFS.isDefinedBy, rdflib.URIRef("http://1.2.3.4:7070/")))
    assert qc.resolve_canonical_uri(graph, "http://1.2.3.4:7070", "http://1.2.3.4:7070/") is None


def test_healthy_catalog_with_live_dataservice_is_accepted(load_backup_graph, fake_url_checker, fake_beacon_checker):
    graph = load_backup_graph("d822792e-fcb9-47d6-8c65-8481cf471c22")
    checker = fake_url_checker({"https://fdp.eatris.eu": (True, "HTTP 200")})

    report = qc.run_qc(graph, EATRIS_CATALOG_URI, url_checker=checker, beacon_checker=fake_beacon_checker())

    # Real finding (2026-10-24): eatris's DataService is alive but has no dcterms:type.
    # Missing dcterms:type is deliberately low-severity (plain DCAT commonly omits it, and
    # it's still valid DCAT) - a notice, not a warning, so this is still a clean accept.
    assert report.verdict == qc.Verdict.ACCEPT
    assert not report.warnings
    assert len(report.notices) == 1
    assert "has no dcterms:type" in report.notices[0]
    assert len(report.dataservice_checks) == 1
    ds_check = report.dataservice_checks[0]
    assert ds_check.alive is True
    assert ds_check.has_title is True
    assert ds_check.has_type is False


def test_fully_clean_dataservice_is_accepted_with_no_warnings(fake_url_checker):
    graph = rdflib.Graph()
    graph.parse(data="""
    @prefix dcat: <http://www.w3.org/ns/dcat#> .
    @prefix dct: <http://purl.org/dc/terms/> .
    <https://example.org/service/1> a dcat:DataService ;
        dct:title "A clean service" ;
        dct:type <https://w3id.org/ejp-rd/vocabulary#VPBeacon2_individuals> ;
        dcat:endpointURL <https://example.org/service/1/endpoint> .
    """, format="turtle")
    checker = fake_url_checker({"https://example.org/service/1/endpoint": (True, "HTTP 200")})

    report = qc.run_qc(graph, "https://example.org/service/1", url_checker=checker)

    assert report.verdict == qc.Verdict.ACCEPT
    assert not report.warnings
    assert report.dataservice_checks[0].has_title is True
    assert report.dataservice_checks[0].has_type is True


def test_catalog_with_dead_dataservice_is_accepted_with_warning(load_backup_graph, fake_url_checker):
    graph = load_backup_graph("bd9320cf-000d-4a9b-aad4-4ab4840571dc")
    checker = fake_url_checker({MIXED_DEAD_DATASERVICE_URI: (False, "connection refused")})

    report = qc.run_qc(graph, MIXED_DEAD_CATALOG_URI, url_checker=checker)

    assert report.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    # Dead is a real warning. Missing dcterms:type is a separate, low-severity notice
    # (not a warning) - this DataService also lacks a type, reported regardless of
    # liveness, but it doesn't add to the warnings count.
    assert len(report.warnings) == 1
    assert "connection refused" in report.warnings[0]
    assert len(report.notices) == 1
    assert "has no dcterms:type" in report.notices[0]


def test_dataservice2_convention_checks_landing_page_when_no_endpoint(
    load_backup_graph, fake_url_checker, fake_beacon_checker
):
    graph = load_backup_graph("980b63ff-5548-4bd9-aed5-d06dc52f58f6")
    checker = fake_url_checker({"https://data.wikipathways.org/20260810/": (True, "HTTP 200")})

    report = qc.run_qc(
        graph, WIKIPATHWAYS_DATASERVICE_URI, url_checker=checker, beacon_checker=fake_beacon_checker()
    )

    # Real finding: this DataService2-style service is alive but also has no dcterms:type -
    # same low-severity notice treatment as eatris above, still a clean accept.
    assert report.verdict == qc.Verdict.ACCEPT
    check = report.dataservice_checks[0]
    assert check.checked_field.startswith("landingPage")
    assert check.checked_url == "https://data.wikipathways.org/20260810/"
    assert check.alive is True
    assert check.has_type is False
    assert len(report.notices) == 1


def test_undeclared_beacon_gets_a_specific_notice(fake_url_checker, fake_beacon_checker):
    graph = rdflib.Graph()
    graph.parse(data="""
    @prefix dcat: <http://www.w3.org/ns/dcat#> .
    @prefix dct: <http://purl.org/dc/terms/> .
    <https://example.org/mystery-service> a dcat:DataService ;
        dct:title "Some generic service" ;
        dcat:endpointURL <https://example.org/mystery-service/endpoint> .
    """, format="turtle")
    url_checker = fake_url_checker({"https://example.org/mystery-service/endpoint": (True, "HTTP 200")})
    beacon_checker = fake_beacon_checker({
        "https://example.org/mystery-service/endpoint": (True, "response contains a beaconId field"),
    })

    report = qc.run_qc(
        graph, "https://example.org/mystery-service", url_checker=url_checker, beacon_checker=beacon_checker
    )

    # Confirmed-by-probing beats the generic missing-type notice - more specific, more useful.
    assert report.verdict == qc.Verdict.ACCEPT
    assert len(report.notices) == 1
    assert "You are registering a beacon without declaring it" in report.notices[0]
    assert "beaconId" in report.notices[0]
    assert report.dataservice_checks[0].looks_like_beacon is True


def test_declared_beacon_is_never_probed(fake_url_checker, mocker):
    graph = rdflib.Graph()
    graph.parse(data="""
    @prefix dcat: <http://www.w3.org/ns/dcat#> .
    @prefix dct: <http://purl.org/dc/terms/> .
    <https://example.org/real-beacon> a dcat:DataService ;
        dct:title "A properly declared beacon" ;
        dct:type <https://w3id.org/ejp-rd/vocabulary#VPBeacon2_individuals> ;
        dcat:endpointURL <https://example.org/real-beacon/endpoint> .
    """, format="turtle")
    url_checker = fake_url_checker({"https://example.org/real-beacon/endpoint": (True, "HTTP 200")})
    mock_beacon_checker = mocker.Mock()

    report = qc.run_qc(
        graph, "https://example.org/real-beacon", url_checker=url_checker, beacon_checker=mock_beacon_checker
    )

    assert report.verdict == qc.Verdict.ACCEPT
    assert not report.notices
    mock_beacon_checker.assert_not_called()


def test_dead_dataservice_is_never_probed(fake_url_checker, mocker):
    graph = rdflib.Graph()
    graph.parse(data="""
    @prefix dcat: <http://www.w3.org/ns/dcat#> .
    @prefix dct: <http://purl.org/dc/terms/> .
    <https://example.org/dead-service> a dcat:DataService ;
        dct:title "A dead service" ;
        dcat:endpointURL <https://example.org/dead-service/endpoint> .
    """, format="turtle")
    url_checker = fake_url_checker({"https://example.org/dead-service/endpoint": (False, "connection refused")})
    mock_beacon_checker = mocker.Mock()

    qc.run_qc(
        graph, "https://example.org/dead-service", url_checker=url_checker, beacon_checker=mock_beacon_checker
    )

    mock_beacon_checker.assert_not_called()


def test_dataservice_with_neither_endpoint_nor_landing_page_is_malformed(load_backup_graph):
    graph = load_backup_graph(MOLGENIS_UUID)

    report = qc.run_qc(graph, MOLGENIS_MALFORMED_DATASERVICE_URI, url_checker=lambda u: (True, "HTTP 200"))

    malformed = [c for c in report.dataservice_checks if c.iri == MOLGENIS_MALFORMED_DATASERVICE_URI]
    assert malformed, "expected the malformed DataService to be found and reported"
    assert malformed[0].alive is False
    assert "malformed" in malformed[0].detail
    assert report.verdict == qc.Verdict.ACCEPT_WITH_WARNING
