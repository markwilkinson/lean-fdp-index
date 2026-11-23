# Lean FDP Index

[![CI](https://github.com/markwilkinson/lean-fdp-index/actions/workflows/ci.yml/badge.svg)](https://github.com/markwilkinson/lean-fdp-index/actions/workflows/ci.yml)

A minimal, SPARQL-only FAIR Data Point Index. See [ARCHITECTURE.md](ARCHITECTURE.md) for the full
design, the reasoning behind every decision, and the current status / what's left before this can
go on a real server; [CHANGELOG.md](CHANGELOG.md) for what changed in each release; and
[API.md](API.md) for how to register/list/re-check/delete entries (also served live, as an OpenAPI
spec, at `GET /openapi.yaml`).

The 2026-10-23 audit of the current production Index that motivated this project
(`erdera/{backup,healthy,dead,report}/` - one such folder per Index audited; `germplasm/` is the
next one) is intentionally **not** in this repo - it names specific partner organizations' broken
infrastructure and stays local-only. `tests/fixtures/` holds just the small subset of that data
(each site's own public RDF, not the audit's judgment) needed to run the tests from a fresh clone.

## Development setup

```sh
python3 -m pip install -e ".[dev]"
```

## Running the tests

```sh
python3 -m pytest                          # fast unit tests only (default)
python3 -m pytest -m "not integration"     # same, explicit
python3 -m pytest --cov=lean_fdp_index --cov-report=term-missing   # with coverage
```

One test (`tests/test_store.py::test_against_real_virtuoso`) is marked `integration` and talks
to a real Virtuoso instance instead of mocking HTTP calls. It skips itself automatically unless
`LEAN_FDP_INDEX_TEST_VIRTUOSO_URL` (and optionally `LEAN_FDP_INDEX_TEST_VIRTUOSO_PASSWORD`) is
set to a running instance. CI runs the full suite, including this one, against a real Virtuoso
service container on every push.

All other tests are self-contained: no network access and no running Virtuoso required. Several
reuse real RDF from `tests/fixtures/` (sourced from the 2026-10-23 production-Index audit) as
realistic fixtures, covering known-healthy, known-empty, and known-mixed-health cases.

## Running it locally

```sh
# bring up a sandbox Virtuoso (see sandbox/docker-compose.yml)
cd sandbox && docker compose up -d && cd ..

export LEAN_FDP_INDEX_VIRTUOSO_URL="http://localhost:18892"
export LEAN_FDP_INDEX_VIRTUOSO_PASSWORD="dba"

# register one resource
python3 -m lean_fdp_index.cli register "<uri>" "<fetch-url>"

# re-run the ingest pipeline for everything already registered (the cron body)
python3 -m lean_fdp_index.cli recheck-all

# or run the HTTP service (registration endpoint + admin UI)
export LEAN_FDP_INDEX_API_KEY="dev-key"
python3 -m lean_fdp_index.wsgi
# then open http://127.0.0.1:5055/ in a browser: lists registered entries (sorted, paginated),
# with Ping/Delete per row and a one-field form to register a new URL. Paste the API key above
# into the page's "API key" field first - it's required for register/ping/delete, not for listing.
```

## Deploying

```sh
cd deploy
cp env_template .env   # fill in real secrets - see comments in the file
docker compose up -d
# http://<host>:${LEAN_FDP_INDEX_PUBLIC_PORT:-80}/        -> admin UI
# http://<host>:${LEAN_FDP_INDEX_PUBLIC_PORT:-80}/sparql  -> public, anonymous, read-only SPARQL
```

Three hardened containers (`virtuoso`, `index`, `proxy`) - see ARCHITECTURE.md decision #12 for
the full security posture (capability drops, the nginx allowlist that keeps Virtuoso's privileged
`-auth` endpoints off the public internet, and the cron setup). TLS is assumed to be terminated
upstream of this host, not inside the stack.

Every registration/re-check rejection (whatever URL, whatever path - direct, via the UI, or
discovered mid-traversal) is appended to a rolling CSV log at `./data/failures.csv` on the host
(`url,date,reason`) - useful for spotting whether your users are making the same mistake
repeatedly, not just whatever's visible on-screen for one registration at a time. Path is
`LEAN_FDP_INDEX_FAILURE_LOG`; defaults to `lean-fdp-index-failures.csv` in the working directory
for local/CLI use outside Docker.

## Status (last updated 2026-10-31)

Built, tested (107 passing tests, CI green), and verified live against a real sandbox Virtuoso,
real reference-implementation FDPs, and a full hardened Docker deployment with cron actually
running inside the container - see ARCHITECTURE.md's punch list for what's still open.
Registration now traverses and splits reference-implementation-style FDPs automatically
(ARCHITECTURE.md decision #1) - verified live against the real `https://w3id.org/duchenne-fdp`
(one registration call discovered and registered 8 further resources 3 levels deep, correctly
skipped 4 dead pointers, and the fixed VP Portal queries found all 9). Each registered entry now
also records its resource type (Catalog, Dataset, DataService...), shown as its own column in the
admin UI. Registration itself now matches the FAIR Data Point reference implementation's own Index
ping endpoint exactly (`POST /`, `{"clientUrl": "..."}`, no API key - decision #13), making this a
drop-in replacement wherever existing infrastructure already knows how to ping an Index; there's no
longer a separate re-check endpoint either, since re-registering an already-known URL does the same
thing - `/entries/delete` is the only route left that needs a key. Every rejection, from any path,
is also appended to a rolling CSV failure log for spotting systematic publisher errors over time
(decision #14). A registered resource's identity can now also be resolved via an explicit
`rdfs:isDefinedBy` declaration (decision #16) when the registered address doesn't itself describe
it - standards-compliant rather than a heuristic guess, flagged with a QC warning rather than
silently trusted. Verified end-to-end against a real backlog: migrating the 24 FDPs a prior
Index's own audit called healthy got 8 accepted outright (pulling in ~110 further resources via
traversal/splitting), with every rejection independently root-caused rather than taken at face
value (`lean-fdp-index bulk-register`). Not yet done: an actual deployment *host* to run this on,
a scoped non-`dba` Virtuoso service account (the DROP/CLEAR privilege question is still unverified
for a restricted account), and rate limiting on the now-open registration endpoint - all
deliberately deferred.
