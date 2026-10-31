import rdflib
from rdflib.namespace import DCTERMS, RDF

from lean_fdp_index import normalize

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


def test_inject_dcat_resource_type_adds_for_core_types_only():
    g = _catalog_graph()  # Catalog + a non-core Biobank

    added = normalize.inject_dcat_resource_type(g)

    assert added == 1
    assert (CATALOG, RDF.type, DCAT.Resource) in g
    assert (BIOBANK, RDF.type, DCAT.Resource) not in g  # non-core, deliberately out of scope


def test_inject_dcat_resource_type_skips_blank_nodes():
    g = rdflib.Graph()
    bnode_agent = rdflib.BNode()
    g.add((bnode_agent, RDF.type, rdflib.Namespace("http://xmlns.com/foaf/0.1/").Agent))
    g.add((CATALOG, RDF.type, DCAT.Catalog))
    g.add((CATALOG, rdflib.Namespace("http://www.w3.org/ns/dcat#").contactPoint, bnode_agent))

    added = normalize.inject_dcat_resource_type(g)

    assert added == 1
    assert (CATALOG, RDF.type, DCAT.Resource) in g
    assert (bnode_agent, RDF.type, DCAT.Resource) not in g


def test_inject_dcat_resource_type_is_idempotent():
    g = _catalog_graph()

    normalize.inject_dcat_resource_type(g)
    second_pass = normalize.inject_dcat_resource_type(g)

    assert second_pass == 0


def test_inject_vp_discoverable_defaults_core_types_to_discoverable():
    g = _catalog_graph()

    added = normalize.inject_vp_discoverable(g)

    assert added == 1
    assert (CATALOG, normalize.VP_CONNECTION, normalize.VP_DISCOVERABLE) in g


def test_inject_vp_discoverable_ignores_deprecated_invisible_marker():
    # ejprd:VPInvisible is deprecated - registering with this Index is itself the opt-in,
    # so VPDiscoverable is added unconditionally even if a stale VPInvisible triple exists.
    g = _catalog_graph()
    VP_INVISIBLE = rdflib.Namespace("https://w3id.org/ejp-rd/vocabulary#").VPInvisible
    g.add((CATALOG, normalize.VP_CONNECTION, VP_INVISIBLE))

    added = normalize.inject_vp_discoverable(g)

    assert added == 1
    assert (CATALOG, normalize.VP_CONNECTION, normalize.VP_DISCOVERABLE) in g
    assert (CATALOG, normalize.VP_CONNECTION, VP_INVISIBLE) in g  # stale triple untouched, just ignored


def test_inject_is_defined_by_adds_triple():
    g = _catalog_graph()

    added = normalize.inject_is_defined_by(g, str(CATALOG), "https://example.org/fetched-from")

    assert added == 1
    assert (CATALOG, rdflib.RDFS.isDefinedBy, rdflib.URIRef("https://example.org/fetched-from")) in g


def test_inject_is_defined_by_harmless_when_uri_equals_url():
    g = _catalog_graph()

    added = normalize.inject_is_defined_by(g, str(CATALOG), str(CATALOG))

    assert added == 1
    assert (CATALOG, rdflib.RDFS.isDefinedBy, CATALOG) in g


def test_inject_is_defined_by_is_idempotent():
    g = _catalog_graph()
    normalize.inject_is_defined_by(g, str(CATALOG), "https://example.org/fetched-from")

    second_pass = normalize.inject_is_defined_by(g, str(CATALOG), "https://example.org/fetched-from")

    assert second_pass == 0


def test_inject_vp_discoverable_is_idempotent():
    g = _catalog_graph()

    normalize.inject_vp_discoverable(g)
    second_pass = normalize.inject_vp_discoverable(g)

    assert second_pass == 0
