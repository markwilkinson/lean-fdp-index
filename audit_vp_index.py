#!/usr/bin/env python3
"""Re-audit of the production ERDERA VP Index (https://index.vp.ejprarediseases.org),
2026-11-20 - a nuanced re-run of the 2026-10-23 audit (see report/REPORT.md for that
one's methodology). Output is for a team of curators to manually follow up with
resource owners, fix records, or delete truly-dead ones - so getting the *category*
right matters as much as getting dead/alive right.

The 2026-10-23 audit only had two site-level buckets (healthy/dead), and classified
anything that wasn't a 2xx response as "dead" - which conflated a server that's
completely gone with one that's alive but TLS-misconfigured, auth-gated, erroring, or
just slow. This version fixes that, and also fixes a second, easy-to-miss conflation:
"the DCAT record" and "the thing the record describes" are not the same resource, and
a problem with one says nothing about the other. So every resource gets checked at TWO
independent levels, not one:

    record level   - does the DCAT record's OWN IRI resolve when dereferenced directly?
                     (the site-level harvest, below, comes from the Index's own
                     pre-assembled export - a different code path - so a record can
                     legitimately have a broken identity even though its FDP's harvest
                     succeeded fine, or vice versa)
    service level  - does the URL the record ADVERTISES about itself (its endpointURL,
                     or landingPage as a DataService2-style fallback) actually work?
                     DataServices only - the only type with service semantics here.

Both levels use the same category vocabulary (`alive` plus six problem categories);
`malformed_record` is service-level-only (a record missing endpointURL/landingPage
still has its own IRI to check at the record level):

    alive              - responded normally (2xx), or a redirect that lands on one
    not_found          - clean 404/410 on an otherwise-responding host
    access_restricted  - 401/403, or redirected to a login/SSO/Keycloak-style gate
    tls_error          - handshake failure (expired/self-signed/incomplete-chain/
                         hostname-mismatch cert) - the host is there, its TLS isn't
    server_error       - 5xx
    slow_no_response   - connected, but never answered within the read timeout
    unreachable        - DNS failure, connection refused/reset, or connect timeout
    malformed_record   - (service level only) no endpointURL/landingPage to check
    skip               - not an http(s) URL (e.g. ftp://) - nothing to check, not a problem

Site-level verdict (healthy/dead, for the folder split) is a third, still-separate
question: "healthy" if the site's own harvested RDF described at least one DCAT
resource at all, "dead" if the harvest was empty - unrelated to whether any individual
resource's record/service checks came back alive. A site can be entirely in `healthy/`
while every one of its resources is flagged at both levels.

flagged/<level>/<category>/<site>/ holds each flagged resource's own extracted triples -
a resource can appear under `record/`, `service/`, both, or neither (if both came back
alive) - these are two different facts, never merged into one bucket. See the README.md
`write_readmes()` generates in every folder for exactly what landed something there.
"""
import csv
import json
import re
import sys
import time
from pathlib import Path

import rdflib
import requests
from rdflib.namespace import DCTERMS, RDF

INDEX_BASE = "https://index.vp.ejprarediseases.org"
OUT = Path(__file__).parent / "erdera"
HEALTHY_DIR = OUT / "healthy"
DEAD_DIR = OUT / "dead"
# Per-resource problem records, split by category (unreachable/tls_error/not_found/...) -
# deliberately NOT under dead/, which is reserved for the genuinely separate site-level
# question "did this site's harvest describe any DCAT resource at all". A resource flagged
# here can belong to a perfectly healthy site - see module docstring.
FLAGGED_DIR = OUT / "flagged"
REPORT_DIR = OUT / "report"
BACKUP_DIR = OUT / "backup"

DCAT = rdflib.Namespace("http://www.w3.org/ns/dcat#")
FDP = rdflib.Namespace("https://w3id.org/fdp/fdp-o#")
CORE_TYPES = {DCAT.Catalog, DCAT.Dataset, DCAT.Distribution, DCAT.DataService}

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 30
RETRIES = 1  # one retry on a transient error, matching the original methodology

AUTH_GATE_MARKERS = ("/realms/", "/auth/realms", "/oauth", "sso", "/login", "keycloak")

# One line each: what landed a resource here, and what a curator should actually do
# about it. Written to flagged/<category>/README.md on every run - kept next to the
# taxonomy itself so the docs can't drift from what the code actually checks for.
# Two independent questions, each checked and categorized separately, because a "yes" to
# one says nothing about the other:
#   record level   - does the DCAT record's OWN identifying IRI resolve when dereferenced
#                    directly? (a record can have a perfectly fine identity but describe a
#                    dead service, or vice versa - e.g. its own IRI 404s/500s even though
#                    the Index's site-level harvest, a *different* code path, picked it up
#                    fine)
#   service level  - does the URL the record ADVERTISES about itself (its endpointURL, or
#                    landingPage as a DataService2-style fallback) actually work?
# Both levels use the same category vocabulary (alive/not_found/access_restricted/
# tls_error/server_error/slow_no_response/unreachable) - only `malformed_record` is
# service-level-only (a record with no endpointURL/landingPage still has its own IRI to
# check at the record level; "malformed" only describes what's missing to check at the
# service level).

RECORD_LEVEL_INTRO = (
    "**Level: record identity.** This checks whether the DCAT record's *own* IRI - its "
    "identifier - resolves when dereferenced directly, independent of anything it "
    "describes. This is a genuinely separate check from the site-level harvest (which "
    "comes from the Index's own pre-assembled `/data` export, a different code path) - a "
    "record can fail here even though its FDP's site-level harvest succeeded, and "
    "legitimately so: an FDP can mint an identifier for a resource whose own canonical "
    "page is itself 404/500/down."
)
SERVICE_LEVEL_INTRO = (
    "**Level: advertised service.** This checks the separate, operational URL the record "
    "*advertises about itself* - its `dcat:endpointURL` (or `dcat:landingPage` as a "
    "DataService2-style fallback). The record's own identity is a different question - "
    "see `flagged/record/` - this is specifically about whether the *thing the record "
    "describes* is actually working."
)

CATEGORY_DOCS = {
    "alive": (
        "Responded normally - a 2xx status, or a redirect that lands on one. No curator "
        "action needed; not written to flagged/ at all (only resources that did *not* "
        "respond normally at this level are)."
    ),
    "not_found": (
        "Came back a clean HTTP 404 or 410 - the host is up and answering requests "
        "normally, it just doesn't have anything at this specific path (anymore).\n\n"
        "**Curator action:** contact the resource owner to fix the URL in their *own* "
        "FDP's metadata (not the Index), or confirm the resource is genuinely gone and "
        "should be deregistered."
    ),
    "access_restricted": (
        "Came back an HTTP 401/403, or redirected to something that looks like a login/"
        "SSO/Keycloak gateway (matched on the redirect target containing `/realms/`, "
        "`/oauth`, `/login`, `sso`, or `keycloak`). The host is up and deliberately "
        "gatekeeping it - not the same as being down.\n\n"
        "**Curator action:** find out whether that's intentional (then it probably "
        "shouldn't be marked `VPDiscoverable`/public in the first place - a policy "
        "question, not a bug) or an accidental misconfiguration that should be open."
    ),
    "tls_error": (
        "The TCP connection succeeded but the TLS handshake failed - an expired "
        "certificate, a self-signed certificate, an incomplete chain (the host didn't "
        "send its intermediate CA cert), or a hostname mismatch. The host is up; only its "
        "certificate is broken.\n\n"
        "**Curator action:** contact the resource owner's sysadmin about that host's "
        "certificate specifically - usually a quick fix, not a sign of neglect."
    ),
    "server_error": (
        "The host answered with an HTTP 5xx - it is up and reachable, but whatever "
        "application serves this URL is erroring on this specific request.\n\n"
        "**Curator action:** contact the resource owner with the exact URL and status "
        "code - the application behind it has a bug."
    ),
    "slow_no_response": (
        "The TCP connection succeeded (the host accepted the connection) but it never "
        "sent an HTTP response within the read timeout (30s). Could be a genuinely "
        "overloaded/hung service, or a firewall that accepts connections but silently "
        "drops the actual request.\n\n"
        "**Curator action:** retest later before concluding anything - a different, less "
        "urgent situation than `unreachable` (which never even got this far)."
    ),
    "unreachable": (
        "Couldn't be reached at all - DNS no longer resolves, the connection was refused/"
        "reset, or the connection attempt itself timed out (not just the response). This "
        "is the closest thing to the old, undifferentiated \"dead\".\n\n"
        "**Curator action:** most likely genuinely gone - attempt contact if a reasonable "
        "one is on file, otherwise deregister."
    ),
    "malformed_record": (
        "Service-level only: the DCAT record has neither an `endpointURL` nor a "
        "`landingPage` at all, so there is no advertised URL to even check. Nothing was "
        "contacted over the network for this one (its separate record-level check, in "
        "`flagged/record/` if it's there, still applies to the record's own IRI).\n\n"
        "**Curator action:** contact the resource owner about their FDP's own metadata - "
        "the record needs at least one of those two properties to be discoverable at all."
    ),
}


# Concrete, level-specific examples - kept separate from CATEGORY_DOCS (shared between
# both levels) so an example true of one level doesn't leak into the other's README.
SERVICE_LEVEL_EXAMPLES = {
    "server_error": (
        "\n\nConcrete example: the `dataservice2`-style Beacon endpoints under `wp13` - "
        "the FDP's own DCAT record for the Beacon service is fine (see `flagged/record/` "
        "- or rather, isn't there, since its record-level check came back alive), "
        "`platform.rd-connect.eu`'s Beacon backend itself is what's 500ing."
    ),
}


def category_doc(category: str, level: str) -> str:
    intro = RECORD_LEVEL_INTRO if level == "record" else SERVICE_LEVEL_INTRO
    example = SERVICE_LEVEL_EXAMPLES.get(category, "") if level == "service" else ""
    return f"{intro}\n\n{CATEGORY_DOCS[category]}{example}"


# malformed_record is service-level-only (see its own doc above) - a record's own IRI
# either resolves or it doesn't, there's no "malformed" state at the record level.
RECORD_CATEGORIES = [c for c in CATEGORY_DOCS if c not in ("alive", "malformed_record")]
SERVICE_CATEGORIES = [c for c in CATEGORY_DOCS if c != "alive"]


def write_readmes():
    """Writes a README.md into healthy/, dead/, flagged/, and each flagged/<category>/
    folder explaining exactly what landed something there and what a curator should do
    about it. Run on every audit, not just once - so the docs can never go stale
    relative to what's actually in each folder, and a category folder that didn't exist
    yet still gets documented up front the first time it's created."""
    (HEALTHY_DIR).mkdir(exist_ok=True)
    (HEALTHY_DIR / "README.md").write_text(
        "# healthy/\n\n"
        "One subfolder per registered FDP whose harvested RDF (the Index's own "
        "pre-assembled export) described at least one `dcat:Catalog`/`Dataset`/"
        "`Distribution`/`DataService` resource - **regardless of whether those "
        "resources actually responded when checked**. A site can be here with every "
        "single one of its DataServices showing up in `flagged/service/unreachable/` - this "
        "folder is about whether there is metadata to show at all, not about liveness. "
        "See `dead/README.md` and `flagged/README.md` for the other two axes.\n\n"
        "Each subfolder holds `site.ttl` - the complete harvested RDF for that site, "
        "unreduced (every resource's own triples, even the ones also split out "
        "elsewhere for individual flagging).\n"
    )

    (DEAD_DIR).mkdir(exist_ok=True)
    (DEAD_DIR / "README.md").write_text(
        "# dead/\n\n"
        "One subfolder per registered FDP whose harvested RDF (the Index's own "
        "pre-assembled export) described **zero** DCAT resources at all - an empty or "
        "near-empty harvest. There is nothing to show for this entry regardless of "
        "whether its root URL currently loads in a browser.\n\n"
        "This is a different, unrelated question from *why an individual resource "
        "didn't respond* - see `flagged/README.md` for that; a site can have plenty of "
        "individually-flagged problem resources and still belong in `healthy/`, not "
        "here, as long as the Index harvested *something* from it.\n\n"
        "Each subfolder holds `site.ttl` - whatever (near-)empty RDF the Index's export "
        "actually contained, kept for reference.\n\n"
        "**Curator action:** these are the strongest deregistration candidates - there's "
        "no metadata here to even evaluate."
    )

    FLAGGED_DIR.mkdir(exist_ok=True)
    (FLAGGED_DIR / "README.md").write_text(
        "# flagged/\n\n"
        "Two independent questions about every DCAT resource that didn't come back "
        "`alive`, checked and categorized separately - see `record/README.md` and "
        "`service/README.md`. A resource can appear in `record/`, `service/`, both, or "
        "neither (if both checks came back alive) - these are not alternative views of "
        "the same fact, they're two different facts.\n"
    )

    for level, categories in (("record", RECORD_CATEGORIES), ("service", SERVICE_CATEGORIES)):
        level_dir = FLAGGED_DIR / level
        level_dir.mkdir(exist_ok=True)
        intro = RECORD_LEVEL_INTRO if level == "record" else SERVICE_LEVEL_INTRO
        overview = [f"# flagged/{level}/\n", intro + "\n", "\n## Categories\n"]
        for category in categories:
            overview.append(f"\n### `{category}`\n\n{CATEGORY_DOCS[category]}\n")
        (level_dir / "README.md").write_text("\n".join(overview))

        for category in categories:
            cat_dir = level_dir / category
            cat_dir.mkdir(parents=True, exist_ok=True)
            (cat_dir / "README.md").write_text(f"# flagged/{level}/{category}/\n\n{category_doc(category, level)}\n")

BEACON_TYPE_HINT = "ejp-rd/vocabulary#VPBeacon2"


# No text/html fallback here, even at a low q-value - this server's content
# negotiation treats Accept as a membership test, not a quality-ordered
# preference, so including text/html at all (confirmed live) gets its SPA shell
# back instead of RDF even though turtle is listed first and weighted higher.
RDF_ACCEPT = "text/turtle, application/rdf+xml;q=0.9, application/ld+json;q=0.8"


def _session():
    s = requests.Session()
    s.headers["User-Agent"] = "Lean-FDP-Index-VP-audit/2 (+curator re-check, 2026-11-20)"
    return s


def fetch_entries_all(session):
    r = session.get(
        f"{INDEX_BASE}/index/entries/all",
        headers={"Accept": "application/json"},
        timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
    )
    r.raise_for_status()
    return r.json()


def fetch_entry_data(session, uuid):
    """The Index's own pre-assembled export for one entry - already crawled
    server-side, so this alone can contain Catalog/Dataset/Distribution/DataService
    triples the registered clientUrl's own page doesn't bundle."""
    r = session.get(
        f"{INDEX_BASE}/index/entries/{uuid}/data",
        headers={"Accept": RDF_ACCEPT},
        timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
    )
    r.raise_for_status()
    graph = rdflib.Graph()
    graph.parse(data=r.text, format="turtle")
    return graph


def _label(type_uri):
    s = str(type_uri)
    return s.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def extract_resources(graph):
    resources = []
    seen = set()
    for s, t in graph.subject_objects(RDF.type):
        if t not in CORE_TYPES or s in seen:
            continue
        seen.add(s)
        title = graph.value(s, DCTERMS.title)
        resources.append({
            "iri": str(s),
            "rdf_type": _label(t),
            "title": str(title) if title else None,
            "dct_type": [str(o) for o in graph.objects(s, DCTERMS.type)],
            "landingPage": [str(o) for o in graph.objects(s, DCAT.landingPage)],
            "endpointURL": [str(o) for o in graph.objects(s, DCAT.endpointURL)],
            "endpointDescription": [str(o) for o in graph.objects(s, DCAT.endpointDescription)],
            "accessURL": [str(o) for o in graph.objects(s, DCAT.accessURL)],
            "downloadURL": [str(o) for o in graph.objects(s, DCAT.downloadURL)],
            "homepage": [str(o) for o in graph.objects(s, rdflib.namespace.FOAF.homepage)],
        })
    return resources


_TLS_PATTERNS = [
    (re.compile(r"certificate has expired", re.I), "certificate expired"),
    (re.compile(r"self[- ]signed certificate", re.I), "self-signed certificate"),
    (re.compile(r"unable to get local issuer certificate|unable to get issuer certificate", re.I), "incomplete certificate chain (missing intermediate)"),
    (re.compile(r"hostname.*doesn.t match|certificate verify failed.*hostname", re.I), "hostname mismatch"),
]


def _tls_detail(exc_text):
    for pattern, label in _TLS_PATTERNS:
        if pattern.search(exc_text):
            return label
    return f"TLS handshake failed: {exc_text[:200]}"


def check_url(session, url, _retry=True):
    """Checks one URL, returns (category, detail). Every branch is reached by a
    failure mode we've actually seen in the wild (see module docstring)."""
    if not url.lower().startswith(("http://", "https://")):
        return "skip", "not an http(s) url"

    try:
        r = session.get(
            url,
            headers={"Accept": "text/html, application/json;q=0.9, */*;q=0.5"},
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            allow_redirects=True,
        )
    except requests.exceptions.SSLError as ex:
        return "tls_error", _tls_detail(str(ex))
    except requests.exceptions.ReadTimeout:
        return "slow_no_response", f"connected but no response within {READ_TIMEOUT}s"
    except requests.exceptions.ConnectTimeout:
        if _retry:
            return check_url(session, url, _retry=False)
        return "unreachable", f"connect timeout after retry ({CONNECT_TIMEOUT}s)"
    except requests.exceptions.ConnectionError as ex:
        text = str(ex)
        if "Name or service not known" in text or "nodename nor servname" in text or "getaddrinfo failed" in text:
            if _retry:
                return check_url(session, url, _retry=False)
            return "unreachable", "DNS lookup failed - domain no longer resolves"
        if _retry:
            return check_url(session, url, _retry=False)
        return "unreachable", f"connection failed after retry: {text[:200]}"
    except requests.exceptions.TooManyRedirects:
        return "unreachable", "too many redirects"
    except requests.exceptions.RequestException as ex:
        return "unreachable", f"request failed: {ex}"

    # Auth-gateway redirect, even if it finally resolves to a 200 login page.
    for hop in r.history:
        location = hop.headers.get("Location", "")
        if any(marker in location.lower() for marker in AUTH_GATE_MARKERS):
            return "access_restricted", f"redirected to an auth gateway: {location}"
    final_url_lower = r.url.lower()
    if any(marker in final_url_lower for marker in AUTH_GATE_MARKERS):
        return "access_restricted", f"final URL looks like an auth gateway: {r.url}"

    if r.status_code in (401, 403):
        return "access_restricted", f"HTTP {r.status_code}"
    if r.status_code in (404, 410):
        return "not_found", f"HTTP {r.status_code}"
    if r.status_code >= 500:
        return "server_error", f"HTTP {r.status_code}"
    if r.status_code >= 400:
        return "server_error", f"HTTP {r.status_code} (unexpected 4xx, treated as server-side issue, not a clean not-found)"
    return "alive", f"HTTP {r.status_code}"


def check_service(session, res):
    """Service level: does the URL this record ADVERTISES about itself actually work?
    Mirrors the original methodology's per-resource checking rules (DataService2
    landingPage convention, malformed detection) but returns the new taxonomy. Only
    meaningful for DataServices (the only type with endpointURL/landingPage-as-service
    semantics in this methodology) - see module docstring."""
    is_dataservice = res["rdf_type"] == "DataService"
    endpoint = res["endpointURL"][0] if res["endpointURL"] else None
    landing = res["landingPage"][0] if res["landingPage"] else None

    if is_dataservice and not endpoint and landing:
        category, detail = check_url(session, landing)
        return "landingPage (DataService2-style, no endpointURL)", landing, category, detail
    if is_dataservice and not endpoint and not landing:
        return "(none)", None, "malformed_record", "no endpointURL and no landingPage - record points at nothing"
    if endpoint:
        category, detail = check_url(session, endpoint)
        return "endpointURL", endpoint, category, detail
    if landing:
        category, detail = check_url(session, landing)
        return "landingPage", landing, category, detail
    return "(none)", None, "malformed_record", "no testable URL on this record (metadata only)"


def check_record_identity(session, res):
    """Record level: does the DCAT record's OWN IRI resolve when dereferenced directly?
    Independent of check_service - a record can be malformed/dead at the service level
    while its own identity resolves fine, or vice versa. Applies to every resource type
    (Catalog/Dataset/Distribution/DataService), not just DataServices - "is this
    identifier itself alive" doesn't depend on what kind of resource it identifies."""
    return check_url(session, res["iri"])


def _write_flagged_file(graph, client_url, site_slug, res, level, category, checked_label, checked_value, detail):
    """Writes one resource's extracted triples under flagged/<level>/<category>/<site>/,
    with a comment header precise about which of the two independent questions
    (record identity vs advertised service) this particular flagging answers."""
    flag_dir = FLAGGED_DIR / level / category / site_slug
    flag_dir.mkdir(parents=True, exist_ok=True)
    res_slug = re.sub(r"[^A-Za-z0-9._-]", "_", res["iri"].split("://", 1)[-1])
    entity_graph = rdflib.Graph()
    subj = rdflib.URIRef(res["iri"])
    for p, o in graph.predicate_objects(subj):
        entity_graph.add((subj, p, o))

    if level == "record":
        body = (
            f"# Level: record identity - see flagged/record/README.md\n"
            f"# This DCAT {res['rdf_type']} record's OWN IRI did not come back alive when\n"
            f"# dereferenced directly - independent of the Index's own site-level harvest,\n"
            f"# which is a separate code path and is how we have this description at all.\n"
            f"#   IRI checked: {checked_value}\n"
            f"#   Result: {detail}\n"
        )
    else:
        body = (
            f"# Level: advertised service - see flagged/service/README.md\n"
            f"# This DCAT {res['rdf_type']} record (from the FDP at {client_url}) was retrieved\n"
            f"# fine - the record's own identity is a separate question (flagged/record/ if it's\n"
            f"# there too). The problem is with the URL this record advertises about itself:\n"
            f"#   Checked ({checked_label}): {checked_value}\n"
            f"#   Result: {detail}\n"
        )
    comment = f"# Category: {category}\n" + body + f"# Parent site metadata is healthy and kept in healthy/{site_slug}/site.ttl\n\n"
    (flag_dir / f"{res['rdf_type'].lower()}__{res_slug}.ttl").write_text(
        comment + entity_graph.serialize(format="turtle")
    )


_CATEGORY_LABEL = {
    "alive": "ALIVE", "not_found": "NOT FOUND", "access_restricted": "ACCESS RESTRICTED",
    "tls_error": "TLS ERROR", "server_error": "SERVER ERROR", "slow_no_response": "SLOW / NO RESPONSE",
    "unreachable": "UNREACHABLE", "malformed_record": "MALFORMED RECORD", "no_url": "n/a",
    "skip": "n/a", "": "n/a",
}
# Rough severity grouping for the badge color only - the README in each flagged/
# category folder is the actual, precise explanation; this is just a visual cue.
_CATEGORY_CSS_CLASS = {
    "alive": "ok", "no_url": "muted", "skip": "muted", "": "muted",
    "not_found": "warn", "access_restricted": "warn", "slow_no_response": "warn",
    "tls_error": "bad", "server_error": "bad", "unreachable": "bad", "malformed_record": "bad",
}


def _html_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def _badge(category):
    label = _CATEGORY_LABEL.get(category, category)
    css = _CATEGORY_CSS_CLASS.get(category, "muted")
    return f'<span class="badge {css}">{_html_escape(label)}</span>'


def write_report_html(rows):
    """Same data as report.csv/REPORT.md, rendered as a single self-contained HTML file -
    for curators without a markdown renderer. No templating dependency: this project's
    whole point is staying lean, and the structure here is simple enough not to need one."""
    from collections import defaultdict, Counter

    by_site = defaultdict(list)
    for r in rows:
        by_site[r["site_clientUrl"]].append(r)

    resource_rows = [r for r in rows if r["resource_iri"]]
    record_counts = Counter(r["record_category"] for r in resource_rows)
    service_counts = Counter(r["service_category"] for r in resource_rows)
    dead_sites = sorted(s for s in by_site if by_site[s][0]["record_folder"].startswith("dead/"))
    healthy_sites = sorted(s for s in by_site if s not in dead_sites)
    n_disagree = sum(
        1 for r in resource_rows
        if r["service_category"] not in ("no_url", "malformed_record", "")
        and (r["record_category"] == "alive") != (r["service_category"] == "alive")
    )

    def count_rows(counter):
        return "".join(
            f"<tr><td>{_badge(cat)}</td><td>{n}</td></tr>" for cat, n in counter.most_common()
        )

    html = ["""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>ERDERA VP Index health audit</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
         max-width: 68rem; margin: 2rem auto; padding: 0 1.5rem; color: #232D3C; line-height: 1.5; }
  h1 { font-size: 1.6rem; } h2 { font-size: 1.2rem; margin-top: 2.5rem; border-bottom: 2px solid #eee; padding-bottom: 0.3rem;
       word-break: break-all; }
  code { background: #f0f2f7; padding: 0.1rem 0.35rem; border-radius: 4px; font-size: 0.9em; }
  table { border-collapse: collapse; width: 100%; margin: 0.8rem 0; }
  th, td { text-align: left; padding: 0.4rem 0.7rem; border-bottom: 1px solid #e5e8ef; font-size: 0.9rem; vertical-align: top; }
  th { color: #67758B; text-transform: uppercase; font-size: 0.72rem; letter-spacing: 0.04em; }
  .badge { display: inline-block; padding: 0.15rem 0.6rem; border-radius: 999px; font-size: 0.78rem; font-weight: 600; white-space: nowrap; }
  .badge.ok { background: #E3F6EE; color: #2A7A62; }
  .badge.warn { background: #FBEFD9; color: #B45309; }
  .badge.bad { background: #FBE8E4; color: #C0392B; }
  .badge.muted { background: #eee; color: #777; }
  .summary-flex { display: flex; gap: 2rem; flex-wrap: wrap; }
  .summary-flex > div { flex: 1; min-width: 16rem; }
  .site-url { font-family: ui-monospace, monospace; font-size: 0.95rem; }
  .dead-note { color: #C0392B; }
  .muted-note { color: #777; font-size: 0.9rem; }
</style></head><body>"""]

    html.append("<h1>ERDERA VP Index health audit (re-run, two-level nuanced categories)</h1>")
    html.append(f'<p>Source: <a href="{INDEX_BASE}">{INDEX_BASE}</a> | entries assessed: {len(by_site)}</p>')
    html.append("""
<h2>Methodology</h2>
<p>Every DCAT resource is checked at <strong>two independent levels</strong> - a problem at one
level says nothing about the other:</p>
<ul>
<li><strong>record level</strong> - does the DCAT record's OWN IRI resolve when dereferenced directly?</li>
<li><strong>service level</strong> - does the URL the record ADVERTISES about itself
(<code>endpointURL</code>, or <code>landingPage</code> as a DataService2-style fallback) actually
work? DataServices only.</li>
</ul>
<p>See <code>flagged/record/README.md</code> and <code>flagged/service/README.md</code> (next to this
file) for the full category definitions and curator-action guidance for each. Site-level healthy/dead
is a third, separate question (did the Index's harvest describe any DCAT resource at all).</p>
""")

    html.append("<h2>Summary</h2>")
    html.append(
        f"<p>Sites with usable metadata (healthy): <strong>{len(healthy_sites)}</strong> &nbsp;|&nbsp; "
        f"Sites with no harvested metadata at all (dead): <strong>{len(dead_sites)}</strong> &nbsp;|&nbsp; "
        f"Total DCAT resources examined: <strong>{len(resource_rows)}</strong></p>"
    )
    html.append(f'<p><strong>{n_disagree} resources</strong> disagree between the two levels (one alive, the other not) - exactly what this split exists to catch.</p>')
    html.append('<div class="summary-flex"><div>')
    html.append("<h3>Record level</h3><table><tr><th>Category</th><th>Count</th></tr>" + count_rows(record_counts) + "</table>")
    html.append("</div><div>")
    html.append("<h3>Service level</h3><table><tr><th>Category</th><th>Count</th></tr>" + count_rows(service_counts) + "</table>")
    html.append("</div></div>")

    html.append("<h2>Per-entry detail</h2>")
    for site in sorted(by_site):
        site_rows = by_site[site]
        html.append(f'<h2 class="site-url">{_html_escape(site)}</h2>')
        if site in dead_sites:
            html.append(f'<p class="dead-note"><strong>DEAD</strong> - {_html_escape(site_rows[0]["record_detail"])}</p>')
            continue
        html.append(f"<p><strong>HEALTHY (site level)</strong> - {len(site_rows)} DCAT resource(s) harvested.</p>")
        flagged_here = [
            r for r in site_rows
            if r["record_category"] not in ("alive", "") or r["service_category"] not in ("alive", "no_url", "")
        ]
        if not flagged_here:
            html.append('<p class="muted-note">No flagged resources.</p>')
            continue
        html.append("<table><tr><th>Resource</th><th>Type</th><th>Record</th><th>Service</th><th>Detail</th></tr>")
        for r in flagged_here:
            detail_bits = []
            if r["record_category"] not in ("alive", ""):
                detail_bits.append(f"record: {_html_escape(r['record_detail'])}")
            if r["service_category"] not in ("alive", "no_url", ""):
                detail_bits.append(f"service ({_html_escape(r['service_checked_field'])}=<code>{_html_escape(r['service_checked_url'])}</code>): {_html_escape(r['service_detail'])}")
            html.append(
                "<tr>"
                f"<td>{_html_escape(r['resource_iri'])}</td>"
                f"<td>{_html_escape(r['resource_type'])}</td>"
                f"<td>{_badge(r['record_category'])}</td>"
                f"<td>{_badge(r['service_category']) if r['service_category'] not in ('no_url', '') else '<span class=\"muted-note\">n/a</span>'}</td>"
                f"<td>{'<br>'.join(detail_bits)}</td>"
                "</tr>"
            )
        html.append("</table>")

    html.append("</body></html>")
    (REPORT_DIR / "REPORT.html").write_text("\n".join(html))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for d in (HEALTHY_DIR, DEAD_DIR, FLAGGED_DIR, REPORT_DIR, BACKUP_DIR):
        d.mkdir(exist_ok=True)
    write_readmes()

    session = _session()
    print(f"Fetching entry list from {INDEX_BASE} ...", file=sys.stderr)
    entries = fetch_entries_all(session)
    (BACKUP_DIR / "entries_all_2.json").write_text(json.dumps(entries, indent=2))
    print(f"{len(entries)} registered entries.", file=sys.stderr)

    rows = []
    summary_healthy = 0
    summary_dead = 0

    for i, entry in enumerate(entries, 1):
        uuid, client_url = entry["uuid"], entry["clientUrl"]
        print(f"[{i}/{len(entries)}] {client_url}", file=sys.stderr)
        site_slug = re.sub(r"[^A-Za-z0-9._-]", "_", client_url.split("://", 1)[-1].rstrip("/"))

        try:
            graph = fetch_entry_data(session, uuid)
        except Exception as ex:
            rows.append({
                "site_clientUrl": client_url, "uuid": uuid, "index_state": entry.get("state"),
                "resource_type": "", "resource_iri": "", "title": "", "dct_type": "",
                "record_category": "unreachable", "record_detail": f"could not retrieve Index export: {ex}",
                "record_folder": f"dead/{site_slug}/",
                "service_checked_field": "", "service_checked_url": "", "service_category": "",
                "service_detail": "", "service_folder": "",
            })
            summary_dead += 1
            continue

        resources = extract_resources(graph)
        if not resources:
            rows.append({
                "site_clientUrl": client_url, "uuid": uuid, "index_state": entry.get("state"),
                "resource_type": "", "resource_iri": "", "title": "", "dct_type": "",
                "record_category": "malformed_record",
                "record_detail": "no Catalog/Dataset/Distribution/DataService triples in the Index's export",
                "record_folder": f"dead/{site_slug}/",
                "service_checked_field": "", "service_checked_url": "", "service_category": "",
                "service_detail": "", "service_folder": "",
            })
            (DEAD_DIR / site_slug).mkdir(exist_ok=True)
            (DEAD_DIR / site_slug / "site.ttl").write_bytes(graph.serialize(format="turtle").encode())
            summary_dead += 1
            continue

        summary_healthy += 1
        site_dir = HEALTHY_DIR / site_slug
        site_dir.mkdir(exist_ok=True)
        (site_dir / "site.ttl").write_bytes(graph.serialize(format="turtle").encode())

        for res in resources:
            record_category, record_detail = check_record_identity(session, res)
            record_flagged = record_category not in ("alive", "skip")
            record_folder = f"flagged/record/{record_category}/{site_slug}/" if record_flagged else f"healthy/{site_slug}/"

            service_checked_field, service_checked_url, service_category, service_detail = (None, None, None, None)
            if res["rdf_type"] == "DataService":
                service_checked_field, service_checked_url, service_category, service_detail = check_service(session, res)
            service_flagged = service_category not in (None, "alive", "skip")
            service_folder = (
                f"flagged/service/{service_category}/{site_slug}/" if service_flagged
                else (f"healthy/{site_slug}/" if service_category else "")
            )

            rows.append({
                "site_clientUrl": client_url, "uuid": uuid, "index_state": entry.get("state"),
                "resource_type": res["rdf_type"], "resource_iri": res["iri"],
                "title": res["title"] or "", "dct_type": ";".join(res["dct_type"]),
                "record_category": record_category, "record_detail": record_detail, "record_folder": record_folder,
                "service_checked_field": service_checked_field or "", "service_checked_url": service_checked_url or "",
                "service_category": service_category or "no_url",
                "service_detail": service_detail or "no testable URL on this record (metadata only)",
                "service_folder": service_folder,
            })

            if record_flagged:
                _write_flagged_file(
                    graph, client_url, site_slug, res, "record", record_category,
                    "IRI", res["iri"], record_detail,
                )
            if service_flagged:
                _write_flagged_file(
                    graph, client_url, site_slug, res, "service", service_category,
                    service_checked_field, service_checked_url, service_detail,
                )

    fieldnames = [
        "site_clientUrl", "uuid", "index_state", "resource_type", "resource_iri", "title", "dct_type",
        "record_category", "record_detail", "record_folder",
        "service_checked_field", "service_checked_url", "service_category", "service_detail", "service_folder",
    ]
    with (REPORT_DIR / "report.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    write_report_html(rows)
    print(f"wrote {REPORT_DIR / 'REPORT.html'}", file=sys.stderr)

    from collections import Counter
    record_counts = Counter(r["record_category"] for r in rows if r["record_category"])
    service_counts = Counter(r["service_category"] for r in rows if r["service_category"])
    print("\n--- record-level category counts (does the DCAT record's own IRI resolve?) ---", file=sys.stderr)
    for cat, n in record_counts.most_common():
        print(f"{cat:20s} {n}", file=sys.stderr)
    print("\n--- service-level category counts (does the advertised endpoint/landingPage work?) ---", file=sys.stderr)
    for cat, n in service_counts.most_common():
        print(f"{cat:20s} {n}", file=sys.stderr)
    print(f"\nsites: {summary_healthy} healthy, {summary_dead} dead (no DCAT content at all)", file=sys.stderr)
    print(f"wrote {REPORT_DIR / 'report.csv'}", file=sys.stderr)


if __name__ == "__main__":
    main()
