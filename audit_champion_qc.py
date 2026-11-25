#!/usr/bin/env python3
"""One-off backlog audit/cleanse against a LIVE Lean-FDP-Index deployment, ahead of
enabling FAIR Champion QC enforcement (ARCHITECTURE.md decision #22) for real.

Reuses the exact production code (champion_qc.run_champion_qc) against every currently-
registered entry's REAL rdf:type - fetched fresh from the public /sparql endpoint, not
guessed from the cached short type label - so its predictions are guaranteed to match
exactly what the deployed app would do once LEAN_FDP_INDEX_QC_CONFIG is live there.

Dry-run by default: prints and writes a CSV report of what WOULD be rejected ("mandatory"
condition fails), warned ("warn" condition fails), or left alone - nothing is touched.

Pass --execute to actually delete every entry whose matched condition is `mandatory` and
fails, via the existing authenticated POST /entries/delete (the same irreversible action
the admin UI's own Delete button performs). Requires an API key - via --api-key or the
LEAN_FDP_INDEX_API_KEY env var - never hardcoded here.

Usage:
    python audit_champion_qc.py --qc-config deploy/qc-config.json
    LEAN_FDP_INDEX_API_KEY=... python audit_champion_qc.py --qc-config deploy/qc-config.json --execute
"""
import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

import rdflib
import requests
from rdflib.namespace import RDF

sys.path.insert(0, str(Path(__file__).parent / "src"))
from lean_fdp_index import champion_qc  # noqa: E402

DEFAULT_BASE_URL = "https://erdera-vp-index.linkeddata.systems"
PAGE_SIZE = 200
HTTP_TIMEOUT = 30


def fetch_all_entries(base_url: str) -> list[dict]:
    entries = []
    offset = 0
    while True:
        r = requests.get(
            f"{base_url}/entries", params={"limit": PAGE_SIZE, "offset": offset}, timeout=HTTP_TIMEOUT
        )
        r.raise_for_status()
        page = r.json()
        entries.extend(page["entries"])
        offset += PAGE_SIZE
        if offset >= page["total"] or not page["entries"]:
            break
    return entries


def fetch_graph(base_url: str, uri: str) -> rdflib.Graph:
    """Pulls just the real rdf:type triples for `uri` from its own named graph on the
    public, anonymous /sparql endpoint - the same real data champion_qc.run_champion_qc
    matches against in production, not a reconstruction from the cached short label."""
    query = f"SELECT ?type WHERE {{ GRAPH <{uri}> {{ <{uri}> a ?type }} }}"
    r = requests.get(
        f"{base_url}/sparql",
        params={"query": query},
        headers={"Accept": "application/sparql-results+json"},
        timeout=HTTP_TIMEOUT,
    )
    r.raise_for_status()
    bindings = r.json()["results"]["bindings"]
    g = rdflib.Graph()
    for b in bindings:
        g.add((rdflib.URIRef(uri), RDF.type, rdflib.URIRef(b["type"]["value"])))
    return g


def delete_entry(base_url: str, uri: str, api_key: str) -> None:
    r = requests.post(
        f"{base_url}/entries/delete",
        json={"uri": uri},
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=HTTP_TIMEOUT,
    )
    r.raise_for_status()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help=f"default: {DEFAULT_BASE_URL}")
    parser.add_argument("--qc-config", required=True, help="path to the qc-config.json to audit against")
    parser.add_argument(
        "--execute", action="store_true",
        help="actually delete mandatory-fail entries (default: dry-run/report only, nothing is touched)",
    )
    parser.add_argument("--api-key", default=os.environ.get("LEAN_FDP_INDEX_API_KEY"))
    parser.add_argument("--report", default="champion_qc_audit.csv")
    parser.add_argument("--sleep", type=float, default=0.0, help="seconds to sleep between entries (be polite to Champion)")
    args = parser.parse_args()

    if args.execute and not args.api_key:
        parser.error("--execute requires an API key: pass --api-key or set LEAN_FDP_INDEX_API_KEY")

    config_data = json.loads(Path(args.qc_config).read_text())
    config = champion_qc.ChampionQcConfig(
        algorithm_endpoint=config_data["algorithm_endpoint"],
        landing_page=config_data.get("landing_page"),
        conditions=[
            champion_qc.ConditionRule(ref=c["ref"], severity=c["severity"], types=list(c["types"]))
            for c in config_data["conditions"]
        ],
    )

    print(f"Fetching all entries from {args.base_url} ...")
    entries = fetch_all_entries(args.base_url)
    print(f"{len(entries)} entries registered. Checking each against Champion ({config.algorithm_endpoint}) ...")

    rows = []
    counts = {"reject": 0, "warn": 0, "pass": 0, "no_match": 0, "error": 0}
    deleted = []

    for i, entry in enumerate(entries, 1):
        uri = entry["uri"]
        try:
            graph = fetch_graph(args.base_url, uri)
        except requests.RequestException as ex:
            counts["error"] += 1
            rows.append({
                "uri": uri, "type": entry.get("type"), "outcome": "error",
                "detail": f"could not fetch graph: {ex}", "champion_seconds": "",
            })
            print(f"[{i}/{len(entries)}] ERROR  {uri}: {ex}")
            continue

        # Seconds spent in run_champion_qc() itself - the real Champion round-trip time
        # (or ~0 for a no_match, which never calls Champion at all) - not the SPARQL
        # type-fetch above, which is fast/internal and not the scaling risk.
        champion_start = time.monotonic()
        result = champion_qc.run_champion_qc(graph, uri, config)
        elapsed = time.monotonic() - champion_start

        if result.verdict_override == champion_qc.qc.Verdict.REJECT:
            outcome = "reject"
            detail = result.warning
        elif result.warning:
            outcome = "warn"
            detail = result.warning
        elif not any({str(t) for t in graph.objects(rdflib.URIRef(uri), RDF.type)} & set(rule.types) for rule in config.conditions) and not any(
            "default" in rule.types for rule in config.conditions
        ):
            outcome = "no_match"
            detail = "no configured condition applies to this resource's type"
        else:
            outcome = "pass"
            detail = ""

        counts[outcome] += 1
        rows.append({
            "uri": uri, "type": entry.get("type"), "outcome": outcome, "detail": detail,
            "champion_seconds": f"{elapsed:.2f}",
        })
        print(f"[{i}/{len(entries)}] {outcome.upper():8s} {elapsed:5.2f}s {entry.get('type') or '?':12s} {uri}")

        if args.execute and outcome == "reject":
            try:
                delete_entry(args.base_url, uri, args.api_key)
                deleted.append(uri)
                print(f"           -> DELETED")
            except requests.RequestException as ex:
                print(f"           -> DELETE FAILED: {ex}")

        if args.sleep:
            time.sleep(args.sleep)

    with open(args.report, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["uri", "type", "outcome", "detail", "champion_seconds"])
        writer.writeheader()
        writer.writerows(rows)

    print()
    print(f"Report written to {args.report}")
    print(f"Totals: {counts}")
    if args.execute:
        print(f"Deleted {len(deleted)} entries.")
    else:
        print(f"DRY RUN - nothing was deleted. {counts['reject']} entries would be deleted with --execute.")

    real_calls = [float(r["champion_seconds"]) for r in rows if r["outcome"] not in ("no_match", "error")]
    if real_calls:
        print(
            f"Champion call timing ({len(real_calls)} real calls): "
            f"total {sum(real_calls):.1f}s, mean {sum(real_calls) / len(real_calls):.2f}s, "
            f"min {min(real_calls):.2f}s, max {max(real_calls):.2f}s"
        )


if __name__ == "__main__":
    main()
