from pathlib import Path

import pytest
import rdflib

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

# Real fixtures from the 2026-10-23 production-Index audit (see ARCHITECTURE.md). Only the
# specific entries actually used below are copied into tests/fixtures/ and tracked in git -
# the full audit (backup/, healthy/, dead/, report/) stays local-only (gitignored), since it
# names specific partner organizations' broken infrastructure.
EATRIS_UUID = "d822792e-fcb9-47d6-8c65-8481cf471c22"
EATRIS_CATALOG_URI = "https://fdp.eatris.eu/catalog/81a1e98e-b0b6-4ae5-9c95-700c859f499e"

MIXED_DEAD_UUID = "bd9320cf-000d-4a9b-aad4-4ab4840571dc"
MIXED_DEAD_CATALOG_URI = "http://45.88.81.224:7070/catalog/63bab2d8-a345-4b4a-8a47-86ed500ed17d"
MIXED_DEAD_DATASERVICE_URI = "http://45.88.81.224:7070"

WIKIPATHWAYS_UUID = "980b63ff-5548-4bd9-aed5-d06dc52f58f6"
WIKIPATHWAYS_DATASERVICE_URI = "https://fdp.wikipathways.org/index.ttl"

CASTOREDC_UUID = "b66277e4-d060-46e5-88b5-3c055b308570"  # empty harvest

MOLGENIS_UUID = "ce8b5349-46be-4b98-8d26-66359ceb3da3"  # has a malformed DataService
MOLGENIS_MALFORMED_DATASERVICE_URI = "https://directory-backend.molgenis.net/api/fdp"


def _load_backup_ttl(uuid: str) -> str:
    return (FIXTURES_DIR / uuid / "data.ttl").read_text()


@pytest.fixture
def load_backup_graph():
    def _load(uuid: str) -> rdflib.Graph:
        g = rdflib.Graph()
        g.parse(data=_load_backup_ttl(uuid), format="turtle")
        return g

    return _load


@pytest.fixture
def load_backup_ttl_text():
    return _load_backup_ttl


@pytest.fixture
def fake_url_checker():
    """fake_url_checker({url: (alive, detail), ...}, default=(True, "HTTP 200"))"""

    def _make(responses: dict, default=(True, "HTTP 200")):
        def checker(url):
            return responses.get(url, default)

        return checker

    return _make


@pytest.fixture
def fake_beacon_checker():
    """fake_beacon_checker({url: (looks_like_beacon, detail), ...}, default=(False, "not a beacon")).
    Tests must always pass one explicitly when a DataService is alive and untyped as a known
    Beacon type - otherwise qc.run_qc's default beacon_checker makes a real network call."""

    def _make(responses: dict | None = None, default=(False, "not probed")):
        responses = responses or {}

        def checker(url):
            return responses.get(url, default)

        return checker

    return _make
