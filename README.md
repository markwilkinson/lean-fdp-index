README.md

# Lean FDP Index

[![CI](https://github.com/markwilkinson/lean-fdp-index/actions/workflows/ci.yml/badge.svg)](https://github.com/markwilkinson/lean-fdp-index/actions/workflows/ci.yml)

A minimal, SPARQL-only FAIR Data Point Index for the ERDERA Virtual Platform. See
[ARCHITECTURE.md](ARCHITECTURE.md) for the full design, the reasoning behind every decision, and
the current status / what's left before this can go on a real server.

The 2026-10-23 audit of the current production Index that motivated this project (`backup/`,
`healthy/`, `dead/`, `report/`) is intentionally **not** in this repo - it names specific partner
organizations' broken infrastructure and stays local-only. `tests/fixtures/` holds just the small
subset of that data (each site's own public RDF, not the audit's judgment) needed to run the tests
from a fresh clone.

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

## Status (end of day, 2026-10-24)

Built, tested (70 passing tests, CI green), and verified live against a real sandbox Virtuoso and
real ERDERA FDPs - see ARCHITECTURE.md's "Open / deferred decisions" for the full punch list.
Not yet done: an actual deployment target/server, a scoped non-`dba` Virtuoso service account (the
DROP/CLEAR privilege question is still unverified for a restricted account), cron actually wired up
anywhere, and migrating the current production Index's real entries into this one.
