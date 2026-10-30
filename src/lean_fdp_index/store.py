import requests
from requests.auth import HTTPDigestAuth


class VirtuosoError(Exception):
    pass


class VirtuosoStore:
    """Thin wrapper around Virtuoso's SPARQL 1.1 Graph Store HTTP Protocol and SPARQL
    Update/Query endpoints. Only ever used over the privileged connection - never the
    public, anonymous, read-only /sparql endpoint.

    Virtuoso's `-auth` endpoints (`/sparql-graph-crud-auth`, `/sparql-auth`) require HTTP
    Digest auth, not Basic - a plain (user, pass) tuple passed straight to `requests` would
    silently be sent as Basic and get a 401, so it's converted to HTTPDigestAuth here."""

    def __init__(self, base_url: str, auth: tuple[str, str] | None = None, timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        self.auth = HTTPDigestAuth(*auth) if auth else None
        self.timeout = timeout

    def _graph_crud_url(self) -> str:
        return f"{self.base_url}/sparql-graph-crud-auth"

    def put_graph(self, graph_uri: str, turtle_data: str) -> None:
        """Replace a named graph's entire contents in one call (clear + load)."""
        r = requests.put(
            self._graph_crud_url(),
            params={"graph-uri": graph_uri},
            data=turtle_data.encode("utf-8"),
            headers={"Content-Type": "text/turtle"},
            auth=self.auth,
            timeout=self.timeout,
        )
        if r.status_code not in (200, 201, 204):
            raise VirtuosoError(f"PUT graph {graph_uri} failed: HTTP {r.status_code}: {r.text[:300]}")

    def delete_graph(self, graph_uri: str) -> None:
        r = requests.delete(
            self._graph_crud_url(),
            params={"graph-uri": graph_uri},
            auth=self.auth,
            timeout=self.timeout,
        )
        if r.status_code not in (200, 204, 404):
            raise VirtuosoError(f"DELETE graph {graph_uri} failed: HTTP {r.status_code}: {r.text[:300]}")

    def sparql_update(self, update: str) -> None:
        r = requests.post(
            f"{self.base_url}/sparql-auth",
            data={"query": update},
            auth=self.auth,
            timeout=self.timeout,
        )
        if r.status_code not in (200, 204):
            raise VirtuosoError(f"SPARQL UPDATE failed: HTTP {r.status_code}: {r.text[:300]}")

    def sparql_select(self, query: str) -> dict:
        r = requests.get(
            f"{self.base_url}/sparql",
            params={"query": query, "format": "application/sparql-results+json"},
            timeout=self.timeout,
        )
        if r.status_code != 200:
            raise VirtuosoError(f"SPARQL SELECT failed: HTTP {r.status_code}: {r.text[:300]}")
        return r.json()
