import datetime

from . import fetch, ingest as ingest_module, registry
from .qc import Verdict

MAX_CONSECUTIVE_FAILURES = 3
MAX_DAYS_SINCE_SUCCESS = 7


def should_delete(entry: registry.RegistryEntry, now: datetime.datetime) -> bool:
    if entry.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
        return True
    if entry.last_success is not None and (now - entry.last_success).days > MAX_DAYS_SINCE_SUCCESS:
        return True
    return False


def recheck_entry(
    entry: registry.RegistryEntry,
    store,
    now: datetime.datetime,
    url_checker=fetch.check_url_liveness,
) -> str:
    """Re-runs the ingest pipeline for an already-registered entry, updates its failure
    bookkeeping, and deletes it outright once the self-curation threshold is crossed.
    Returns 'kept' or 'deleted'."""
    result = ingest_module.ingest(entry.uri, entry.url, store, url_checker)

    if result.verdict == Verdict.REJECT:
        entry.last_checked = now
        entry.consecutive_failures += 1
        if should_delete(entry, now):
            store.delete_graph(entry.uri)
            registry.remove_entry(store, entry.uri)
            return "deleted"
        registry.upsert_entry(store, entry)
        return "kept"

    registry.upsert_on_success(store, entry.uri, entry.url, result.report, now, title=result.title)
    return "kept"
