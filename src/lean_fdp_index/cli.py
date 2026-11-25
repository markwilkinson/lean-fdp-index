import argparse
import datetime
import fcntl
import os
import sys

from . import ingest as ingest_module
from . import registry, scheduler
from .qc import Verdict
from .store import VirtuosoStore
DEFAULT_RECHECK_LOCK_PATH = "/tmp/lean-fdp-index-recheck-all.lock"


def _store_from_env() -> VirtuosoStore:
    base_url = os.environ["LEAN_FDP_INDEX_VIRTUOSO_URL"]
    user = os.environ.get("LEAN_FDP_INDEX_VIRTUOSO_USER", "dba")
    password = os.environ["LEAN_FDP_INDEX_VIRTUOSO_PASSWORD"]
    return VirtuosoStore(base_url, auth=(user, password))


def cmd_register(args) -> int:
    store = _store_from_env()
    result = ingest_module.ingest(args.uri, args.url, store)

    if result.error:
        print(f"REJECT: {result.error}", file=sys.stderr)
        return 1

    print(f"{result.report.verdict.value}: {result.report.reason}")
    for w in result.report.warnings:
        print(f"  warning: {w}")
    for n in result.report.notices:
        print(f"  notice: {n}")

    if result.report.verdict != Verdict.REJECT:
        found = [e for e in result.discovered if e.verdict != Verdict.REJECT]
        unreachable = [e for e in result.discovered if e.verdict == Verdict.REJECT]
        if found:
            print(f"  discovered {len(found)} additional resource(s) via traversal/bundling")
        for e in unreachable:
            print(f"  skipped (unreachable): {e.uri}: {e.reason}", file=sys.stderr)
        return 0
    return 1


def cmd_bulk_register(args) -> int:
    """Registers every URL in a plain text file (one per line, '#' comments and blank
    lines skipped) - each treated exactly like `register <url> <url>` (clientUrl used
    as both uri and fetch url, same as the HTTP ping contract). For migrating a backlog
    of known-good URLs (e.g. from a prior Index's own export) straight into this one
    without going through the HTTP API - existing traversal/splitting/QC runs exactly
    as it would for a live POST /, so a URL that no longer resolves is rejected and
    failure-logged like any other registration attempt, not a script error.
    """
    store = _store_from_env()
    with open(args.file) as f:
        urls = [line.strip() for line in f if line.strip() and not line.strip().startswith("#")]

    accepted = accepted_with_warning = rejected = 0
    for url in urls:
        result = ingest_module.ingest(url, url, store)
        if result.error or (result.report and result.report.verdict == Verdict.REJECT):
            reason = result.error or result.report.reason
            print(f"REJECT  {url}: {reason}")
            rejected += 1
            continue
        if result.report.verdict == Verdict.ACCEPT_WITH_WARNING:
            accepted_with_warning += 1
        else:
            accepted += 1
        print(f"{result.report.verdict.value:25s} {url}")
        found = [e for e in result.discovered if e.verdict != Verdict.REJECT]
        if found:
            print(f"  discovered {len(found)} additional resource(s) via traversal/bundling")

    print(
        f"\n{len(urls)} attempted, {accepted} accepted, "
        f"{accepted_with_warning} accepted with warning, {rejected} rejected"
    )
    return 0


def cmd_recheck_all(args) -> int:
    """The cron body (decision #23) - runs hourly, but by default only actually
    rechecks entries whose own `last_checked` is at least `RECHECK_INTERVAL_HOURS` old,
    not every entry every time. Entries were registered (and last rechecked) at
    different times to begin with, so their due times are already spread across the
    day on their own - no artificial staggering logic needed, just a cron that fires
    often enough to catch each one close to when it's actually due. `--force` bypasses
    that and rechecks everything regardless of age, for a manual full sweep (e.g. right
    after a QC config change).

    The lock itself is a plain OS-level advisory lock (released automatically by the
    kernel if the holding process dies, crash or kill -9 alike - no stale-lock cleanup
    needed) - guards against the cron firing this again while a previous run is still
    in progress. LEAN_FDP_INDEX_RECHECK_LOCK defaults to a path under /tmp, the
    container's own tmpfs mount, wiped on every restart - exactly the right lifetime,
    since a restart means no process survived to hold the lock anyway."""
    lock_path = os.environ.get("LEAN_FDP_INDEX_RECHECK_LOCK", DEFAULT_RECHECK_LOCK_PATH)
    lock_file = open(lock_path, "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("recheck-all is already running elsewhere - skipping this run.", file=sys.stderr)
        return 0

    try:
        store = _store_from_env()
        now = datetime.datetime.now()
        entries = registry.list_entries(store)
        if not args.force:
            entries = [e for e in entries if scheduler.due_for_recheck(e, now)]

        kept, deleted = 0, 0
        for entry in entries:
            action = scheduler.recheck_entry(entry, store, now)
            print(f"{action:7s} {entry.uri} (failures={entry.consecutive_failures})")
            if action == "deleted":
                deleted += 1
            else:
                kept += 1

        print(f"\n{len(entries)} checked, {kept} kept, {deleted} deleted")
        return 0
    finally:
        fcntl.flock(lock_file, fcntl.LOCK_UN)
        lock_file.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="lean-fdp-index")
    sub = parser.add_subparsers(dest="command", required=True)

    p_register = sub.add_parser("register", help="Register (or re-ingest) one resource URI -> fetch URL tuple")
    p_register.add_argument("uri", help="The resource's own identifying URI")
    p_register.add_argument("url", help="The URL to fetch its RDF from")
    p_register.set_defaults(func=cmd_register)

    p_bulk = sub.add_parser(
        "bulk-register", help="Register every URL in a file (one per line, '#' comments allowed)"
    )
    p_bulk.add_argument("file", help="Path to a text file of URLs, one per line")
    p_bulk.set_defaults(func=cmd_bulk_register)

    p_recheck = sub.add_parser(
        "recheck-all", help="Re-run the ingest pipeline for every entry due for its periodic recheck (the cron body)"
    )
    p_recheck.add_argument(
        "--force", action="store_true",
        help="Recheck every entry regardless of when it was last checked, not just the ones currently due",
    )
    p_recheck.set_defaults(func=cmd_recheck_all)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
