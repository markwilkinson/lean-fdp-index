import rdflib

DCAT = rdflib.Namespace("http://www.w3.org/ns/dcat#")
DCTERMS = rdflib.namespace.DCTERMS
EJPRD = rdflib.Namespace("https://w3id.org/ejp-rd/vocabulary#")
FDP = rdflib.Namespace("https://w3id.org/fdp/fdp-o#")
LDP = rdflib.Namespace("http://www.w3.org/ns/ldp#")

CORE_DCAT_TYPES = {DCAT.Catalog, DCAT.Dataset, DCAT.Distribution, DCAT.DataService}

VP_CONNECTION = EJPRD.vpConnection
VP_DISCOVERABLE = EJPRD.VPDiscoverable
VP_INVISIBLE = EJPRD.VPInvisible

# Curated, deliberately small set of predicates treated as "this points at a child
# resource" during traversal (decision #1, revised 2026-10-30) - NOT every URI-valued
# predicate. A real FDP record carries dozens of other URI-valued predicates
# (dcat:theme, foaf:logo, dcterms:license, dcterms:conformsTo...) that point at
# ontology terms, images, license pages - following those would try to "ingest"
# arbitrary external pages as if they were FDP sub-resources. Confirmed live against
# the real Duchenne FDP (w3id.org/duchenne-fdp) that fdp:metadataCatalog and
# dcat:dataset are exactly the predicates that connect FDP -> Catalog -> Dataset there,
# each only as a pointer (object URI not described in the same document).
TRAVERSAL_PREDICATES = {
    FDP.metadataCatalog,
    DCAT.dataset,
    DCAT.distribution,
    DCAT.service,
    DCAT.accessService,
    LDP.contains,
    DCTERMS.hasPart,
}

# Known dcat:DataService dcterms:type values seen in real EJP-RD/ERDERA records - purely
# for actionable guidance in QC messages (e.g. "if this is a Beacon, use one of these URIs").
# Never used to guess/auto-select a type for a publisher - only to suggest options.
KNOWN_DATASERVICE_TYPES = {
    EJPRD.VPBeacon2_individuals: "Beacon v2 individuals endpoint",
    EJPRD.VPBeacon2_biosamples: "Beacon v2 biosamples endpoint",
    EJPRD.VPBeacon2_catalog: "Beacon v2 catalog endpoint",
}
