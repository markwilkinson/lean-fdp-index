from unittest.mock import Mock

import pytest

from frugal_fdp_index import cli
from frugal_fdp_index.qc import QcReport, Verdict
from frugal_fdp_index.registry import RegistryEntry


@pytest.fixture(autouse=True)
def virtuoso_env(monkeypatch):
    monkeypatch.setenv("FRUGAL_FDP_INDEX_VIRTUOSO_URL", "http://localhost:18892")
    monkeypatch.setenv("FRUGAL_FDP_INDEX_VIRTUOSO_PASSWORD", "dba")


def test_register_accept_writes_registry_and_returns_zero(mocker):
    report = QcReport(verdict=Verdict.ACCEPT, reason="ok")
    mocker.patch("frugal_fdp_index.cli.VirtuosoStore")
    mocker.patch("frugal_fdp_index.cli.ingest_module.ingest", return_value=Mock(error=None, report=report))
    mock_upsert = mocker.patch("frugal_fdp_index.cli.registry.upsert_on_success")

    code = cli.main(["register", "https://example.org/1", "https://example.org/1.ttl"])

    assert code == 0
    mock_upsert.assert_called_once()


def test_register_reject_does_not_write_registry_and_returns_nonzero(mocker, capsys):
    mocker.patch("frugal_fdp_index.cli.VirtuosoStore")
    mocker.patch(
        "frugal_fdp_index.cli.ingest_module.ingest",
        return_value=Mock(error="empty harvest", report=None),
    )
    mock_upsert = mocker.patch("frugal_fdp_index.cli.registry.upsert_on_success")

    code = cli.main(["register", "https://example.org/1", "https://example.org/1.ttl"])

    assert code == 1
    mock_upsert.assert_not_called()
    assert "REJECT" in capsys.readouterr().err


def test_recheck_all_reports_kept_and_deleted(mocker, capsys):
    mocker.patch("frugal_fdp_index.cli.VirtuosoStore")
    entries = [
        RegistryEntry(uri="https://example.org/alive", url="x"),
        RegistryEntry(uri="https://example.org/dying", url="y", consecutive_failures=2),
    ]
    mocker.patch("frugal_fdp_index.cli.registry.list_entries", return_value=entries)
    mocker.patch("frugal_fdp_index.cli.scheduler.recheck_entry", side_effect=["kept", "deleted"])

    code = cli.main(["recheck-all"])

    out = capsys.readouterr().out
    assert code == 0
    assert "1 kept, 1 deleted" in out


def test_missing_required_env_var_raises(monkeypatch):
    monkeypatch.delenv("FRUGAL_FDP_INDEX_VIRTUOSO_PASSWORD", raising=False)

    with pytest.raises(KeyError):
        cli.main(["register", "https://example.org/1", "https://example.org/1.ttl"])
