import datetime
from unittest.mock import Mock

from lean_fdp_index import scheduler
from lean_fdp_index.qc import QcReport, Verdict
from lean_fdp_index.registry import RegistryEntry

NOW = datetime.datetime(2026, 10, 23, 12, 0, 0)


def test_should_delete_after_three_consecutive_failures():
    entry = RegistryEntry(uri="u", url="x", consecutive_failures=3, last_success=NOW)
    assert scheduler.should_delete(entry, NOW) is True


def test_should_not_delete_after_two_consecutive_failures():
    entry = RegistryEntry(uri="u", url="x", consecutive_failures=2, last_success=NOW)
    assert scheduler.should_delete(entry, NOW) is False


def test_should_delete_after_eight_days_since_last_success():
    entry = RegistryEntry(uri="u", url="x", consecutive_failures=1, last_success=NOW - datetime.timedelta(days=8))
    assert scheduler.should_delete(entry, NOW) is True


def test_should_not_delete_after_exactly_seven_days():
    entry = RegistryEntry(uri="u", url="x", consecutive_failures=1, last_success=NOW - datetime.timedelta(days=7))
    assert scheduler.should_delete(entry, NOW) is False


def test_due_for_recheck_never_checked_is_due():
    entry = RegistryEntry(uri="u", url="x", last_checked=None)
    assert scheduler.due_for_recheck(entry, NOW) is True


def test_due_for_recheck_recently_checked_is_not_due():
    entry = RegistryEntry(uri="u", url="x", last_checked=NOW - datetime.timedelta(hours=47))
    assert scheduler.due_for_recheck(entry, NOW) is False


def test_due_for_recheck_at_exactly_the_interval_is_due():
    entry = RegistryEntry(uri="u", url="x", last_checked=NOW - datetime.timedelta(hours=48))
    assert scheduler.due_for_recheck(entry, NOW) is True


def test_due_for_recheck_well_past_the_interval_is_due():
    entry = RegistryEntry(uri="u", url="x", last_checked=NOW - datetime.timedelta(days=10))
    assert scheduler.due_for_recheck(entry, NOW) is True


def test_recheck_entry_resets_failures_on_success(mocker):
    """ingest() now owns its own registry upserts (for entry itself and anything it
    discovers) - scheduler.recheck_entry no longer calls registry.upsert_on_success
    directly, just passes `now` through so ingest()'s own upsert is deterministic."""
    mock_ingest = mocker.patch(
        "lean_fdp_index.scheduler.ingest_module.ingest",
        return_value=Mock(
            verdict=Verdict.ACCEPT, report=QcReport(verdict=Verdict.ACCEPT, reason="ok"), title="Example Title"
        ),
    )
    mock_upsert = mocker.patch("lean_fdp_index.scheduler.registry.upsert_on_success")
    entry = RegistryEntry(uri="u", url="x", consecutive_failures=2)
    store = Mock()

    action = scheduler.recheck_entry(entry, store, NOW)

    assert action == "kept"
    mock_ingest.assert_called_once_with(entry.uri, entry.url, store, scheduler.fetch.check_url_liveness, now=NOW)
    mock_upsert.assert_not_called()
    store.delete_graph.assert_not_called()


def test_recheck_entry_deletes_after_third_consecutive_failure(mocker):
    mocker.patch(
        "lean_fdp_index.scheduler.ingest_module.ingest",
        return_value=Mock(verdict=Verdict.REJECT, report=None),
    )
    mocker.patch("lean_fdp_index.scheduler.registry.remove_entry")
    entry = RegistryEntry(uri="https://dead.example/", url="x", consecutive_failures=2, last_success=NOW)
    store = Mock()

    action = scheduler.recheck_entry(entry, store, NOW)

    assert action == "deleted"
    assert entry.consecutive_failures == 3
    store.delete_graph.assert_called_once_with("https://dead.example/")


def test_recheck_entry_keeps_after_first_failure(mocker):
    mocker.patch(
        "lean_fdp_index.scheduler.ingest_module.ingest",
        return_value=Mock(verdict=Verdict.REJECT, report=None),
    )
    mocker.patch("lean_fdp_index.scheduler.registry.upsert_entry")
    entry = RegistryEntry(uri="u", url="x", consecutive_failures=0, last_success=NOW)
    store = Mock()

    action = scheduler.recheck_entry(entry, store, NOW)

    assert action == "kept"
    assert entry.consecutive_failures == 1
    store.delete_graph.assert_not_called()
