import datetime
import fcntl
from unittest.mock import Mock

import pytest

from lean_fdp_index import cli
from lean_fdp_index.ingest import EntityResult
from lean_fdp_index.qc import QcReport, Verdict
from lean_fdp_index.registry import RegistryEntry

NOW = datetime.datetime(2026, 11, 23, 12, 0, 0)


@pytest.fixture(autouse=True)
def virtuoso_env(monkeypatch, tmp_path):
    monkeypatch.setenv("LEAN_FDP_INDEX_VIRTUOSO_URL", "http://localhost:18892")
    monkeypatch.setenv("LEAN_FDP_INDEX_VIRTUOSO_PASSWORD", "dba")
    # Isolates each test's recheck-all lock from the real /tmp default and from other
    # tests - LEAN_FDP_INDEX_RECHECK_LOCK is read fresh inside cmd_recheck_all itself
    # (not a module-level constant), so this monkeypatch actually takes effect.
    monkeypatch.setenv("LEAN_FDP_INDEX_RECHECK_LOCK", str(tmp_path / "recheck-all.lock"))


def test_register_accept_returns_zero(mocker):
    """ingest() owns its own registry writes now - the CLI command just reports."""
    report = QcReport(verdict=Verdict.ACCEPT, reason="ok")
    mocker.patch("lean_fdp_index.cli.VirtuosoStore")
    mocker.patch(
        "lean_fdp_index.cli.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=[]),
    )

    code = cli.main(["register", "https://example.org/1", "https://example.org/1.ttl"])

    assert code == 0


def test_register_reports_discovered_and_unreachable(mocker, capsys):
    report = QcReport(verdict=Verdict.ACCEPT, reason="ok")
    discovered = [
        EntityResult(uri="https://x/a", url="https://x/a", verdict=Verdict.ACCEPT),
        EntityResult(
            uri="https://x/dead", url="https://x/dead", verdict=Verdict.REJECT, reason="HTTP 404"
        ),
    ]
    mocker.patch("lean_fdp_index.cli.VirtuosoStore")
    mocker.patch(
        "lean_fdp_index.cli.ingest_module.ingest",
        return_value=Mock(error=None, report=report, discovered=discovered),
    )

    code = cli.main(["register", "https://example.org/1", "https://example.org/1.ttl"])

    assert code == 0
    captured = capsys.readouterr()
    assert "discovered 1 additional resource" in captured.out
    assert "skipped (unreachable): https://x/dead: HTTP 404" in captured.err


def test_register_reject_returns_nonzero(mocker, capsys):
    mocker.patch("lean_fdp_index.cli.VirtuosoStore")
    mocker.patch(
        "lean_fdp_index.cli.ingest_module.ingest",
        return_value=Mock(error="empty harvest", report=None),
    )

    code = cli.main(["register", "https://example.org/1", "https://example.org/1.ttl"])

    assert code == 1
    assert "REJECT" in capsys.readouterr().err


def test_recheck_all_reports_kept_and_deleted(mocker, capsys):
    mocker.patch("lean_fdp_index.cli.VirtuosoStore")
    entries = [
        RegistryEntry(uri="https://example.org/alive", url="x"),
        RegistryEntry(uri="https://example.org/dying", url="y", consecutive_failures=2),
    ]
    mocker.patch("lean_fdp_index.cli.registry.list_entries", return_value=entries)
    mocker.patch("lean_fdp_index.cli.scheduler.recheck_entry", side_effect=["kept", "deleted"])

    code = cli.main(["recheck-all"])

    out = capsys.readouterr().out
    assert code == 0
    assert "1 kept, 1 deleted" in out


def test_recheck_all_only_processes_due_entries_by_default(mocker, capsys):
    mocker.patch("lean_fdp_index.cli.VirtuosoStore")
    mocker.patch("lean_fdp_index.cli.datetime.datetime", **{"now.return_value": NOW})
    entries = [
        RegistryEntry(uri="https://example.org/not-due", url="x", last_checked=NOW - datetime.timedelta(hours=1)),
        RegistryEntry(uri="https://example.org/due", url="y", last_checked=NOW - datetime.timedelta(hours=49)),
    ]
    mocker.patch("lean_fdp_index.cli.registry.list_entries", return_value=entries)
    mock_recheck = mocker.patch("lean_fdp_index.cli.scheduler.recheck_entry", return_value="kept")

    code = cli.main(["recheck-all"])

    assert code == 0
    mock_recheck.assert_called_once_with(entries[1], mocker.ANY, NOW)
    assert "1 checked" in capsys.readouterr().out


def test_recheck_all_force_processes_everything_regardless_of_age(mocker, capsys):
    mocker.patch("lean_fdp_index.cli.VirtuosoStore")
    entries = [
        RegistryEntry(uri="https://example.org/not-due", url="x", last_checked=NOW),
        RegistryEntry(uri="https://example.org/due", url="y", last_checked=NOW - datetime.timedelta(hours=49)),
    ]
    mocker.patch("lean_fdp_index.cli.registry.list_entries", return_value=entries)
    mock_recheck = mocker.patch("lean_fdp_index.cli.scheduler.recheck_entry", return_value="kept")

    code = cli.main(["recheck-all", "--force"])

    assert code == 0
    assert mock_recheck.call_count == 2
    assert "2 checked" in capsys.readouterr().out


def test_recheck_all_skips_when_already_running(mocker, capsys, monkeypatch, tmp_path):
    """Simulates a second invocation while a prior recheck-all is still mid-run - the
    OS-level lock (same file another instance would hold open) must make this one skip
    entirely, not run concurrently."""
    lock_path = tmp_path / "held.lock"
    monkeypatch.setenv("LEAN_FDP_INDEX_RECHECK_LOCK", str(lock_path))
    holder = open(lock_path, "w")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        mocker.patch("lean_fdp_index.cli.VirtuosoStore")
        mock_list = mocker.patch("lean_fdp_index.cli.registry.list_entries")

        code = cli.main(["recheck-all"])

        assert code == 0
        mock_list.assert_not_called()
        assert "already running" in capsys.readouterr().err
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        holder.close()


def test_bulk_register_reports_summary_and_skips_comments(mocker, capsys, tmp_path):
    urls_file = tmp_path / "urls.txt"
    urls_file.write_text(
        "# a comment\n"
        "\n"
        "https://example.org/ok\n"
        "https://example.org/warn\n"
        "https://example.org/dead\n"
    )
    reports_by_url = {
        "https://example.org/ok": Mock(
            error=None, report=QcReport(verdict=Verdict.ACCEPT, reason="ok"), discovered=[]
        ),
        "https://example.org/warn": Mock(
            error=None,
            report=QcReport(verdict=Verdict.ACCEPT_WITH_WARNING, reason="ok", warnings=["w"]),
            discovered=[],
        ),
        "https://example.org/dead": Mock(error="connection refused", report=None, discovered=[]),
    }
    mocker.patch("lean_fdp_index.cli.VirtuosoStore")
    mocker.patch(
        "lean_fdp_index.cli.ingest_module.ingest",
        side_effect=lambda uri, url, store: reports_by_url[url],
    )

    code = cli.main(["bulk-register", str(urls_file)])

    assert code == 0
    out = capsys.readouterr().out
    assert "REJECT  https://example.org/dead: connection refused" in out
    assert "3 attempted, 1 accepted, 1 accepted with warning, 1 rejected" in out


def test_missing_required_env_var_raises(monkeypatch):
    monkeypatch.delenv("LEAN_FDP_INDEX_VIRTUOSO_PASSWORD", raising=False)

    with pytest.raises(KeyError):
        cli.main(["register", "https://example.org/1", "https://example.org/1.ttl"])
