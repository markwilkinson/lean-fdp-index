import json
import os
from pathlib import Path


def load_preview_queries() -> list[dict]:
    """Optional, operator-configured SPARQL queries exposed on the admin UI as "preview"
    buttons - e.g. a VP's own discovery queries, so a publisher can self-check "what does
    the VP see" right after registering, without needing separate tooling. Deliberately
    not baked into this generic project: path comes from LEAN_FDP_INDEX_PREVIEW_QUERIES,
    a JSON file `[{"id": "...", "label": "...", "sparql": "..."}]` the deployer supplies.
    No env var, missing file, or unparseable JSON all mean "no preview queries configured" -
    the admin UI simply shows none, not an error; this is a nice-to-have, not core function.
    """
    path = os.environ.get("LEAN_FDP_INDEX_PREVIEW_QUERIES")
    if not path or not Path(path).exists():
        return []
    try:
        queries = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(queries, list):
        return []
    return [
        q for q in queries
        if isinstance(q, dict) and q.get("id") and q.get("label") and q.get("sparql")
    ]


def sparql_results_to_csv(results: dict) -> str:
    """Converts a SPARQL JSON results object (results.bindings) to a simplified CSV -
    just each variable's plain lexical value, no RDF type/datatype/lang-tag decoration.
    Column order follows the results' own `head.vars` so it's stable across rows even
    when some rows have fewer bound variables (OPTIONAL) than others."""
    import csv
    import io

    variables = results.get("head", {}).get("vars", [])
    rows = results.get("results", {}).get("bindings", [])

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(variables)
    for row in rows:
        writer.writerow([row[v]["value"] if v in row else "" for v in variables])
    return buf.getvalue()
