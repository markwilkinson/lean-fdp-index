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

Everything else - registration (`POST /`) and `GET /entries` - needs no authentication.
Registration is deliberately open: it matches the FAIR Data Point reference implementation's own
Index ping endpoint exactly, so anything already built to register with a reference-implementation
Index - a real FDP's own periodic self-ping, `FDP-Index-Proxy` - can register here with zero
changes. (The reference implementation itself relies on rate limiting rather than a key to bound
abuse of that endpoint; this Index does not yet implement that - see `ARCHITECTURE.md`'s punch
list.) `GET /entries` is open because it's a read of the same operational metadata that's already
queryable anonymously through the public SPARQL endpoint, just paginated and sorted for
convenience.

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
and `order=desc` to reverse either one.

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

That's the entire success response - no body, matching upstream exactly (its own harvesting is
asynchronous, decoupled from the ping's HTTP response, so it has nothing to report synchronously
either). Registering isn't just "fetch this one URL," though: the Index also **traverses** (follows
a small, fixed set of containment links - the kind a FAIR Data Point reference-implementation uses
to point from a Catalog to its Datasets, a Dataset to its Distributions and DataServices, and so on
- for anything the document doesn't already describe in full) and **splits** out any other resource
that's already fully described in a document it has in hand (a single file bundling several
resources together). Either way, every such resource ends up as its own entry, independently
re-checked and independently prunable later. None of that shows up in the `204` itself - check
`GET /entries` afterward to see what was actually registered, including anything discovered along
the way, and each entry's own `warnings` if it came back `accepted_with_warning`.

On failure:

```json
{"error": "could not retrieve RDF from https://dead.example/: connection refused"}
```

| status | meaning |
|---|---|
| 204 | Registered cleanly (with or without QC warnings - check the entry's own `warnings` via `GET /entries`). |
| 400 | `clientUrl` missing/not a URL, or registration was rejected - the fetch failed, the response was empty/unparseable, or `clientUrl` isn't actually described as a subject in the fetched graph. Nothing is stored in the rejection case. |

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

## Errors

Every error response is `{"error": "<message>"}`. Common cases:

| status | when |
|---|---|
| 400 | A required field is missing/invalid, `limit`/`offset` aren't valid, or `POST /` rejected the resource (see Register, above). |
| 401 | Missing or wrong `Authorization` header on `/entries/delete`. |
