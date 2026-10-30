import rdflib

from lean_fdp_index import traverse
from lean_fdp_index.vocab import DCAT, DCTERMS, EJPRD, VP_CONNECTION, VP_DISCOVERABLE

CATALOG = rdflib.URIRef("https://example.org/catalog/1")
DATASET = rdflib.URIRef("https://example.org/dataset/1")
BIOBANK = rdflib.URIRef("https://example.org/biobank/1")
UNTYPED = rdflib.URIRef("https://example.org/untyped/1")
BIOBANK_CUSTOM_TYPE = rdflib.URIRef("https://example.org/vocab#BioBank")


def test_is_discoverable_true_for_core_dcat_type():
    g = rdflib.Graph()
    g.add((CATALOG, rdflib.RDF.type, DCAT.Catalog))

    assert traverse.is_discoverable(g, CATALOG) is True


def test_is_discoverable_false_for_custom_type_without_native_tag():
    g = rdflib.Graph()
    g.add((BIOBANK, rdflib.RDF.type, BIOBANK_CUSTOM_TYPE))

    assert traverse.is_discoverable(g, BIOBANK) is False


def test_is_discoverable_true_for_custom_type_with_native_vpconnection():
    g = rdflib.Graph()
    g.add((BIOBANK, rdflib.RDF.type, BIOBANK_CUSTOM_TYPE))
    g.add((BIOBANK, VP_CONNECTION, VP_DISCOVERABLE))

    assert traverse.is_discoverable(g, BIOBANK) is True


def test_discoverable_entities_returns_only_matching_subjects():
    g = rdflib.Graph()
    g.add((CATALOG, rdflib.RDF.type, DCAT.Catalog))
    g.add((UNTYPED, DCTERMS.title, rdflib.Literal("not discoverable")))

    assert traverse.discoverable_entities(g) == {CATALOG}


def test_describe_includes_own_triples_and_nested_blank_nodes():
    g = rdflib.Graph()
    contact = rdflib.BNode()
    g.add((CATALOG, rdflib.RDF.type, DCAT.Catalog))
    g.add((CATALOG, DCAT.contactPoint, contact))
    g.add((contact, rdflib.RDF.type, rdflib.URIRef("http://www.w3.org/2006/vcard/ns#Agent")))
    g.add((DATASET, rdflib.RDF.type, DCAT.Dataset))  # unrelated subject

    described = traverse.describe(g, CATALOG)

    assert (CATALOG, rdflib.RDF.type, DCAT.Catalog) in described
    assert (CATALOG, DCAT.contactPoint, contact) in described
    assert (contact, rdflib.RDF.type, rdflib.URIRef("http://www.w3.org/2006/vcard/ns#Agent")) in described
    assert not any(described.triples((DATASET, None, None)))


def test_traversal_targets_finds_undescribed_pointer():
    g = rdflib.Graph()
    g.add((CATALOG, DCAT.dataset, DATASET))  # DATASET has no triples of its own - a pointer

    targets = traverse.traversal_targets(g, exclude=set())

    assert (CATALOG, DCAT.dataset, DATASET) in targets


def test_traversal_targets_skips_bundled_child_already_described():
    g = rdflib.Graph()
    g.add((CATALOG, DCAT.dataset, DATASET))
    g.add((DATASET, rdflib.RDF.type, DCAT.Dataset))  # bundled - already described inline

    targets = traverse.traversal_targets(g, exclude=set())

    assert targets == []


def test_traversal_targets_ignores_non_traversal_predicates():
    g = rdflib.Graph()
    theme = rdflib.URIRef("http://www.orpha.net/ORDO/Orphanet_98895")
    g.add((CATALOG, DCAT.theme, theme))  # not a containment predicate

    targets = traverse.traversal_targets(g, exclude=set())

    assert targets == []


def test_traversal_targets_respects_exclude_set():
    g = rdflib.Graph()
    g.add((CATALOG, DCAT.dataset, DATASET))

    targets = traverse.traversal_targets(g, exclude={str(DATASET)})

    assert targets == []
