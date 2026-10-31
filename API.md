# API

This covers the registration/administration API. A machine-readable description is served by the
running Index itself at `GET /openapi.yaml` (also linked from the admin UI's footer), and tracked
in the repo at [`src/lean_fdp_index/static/openapi.yaml`](src/lean_fdp_index/static/openapi.yaml).

This is **not** how you query the Index's actual data. That's a separate, public, anonymous,
read-only SPARQL endpoint - see the main [README](README.md#deploying) for that. This API is only
for registering, re-checking, deleting, and listing entries.

## Authentication

Three routes mutate state and require a Bearer token:

```
Authorization: Bearer <your-api-key>
```

The key is whatever `LEAN_FDP_INDEX_API_KEY` was set to on the server. If the server has no key
configured at all, those three routes refuse every request - fail closed, not open.

`GET /entries` needs no authentication - it's a read of the same operational metadata that's
already queryable (anonymously) through the public SPARQL endpoint, just paginated and sorted for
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
      "status": "accept",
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
everything. Sorted by title (case-insensitive), falling back to the URI for entries with no title.

## Register a resource

```sh
curl -X POST "https://your-index.example/entries" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"uri": "https://fdp.example.org/", "url": "https://fdp.example.org/"}'
```

`uri` and `url` are almost always the same value - you're registering a resource by its own URL.
They can differ if the resource's identifying URI and the URL you fetch its RDF from aren't the
same thing.

Registering isn't just "fetch this one URL." The Index also **traverses**: it follows a small,
fixed set of containment links (the kind a FAIR Data Point reference-implementation uses to point
from a Catalog to its Datasets, a Dataset to its Distributions and DataServices, and so on) for
anything the document doesn't already describe in full, and **splits** out any other resource that
*is* already fully described in a document it has in hand (a single file bundling several
resources together). Either way, every such resource ends up as its own entry, independently
re-checked and independently prunable later - not just a sub-part of the one you registered.

A successful registration reports what else it found along the way:

```json
{
  "verdict": "accept",
  "reason": "ok",
  "warnings": [],
  "notices": [],
  "discovered": 8,
  "discovery_failures": [
    {
      "uri": "https://fdp.example.org/dataservice/stale-1",
      "reason": "could not retrieve RDF from https://fdp.example.org/dataservice/stale-1: no content-negotiated format succeeded"
    }
  ]
}
```

- `discovered` - how many additional resources were found and successfully registered.
- `discovery_failures` - resources that were *found* (a document pointed at them) but couldn't
  actually be fetched or registered - a dead link, typically. These don't stop anything else from
  registering; they're just reported so you know they exist.

`verdict` is one of:

| verdict | HTTP status | meaning |
|---|---|---|
| `accept` | 201 | Registered cleanly, no issues. |
| `accept_with_warning` | 201 | Registered, but something's off - see `warnings` (e.g. a dead `DataService`, a missing `dcterms:title`). |
| `reject` | 422 | Nothing was stored. The fetch failed, the response was empty/unparseable, or `uri` isn't actually described in the fetched document. |

## Re-check (ping) an entry

```sh
curl -X POST "https://your-index.example/entries/recheck" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"uri": "https://fdp.example.org/"}'
```

```json
{"action": "kept"}
```

Runs the exact same pipeline as registration (including traversal) against the entry's stored
`url`. `action` is `"kept"` or `"deleted"` - an entry is deleted outright once it's failed 3
re-checks in a row, or it's been more than 7 days since its last success, whichever comes first.
This is also what runs automatically on the deployment's daily cron job; this endpoint just lets
you trigger it on demand for one entry.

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
| 400 | A required field is missing, or `limit`/`offset` aren't valid. |
| 401 | Missing or wrong `Authorization` header on a mutating route. |
| 404 | `/entries/recheck` called with a `uri` that isn't registered. |
| 422 | `POST /entries` rejected the resource (see Register, above). |
