# API

This covers the registration/administration API. A machine-readable description is served by the
running Index itself at `GET /openapi.yaml` (also linked from the admin UI's footer), and tracked
in the repo at [`src/lean_fdp_index/static/openapi.yaml`](src/lean_fdp_index/static/openapi.yaml).

This is **not** how you query the Index's actual data. That's a separate, public, anonymous,
read-only SPARQL endpoint - see the main [README](README.md#deploying) for that. This API is only
for registering (which also covers re-checking - see below), deleting, and listing entries.

## Authentication

Exactly one route requires a Bearer token - deleting an entry, the one genuinely irreversible
action here:

```
Authorization: Bearer <your-api-key>
```

The key is whatever `LEAN_FDP_INDEX_API_KEY` was set to on the server. If the server has no key
configured at all, `/entries/delete` refuses every request - fail closed, not open.

Everything else - registration (`POST /`), `GET /entries`, and `GET /failures` - needs no
authentication. Registration is deliberately open: it matches the FAIR Data Point reference
implementation's own Index ping endpoint exactly, so anything already built to register with a
reference-implementation Index - a real FDP's own periodic self-ping, `FDP-Index-Proxy` - can
register here with zero changes. (The reference implementation itself relies on rate limiting
rather than a key to bound abuse of that endpoint; this Index does not yet implement that - see
`ARCHITECTURE.md`'s punch list.) `GET /entries` and `GET /failures` are open because they're reads
of operational metadata that's already queryable anonymously through the public SPARQL endpoint
(entries, at least) - just paginated/sorted, or tailed, for convenience.

## List registered entries

```sh
curl "https://your-index.example/entries?limit=50&offset=0"
```

```json
{
  "entries": [
    {
      "uri": "https://fdp.example.org/catalog/1",
      "url": "https://fdp.example.org/catalog/1",
      "title": "Example Catalog",
      "description": "An example DCAT Catalog used for documentation purposes.",
      "type": "Catalog",
      "status": "accepted",
      "consecutive_failures": 0,
      "last_checked": "2026-10-30T22:39:04.478792",
      "last_success": "2026-10-30T22:39:04.478792",
      "warnings": []
    }
  ],
  "total": 1,
  "limit": 50,
  "offset": 0
}
```

`total` is the overall count, not just this page - use it with `limit`/`offset` to page through
everything. Sorted by title (case-insensitive, falling back to the URI for entries with no title)
by default; pass `sort=type` to sort by resource type instead (title is always the secondary key),
and `order=desc` to reverse either one. Pass `q=<keyword>` to restrict to entries whose cached
title or description contains it (case-insensitive substring, matching either still only returns
the entry once) - the admin UI's search box is exactly this parameter, rendered with the same
table/pager as the unfiltered listing.

## Register a resource

```sh
curl -X POST "https://your-index.example/" \
  -H "Content-Type: application/json" \
  -d '{"clientUrl": "https://fdp.example.org/"}'
```

No `Authorization` header, no `uri`/`url` split - this is deliberately identical to the FAIR Data
Point reference implementation's own Index ping endpoint (`POST` the bare root, body
`{"clientUrl": "..."}`), so anything already built to ping a reference-implementation Index can
register here unmodified. `clientUrl` is used as both the registered URI and the fetch URL - the
ordinary case. If you need to register a split (different URI, different fetch URL) pair, that's
only possible through the CLI (`lean-fdp-index register <uri> <url>`), not this endpoint.

One exception: if `clientUrl` itself isn't described in the fetched RDF, but some other resource
in it explicitly declares `rdfs:isDefinedBy <clientUrl>` (ARCHITECTURE.md decision #16 - some real
FDPs self-identify with a persistent identifier rather than whatever address resolves them), *that*
resource's own URI is registered instead - check `GET /entries` if you need to know the actual
registered `uri` rather than assuming it always equals the `clientUrl` you posted.

```http
204 No Content
```

That's the entire success response - no body, matching upstream exactly. **This endpoint is
fire-and-forget**: only `clientUrl` being a well-formed `http(s)` URL is checked before responding;
the actual fetch/QC/traversal happens in a background thread *after* the `204` is already sent. So
`204` means "accepted for processing," not "succeeded" - there is no way to learn the outcome from
this response at all, matching upstream's own ping exactly (its own harvesting is equally decoupled
from the ping's HTTP response).

Registering isn't just "fetch this one URL," though: the Index also **traverses** (follows a small,
fixed set of containment links - the kind a FAIR Data Point reference-implementation uses to point
from a Catalog to its Datasets, a Dataset to its Distributions and DataServices, and so on - for
anything the document doesn't already describe in full) and **splits** out any other resource
that's already fully described in a document it has in hand (a single file bundling several
resources together). Either way, every such resource ends up as its own entry, independently
re-checked and independently prunable later.

Check `GET /entries` afterward to see what actually landed - including anything discovered along
the way, and each entry's own `warnings` if it came back `accepted_with_warning` - and
`GET /failures` to see why anything didn't. If this deployment has an operator-configured FAIR
Champion QC check attached (decision #22 in `ARCHITECTURE.md`), either outcome can originate there:
a `mandatory`-severity Condition failing rejects exactly like any other QC failure (reason in
`GET /failures`), and a `warn`-severity one lands in `warnings` - possibly with a trailing
`(guidance: <url>)` suffix (a plain string convention, not a schema change) that the admin UI
renders as a separate clickable link next to the warning badge.

```sh
curl "https://your-index.example/failures?limit=20"
```

```json
[
  {
    "url": "https://dead.example/",
    "date": "2026-10-31T22:39:04.478792",
    "reason": "could not retrieve RDF from https://dead.example/: connection refused"
  }
]
```

Newest first, capped at `limit` (default 20). Every rejection from any path - direct registration,
traversal-discovered sub-resource, the scheduled recheck - lands here, not just the ones that came
through `POST /`.

| status | meaning |
|---|---|
| 204 | `clientUrl` was well-formed and accepted for processing - not a claim that it will succeed. |
| 400 | `clientUrl` is missing, not a string, or not a well-formed `http(s)` URL. |

**Re-checking an entry is just registering it again.** There's no separate endpoint for it -
re-POSTing an already-registered URL does exactly the same thing on success (fresh fetch, fresh
store, failure count reset to 0) as it did the first time. The one difference from the deployment's
daily automated recheck: a failed re-POST here leaves the existing entry completely untouched - no
failure-count increment, no auto-delete. Only the scheduled cron recheck (`lean-fdp-index
recheck-all`) advances that self-curation bookkeeping; this endpoint never does, on purpose - a
rejection here doesn't accidentally move an entry closer to being pruned.

## Delete an entry

```sh
curl -X POST "https://your-index.example/entries/delete" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"uri": "https://fdp.example.org/"}'
```

```json
{"status": "deleted"}
```

Removes the entry's own named graph and its registry entry. If that entry's own registration
discovered other resources (via traversal or splitting), those are separate registry entries and
are **not** deleted along with it - delete them individually if you want them gone too.

## Querying the data (SPARQL)

Everything above is the registration/administration API - it's not how you actually query what's
been registered. Each registered resource's full harvested RDF lives in its own named graph (keyed
by the resource's own URI), on a separate, public, anonymous, read-only SPARQL endpoint:

```
https://your-index.example/sparql
```

This is a real, standards-compliant **SPARQL 1.1 Protocol** endpoint (query only - there is no
public SPARQL Update anywhere) - confirmed end-to-end with a generic SPARQL client library
(Python's `SPARQLWrapper`), not just hand-written `curl` calls, so any standard SPARQL tooling
(a triple-store browser, a SPARQL client library in any language, `rdflib`'s own `SPARQLStore`)
can point at it directly and get correct results.

**Use POST, not GET.** The production deployment's Cloudflare proxy rejects some well-formed
multi-line queries over GET with `400 Bad Request` (confirmed: the underlying endpoint itself
handles them fine - this is Cloudflare's own edge layer, not this project's nginx/Virtuoso). A
Cloudflare-side fix/workaround is a possible future improvement; until then, POST avoids the
issue entirely and is what the example below uses.

Since every resource has its own named graph, a query over *everything* registered needs to match
across all of them with `GRAPH ?g { ... }` rather than assuming a single default graph. For example,
every registered `DataService`'s title and endpoint:

```sh
curl "https://your-index.example/sparql" \
  -H "Accept: application/sparql-results+json" \
  --data-urlencode 'query=PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dcterms: <http://purl.org/dc/terms/>
SELECT ?dataService ?title ?endpointURL WHERE {
  GRAPH ?g {
    ?dataService a dcat:DataService ;
                 dcterms:title ?title ;
                 dcat:endpointURL ?endpointURL .
  }
}
ORDER BY ?title'
```

(`curl` without `-G` sends `--data-urlencode` as a POST body, `application/x-www-form-urlencoded`
by default - exactly the SPARQL 1.1 Protocol's POST form.)

```json
{
  "head": { "vars": ["dataService", "title", "endpointURL"] },
  "results": {
    "bindings": [
      {
        "dataService": { "type": "uri", "value": "https://fdp.example.org/dataservice/1" },
        "title": { "type": "literal", "value": "Example Beacon API" },
        "endpointURL": { "type": "uri", "value": "https://fdp.example.org/beacon/" }
      }
    ]
  }
}
```

This is the same endpoint the admin UI's own "Preview" buttons use (decision #17 in
`ARCHITECTURE.md`) - anything that works there works with `curl` too. It's also the one place any
triple not surfaced by `GET /entries` - custom `dcterms:type` values, discoverability markers a
publisher's own vocabulary defines, warnings, or anything else in a resource's own harvested RDF -
can be queried directly.

## Errors

Every error response is `{"error": "<message>"}`. Common cases:

| status | when |
|---|---|
| 400 | A required field is missing/invalid, `limit`/`offset`/`sort`/`order` (on `/entries`) or `limit` (on `/failures`) aren't valid, or `clientUrl` isn't a well-formed `http(s)` URL (see Register, above). |
| 401 | Missing or wrong `Authorization` header on `/entries/delete`. |
