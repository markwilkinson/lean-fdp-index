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

    assert report.verdict == qc.Verdict.ACCEPT
    assert not report.warnings
    assert len(report.dataservice_checks) == 1
    assert report.dataservice_checks[0].alive is True


def test_catalog_with_dead_dataservice_is_accepted_with_warning(load_backup_graph, fake_url_checker):
    graph = load_backup_graph("bd9320cf-000d-4a9b-aad4-4ab4840571dc")
    checker = fake_url_checker({MIXED_DEAD_DATASERVICE_URI: (False, "connection refused")})

    report = qc.run_qc(graph, MIXED_DEAD_CATALOG_URI, url_checker=checker)

    assert report.verdict == qc.Verdict.ACCEPT_WITH_WARNING
    assert len(report.warnings) == 1
    assert "connection refused" in report.warnings[0]


def test_dataservice2_convention_checks_landing_page_when_no_endpoint(load_backup_graph, fake_url_checker):
    graph = load_backup_graph("980b63ff-5548-4bd9-aed5-d06dc52f58f6")
    checker = fake_url_checker({"https://data.wikipathways.org/20260810/": (True, "HTTP 200")})

    report = qc.run_qc(graph, WIKIPATHWAYS_DATASERVICE_URI, url_checker=checker)

    assert report.verdict == qc.Verdict.ACCEPT
    check = report.dataservice_checks[0]
    assert check.checked_field.startswith("landingPage")
    assert check.checked_url == "https://data.wikipathways.org/20260810/"


def test_dataservice_with_neither_endpoint_nor_landing_page_is_malformed(load_backup_graph):
    graph = load_backup_graph(MOLGENIS_UUID)

    report = qc.run_qc(graph, MOLGENIS_MALFORMED_DATASERVICE_URI, url_checker=lambda u: (True, "HTTP 200"))

    malformed = [c for c in report.dataservice_checks if c.iri == MOLGENIS_MALFORMED_DATASERVICE_URI]
    assert malformed, "expected the malformed DataService to be found and reported"
    assert malformed[0].alive is False
    assert "malformed" in malformed[0].detail
    assert report.verdict == qc.Verdict.ACCEPT_WITH_WARNING
