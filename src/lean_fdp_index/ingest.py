import datetime
from dataclasses import dataclass, field

import rdflib
from rdflib.namespace import DCTERMS, RDF

from . import beacon, champion_qc, failure_log, fetch, normalize, qc, registry, traverse
from .vocab import DCAT, FDP

# Preference order for the human-readable "type" column: the 4 core DCAT types (an
# entity normally has at most one of these), then the FDP reference implementation's
# own root type, covering the common real-world shapes seen live against the Duchenne
# FDP (a root typed fdp:FAIRDataPoint, not any core DCAT type at all).
_TYPE_LABEL_PRIORITY = [DCAT.Catalog, DCAT.Dataset, DCAT.Distribution, DCAT.DataService, FDP.FAIRDataPoint]


def _local_name(uri_ref: rdflib.URIRef) -> str:
    s = str(uri_ref)
    return s.rsplit("#", 1)[-1] if "#" in s else s.rsplit("/", 1)[-1]


def _type_of(graph: rdflib.Graph, uri: str) -> str | None:
    """A short, human-readable label for the admin UI's Type column - "Catalog",
    "Dataset", "DataService", "FAIRDataPoint"... Falls back to whatever other type is
    present (excluding dcat:Resource, which normalize.py injects onto everything core
    and so is never informative on its own) rather than leaving the column blank."""
    types = set(graph.objects(rdflib.URIRef(uri), RDF.type))
    for candidate in _TYPE_LABEL_PRIORITY:
        if candidate in types:
            return _local_name(candidate)
    others = types - {DCAT.Resource}
    if others:
        return _local_name(next(iter(others)))
    return None


def _apply_champion_qc(report: qc.QcReport, result: champion_qc.ChampionQcResult) -> None:
    """Merges a Champion QC result into an existing QcReport in place - reuses the exact
    same Verdict/warnings machinery as every other QC check here, so a `mandatory`
    condition failure rejects (via the same REJECT short-circuit every other rejection
    already goes through) and a `warn` failure upgrades ACCEPT -> ACCEPT_WITH_WARNING
    exactly like the resolved_via_isdefinedby warning elsewhere in this file does."""
    if result.verdict_override == qc.Verdict.REJECT:
        report.verdict = qc.Verdict.REJECT
        report.reason = result.warning
    elif result.warning:
        report.warnings.append(result.warning)
        if report.verdict == qc.Verdict.ACCEPT:
            report.verdict = qc.Verdict.ACCEPT_WITH_WARNING
            report.reason = f"{len(report.warnings)} warning(s) - see warnings list"


@dataclass
class EntityResult:
    """One entity that ended up with its own named graph + registry entry - either the
    explicitly-registered root, something discovered by traversal (its own separate
    fetch), or something split out of a bundled document (decision #1/#3, revised
    2026-10-30)."""
    uri: str
    url: str
    verdict: qc.Verdict
    title: str | None = None
    resource_type: str | None = None
    description: str | None = None
    reason: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass
class IngestResult:
    """Outcome of registering `uri`. Top-level fields (verdict/report/error/title)
    describe `uri` itself only, same contract as before traversal/splitting existed -
    existing callers checking `result.verdict` need no changes. `discovered` is new:
    every *other* entity found along the way (via traversal or bundle-splitting), each
    already upserted into the registry - callers that want a summary can report
    `len(result.discovered)`; callers that don't care can ignore it entirely."""
    verdict: qc.Verdict
    report: qc.QcReport | None = None
    error: str | None = None
    triples_normalized: int = 0
    title: str | None = None
    resource_type: str | None = None
    description: str | None = None
    discovered: list[EntityResult] = field(default_factory=list)


def _fetch_and_parse(url: str) -> tuple[rdflib.Graph, str] | tuple[None, str]:
    try:
        text, fmt = fetch.fetch_rdf(url)
    except fetch.FetchError as ex:
        return None, str(ex)

    graph = rdflib.Graph()
    try:
        graph.parse(data=text, format=fmt)
    except Exception as ex:
        return None, f"unparseable RDF: {ex}"
    return graph, fmt


def _title_of(graph: rdflib.Graph, uri: str) -> str | None:
    title_obj = graph.value(rdflib.URIRef(uri), DCTERMS.title)
    return str(title_obj) if title_obj is not None else None


def _description_of(graph: rdflib.Graph, uri: str) -> str | None:
    """Cached alongside title/resource_type for the same reason - the admin UI's
    keyword search matches title and description without re-fetching/re-parsing
    anything, same as the Type column."""
    description_obj = graph.value(rdflib.URIRef(uri), DCTERMS.description)
    return str(description_obj) if description_obj is not None else None


def _split_bundled_entities(
    graph: rdflib.Graph,
    root_uri: str,
    url: str,
    store,
    now: datetime.datetime,
    champion_config: champion_qc.ChampionQcConfig | None = None,
) -> list[EntityResult]:
    """Every other discoverable entity already described within `graph` (the bundled
    case - no fetch needed, see traverse.describe) gets its own named graph + registry
    entry, duplicating its slice of the data rather than only living inside root_uri's
    own stored graph (which keeps the full original document, unreduced - see
    ingest()'s docstring for why nothing is lost by also keeping that)."""
    results = []
    root = rdflib.URIRef(root_uri)
    for entity in traverse.discoverable_entities(graph) - {root}:
        entity_graph = traverse.describe(graph, entity)
        entity_uri = str(entity)
        entity_title = _title_of(entity_graph, entity_uri)
        entity_type = _type_of(entity_graph, entity_uri)
        entity_description = _description_of(entity_graph, entity_uri)
        normalize.inject_is_defined_by(entity_graph, entity_uri, url)
        report = qc.QcReport(
            verdict=qc.Verdict.ACCEPT,
            reason=f"bundled within {root_uri}",
            triple_count=len(entity_graph),
        )
        # Split entities get the exact same Champion QC treatment as traversed/directly-
        # registered ones (see ingest()) - "bundled within a document" is not itself a
        # pass, matching this file's "every resource... gets its own independently-
        # tracked registry entry" philosophy regardless of how it was discovered. Checked
        # before storing anything, so a rejected split entity never ends up with an
        # orphaned graph and no registry entry (same posture as ingest()'s own REJECT path).
        _apply_champion_qc(report, champion_qc.run_champion_qc(entity_graph, entity_uri, champion_config))
        if report.verdict == qc.Verdict.REJECT:
            failure_log.log_failure(url, report.reason, now)
            results.append(
                EntityResult(
                    uri=entity_uri, url=url, verdict=report.verdict,
                    title=entity_title, resource_type=entity_type, description=entity_description,
                    reason=report.reason,
                )
            )
            continue
        store.put_graph(entity_uri, entity_graph.serialize(format="turtle"))
        registry.upsert_on_success(
            store, entity_uri, url, report, now,
            title=entity_title, resource_type=entity_type, description=entity_description,
        )
        results.append(
            EntityResult(
                uri=entity_uri, url=url, verdict=report.verdict,
                title=entity_title, resource_type=entity_type, description=entity_description,
                warnings=report.warnings,
            )
        )
    return results


def ingest(
    uri: str,
    url: str,
    store,
    url_checker: qc.UrlChecker = fetch.check_url_liveness,
    beacon_checker: qc.BeaconChecker = beacon.probe_looks_like_beacon,
    now: datetime.datetime | None = None,
    _visited: set[str] | None = None,
) -> IngestResult:
    """Fetches `url`, QCs/normalizes it, stores it, and registers it - then recurses.

    Decision #1 originally had no crawler at all: registration was exactly one fetch,
    one named graph. Revised 2026-10-30 - real reference-implementation FDPs can have
    hundreds of sub-components reachable only by walking pointer predicates
    (fdp:metadataCatalog, dcat:dataset, ...), and nobody registering one of these will
    register each by hand. Every resource that ends up VPDiscoverable (core DCAT type,
    or a custom type a publisher already tagged natively - traverse.is_discoverable)
    gets its own named graph and its own independently-tracked registry entry, no
    matter whether its triples came from a separate fetch (traversal) or were sitting
    in a bundled document already in hand (splitting) - same outcome either way, so the
    database shape doesn't depend on how any given publisher happened to structure
    their files.

    `uri`'s own document is still stored in full, unreduced, under its own named graph
    (exactly as before splitting/traversal existed) - nothing is lost by also splitting
    other entities out of it: the Portal's discovery queries run over the union of all
    graphs, so a split-out entity's own direct triples plus whatever it points at
    (still present in `uri`'s own full graph) both remain queryable regardless of which
    specific named graph each triple lives in.

    `_visited` is shared across the whole recursive run (by URI string) to avoid
    re-fetching/re-processing the same resource twice - both for genuine reference
    cycles and for a resource reachable by more than one path.
    """
    now = now or datetime.datetime.now()
    visited = _visited if _visited is not None else set()
    visited.add(uri)

    graph, fmt_or_error = _fetch_and_parse(url)
    if graph is None:
        failure_log.log_failure(url, fmt_or_error, now)
        return IngestResult(verdict=qc.Verdict.REJECT, error=fmt_or_error)

    # Some real FDPs self-identify with a URI other than whatever address actually
    # resolves (decision #16) - only honored when the *other* resource explicitly
    # declares the relationship via rdfs:isDefinedBy back to `url`; otherwise `uri`
    # is left unchanged and run_qc's own check below rejects it as today. Standards
    # don't require the resolved identity to itself be dereferenceable (a urn: is
    # legitimate here) - so this is never independently re-verified, only flagged
    # as a warning below, not blocked.
    canonical_uri = qc.resolve_canonical_uri(graph, uri, url)
    resolved_via_isdefinedby = canonical_uri is not None and canonical_uri != uri
    if canonical_uri is not None:
        uri = canonical_uri

    title = _title_of(graph, uri)
    resource_type = _type_of(graph, uri)
    description = _description_of(graph, uri)

    champion_config = champion_qc.load_qc_config()

    report = qc.run_qc(graph, uri, url_checker, beacon_checker)
    if report.verdict != qc.Verdict.REJECT:
        # Champion QC only applies to something our own basic QC hasn't already
        # rejected - no point assessing a resource we're not going to store anyway.
        _apply_champion_qc(report, champion_qc.run_champion_qc(graph, uri, champion_config))
    if report.verdict == qc.Verdict.REJECT:
        failure_log.log_failure(url, report.reason, now)
        return IngestResult(
            verdict=report.verdict, report=report, title=title, resource_type=resource_type, description=description
        )

    if resolved_via_isdefinedby:
        report.warnings.append(
            f"identity {uri!r} was declared via rdfs:isDefinedBy from the document fetched "
            f"at {url!r} - not independently verified (the identity need not itself resolve)"
        )
        if report.verdict == qc.Verdict.ACCEPT:
            report.verdict = qc.Verdict.ACCEPT_WITH_WARNING
            report.reason = f"{len(report.warnings)} warning(s) - see warnings list"

    added = normalize.inject_has_part(graph)
    added += normalize.inject_dcat_resource_type(graph)
    added += normalize.inject_vp_discoverable(graph)
    added += normalize.inject_is_defined_by(graph, uri, url)

    # Containment links that cross documents (traversal) get the same dct:hasPart
    # normalization as same-document links (decision #3) - added to `graph` (uri's own
    # stored graph) before it's serialized, so the parent->child link is recorded
    # exactly where a human would look for it: on the parent itself.
    targets = traverse.traversal_targets(graph, exclude=visited)
    for parent, _predicate, child in targets:
        triple = (parent, DCTERMS.hasPart, child)
        if triple not in graph:
            graph.add(triple)
            added += 1

    turtle = graph.serialize(format="turtle")
    store.put_graph(uri, turtle)
    registry.upsert_on_success(
        store, uri, url, report, now, title=title, resource_type=resource_type, description=description
    )

    discovered = _split_bundled_entities(graph, uri, url, store, now, champion_config)

    for _parent, _predicate, child in targets:
        child_uri = str(child)
        if child_uri in visited:
            continue
        child_result = ingest(
            child_uri, child_uri, store, url_checker, beacon_checker, now=now, _visited=visited
        )
        discovered.append(
            EntityResult(
                uri=child_uri,
                url=child_uri,
                verdict=child_result.verdict,
                title=child_result.title,
                resource_type=child_result.resource_type,
                description=child_result.description,
                reason=child_result.error or (child_result.report.reason if child_result.report else ""),
                warnings=child_result.report.warnings if child_result.report else [],
            )
        )
        discovered.extend(child_result.discovered)

    # Fire-and-forget (decision #19) means a publisher has no other way to learn that
    # something it pointed at got rejected - no persistent hierarchy tracking needed,
    # since by this point `discovered` already holds everything found during this one
    # run. Re-upserts `uri` with the updated report only when there's something new to
    # say (upsert_on_success is already safe to call again - re-registration relies on
    # exactly that), so the common all-clear path pays no extra write.
    rejected = sum(1 for e in discovered if e.verdict == qc.Verdict.REJECT)
    if rejected:
        report.warnings.append(f"{rejected} discovered sub-resource(s) were rejected by QC - see /failures for details")
        if report.verdict == qc.Verdict.ACCEPT:
            report.verdict = qc.Verdict.ACCEPT_WITH_WARNING
            report.reason = f"{len(report.warnings)} warning(s) - see warnings list"
        registry.upsert_on_success(
            store, uri, url, report, now, title=title, resource_type=resource_type, description=description
        )

    return IngestResult(
        verdict=report.verdict,
        report=report,
        triples_normalized=added,
        title=title,
        resource_type=resource_type,
        description=description,
        discovered=discovered,
    )
