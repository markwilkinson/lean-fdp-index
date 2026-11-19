import csv
import datetime

import pytest

from lean_fdp_index import failure_log

NOW = datetime.datetime(2026, 10, 31, 9, 0, 0)


@pytest.fixture(autouse=True)
def log_path(tmp_path, monkeypatch):
    path = tmp_path / "failures.csv"
    monkeypatch.setenv("LEAN_FDP_INDEX_FAILURE_LOG", str(path))
    return path


def _rows(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.reader(f))


def test_creates_file_with_header_and_one_row(log_path):
    failure_log.log_failure("https://example.org/1", "connection refused", NOW)

    rows = _rows(log_path)
    assert rows[0] == failure_log.HEADER
    assert rows[1] == ["https://example.org/1", NOW.isoformat(), "connection refused"]


def test_appends_without_duplicating_header(log_path):
    failure_log.log_failure("https://example.org/1", "first failure", NOW)
    failure_log.log_failure("https://example.org/2", "second failure", NOW)

    rows = _rows(log_path)
    assert rows[0] == failure_log.HEADER
    assert len(rows) == 3
    assert rows[2] == ["https://example.org/2", NOW.isoformat(), "second failure"]


def test_reason_with_commas_and_quotes_round_trips(log_path):
    reason = 'could not retrieve RDF: "timeout", retried 3 times, gave up'
    failure_log.log_failure("https://example.org/1", reason, NOW)

    rows = _rows(log_path)
    assert rows[1][2] == reason


def test_defaults_now_to_current_time_when_omitted(log_path):
    before = datetime.datetime.now()
    failure_log.log_failure("https://example.org/1", "boom")
    after = datetime.datetime.now()

    rows = _rows(log_path)
    logged_at = datetime.datetime.fromisoformat(rows[1][1])
    assert before <= logged_at <= after


def test_read_recent_empty_when_file_missing(log_path):
    assert failure_log.read_recent() == []


def test_read_recent_returns_newest_first(log_path):
    failure_log.log_failure("https://example.org/1", "first", NOW)
    failure_log.log_failure("https://example.org/2", "second", NOW)
    failure_log.log_failure("https://example.org/3", "third", NOW)

    rows = failure_log.read_recent()

    assert [r["url"] for r in rows] == [
        "https://example.org/3", "https://example.org/2", "https://example.org/1",
    ]
    assert rows[0]["reason"] == "third"
    assert rows[0]["date"] == NOW.isoformat()


def test_read_recent_respects_limit(log_path):
    for i in range(5):
        failure_log.log_failure(f"https://example.org/{i}", f"reason {i}", NOW)

    rows = failure_log.read_recent(limit=2)

    assert [r["url"] for r in rows] == ["https://example.org/4", "https://example.org/3"]


def test_write_failure_is_swallowed_not_raised(tmp_path, monkeypatch, capsys):
    # Point the log at a path whose parent can never be created (a file, not a dir).
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x")
    monkeypatch.setenv("LEAN_FDP_INDEX_FAILURE_LOG", str(blocker / "failures.csv"))

    failure_log.log_failure("https://example.org/1", "boom", NOW)

    assert "could not write failure log entry" in capsys.readouterr().err
