from dataclasses import dataclass

import rdflib
from rdflib.namespace import DCTERMS

from . import beacon, fetch, normalize, qc


@dataclass
class IngestResult:
    verdict: qc.Verdict
    report: qc.QcReport | None = None
    error: str | None = None
    triples_normalized: int = 0
    title: str | None = None


def ingest(
    uri: str,
    url: str,
    store,
    url_checker: qc.UrlChecker = fetch.check_url_liveness,
    beacon_checker: qc.BeaconChecker = beacon.probe_looks_like_beacon,
) -> IngestResult:
    try:
        text, fmt = fetch.fetch_rdf(url)
    except fetch.FetchError as ex:
        return IngestResult(verdict=qc.Verdict.REJECT, error=str(ex))

    graph = rdflib.Graph()
    try:
        graph.parse(data=text, format=fmt)
    except Exception as ex:
        return IngestResult(verdict=qc.Verdict.REJECT, error=f"unparseable RDF: {ex}")

    title_obj = graph.value(rdflib.URIRef(uri), DCTERMS.title)
    title = str(title_obj) if title_obj is not None else None

    report = qc.run_qc(graph, uri, url_checker, beacon_checker)
    if report.verdict == qc.Verdict.REJECT:
        return IngestResult(verdict=report.verdict, report=report)

    added = normalize.inject_has_part(graph)
    added += normalize.inject_dcat_resource_type(graph)
    added += normalize.inject_vp_discoverable(graph)

    turtle = graph.serialize(format="turtle")
    store.put_graph(uri, turtle)

    return IngestResult(verdict=report.verdict, report=report, triples_normalized=added, title=title)
