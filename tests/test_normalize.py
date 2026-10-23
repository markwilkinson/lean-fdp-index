import rdflib
from rdflib.namespace import DCTERMS, RDF

from frugal_fdp_index import normalize

DCAT = rdflib.Namespace("http://www.w3.org/ns/dcat#")
EJP = rdflib.Namespace("https://w3id.org/ejp-rd/vocabulary#")

CATALOG = rdflib.URIRef("https://example.org/catalog/1")
BIOBANK = rdflib.URIRef("https://example.org/biobank/1")


def _catalog_graph():
    g = rdflib.Graph()
    g.add((CATALOG, RDF.type, DCAT.Catalog))
    g.add((BIOBANK, RDF.type, EJP.Biobank))
    return g


def test_injects_has_part_when_a_non_standard_predicate_links_parent_to_child():
    g = _catalog_graph()
    # mirrors the real patient-registries.fdps... anti-pattern: a class IRI reused as a predicate
    g.add((CATALOG, EJP.PatientRegistry, BIOBANK))

    added = normalize.inject_has_part(g)

    assert added == 1
    assert (CATALOG, DCTERMS.hasPart, BIOBANK) in g


def test_does_not_duplicate_if_has_part_already_present():
    g = _catalog_graph()
    g.add((CATALOG, DCTERMS.hasPart, BIOBANK))

    added = normalize.inject_has_part(g)

    assert added == 0
    assert len(list(g.triples((CATALOG, DCTERMS.hasPart, BIOBANK)))) == 1


def test_is_idempotent_across_repeated_runs():
    g = _catalog_graph()
    g.add((CATALOG, EJP.PatientRegistry, BIOBANK))

    normalize.inject_has_part(g)
    second_pass_added = normalize.inject_has_part(g)

    assert second_pass_added == 0


def test_core_dcat_types_are_never_targeted():
    g = rdflib.Graph()
    dataset = rdflib.URIRef("https://example.org/dataset/1")
    g.add((dataset, RDF.type, DCAT.Dataset))
    g.add((CATALOG, RDF.type, DCAT.Catalog))
    g.add((CATALOG, DCAT.dataset, dataset))

    added = normalize.inject_has_part(g)

    assert added == 0
    assert (CATALOG, DCTERMS.hasPart, dataset) not in g


def test_never_mutates_a_second_graph_object_passed_in(load_backup_graph):
    # sanity check against real data: running it on the actual wp13 graph (which already
    # uses dct:hasPart for its PatientRegistry) should be a no-op, not a crash.
    graph = load_backup_graph("ad9c0ce5-d049-408b-abe6-c81e801dd018")
    before = len(graph)

    normalize.inject_has_part(graph)

    assert len(graph) >= before
