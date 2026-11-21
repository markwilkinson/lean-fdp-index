import datetime
from dataclasses import dataclass, field

import rdflib
from rdflib.namespace import XSD

REGISTRY_GRAPH = "https://w3id.org/lean-fdp-index/registry"
LEAN = rdflib.Namespace("https://w3id.org/lean-fdp-index/vocab#")


@dataclass
class RegistryEntry:
    uri: str
    url: str
    title: str | None = None
    resource_type: str | None = None
    description: str | None = None
    status: str = "accepted"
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
    g.add((subj, LEAN.registeredUrl, rdflib.Literal(entry.url)))
    if entry.title:
        g.add((subj, LEAN.title, rdflib.Literal(entry.title)))
    if entry.resource_type:
        g.add((subj, LEAN.resourceType, rdflib.Literal(entry.resource_type)))
    if entry.description:
        g.add((subj, LEAN.description, rdflib.Literal(entry.description)))
    g.add((subj, LEAN.status, rdflib.Literal(entry.status)))
    g.add((subj, LEAN.consecutiveFailures, rdflib.Literal(entry.consecutive_failures)))
    if entry.last_checked is not None:
        g.add((subj, LEAN.lastChecked, _lit(entry.last_checked)))
    if entry.last_success is not None:
        g.add((subj, LEAN.lastSuccess, _lit(entry.last_success)))
    for w in entry.warnings:
        g.add((subj, LEAN.warning, rdflib.Literal(w)))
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
        if pred == str(LEAN.registeredUrl):
            fields["url"] = val
        elif pred == str(LEAN.title):
            fields["title"] = val
        elif pred == str(LEAN.resourceType):
            fields["resource_type"] = val
        elif pred == str(LEAN.description):
            fields["description"] = val
        elif pred == str(LEAN.status):
            fields["status"] = val
        elif pred == str(LEAN.consecutiveFailures):
            fields["consecutive_failures"] = int(val)
        elif pred == str(LEAN.lastChecked):
            fields["last_checked"] = _parse_dt(val)
        elif pred == str(LEAN.lastSuccess):
            fields["last_success"] = _parse_dt(val)
        elif pred == str(LEAN.warning):
            fields["warnings"].append(val)

    return RegistryEntry(**fields)


def _escape_sparql_literal(s: str) -> str:
    """Minimal escaping for embedding free-text search input in a SPARQL string
    literal - this one value (unlike `uri` elsewhere in this file) is genuinely
    arbitrary, unauthenticated end-user input (GET /entries?q=...), not something
    the registry itself produced, so it needs real escaping rather than the bare
    interpolation used for our own URIs."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _search_clause(q: str | None) -> str:
    """Case-insensitive substring match against title OR description - an entry
    matching in both still only ever appears once, since this filters which rows
    exist rather than unioning one row per matching field."""
    if not q:
        return ""
    escaped = _escape_sparql_literal(q)
    return f"""
        OPTIONAL {{ ?uri lean:description ?description }}
        FILTER(
            CONTAINS(LCASE(STR(COALESCE(?title, ""))), LCASE("{escaped}")) ||
            CONTAINS(LCASE(STR(COALESCE(?description, ""))), LCASE("{escaped}"))
        )
    """


def count_entries(store, q: str | None = None) -> int:
    """Total number of registered entries (optionally matching a keyword search) -
    lets a paginated listing show "N of M" / disable its Next button without
    fetching every entry just to len() them."""
    result = store.sparql_select(f"""
    PREFIX lean: <{LEAN}>
    SELECT (COUNT(DISTINCT ?uri) AS ?count) WHERE {{
        GRAPH <{REGISTRY_GRAPH}> {{
            ?uri lean:registeredUrl ?url .
            OPTIONAL {{ ?uri lean:title ?title }}
            {_search_clause(q)}
        }}
    }}
    """)
    bindings = result["results"]["bindings"]
    return int(bindings[0]["count"]["value"]) if bindings else 0


_SORT_KEYS = {
    # Each maps to a COALESCE expression bound to ?sortkey - never inlined directly into
    # ORDER BY (see the Virtuoso gotcha below). Secondary key is always title, so entries
    # that tie on type still land in a stable, predictable order.
    "title": "LCASE(STR(COALESCE(?title, ?uri)))",
    "type": "LCASE(STR(COALESCE(?type, '')))",
}


def list_entries(
    store, limit: int | None = None, offset: int = 0, sort: str = "title", order: str = "asc",
    q: str | None = None,
) -> list[RegistryEntry]:
    """Registered entries, sorted and optionally paged. The sort/page happens in SPARQL,
    against the registry graph alone, so it stays cheap even at several hundred entries -
    Python never has to pull every entry in just to sort or slice them.

    `sort` is "title" (default - case-insensitive, falling back to the URI for entries
    with no cached title) or "type" (case-insensitive, falling back to empty so untyped
    entries sort first) - title is always the secondary key, so a "type" sort still
    groups consistently within each type. `order` is "asc" or "desc".

    `q`, if given, restricts to entries whose cached title or description contains it
    (case-insensitive substring) - the same sort/page machinery applies to the filtered
    set, so the admin UI can render search results with the exact same code path as the
    unfiltered listing.

    Virtuoso gotcha: ORDER BY an inline expression (e.g. `ORDER BY LCASE(STR(...))`)
    silently sorts wrong - the expression must be bound to a projected variable first and
    ORDER BY that variable instead. Confirmed live against Virtuoso 07.20, 2026-10-30.

    Still one SELECT for the (sorted/paged) subject list, then one get_entry per subject -
    but now bounded by `limit` (the page size), not the total entry count."""
    if sort not in _SORT_KEYS:
        raise ValueError(f"unknown sort key: {sort!r}")
    if order not in ("asc", "desc"):
        raise ValueError(f"unknown sort order: {order!r}")

    limit_clause = f"LIMIT {int(limit)}" if limit is not None else ""
    order_expr = "DESC(?sortkey)" if order == "desc" else "?sortkey"
    result = store.sparql_select(f"""
    PREFIX lean: <{LEAN}>
    SELECT ?uri ({_SORT_KEYS[sort]} AS ?sortkey) (LCASE(STR(COALESCE(?title, ?uri))) AS ?titlekey) WHERE {{
        GRAPH <{REGISTRY_GRAPH}> {{
            ?uri lean:registeredUrl ?url .
            OPTIONAL {{ ?uri lean:title ?title }}
            OPTIONAL {{ ?uri lean:resourceType ?type }}
            {_search_clause(q)}
        }}
    }}
    ORDER BY {order_expr} ?titlekey
    {limit_clause}
    OFFSET {int(offset)}
    """)
    uris = [row["uri"]["value"] for row in result["results"]["bindings"]]
    entries = [get_entry(store, uri) for uri in uris]
    return [e for e in entries if e is not None]


def upsert_on_success(
    store,
    uri: str,
    url: str,
    report,
    now: datetime.datetime,
    title: str | None = None,
    resource_type: str | None = None,
    description: str | None = None,
) -> RegistryEntry:
    """Called whenever an ingest succeeds (accept or accept_with_warning) - by the fresh-
    registration endpoint and by a re-check alike. Always resets the failure streak, since a
    successful ingest is by definition not a failure.

    `title`/`resource_type`/`description` are cached here purely so the listing UI can
    sort/page/search and show a Type column without a second, cross-graph query per entry
    (see list_entries) - none of them is itself operational state."""
    entry = RegistryEntry(
        uri=uri,
        url=url,
        title=title,
        resource_type=resource_type,
        description=description,
        status=report.verdict.value,
        consecutive_failures=0,
        last_checked=now,
        last_success=now,
        warnings=report.warnings,
    )
    upsert_entry(store, entry)
    return entry
