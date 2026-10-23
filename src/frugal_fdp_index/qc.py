from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

import rdflib
from rdflib.namespace import DCTERMS, RDF

from .fetch import check_url_liveness

DCAT = rdflib.Namespace("http://www.w3.org/ns/dcat#")

UrlChecker = Callable[[str], tuple[bool, str]]


class Verdict(str, Enum):
    ACCEPT = "accept"
    ACCEPT_WITH_WARNING = "accept_with_warning"
    REJECT = "reject"


@dataclass
class DataServiceCheck:
    iri: str
    dct_type: list[str]
    checked_field: str | None
    checked_url: str | None
    alive: bool
    detail: str


@dataclass
class QcReport:
    verdict: Verdict
    reason: str
    triple_count: int = 0
    dataservice_checks: list[DataServiceCheck] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def is_empty(graph: rdflib.Graph) -> bool:
    return len(graph) == 0


def resource_is_described(graph: rdflib.Graph, resource_uri: str) -> bool:
    subj = rdflib.URIRef(resource_uri)
    return any(graph.triples((subj, None, None)))


def find_dataservices(graph: rdflib.Graph) -> list[rdflib.URIRef]:
    return list(graph.subjects(RDF.type, DCAT.DataService))


def classify_dataservice_liveness(
    graph: rdflib.Graph, ds_iri: rdflib.URIRef, url_checker: UrlChecker
) -> DataServiceCheck:
    dct_types = [str(o) for o in graph.objects(ds_iri, DCTERMS.type)]
    endpoint_urls = [str(o) for o in graph.objects(ds_iri, DCAT.endpointURL)]
    landing_pages = [str(o) for o in graph.objects(ds_iri, DCAT.landingPage)]

    if endpoint_urls:
        field_, url = "endpointURL", endpoint_urls[0]
        alive, detail = url_checker(url)
    elif landing_pages:
        # EJP-RD "DataService2" convention: algorithmic/plotting services may omit
        # endpointURL as long as they have a landingPage.
        field_, url = "landingPage (DataService2-style, no endpointURL)", landing_pages[0]
        alive, detail = url_checker(url)
    else:
        field_, url = None, None
        alive, detail = False, "malformed: no endpointURL and no landingPage - record points at nothing"

    return DataServiceCheck(
        iri=str(ds_iri), dct_type=dct_types, checked_field=field_, checked_url=url,
        alive=alive, detail=detail,
    )


def run_qc(
    graph: rdflib.Graph, resource_uri: str, url_checker: UrlChecker = check_url_liveness
) -> QcReport:
    if is_empty(graph):
        return QcReport(verdict=Verdict.REJECT, reason="empty or unparseable harvest - no triples")

    if not resource_is_described(graph, resource_uri):
        return QcReport(
            verdict=Verdict.REJECT,
            reason=(
                f"registered URI {resource_uri!r} is not described (no triples with it "
                "as subject) in the fetched graph"
            ),
            triple_count=len(graph),
        )

    ds_checks = [
        classify_dataservice_liveness(graph, ds, url_checker)
        for ds in find_dataservices(graph)
    ]
    dead = [c for c in ds_checks if not c.alive]
    warnings = [f"DataService {c.iri} is dead: {c.detail}" for c in dead]

    verdict = Verdict.ACCEPT_WITH_WARNING if warnings else Verdict.ACCEPT
    reason = "ok" if not warnings else f"{len(dead)} of {len(ds_checks)} DataService(s) dead"

    return QcReport(
        verdict=verdict, reason=reason, triple_count=len(graph),
        dataservice_checks=ds_checks, warnings=warnings,
    )
