import argparse
import datetime
import os
import sys

from . import ingest as ingest_module
from . import registry, scheduler
from .qc import Verdict
from .store import VirtuosoStore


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


def cmd_recheck_all(args) -> int:
    store = _store_from_env()
    entries = registry.list_entries(store)
    now = datetime.datetime.now()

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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="lean-fdp-index")
    sub = parser.add_subparsers(dest="command", required=True)

    p_register = sub.add_parser("register", help="Register (or re-ingest) one resource URI -> fetch URL tuple")
    p_register.add_argument("uri", help="The resource's own identifying URI")
    p_register.add_argument("url", help="The URL to fetch its RDF from")
    p_register.set_defaults(func=cmd_register)

    p_recheck = sub.add_parser("recheck-all", help="Re-run the ingest pipeline for every registered entry (the cron body)")
    p_recheck.set_defaults(func=cmd_recheck_all)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
