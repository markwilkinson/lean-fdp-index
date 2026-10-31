# Changelog

All notable changes to this project are documented here. See [ARCHITECTURE.md](ARCHITECTURE.md)
for the full reasoning behind each decision.

## [0.3.0] - 2026-10-30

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
