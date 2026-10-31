from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

import rdflib
from rdflib.namespace import DCTERMS, RDF, RDFS

from . import beacon
from .fetch import check_url_liveness
from .vocab import CORE_DCAT_TYPES, DCAT, KNOWN_DATASERVICE_TYPES

UrlChecker = Callable[[str], tuple[bool, str]]
BeaconChecker = Callable[[str], tuple[bool, str]]

_KNOWN_TYPE_HINT = ", ".join(f"{uri} ({label})" for uri, label in KNOWN_DATASERVICE_TYPES.items())
_KNOWN_TYPE_STRS = {str(uri) for uri in KNOWN_DATASERVICE_TYPES}


class Verdict(str, Enum):
    # Past tense - a status report ("this was accepted"), not an imperative ("accept!").
    # Member names unchanged (Verdict.ACCEPT etc.) - only the serialized string values,
    # which is what actually shows up in the UI/API, changed.
    ACCEPT = "accepted"
    ACCEPT_WITH_WARNING = "accepted_with_warning"
    REJECT = "rejected"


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
    looks_like_beacon: bool = False
    beacon_probe_detail: str | None = None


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


def resolve_canonical_uri(graph: rdflib.Graph, resource_uri: str, fetch_url: str) -> str | None:
    """Finds the resource to register when `resource_uri` (the address we registered/
    fetched) isn't itself described in the fetched graph - some real FDPs self-identify
    with a different URI than whatever address actually resolves (a w3id.org persistent
    identifier is the common case, but it's not limited to that).

    Per RDFS/Linked Data convention - and matching real usage already seen in this
    ecosystem (FDP-Index-Proxy's own proxied output uses exactly this pattern for a
    DataService whose record lives elsewhere) - this is only honored when the *other*
    resource explicitly declares the relationship itself, via `rdfs:isDefinedBy
    <fetch_url>` (accepting a plain URIRef object or the xsd:anyURI-typed literal form
    seen in the wild - both stringify to the same value via `str()`). Silently guessing
    based on resource type or count would paper over exactly the kind of publisher error
    this Index's failure log exists to surface instead.

    Returns the canonical URI (as a string) if exactly one subject makes that claim,
    None if zero do (nothing to resolve - caller rejects) or more than one do
    (ambiguous - caller rejects rather than guess).
    """
    if resource_is_described(graph, resource_uri):
        return resource_uri

    candidates = {
        s for s, o in graph.subject_objects(RDFS.isDefinedBy)
        if str(o) == fetch_url
    }
    if len(candidates) == 1:
        return str(candidates.pop())
    return None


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


def mistyped_beacon_notice(ds_iri, dct_types: list[str], probe_detail: str) -> str:
    # The VP Portal's own caveat (confirmed by the user, 2026-10-24): it only attempts to
    # query a DataService as a Beacon if dcterms:type is specifically one of its recognized
    # Beacon type URIs - having *some* dcterms:type is enough to satisfy
    # vp_level2_query.sparql's generic discovery pattern, but not enough to actually be
    # queried as a Beacon. Confirmed by actually probing the live endpoint (beacon.py), not
    # just guessing from its name/IRI - a service that really behaves like a Beacon but is
    # typed with something else (or nothing) will still show up in the Portal's general
    # discovery results while being silently skipped by the Beacon-querying feature itself.
    declared = ", ".join(dct_types) if dct_types else "(none)"
    return (
        f"You are registering a beacon without declaring it: DataService {ds_iri} responds "
        f"like a real Beacon v2 endpoint ({probe_detail}), but its declared dcterms:type "
        f"({declared}) isn't one of the VP Portal's recognized Beacon types, so the Portal's "
        f"Beacon-querying feature will not attempt queries against it. Known Beacon types: "
        f"{_KNOWN_TYPE_HINT}."
    )


def classify_dataservice_liveness(
    graph: rdflib.Graph,
    ds_iri: rdflib.URIRef,
    url_checker: UrlChecker,
    beacon_checker: BeaconChecker = beacon.probe_looks_like_beacon,
) -> DataServiceCheck:
    dct_types = [str(o) for o in graph.objects(ds_iri, DCTERMS.type)]
    endpoint_urls = [str(o) for o in graph.objects(ds_iri, DCAT.endpointURL)]
    landing_pages = [str(o) for o in graph.objects(ds_iri, DCAT.landingPage)]
    has_title = (ds_iri, DCTERMS.title, None) in graph
    has_type = bool(dct_types)
    declared_as_beacon = any(t in _KNOWN_TYPE_STRS for t in dct_types)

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

    looks_like_a_beacon, beacon_probe_detail = False, None
    if alive and not declared_as_beacon and url:
        looks_like_a_beacon, beacon_probe_detail = beacon_checker(url)

    return DataServiceCheck(
        iri=str(ds_iri), dct_type=dct_types, checked_field=field_, checked_url=url,
        alive=alive, detail=detail, has_title=has_title, has_type=has_type,
        looks_like_beacon=looks_like_a_beacon, beacon_probe_detail=beacon_probe_detail,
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
    graph: rdflib.Graph,
    resource_uri: str,
    url_checker: UrlChecker = check_url_liveness,
    beacon_checker: BeaconChecker = beacon.probe_looks_like_beacon,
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
        classify_dataservice_liveness(graph, ds, url_checker, beacon_checker)
        for ds in find_dataservices(graph)
    ]
    dead = [c for c in ds_checks if not c.alive]
    missing_title = [c for c in ds_checks if not c.has_title]

    warnings = [f"DataService {c.iri} is dead: {c.detail}" for c in dead]
    warnings += [
        f"DataService {c.iri} has no dcterms:title - will be invisible to the VP Portal's "
        "discovery queries"
        for c in missing_title
    ]
    warnings += check_portal_title_warnings(graph)

    notices = []
    for c in ds_checks:
        if c.looks_like_beacon:
            # Confirmed by actually probing the endpoint, not just guessing - takes priority
            # over the generic missing-type notice since it's a more specific, stronger finding.
            notices.append(mistyped_beacon_notice(c.iri, c.dct_type, c.beacon_probe_detail))
        elif not c.has_type:
            notices.append(missing_type_notice(c.iri))

    verdict = Verdict.ACCEPT_WITH_WARNING if warnings else Verdict.ACCEPT
    reason = "ok" if not warnings else f"{len(warnings)} warning(s) - see warnings list"

    return QcReport(
        verdict=verdict, reason=reason, triple_count=len(graph),
        dataservice_checks=ds_checks, warnings=warnings, notices=notices,
    )
