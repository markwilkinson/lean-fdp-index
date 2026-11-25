import json
import os
from dataclasses import dataclass
from pathlib import Path

import rdflib
import requests
from rdflib.namespace import RDF

from . import qc

DEFAULT_TIMEOUT = 60
MAX_REDIRECTS = 5


@dataclass
class ConditionRule:
    ref: str
    severity: str  # "mandatory" or "warn"
    types: list[str]  # full type URIs, plus the literal "default" meaning "every type"


@dataclass
class ChampionQcConfig:
    algorithm_endpoint: str
    landing_page: str | None
    conditions: list[ConditionRule]


@dataclass
class ChampionQcResult:
    verdict_override: qc.Verdict | None = None
    warning: str | None = None


def load_qc_config() -> ChampionQcConfig | None:
    """Operator-supplied FAIR Champion QC config - which Algorithm to call, and which
    Condition(s) apply to which resource type(s), each with its own severity. Optional,
    same degrade-to-nothing posture as branding.py/preview_queries.py: unset, missing, or
    unreadable/malformed all just mean "no Champion QC this run," never an error.

    LEAN_FDP_INDEX_QC_CONFIG - path to a JSON file shaped like:
    {
      "algorithm_endpoint": "https://w3id.org/FAIR-Champion/assess/algorithm/d/<id>",
      "landing_page": "https://.../ERDERA_Onboard.ttl",
      "conditions": [
        {"ref": "C0", "severity": "mandatory", "types": ["default"]},
        {"ref": "C1", "severity": "mandatory", "types": ["default"]},
        {"ref": "C2", "severity": "warn", "types": ["http://www.w3.org/ns/dcat#DataService"]}
      ]
    }
    Every entry in a condition's "types" is either the literal string "default" (this
    condition applies to *every* resource type, unconditionally) or a full type URI -
    deliberately no CURIE/prefix support, since we can't know in advance what prefixes an
    operator's own vocabulary (e.g. a custom registry type) uses. More than one condition
    can be relevant to the same resource at once (e.g. C0 and C1 both apply to everything
    above) - each is evaluated independently; C2 is simply never relevant to anything but
    a DataService, so it's never evaluated or reported for anything else. The config alone
    decides relevance - there's no "pick exactly one condition" rule to reason about.
    """
    path = os.environ.get("LEAN_FDP_INDEX_QC_CONFIG")
    if not path or not Path(path).exists():
        return None
    try:
        data = json.loads(Path(path).read_text())
        conditions = [
            ConditionRule(ref=c["ref"], severity=c["severity"], types=list(c["types"]))
            for c in data["conditions"]
        ]
        return ChampionQcConfig(
            algorithm_endpoint=data["algorithm_endpoint"],
            landing_page=data.get("landing_page"),
            conditions=conditions,
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _post_following_redirects(url: str, json_body: dict, timeout: int) -> requests.Response:
    """A plain `requests.post(..., allow_redirects=True)` silently demotes the retry to
    GET on a 301/302/303 (only 307/308 preserve the method - a well-known `requests`
    gotcha). Champion's own w3id.org algorithm PIDs 302-redirect to their real host, so
    that default would silently drop the POST body and land on the GET route instead -
    which still returns 200 with valid JSON (the endpoint's own OpenAPI spec), so
    nothing here would ever raise; it would just quietly never execute anything. Follow
    redirects ourselves instead, re-POSTing the same body at every hop."""
    for _ in range(MAX_REDIRECTS):
        response = requests.post(
            url, json=json_body, headers={"Accept": "application/json"}, timeout=timeout, allow_redirects=False,
        )
        if response.is_redirect and "Location" in response.headers:
            url = response.headers["Location"]
            continue
        return response
    return response


def _relevant_conditions(entity_types: set[str], conditions: list[ConditionRule]) -> list[ConditionRule]:
    """Every configured Condition that applies to this resource - not just one. `"default"`
    in a rule's `types` means "applies to every resource type, unconditionally" (not a
    fallback-of-last-resort); a rule can also list explicit type URIs instead, or as well.
    The config decides relevance entirely - e.g. a DataService-only rule is simply never
    relevant to a Dataset, and never gets evaluated or reported for one."""
    return [rule for rule in conditions if "default" in rule.types or (entity_types & set(rule.types))]


def run_champion_qc(
    graph: rdflib.Graph,
    uri: str,
    config: ChampionQcConfig | None,
    timeout: int = DEFAULT_TIMEOUT,
) -> ChampionQcResult:
    """Evaluates every configured Condition relevant to `uri`'s own resource type, calls
    the configured Champion Algorithm once, and reads each relevant Condition's pass/fail
    state back out of the report - never the raw per-test results, and never Champion's
    own `conditions`/`narratives` text as anything other than display text, so
    Lean-FDP-Index never re-implements Champion's own pass/fail logic.

    Any relevant Condition failing with severity `mandatory` rejects; otherwise any
    relevant Condition failing with severity `warn` warns - combining diagnostic text from
    every relevant *failing* Condition, not just whichever one decided the verdict, since
    one Condition's formula can be a compound AND over others (e.g. "(C0 > 0) AND (T1 >
    0)") and a publisher needs to know which part actually failed.

    No relevant conditions, no config, any network/HTTP error, or a condition reference
    the response doesn't actually contain all degrade to a no-op result (graceful
    degradation) rather than raising or rejecting - Champion being unreachable, or an
    algorithm/config mismatch, must never be the reason a registration is rejected.
    """
    if config is None:
        return ChampionQcResult()

    entity_types = {str(o) for o in graph.objects(rdflib.URIRef(uri), RDF.type)}
    relevant = _relevant_conditions(entity_types, config.conditions)
    if not relevant:
        return ChampionQcResult()

    try:
        response = _post_following_redirects(config.algorithm_endpoint, {"guid": uri}, timeout)
        response.raise_for_status()
        report = response.json()
    except (requests.RequestException, ValueError):
        return ChampionQcResult()

    conditions = report.get("conditions") or []
    narratives = report.get("narratives") or []
    guidances = report.get("guidances") or []

    failing_indices = []
    worst_severity = None
    for rule in relevant:
        index = next((i for i, c in enumerate(conditions) if c.get("condition") == rule.ref), None)
        if index is None or index >= len(guidances) or not guidances[index]:
            continue  # not in the report, or passed
        failing_indices.append(index)
        if rule.severity == "mandatory":
            worst_severity = "mandatory"
        elif worst_severity is None:
            worst_severity = "warn"

    if not failing_indices:
        return ChampionQcResult()

    text = "; ".join(_condition_failure_text(i, conditions, narratives, guidances) for i in failing_indices)

    if worst_severity == "mandatory":
        return ChampionQcResult(verdict_override=qc.Verdict.REJECT, warning=text)
    return ChampionQcResult(warning=text)


def _condition_failure_text(index: int, conditions: list[dict], narratives: list, guidances: list) -> str:
    ref = conditions[index].get("condition", f"condition #{index}") if index < len(conditions) else f"condition #{index}"
    text = narratives[index] if index < len(narratives) else f"{ref} failed"
    # `guidance` is a LIST of [url, label] pairs (confirmed against a live response -
    # not a bare [url, label] pair itself, even though a condition only ever seems to
    # carry one in practice). One "(guidance: <url>)" suffix per pair, so the admin
    # UI's own guidance-link regex (which already matches globally) picks up all of them.
    guidance = guidances[index] if index < len(guidances) else None
    for pair in guidance if isinstance(guidance, list) else []:
        if isinstance(pair, list) and pair and pair[0]:
            text = f"{text} (guidance: {pair[0]})"
    return text
