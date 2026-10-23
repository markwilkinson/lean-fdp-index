import datetime
from dataclasses import dataclass, field

import rdflib
from rdflib.namespace import XSD

REGISTRY_GRAPH = "https://w3id.org/frugal-fdp-index/registry"
FRUGAL = rdflib.Namespace("https://w3id.org/frugal-fdp-index/vocab#")


@dataclass
class RegistryEntry:
    uri: str
    url: str
    status: str = "accept"
    consecutive_failures: int = 0
    last_checked: datetime.datetime | None = None
    last_success: datetime.datetime | None = None
    warnings: list[str] = field(default_factory=list)


def _lit(dt: datetime.datetime) -> rdflib.Literal:
    return rdflib.Literal(dt.isoformat(), datatype=XSD.dateTime)


def entry_to_graph(entry: RegistryEntry) -> rdflib.Graph:
    """Serializes one registry entry as RDF triples, ready to upsert into REGISTRY_GRAPH."""
    g = rdflib.Graph()
    subj = rdflib.URIRef(entry.uri)
    g.add((subj, FRUGAL.registeredUrl, rdflib.Literal(entry.url)))
    g.add((subj, FRUGAL.status, rdflib.Literal(entry.status)))
    g.add((subj, FRUGAL.consecutiveFailures, rdflib.Literal(entry.consecutive_failures)))
    if entry.last_checked is not None:
        g.add((subj, FRUGAL.lastChecked, _lit(entry.last_checked)))
    if entry.last_success is not None:
        g.add((subj, FRUGAL.lastSuccess, _lit(entry.last_success)))
    for w in entry.warnings:
        g.add((subj, FRUGAL.warning, rdflib.Literal(w)))
    return g


def upsert_entry(store, entry: RegistryEntry) -> None:
    """Replaces this entry's slice of the registry graph. Scoped with a CONSTRUCT-style
    delete of just this subject's triples, so other entries in the same registry graph
    are untouched."""
    subj = f"<{entry.uri}>"
    delete_clause = f"DELETE WHERE {{ GRAPH <{REGISTRY_GRAPH}> {{ {subj} ?p ?o }} }} ;"
    insert_triples = entry_to_graph(entry).serialize(format="nt")
    insert_clause = f"INSERT DATA {{ GRAPH <{REGISTRY_GRAPH}> {{ {insert_triples} }} }}"
    store.sparql_update(f"{delete_clause}\n{insert_clause}")


def remove_entry(store, uri: str) -> None:
    store.sparql_update(
        f"DELETE WHERE {{ GRAPH <{REGISTRY_GRAPH}> {{ <{uri}> ?p ?o }} }}"
    )


def _parse_dt(value: str | None) -> datetime.datetime | None:
    return datetime.datetime.fromisoformat(value) if value else None


def get_entry(store, uri: str) -> RegistryEntry | None:
    """Reads one registry entry back out of REGISTRY_GRAPH. Returns None if not registered."""
    result = store.sparql_select(f"""
    SELECT ?p ?o WHERE {{ GRAPH <{REGISTRY_GRAPH}> {{ <{uri}> ?p ?o }} }}
    """)
    bindings = result["results"]["bindings"]
    if not bindings:
        return None

    fields: dict = {"uri": uri, "warnings": []}
    for row in bindings:
        pred, val = row["p"]["value"], row["o"]["value"]
        if pred == str(FRUGAL.registeredUrl):
            fields["url"] = val
        elif pred == str(FRUGAL.status):
            fields["status"] = val
        elif pred == str(FRUGAL.consecutiveFailures):
            fields["consecutive_failures"] = int(val)
        elif pred == str(FRUGAL.lastChecked):
            fields["last_checked"] = _parse_dt(val)
        elif pred == str(FRUGAL.lastSuccess):
            fields["last_success"] = _parse_dt(val)
        elif pred == str(FRUGAL.warning):
            fields["warnings"].append(val)

    return RegistryEntry(**fields)


def list_entries(store) -> list[RegistryEntry]:
    """Every currently-registered entry. Small-N+1 (one SELECT for the subject list, then
    one get_entry per subject) - fine at this index's expected scale; revisit if it isn't."""
    result = store.sparql_select(f"""
    SELECT DISTINCT ?uri WHERE {{ GRAPH <{REGISTRY_GRAPH}> {{ ?uri ?p ?o }} }}
    """)
    uris = [row["uri"]["value"] for row in result["results"]["bindings"]]
    entries = [get_entry(store, uri) for uri in uris]
    return [e for e in entries if e is not None]


def upsert_on_success(store, uri: str, url: str, report, now: datetime.datetime) -> RegistryEntry:
    """Called whenever an ingest succeeds (accept or accept_with_warning) - by the fresh-
    registration endpoint and by a re-check alike. Always resets the failure streak, since a
    successful ingest is by definition not a failure."""
    entry = RegistryEntry(
        uri=uri,
        url=url,
        status=report.verdict.value,
        consecutive_failures=0,
        last_checked=now,
        last_success=now,
        warnings=report.warnings,
    )
    upsert_entry(store, entry)
    return entry
