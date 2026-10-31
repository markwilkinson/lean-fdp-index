import rdflib
from rdflib.namespace import DCTERMS, RDF, RDFS

from .vocab import CORE_DCAT_TYPES, DCAT, VP_CONNECTION, VP_DISCOVERABLE


def inject_has_part(graph: rdflib.Graph) -> int:
    """For every resource whose rdf:type is not one of the 4 core DCAT classes, if some
    other predicate already links a parent to it (including non-standard ones, e.g. a
    publisher mistakenly reusing a class IRI as a predicate), add a dct:hasPart triple
    (parent -> child) if one isn't already present.

    Mutates `graph` in place. Returns the number of triples added. Our-copy-only
    normalization - this never touches the source FDP's own data.
    """
    added = 0
    noncore_subjects = {
        s for s, t in graph.subject_objects(RDF.type)
        if isinstance(s, rdflib.URIRef) and isinstance(t, rdflib.URIRef) and t not in CORE_DCAT_TYPES
    }

    for child in noncore_subjects:
        parents = {
            s for s, p in graph.subject_predicates(object=child)
            if p not in (RDF.type, DCTERMS.hasPart)
        }
        for parent in parents:
            triple = (parent, DCTERMS.hasPart, child)
            if triple not in graph:
                graph.add(triple)
                added += 1

    return added


def inject_dcat_resource_type(graph: rdflib.Graph) -> int:
    """The ERDERA VP Portal's own discovery queries (vp_level1_query.sparql,
    vp_level2_query.sparql) match `?resource a dcat:Resource` as a literal triple pattern -
    no RDFS/OWL inference. Every dcat:Catalog/Dataset/Distribution/DataService (and any
    other typed resource) genuinely *is* a dcat:Resource per the DCAT ontology, but most
    publishers never bother writing that triple explicitly since it's normally inferable.
    Without it, the resource is invisible to the Portal regardless of everything else.

    Adds `<s> a dcat:Resource` for every dcat:Catalog/Dataset/Distribution/DataService that
    doesn't already have it. Purely structural (zero information added beyond what the
    ontology already implies) - our-copy-only, never touches the source.

    Deliberately scoped to the 4 core DCAT types only, not every typed subject in the graph
    - most real-world records carry auxiliary blank nodes (vcard:Agent contact points,
    dct:RightsStatement, SPAR identifiers...) that are not independently-discoverable
    "resources" in the Portal's sense, and marking them dcat:Resource would be both
    meaningless and noisy. Extending this to custom non-core resource types (BioBank,
    PatientRegistry...) is a known, deliberately deferred gap - see ARCHITECTURE.md.
    """
    added = 0
    typed_subjects = {
        s for s, t in graph.subject_objects(RDF.type)
        if isinstance(s, rdflib.URIRef) and t in CORE_DCAT_TYPES
    }
    for s in typed_subjects:
        triple = (s, RDF.type, DCAT.Resource)
        if triple not in graph:
            graph.add(triple)
            added += 1
    return added


def inject_is_defined_by(graph: rdflib.Graph, uri: str, url: str) -> int:
    """Adds `<uri> rdfs:isDefinedBy <url>` to the registered entity's own stored graph -
    the one place every registered resource (however its identity was established)
    records where its actual source document was fetched from.

    Unconditional, even when `uri == url` (decision #16's ordinary case) - a trivial
    self-reference does no harm, and ensures every registry entry's own stored graph
    answers "where did this come from" the same way, rather than only the entities that
    happened to need the rdfs:isDefinedBy fallback to get registered at all. Our-copy-
    only - never touches the source.
    """
    triple = (rdflib.URIRef(uri), RDFS.isDefinedBy, rdflib.URIRef(url))
    if triple not in graph:
        graph.add(triple)
        return 1
    return 0


def inject_vp_discoverable(graph: rdflib.Graph) -> int:
    """Registering a resource with this Index *is* the opt-in to be discoverable on the
    ERDERA VP - requiring a separate ejprd:vpConnection ejprd:VPDiscoverable triple on top
    of that is redundant (if you don't want to be seen, don't register). This matches the
    existing precedent in FDP-Index-Proxy, which injects the same property for the same
    reason when proxying non-reference-implementation FDPs.

    Unconditionally adds `<s> ejprd:vpConnection ejprd:VPDiscoverable` for every
    dcat:Catalog/Dataset/Distribution/DataService that doesn't already have it (idempotent -
    a repeat run adds nothing new). ejprd:VPInvisible is deprecated and intentionally never
    checked here: lack of VPDiscoverable means invisible, so there is nothing to respect by
    leaving an existing VPInvisible triple alone. Our-copy-only - never touches the source.

    Scoped to the 4 core DCAT types only - see inject_dcat_resource_type's docstring for why.
    """
    added = 0
    typed_subjects = {
        s for s, t in graph.subject_objects(RDF.type)
        if isinstance(s, rdflib.URIRef) and t in CORE_DCAT_TYPES
    }
    for s in typed_subjects:
        triple = (s, VP_CONNECTION, VP_DISCOVERABLE)
        if triple not in graph:
            graph.add(triple)
            added += 1
    return added
