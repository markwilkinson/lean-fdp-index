import json
import os
import threading
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

from . import branding, champion_qc, failure_log
from . import ingest as ingest_module
from . import preview_queries, registry

_STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_PAGE_SIZE = 50
DEFAULT_ASSETS_DIR = "assets"


def _entry_to_dict(entry: registry.RegistryEntry) -> dict:
    return {
        "uri": entry.uri,
        "url": entry.url,
        "title": entry.title,
        "type": entry.resource_type,
        "description": entry.description,
        "status": entry.status,
        "consecutive_failures": entry.consecutive_failures,
        "last_checked": entry.last_checked.isoformat() if entry.last_checked else None,
        "last_success": entry.last_success.isoformat() if entry.last_success else None,
        "warnings": entry.warnings,
    }


def create_app(store, api_key: str | None = None) -> Flask:
    app = Flask(__name__)
    api_key = api_key or os.environ.get("LEAN_FDP_INDEX_API_KEY")
    queries = {q["id"]: q for q in preview_queries.load_preview_queries()}
    brand = branding.load_branding()
    assets_dir = Path(os.environ.get("LEAN_FDP_INDEX_ASSETS_DIR", DEFAULT_ASSETS_DIR))
    qc_config = champion_qc.load_qc_config()

    def _authorized() -> bool:
        return bool(api_key) and request.headers.get("Authorization") == f"Bearer {api_key}"

    @app.get("/")
    def index():
        html = (_STATIC_DIR / "index.html").read_text()
        html = html.replace("<!--BRANDING_LOGO-->", brand["logo_html"])
        html = html.replace("<!--BRANDING_FOOTER-->", brand["footer_html"])
        champion_footer = ""
        if qc_config and qc_config.landing_page:
            escaped = branding._attr_escape(qc_config.landing_page)
            champion_footer = (
                'Quality Control via the FAIR Champion Benchmark: '
                f'<a href="{escaped}" target="_blank" rel="noopener">{escaped}</a>'
            )
        html = html.replace("<!--CHAMPION_QC_FOOTER-->", champion_footer)
        html = html.replace(
            "CHAMPION_ALGORITHM_ENDPOINT_PLACEHOLDER",
            json.dumps(qc_config.algorithm_endpoint) if qc_config else "null",
        )
        return html, 200, {"Content-Type": "text/html"}

    @app.get("/assets/<path:filename>")
    def assets(filename):
        """Serves whatever the deployer drops into the mounted assets directory (e.g.
        a project logo referenced by LEAN_FDP_INDEX_LOGO_URL=/assets/<filename>) -
        generic, not limited to logos. send_from_directory guards against path
        traversal; a missing assets_dir or file is a plain 404, not an error."""
        if not assets_dir.is_dir():
            abort(404)
        return send_from_directory(assets_dir, filename)

    def _run_registration(client_url: str) -> None:
        """Runs the real fetch/QC/traversal in the background, off the request
        thread (decision #19). ingest() already handles all of its own success/
        failure side effects (storing the graph, upserting the registry, logging
        to the rolling failure CSV) regardless of who's watching its return value
        - this wrapper exists only so a genuine bug (not a QC rejection, an actual
        crash) still lands somewhere visible via GET /failures instead of vanishing
        into a background thread nothing is watching."""
        try:
            ingest_module.ingest(client_url, client_url, store)
        except Exception as ex:
            failure_log.log_failure(client_url, f"unexpected error during background registration: {ex}")

    @app.post("/")
    def receive_ping():
        """Matches the FAIR Data Point reference implementation's own Index ping
        endpoint exactly (IndexPingController: POST /, body {"clientUrl": "..."},
        204 on success) - not our own invention, so that anything already built to
        ping a reference-implementation Index (a real FDP's self-ping, FDP-Index-Proxy)
        can point here with zero changes on their end. Deliberately the only
        registration route and deliberately unauthenticated, same as upstream - a
        second, Bearer-protected registration route alongside this one would just be
        a second, differently-locked front door into the same thing, not real
        protection (see ARCHITECTURE.md decision #13). This is also how you re-check
        an already-registered entry: ingest() treats a repeat registration of the same
        URL identically to the first one (resets its failure count on success, same as
        a dedicated recheck would) - there is no separate recheck endpoint, for the
        same one-way-to-do-things reason.

        Decision #19: the actual fetch/QC/traversal runs in a background thread, not
        on the request - 204 means "accepted", not "succeeded", matching upstream's
        own documented behavior exactly (their harvesting is equally decoupled from
        the ping's HTTP response). Only the trivial, instant check (clientUrl is a
        well-formed http(s) URL - no network I/O) still happens synchronously and can
        still 400. Check GET /entries to see whether/how it landed, or GET /failures
        for why it didn't - there is no longer any reason in the response itself.
        The one thing a repeat POST here does NOT do that the scheduled cron recheck
        does: advance the self-curation failure count on REJECT. ingest() never
        touches an existing entry on failure, by design (see _fetch_and_parse/run_qc's
        early returns) - only scheduler.recheck_entry, which only the cron's
        recheck-all calls, does that bookkeeping."""
        client_url = (request.get_json(silent=True) or {}).get("clientUrl")
        if not client_url or not isinstance(client_url, str) or not client_url.startswith(("http://", "https://")):
            return jsonify({"error": "'clientUrl' must be a http(s) URL"}), 400

        threading.Thread(target=_run_registration, args=(client_url,), daemon=False).start()
        return "", 204

    @app.get("/failures")
    def list_failures_route():
        """Tails the rolling CSV failure log (decision #14) - every rejection from
        any path, newest first. Became the only way to see a rejection reason at
        all once registration went asynchronous (decision #19)."""
        try:
            limit = int(request.args.get("limit", 20))
        except ValueError:
            return jsonify({"error": "'limit' must be an integer"}), 400
        if limit < 1:
            return jsonify({"error": "'limit' must be >= 1"}), 400
        return jsonify(failure_log.read_recent(limit))

    @app.get("/openapi.yaml")
    def openapi_spec():
        return (_STATIC_DIR / "openapi.yaml").read_text(), 200, {"Content-Type": "application/yaml"}

    @app.get("/preview-queries")
    def list_preview_queries_route():
        """Operator-configured SPARQL queries (see preview_queries.py) the admin UI
        offers as "preview" buttons - e.g. so a publisher can self-check what a VP's
        own discovery queries actually see right after registering. Empty list, not
        an error, when nothing is configured."""
        return jsonify([{"id": q["id"], "label": q["label"]} for q in queries.values()])

    @app.get("/preview-queries/<query_id>/run")
    def run_preview_query_route(query_id):
        query = queries.get(query_id)
        if query is None:
            return jsonify({"error": f"no such preview query: {query_id!r}"}), 404
        results = store.sparql_select(query["sparql"])
        csv_text = preview_queries.sparql_results_to_csv(results)
        return csv_text, 200, {"Content-Type": "text/csv"}

    @app.get("/entries")
    def list_entries_route():
        try:
            limit = int(request.args.get("limit", DEFAULT_PAGE_SIZE))
            offset = int(request.args.get("offset", 0))
        except ValueError:
            return jsonify({"error": "'limit' and 'offset' must be integers"}), 400
        if limit < 1 or offset < 0:
            return jsonify({"error": "'limit' must be >= 1 and 'offset' must be >= 0"}), 400

        sort = request.args.get("sort", "title")
        order = request.args.get("order", "asc")
        q = request.args.get("q") or None
        try:
            entries = registry.list_entries(store, limit=limit, offset=offset, sort=sort, order=order, q=q)
        except ValueError as ex:
            return jsonify({"error": str(ex)}), 400
        return jsonify({
            "entries": [_entry_to_dict(e) for e in entries],
            "total": registry.count_entries(store, q=q),
            "limit": limit,
            "offset": offset,
        })

    @app.post("/entries/delete")
    def delete_entry_route():
        if not _authorized():
            return jsonify({"error": "unauthorized"}), 401

        uri = (request.get_json(silent=True) or {}).get("uri")
        if not uri:
            return jsonify({"error": "'uri' is required"}), 400

        store.delete_graph(uri)
        registry.remove_entry(store, uri)
        return jsonify({"status": "deleted"})

    return app
