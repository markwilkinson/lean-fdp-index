import rdflib

DCAT = rdflib.Namespace("http://www.w3.org/ns/dcat#")
DCTERMS = rdflib.namespace.DCTERMS
EJPRD = rdflib.Namespace("https://w3id.org/ejp-rd/vocabulary#")

CORE_DCAT_TYPES = {DCAT.Catalog, DCAT.Dataset, DCAT.Distribution, DCAT.DataService}

VP_CONNECTION = EJPRD.vpConnection
VP_DISCOVERABLE = EJPRD.VPDiscoverable
VP_INVISIBLE = EJPRD.VPInvisible

# Known dcat:DataService dcterms:type values seen in real EJP-RD/ERDERA records - purely
# for actionable guidance in QC messages (e.g. "if this is a Beacon, use one of these URIs").
# Never used to guess/auto-select a type for a publisher - only to suggest options.
KNOWN_DATASERVICE_TYPES = {
    EJPRD.VPBeacon2_individuals: "Beacon v2 individuals endpoint",
    EJPRD.VPBeacon2_biosamples: "Beacon v2 biosamples endpoint",
    EJPRD.VPBeacon2_catalog: "Beacon v2 catalog endpoint",
}
