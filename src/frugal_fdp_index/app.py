import datetime
import os

from flask import Flask, jsonify, request

from . import ingest as ingest_module
from . import registry
from .qc import Verdict


def create_app(store, api_key: str | None = None) -> Flask:
    app = Flask(__name__)
    api_key = api_key or os.environ.get("FRUGAL_FDP_INDEX_API_KEY")

    @app.post("/entries")
    def register_entry():
        auth = request.headers.get("Authorization", "")
        if not api_key or auth != f"Bearer {api_key}":
            return jsonify({"error": "unauthorized"}), 401

        data = request.get_json(silent=True) or {}
        uri, url = data.get("uri"), data.get("url")
        if not uri or not url:
            return jsonify({"error": "both 'uri' and 'url' are required"}), 400

        result = ingest_module.ingest(uri, url, store)

        if result.error:
            return jsonify({"verdict": "reject", "error": result.error}), 422

        if result.report.verdict != Verdict.REJECT:
            registry.upsert_on_success(store, uri, url, result.report, datetime.datetime.now())

        body = {
            "verdict": result.report.verdict.value,
            "reason": result.report.reason,
            "warnings": result.report.warnings,
            "notices": result.report.notices,
        }
        status = 422 if result.report.verdict == Verdict.REJECT else 201
        return jsonify(body), status

    return app
