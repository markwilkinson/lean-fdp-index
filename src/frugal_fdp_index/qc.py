from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

import rdflib
from rdflib.namespace import DCTERMS, RDF

from .fetch import check_url_liveness
from .vocab import CORE_DCAT_TYPES, DCAT, KNOWN_DATASERVICE_TYPES

UrlChecker = Callable[[str], tuple[bool, str]]

_KNOWN_TYPE_HINT = ", ".join(f"{uri} ({label})" for uri, label in KNOWN_DATASERVICE_TYPES.items())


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
    has_title: bool = True
    has_type: bool = True


@dataclass
class QcReport:
    verdict: Verdict
    reason: str
    triple_count: int = 0
    dataservice_checks: list[DataServiceCheck] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)


def is_empty(graph: rdflib.Graph) -> bool:
    return len(graph) == 0


def resource_is_described(graph: rdflib.Graph, resource_uri: str) -> bool:
    subj = rdflib.URIRef(resource_uri)
    return any(graph.triples((subj, None, None)))


def find_dataservices(graph: rdflib.Graph) -> list[rdflib.URIRef]:
    return list(graph.subjects(RDF.type, DCAT.DataService))


def missing_type_notice(ds_iri) -> str:
    # Low-severity by design: plain DCAT commonly omits dcterms:type on a DataService (it's
    # valid DCAT either way), so this must not make an otherwise-healthy service look broken
    # or affect the accept/reject verdict - same "heads up, not an admonishment" treatment as
    # vpConnection got. It's still worth surfacing with actionable guidance, since missing it
    # is specifically why the VP Portal's vp_level2_query.sparql won't find the service.
    return (
        f"Heads up: DataService {ds_iri} has no dcterms:type, so the VP Portal's "
        f"vp_level2_query.sparql won't find it (regardless of liveness) - this is valid "
        f"DCAT, no action required. If you do want it Portal-discoverable, known EJP-RD "
        f"service types include: {_KNOWN_TYPE_HINT}. If none apply, consult the EJP-RD "
        f"vocabulary for the correct dcterms:type value."
    )


def classify_dataservice_liveness(
    graph: rdflib.Graph, ds_iri: rdflib.URIRef, url_checker: UrlChecker
) -> DataServiceCheck:
    dct_types = [str(o) for o in graph.objects(ds_iri, DCTERMS.type)]
    endpoint_urls = [str(o) for o in graph.objects(ds_iri, DCAT.endpointURL)]
    landing_pages = [str(o) for o in graph.objects(ds_iri, DCAT.landingPage)]
    has_title = (ds_iri, DCTERMS.title, None) in graph
    has_type = bool(dct_types)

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
        alive=alive, detail=detail, has_title=has_title, has_type=has_type,
    )


def check_portal_title_warnings(graph: rdflib.Graph) -> list[str]:
    """Every resource the ERDERA VP Portal's queries can find needs its own dcterms:title -
    not inherited from a parent, not optional, in either vp_level1_query.sparql or
    vp_level2_query.sparql. One warning per Catalog/Dataset/Distribution missing it.

    DataService is deliberately excluded here - classify_dataservice_liveness/run_qc already
    checks its title to avoid double-reporting. Scoped to the 4 core DCAT types for the same
    reason as normalize.py's injection functions: scanning every typed subject would also
    flag auxiliary blank nodes (vcard:Agent, dct:RightsStatement...) that aren't
    independently-discoverable resources at all.
    """
    warnings = []
    checked_types = CORE_DCAT_TYPES - {DCAT.DataService}
    subjects = {
        s for s, t in graph.subject_objects(RDF.type)
        if isinstance(s, rdflib.URIRef) and t in checked_types
    }
    for s in subjects:
        if (s, DCTERMS.title, None) not in graph:
            warnings.append(f"{s} has no dcterms:title - will be invisible to the VP Portal's discovery queries")
    return warnings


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
    missing_type = [c for c in ds_checks if not c.has_type]
    missing_title = [c for c in ds_checks if not c.has_title]

    warnings = [f"DataService {c.iri} is dead: {c.detail}" for c in dead]
    warnings += [
        f"DataService {c.iri} has no dcterms:title - will be invisible to the VP Portal's "
        "discovery queries"
        for c in missing_title
    ]
    warnings += check_portal_title_warnings(graph)

    notices = [missing_type_notice(c.iri) for c in missing_type]

    verdict = Verdict.ACCEPT_WITH_WARNING if warnings else Verdict.ACCEPT
    reason = "ok" if not warnings else f"{len(warnings)} warning(s) - see warnings list"

    return QcReport(
        verdict=verdict, reason=reason, triple_count=len(graph),
        dataservice_checks=ds_checks, warnings=warnings, notices=notices,
    )
