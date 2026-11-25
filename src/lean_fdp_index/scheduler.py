import datetime

from . import fetch, ingest as ingest_module, registry
from .qc import Verdict

MAX_CONSECUTIVE_FAILURES = 3
MAX_DAYS_SINCE_SUCCESS = 7
RECHECK_INTERVAL_HOURS = 48


def should_delete(entry: registry.RegistryEntry, now: datetime.datetime) -> bool:
    if entry.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
        return True
    if entry.last_success is not None and (now - entry.last_success).days > MAX_DAYS_SINCE_SUCCESS:
        return True
    return False


def due_for_recheck(entry: registry.RegistryEntry, now: datetime.datetime) -> bool:
    """Whether `entry` is due for its periodic recheck - `last_checked` is far enough in
    the past, or missing entirely (never actually checked yet, shouldn't happen in
    practice but treated as overdue rather than skipped if it ever does).

    Deliberately keyed off each entry's *own* `last_checked` rather than "recheck
    everything once a day" - entries were registered (and last [re]checked) at
    different times to begin with, so their due times land spread across the day on
    their own, without any artificial staggering logic. This only matters once the cron
    that calls it also runs more often than the interval itself (hourly, for a 48h
    interval) - otherwise every entry would still just pile up at the one time the cron
    happens to fire, interval or not."""
    if entry.last_checked is None:
        return True
    return (now - entry.last_checked) >= datetime.timedelta(hours=RECHECK_INTERVAL_HOURS)


def recheck_entry(
    entry: registry.RegistryEntry,
    store,
    now: datetime.datetime,
    url_checker=fetch.check_url_liveness,
) -> str:
    """Re-runs the ingest pipeline for an already-registered entry, updates its failure
    bookkeeping, and deletes it outright once the self-curation threshold is crossed.
    Returns 'kept' or 'deleted'.

    `ingest()` re-traverses on every call (not just at first registration) and owns its
    own registry upserts now (for `entry` itself and for anything discovered along the
    way) - a publisher adding a new child resource later gets picked up automatically
    on the next scheduled recheck, and a child that previously came from a bundle or
    traversal is rechecked the same way any other entry is: re-fetch `entry.url`, see
    if `entry.uri` is still describable in whatever comes back."""
    result = ingest_module.ingest(entry.uri, entry.url, store, url_checker, now=now)

    if result.verdict == Verdict.REJECT:
        entry.last_checked = now
        entry.consecutive_failures += 1
        if should_delete(entry, now):
            store.delete_graph(entry.uri)
            registry.remove_entry(store, entry.uri)
            return "deleted"
        registry.upsert_entry(store, entry)
        return "kept"

    return "kept"
