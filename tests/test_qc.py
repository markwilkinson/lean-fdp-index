import rdflib

from frugal_fdp_index import qc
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


def test_healthy_catalog_with_live_dataservice_is_accepted(load_backup_graph, fake_url_checker):
    graph = load_backup_graph("d822792e-fcb9-47d6-8c65-8481cf471c22")
    checker = fake_url_checker({"https://fdp.eatris.eu": (True, "HTTP 200")})

    report = qc.run_qc(graph, EATRIS_CATALOG_URI, url_checker=checker)

    # Real finding (2026-10-24): eatris's DataService is alive but has no dcterms:type,
    # so it's invisible to the VP Portal's vp_level2_query.sparql regardless of liveness -
    # accept-with-warning, not a clean accept.
    assert report.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    assert len(report.warnings) == 1
    assert "has no dcterms:type" in report.warnings[0]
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
    # Dead AND missing dcterms:type are two independent defects - this DataService also
    # lacks a type, which is reported regardless of liveness, so both warnings fire.
    assert len(report.warnings) == 2
    assert any("connection refused" in w for w in report.warnings)
    assert any("has no dcterms:type" in w for w in report.warnings)


def test_dataservice2_convention_checks_landing_page_when_no_endpoint(load_backup_graph, fake_url_checker):
    graph = load_backup_graph("980b63ff-5548-4bd9-aed5-d06dc52f58f6")
    checker = fake_url_checker({"https://data.wikipathways.org/20260810/": (True, "HTTP 200")})

    report = qc.run_qc(graph, WIKIPATHWAYS_DATASERVICE_URI, url_checker=checker)

    # Real finding: this DataService2-style service is alive but also has no dcterms:type,
    # so (same as eatris above) it's accept-with-warning, not a clean accept.
    assert report.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    check = report.dataservice_checks[0]
    assert check.checked_field.startswith("landingPage")
    assert check.checked_url == "https://data.wikipathways.org/20260810/"
    assert check.alive is True
    assert check.has_type is False


def test_dataservice_with_neither_endpoint_nor_landing_page_is_malformed(load_backup_graph):
    graph = load_backup_graph(MOLGENIS_UUID)

    report = qc.run_qc(graph, MOLGENIS_MALFORMED_DATASERVICE_URI, url_checker=lambda u: (True, "HTTP 200"))

    malformed = [c for c in report.dataservice_checks if c.iri == MOLGENIS_MALFORMED_DATASERVICE_URI]
    assert malformed, "expected the malformed DataService to be found and reported"
    assert malformed[0].alive is False
    assert "malformed" in malformed[0].detail
    assert report.verdict == qc.Verdict.ACCEPT_WITH_WARNING
