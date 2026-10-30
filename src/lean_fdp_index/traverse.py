import rdflib
from rdflib.namespace import RDF

from .qc import resource_is_described
from .vocab import CORE_DCAT_TYPES, TRAVERSAL_PREDICATES, VP_CONNECTION, VP_DISCOVERABLE


def is_discoverable(graph: rdflib.Graph, subject: rdflib.URIRef) -> bool:
    """A subject that either is one of the 4 core DCAT types (which normalize.py's
    inject_vp_discoverable will tag VPDiscoverable regardless) or already carries the
    VPDiscoverable triple natively (covers a publisher's own custom type, e.g.
    ejp:BioBank, that our injection deliberately never touches - see
    inject_vp_discoverable's docstring). This is the single criterion for "does this
    subject get split into its own named graph and registry entry" - decision #1/#3,
    revised 2026-10-30: whether a resource's triples came from a separate fetch or were
    sitting in a bundled document, the same thing happens to it either way."""
    types = set(graph.objects(subject, RDF.type))
    if types & CORE_DCAT_TYPES:
        return True
    return (subject, VP_CONNECTION, VP_DISCOVERABLE) in graph


def discoverable_entities(graph: rdflib.Graph) -> set[rdflib.URIRef]:
    return {
        s for s in {s for s in graph.subjects() if isinstance(s, rdflib.URIRef)}
        if is_discoverable(graph, s)
    }


def describe(graph: rdflib.Graph, subject: rdflib.URIRef) -> rdflib.Graph:
    """Concise Bounded Description: `subject`'s own triples, plus (recursively) every
    blank node reachable from it. Blank nodes have no identity of their own, so they
    must travel with whichever named entity references them - this is how a subject's
    "own slice" of a larger fetched document is extracted for storing in its own named
    graph."""
    result = rdflib.Graph()
    seen_bnodes: set[rdflib.BNode] = set()

    def _add(node):
        for triple in graph.triples((node, None, None)):
            result.add(triple)
            obj = triple[2]
            if isinstance(obj, rdflib.BNode) and obj not in seen_bnodes:
                seen_bnodes.add(obj)
                _add(obj)

    _add(subject)
    return result


def traversal_targets(
    graph: rdflib.Graph, exclude: set[str]
) -> list[tuple[rdflib.URIRef, rdflib.URIRef, rdflib.URIRef]]:
    """(parent, predicate, child) triples for every TRAVERSAL_PREDICATES edge whose
    object is a URI that is NOT already described within `graph` (the bundled case -
    nothing to fetch, it's already here) and not in `exclude` (already visited this
    traversal run, or is the subject currently being processed)."""
    targets = []
    for predicate in TRAVERSAL_PREDICATES:
        for parent, child in graph.subject_objects(predicate):
            if not isinstance(child, rdflib.URIRef):
                continue
            if str(child) in exclude:
                continue
            if resource_is_described(graph, str(child)):
                continue
            targets.append((parent, predicate, child))
    return targets
