README.md

# Frugal FDP Index

A minimal, SPARQL-only FAIR Data Point Index for the ERDERA Virtual Platform. See
[ARCHITECTURE.md](ARCHITECTURE.md) for the full design and the reasoning behind it, and
`report/` for the 2026-10-23 audit of the current production Index that motivated this project.

## Development setup

```sh
python3 -m pip install -e ".[dev]"
```

## Running the tests

```sh
python3 -m pytest                          # fast unit tests only (default)
python3 -m pytest -m "not integration"     # same, explicit
python3 -m pytest --cov=frugal_fdp_index --cov-report=term-missing   # with coverage
```

One test (`tests/test_store.py::test_against_real_virtuoso`) is marked `integration` and talks
to a real Virtuoso instance instead of mocking HTTP calls. It skips itself automatically unless
`FRUGAL_FDP_INDEX_TEST_VIRTUOSO_URL` (and optionally `FRUGAL_FDP_INDEX_TEST_VIRTUOSO_PASSWORD`) is
set to a running instance.

All other tests are self-contained: no network access and no running Virtuoso required. Several
reuse real, already-harvested RDF from `backup/entries/` (the 2026-10-23 production-Index audit)
as realistic fixtures, covering known-healthy, known-empty, and known-mixed-health cases.
