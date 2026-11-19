import csv
import datetime
import os
import sys
from pathlib import Path

DEFAULT_PATH = "lean-fdp-index-failures.csv"
HEADER = ["url", "date", "reason"]


def log_failure(url: str, reason: str, now: datetime.datetime | None = None) -> None:
    """Appends one row to the rolling CSV failure log - url, date, reason. Every
    ingest rejection, from any path (a direct registration, a traversal-discovered
    sub-resource failing mid-crawl, the scheduled recheck), goes through ingest.py's
    own two REJECT points, which both call this - so this file is the one place to
    look for whether users are making systematic errors in their FDP publications,
    not just whatever happened to be on-screen for one registration at a time.

    Path is LEAN_FDP_INDEX_FAILURE_LOG (defaults to DEFAULT_PATH, relative to the
    current working directory - the deployment sets this to an absolute, volume-
    mounted path so it survives container restarts; see deploy/docker-compose.yml).

    Best-effort: a failure to write the log itself (disk full, permission denied)
    is reported to stderr and swallowed, never raised - this is a side channel, and
    must never be the reason an otherwise-handled rejection turns into a 500."""
    now = now or datetime.datetime.now()
    path = Path(os.environ.get("LEAN_FDP_INDEX_FAILURE_LOG", DEFAULT_PATH))
    try:
        if path.parent != Path(""):
            path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not path.exists()
        with path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if is_new:
                writer.writerow(HEADER)
            writer.writerow([url, now.isoformat(), reason])
    except OSError as ex:
        print(f"warning: could not write failure log entry to {path}: {ex}", file=sys.stderr)


def read_recent(limit: int = 20) -> list[dict]:
    """Returns the most recent `limit` rows from the rolling failure log, newest
    first. Became load-bearing (not just a diagnostic nicety) once registration
    went asynchronous (decision #19) - a caller no longer gets a rejection reason
    back in the HTTP response at all, so this is the only place to see why
    something didn't land. Empty list if the log doesn't exist yet or can't be
    read - nothing has failed yet is a normal state, not an error to report; same
    best-effort posture as log_failure itself."""
    path = Path(os.environ.get("LEAN_FDP_INDEX_FAILURE_LOG", DEFAULT_PATH))
    if not path.exists():
        return []
    try:
        with path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except OSError:
        return []
    return list(reversed(rows[-limit:]))
