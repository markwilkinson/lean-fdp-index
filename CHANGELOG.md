# Changelog

All notable changes to this project are documented here. See [ARCHITECTURE.md](ARCHITECTURE.md)
for the full reasoning behind each decision.

## [0.8.0] - 2026-11-25

### Added
- FAIR Champion QC (decision #22): an operator-configured Benchmarking Algorithm can now
  be attached to ingestion (`LEAN_FDP_INDEX_QC_CONFIG`). Every Champion Condition relevant
  to a resource's type (its own `types` list, or the literal `"default"` meaning "every
  type") is evaluated independently, each with its own severity (`mandatory` -> reject,
  `warn` -> accept with warning) - Champion itself decides pass/fail per Condition,
  Lean-FDP-Index only routes those verdicts into its own existing accept/warn/reject
  machinery, and only ever reports on Conditions actually relevant to that resource (a
  DataService-only Condition is simply never evaluated or mentioned for a Dataset). No
  cascading - a rejected sub-resource doesn't affect its parent's own verdict, but the
  parent picks up a summary warning noting how many of its discovered sub-resources didn't
  make it in, since fire-and-forget registration gives a publisher no other way to find
  out. Champion being unreachable degrades gracefully - QC is simply skipped for that run.
  Admin UI: a homepage footer link to the algorithm's landing page, and a per-entry
  "Reproduce" button that opens Champion's own rendered report for that resource in a new
  tab.
- `recheck-all` (decision #23) now only rechecks entries whose own `last_checked` is at
  least 48h old (`--force` to recheck everything regardless, e.g. after a QC config
  change), and the cron that invokes it moved from daily to hourly - so staggered entries
  get caught close to when they're actually due, and no single run's batch (or Champion
  QC load) balloons the way a once-daily sweep over a large index would. An OS-level
  advisory lock guards against two overlapping runs regardless.

### Changed
- A warning's text may now carry a trailing `(guidance: <url>)` suffix (Champion's own
  per-condition guidance link) - `warnings` stays `string[]`; the admin UI renders that
  suffix as a separate clickable link next to the warning badge, since the existing
  tooltip (a native `title` attribute) can't render a link at all.

### Fixed
- Champion QC was silently never executing at all: `requests.post(..., allow_redirects=True)`
  (the default) demotes a 301/302/303 retry to GET, dropping the POST body - and
  Champion's own `w3id.org/FAIR-Champion/...` PIDs currently 302-redirect, landing on a
  GET route that still returns 200 with valid (but wrong-shaped) JSON, so nothing ever
  raised. Caught by sanity-checking a known-bad example against the live service rather
  than trusting a suspiciously clean first audit result (0 rejected, 0 warned, 114
  passed). Fixed by following redirects manually, re-POSTing at every hop.
- A Champion condition's `guidances[i]` is a list of `[url, text]` pairs, not a bare
  pair itself - fixed the warning text to iterate every pair instead of misreading the
  first pair's two elements as one malformed guidance URL.

## [0.7.0] - 2026-11-21

### Added
- Keyword search (decision #21): `GET /entries?q=<keyword>` restricts the listing to
  entries whose cached title or description contains it (case-insensitive substring,
  matching both still only returns an entry once). The admin UI's new search box
  renders results through the exact same table/pager as the unfiltered listing - no
  second view to keep in sync. Clicking the project's own brand block clears an active
  search and returns to the full listing (standard "click the logo to go home").
  Required caching `dcterms:description` at ingest time, same mechanism as title/type.

### Changed
- Admin UI: the Preview/Diagnostics buttons (decision #17/#19) now toggle - clicking an
  already-open one closes it, with a visual "active" state while its output is showing,
  rather than only ever opening and overwriting.
- Admin UI: an operator-configured project logo (decision #20) now matches the height
  of the project's own brand text rather than looking undersized next to it.

## [0.6.0] - 2026-11-21

### Added
- Operator-configurable branding (decision #20): a project-specific logo shown beside this
  project's own generic mark (`LEAN_FDP_INDEX_LOGO_URL`/`_LOGO_LINK`/`_LOGO_ALT`), and a
  free-form HTML acknowledgement block injected at the foot of the page
  (`LEAN_FDP_INDEX_FOOTER_HTML` - grant numbers, partner logos, whatever a deployer wants
  there, not one fixed field). A new generic `GET /assets/<file>` route serves a
  deployment's own logo image. All optional, nothing shown unless configured.
- `GET /failures` (decision #19): tails the rolling CSV failure log, newest first - the
  only way to see a rejection reason now that registration is fire-and-forget (below).
  Surfaced on the admin UI as a "Recent Failures" button next to the preview queries.

### Changed
- `POST /` is now fire-and-forget (decision #19): only `clientUrl`'s basic shape is
  validated synchronously; the actual fetch/QC/traversal runs on a background thread, and
  `204` means "accepted," not "succeeded." Found necessary live: any reverse proxy/CDN in
  front of a real deployment (Cloudflare, in the case that surfaced this) has its own
  timeout outside this project's control, and a slow-but-successful registration looked
  like a failure to the caller even though the server finished the work.
- Admin UI: the Status column is now "Warnings" - the underlying status field only ever
  has two real values in practice (rejections are never stored), so the old pill text was
  redundant with the warning count already shown next to it; now reads "none" or the
  existing hoverable count.
- Admin UI: a resource's full title now always shows on hover, not only past the 60-char
  display cap - the CSS ellipsis can visually truncate well before that length depending
  on actual column width.

### Fixed
- gunicorn/nginx timeouts raised to 300s (decision #18) - gunicorn's 30s default was
  silently killing any registration whose fetch/QC/traversal took longer than that,
  returning a bare 500 with no useful reason. Broke registering any sufficiently large FDP
  (confirmed live: 89 resources) through the real HTTP API, even though the identical
  registration worked fine via the CLI.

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
