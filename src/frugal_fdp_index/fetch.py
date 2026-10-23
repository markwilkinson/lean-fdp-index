import time

import requests

USER_AGENT = "Mozilla/5.0 (Frugal-FDP-Index-Ingestion/1.0; +https://erdera.org/)"
DEFAULT_TIMEOUT = 15
RDF_MIME_PRIORITY = [
    ("text/turtle", "turtle"),
    ("application/ld+json", "json-ld"),
    ("application/rdf+xml", "xml"),
]


class FetchError(Exception):
    pass


def fetch_rdf(url: str, timeout: int = DEFAULT_TIMEOUT) -> tuple[str, str]:
    """Content-negotiated GET. Returns (text, rdflib_format) for the first MIME type that
    succeeds with a non-empty body."""
    last_exc = None
    for mime, fmt in RDF_MIME_PRIORITY:
        try:
            r = requests.get(
                url,
                headers={"Accept": mime, "User-Agent": USER_AGENT},
                timeout=timeout,
            )
            if r.status_code == 200 and r.content.strip():
                return r.text, fmt
        except requests.RequestException as ex:
            last_exc = ex
            continue
    if last_exc:
        raise FetchError(f"could not retrieve RDF from {url}: {last_exc}")
    raise FetchError(f"could not retrieve RDF from {url}: no content-negotiated format succeeded")


def check_url_liveness(url: str, timeout: int = DEFAULT_TIMEOUT, attempts: int = 2) -> tuple[bool, str]:
    """Dead = DNS failure, connection refused/reset, TLS failure, timeout, or HTTP 404/410.
    Alive = any other HTTP response - the server is there and answering."""
    last_err = "unknown error"
    for _ in range(attempts):
        try:
            r = requests.get(
                url,
                headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
                timeout=timeout,
                allow_redirects=True,
                stream=True,
            )
            status = r.status_code
            r.close()
            if status in (404, 410):
                return False, f"HTTP {status}"
            return True, f"HTTP {status}"
        except requests.exceptions.Timeout as ex:
            last_err = f"Timeout: {ex}"
        except requests.exceptions.ConnectionError as ex:
            last_err = f"ConnectionError: {ex}"
        except requests.RequestException as ex:
            last_err = f"{ex.__class__.__name__}: {ex}"
        time.sleep(0.5)
    return False, last_err
