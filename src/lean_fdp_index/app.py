import datetime
import os
from pathlib import Path

from flask import Flask, jsonify, request

from . import ingest as ingest_module
from . import registry, scheduler
from .qc import Verdict

_STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_PAGE_SIZE = 50


def _entry_to_dict(entry: registry.RegistryEntry) -> dict:
    return {
        "uri": entry.uri,
        "url": entry.url,
        "title": entry.title,
        "type": entry.resource_type,
        "status": entry.status,
        "consecutive_failures": entry.consecutive_failures,
        "last_checked": entry.last_checked.isoformat() if entry.last_checked else None,
        "last_success": entry.last_success.isoformat() if entry.last_success else None,
        "warnings": entry.warnings,
    }


def create_app(store, api_key: str | None = None) -> Flask:
    app = Flask(__name__)
    api_key = api_key or os.environ.get("LEAN_FDP_INDEX_API_KEY")

    def _authorized() -> bool:
        return bool(api_key) and request.headers.get("Authorization") == f"Bearer {api_key}"

    @app.get("/")
    def index():
        return (_STATIC_DIR / "index.html").read_text(), 200, {"Content-Type": "text/html"}

    @app.get("/openapi.yaml")
    def openapi_spec():
        return (_STATIC_DIR / "openapi.yaml").read_text(), 200, {"Content-Type": "application/yaml"}

    @app.get("/entries")
    def list_entries_route():
        try:
            limit = int(request.args.get("limit", DEFAULT_PAGE_SIZE))
            offset = int(request.args.get("offset", 0))
        except ValueError:
            return jsonify({"error": "'limit' and 'offset' must be integers"}), 400
        if limit < 1 or offset < 0:
            return jsonify({"error": "'limit' must be >= 1 and 'offset' must be >= 0"}), 400

        entries = registry.list_entries(store, limit=limit, offset=offset)
        return jsonify({
            "entries": [_entry_to_dict(e) for e in entries],
            "total": registry.count_entries(store),
            "limit": limit,
            "offset": offset,
        })

    @app.post("/entries")
    def register_entry():
        if not _authorized():
            return jsonify({"error": "unauthorized"}), 401

        data = request.get_json(silent=True) or {}
        uri, url = data.get("uri"), data.get("url")
        if not uri or not url:
            return jsonify({"error": "both 'uri' and 'url' are required"}), 400

        result = ingest_module.ingest(uri, url, store)

        if result.error:
            return jsonify({"verdict": "reject", "error": result.error}), 422

        found = [e for e in result.discovered if e.verdict != Verdict.REJECT]
        unreachable = [e for e in result.discovered if e.verdict == Verdict.REJECT]
        body = {
            "verdict": result.report.verdict.value,
            "reason": result.report.reason,
            "warnings": result.report.warnings,
            "notices": result.report.notices,
            "discovered": len(found),
            "discovery_failures": [{"uri": e.uri, "reason": e.reason} for e in unreachable],
        }
        status = 422 if result.report.verdict == Verdict.REJECT else 201
        return jsonify(body), status

    @app.post("/entries/recheck")
    def recheck_entry_route():
        if not _authorized():
            return jsonify({"error": "unauthorized"}), 401

        uri = (request.get_json(silent=True) or {}).get("uri")
        entry = registry.get_entry(store, uri) if uri else None
        if entry is None:
            return jsonify({"error": "not registered"}), 404

        action = scheduler.recheck_entry(entry, store, datetime.datetime.now())
        return jsonify({"action": action})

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
