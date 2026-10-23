import rdflib
from rdflib.namespace import DCTERMS, RDF

DCAT = rdflib.Namespace("http://www.w3.org/ns/dcat#")

CORE_DCAT_TYPES = {DCAT.Catalog, DCAT.Dataset, DCAT.Distribution, DCAT.DataService}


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
        if isinstance(t, rdflib.URIRef) and t not in CORE_DCAT_TYPES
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
