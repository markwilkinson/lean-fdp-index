# Changelog

All notable changes to this project are documented here. See [ARCHITECTURE.md](ARCHITECTURE.md)
for the full reasoning behind each decision.

## [0.5.0] - 2026-10-31

### Added
- `GET /entries` can now sort by resource type (`sort=type`, plus `order=asc|desc` for either
  sort key) - title stays the default and is always the secondary key, so a type sort still
  groups consistently. The admin UI's Title and Type column headers are now clickable, with a
  sort-direction indicator.
- Optional, operator-configured "preview query" buttons on the admin UI (decision #17) - e.g. a
  VP's own discovery queries, so a publisher can self-check what they actually find right after
  registering, without separate tooling. Config-driven (`LEAN_FDP_INDEX_PREVIEW_QUERIES`, a JSON
  file of `{id, label, sparql}`), not baked into this generic project - no buttons at all when
  unset. Results render as simplified CSV, not a second query UI.

### Fixed
- Admin UI: the Type column's cell styling was applied to the `<td>` itself rather than an inner
  element, breaking its table-cell layout and leaving a visible blank gap under the value - caught
  by the user from a live screenshot.

## [0.4.0] - 2026-10-31

### Added
- `lean-fdp-index bulk-register <file>` - a generic CLI command for importing a plain list of
  URLs (one per line), each registered exactly as `register <url> <url>` would. Built to migrate
  the backlog of known-good FDPs from a prior Index's own audit, but useful for any one-off bulk
  import.
- Decision #16: when a registered address doesn't itself describe the resource being registered,
  an explicit `rdfs:isDefinedBy <that-address>` triple elsewhere in the fetched document is now
  honored as a standards-compliant way to resolve the *real* identity URI (the ERDERA VP Index
  migration surfaced several real FDPs self-identifying via a w3id.org persistent identifier
  rather than their physical hostname). Deliberately not a heuristic guess - only an explicit
  publisher declaration is trusted, and the registered entry is flagged with a QC warning
  ("not independently verified") rather than silently accepted. This standards-based approach -
  rather than requiring the resolved identity to itself be independently dereferenceable, which
  would have broken legitimate non-resolvable identifiers like `urn:` - was the user's own call.
  Every registered entity's own stored copy now also unconditionally records `rdfs:isDefinedBy`
  back to wherever it was actually fetched from (harmless even when identical to its own URI),
  also the user's suggestion.

### Fixed
- Admin UI: the entries table now uses fixed column widths with ellipsis truncation (Title/URI/
  Status/Last checked), so Ping/Delete are always visible without needing to scroll horizontally -
  previously a long status word alone (e.g. `accepted_with_warning`) could push them out of frame,
  caught by the user while reviewing a live deployment.

## [0.3.0] - 2026-10-31

Consistency between the API and UI regarding registration and ping, and the authorization required. Ping and re-register via the APIs that result in failure will NOT remove the entity from the registry. Only the automated ping, after three failures, will remove it.  Authenticated DELETE will remove it manually.

## [0.2.0] - 2026-10-30

### Added
- Admin UI: a single static page (`GET /`) listing registered entries, sorted and paginated
  server-side, with Ping (re-check) and Delete per row and a one-field form to register a new URL.
- Registration now traverses and splits automatically. A curated set of containment predicates
  (`fdp:metadataCatalog`, `dcat:dataset`, `dcat:distribution`, `dcat:service`/`accessService`,
  `ldp:contains`, `dct:hasPart`) is followed for any pointer not already described in a document
  already fetched, and every resource that ends up `VPDiscoverable` - whether found by traversal or
  sitting in a bundled document - gets its own named graph and its own independently-tracked
  registry entry. Verified live against a real reference-implementation FDP
  (`https://w3id.org/duchenne-fdp`): one `register` call discovered and registered 8 further
  resources 3 levels deep, and correctly skipped 4 dead pointers without failing anything else.
- Each registered entry now records its resource type (Catalog, Dataset, Distribution, DataService,
  FAIRDataPoint...), shown as its own Type column in the admin UI.
- The admin UI now shows the actual warnings, notices, and unreachable-discovery failures (with
  reason) after a register call, instead of a bare verdict string.
- A hardened Docker deployment (`deploy/`): three containers (Virtuoso, the Index app, an nginx
  allowlist proxy), each running with `cap_drop: ALL` and only the specific capabilities it
  actually needs added back. Virtuoso's privileged `-auth` endpoints are reachable only from the
  Index container, never the public internet - only its anonymous `/sparql` path is proxied
  through. The periodic recheck now runs via a real cron job inside the container (replacing the
  old `FDP-Index-Proxy`'s HTTP-ping-based cron).
- A project mark ("Convergent Signal") and favicon.

### Changed
- Project and package renamed from Frugal FDP Index / `frugal_fdp_index` to Lean FDP Index /
  `lean_fdp_index`.
- Admin UI restyled, including alternating row shading for readability.
- Generalized wording that had tied the project to one specific VP/consortium, so it reads as
  usable for any FDP ecosystem.

## [0.1.0] - 2026-10-24

Initial release: a minimal, SPARQL-only FAIR Data Point Index built as a deliberate alternative to
the FDP reference implementation's LDP/`ldp:contains` requirements (see ARCHITECTURE.md's "Why this
exists"). No crawler yet at this point - registration was exactly one fetch, one named graph (see
decision #1's 2026-10-30 revision above).

- Ingestion pipeline: content-negotiated fetch, QC (empty/unparseable rejection, per-`DataService`
  liveness check, live Beacon v2 probing, Portal-discoverability checks), our-copy-only
  normalization (`dct:hasPart` injection, `dcat:Resource` typing, `ejprd:vpConnection
  ejprd:VPDiscoverable` injection).
- Self-curating registry: periodic re-check with automatic pruning after repeated failures or a
  stale last-success date - no manual audit needed.
- CLI (`lean-fdp-index register` / `recheck-all`) and an authenticated HTTP registration endpoint.
