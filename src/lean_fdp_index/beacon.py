import requests

from .fetch import USER_AGENT

PROBE_TIMEOUT = 10


def _contains_beacon_id_key(value, depth: int = 0) -> bool:
    """Recursively search a parsed JSON structure for any key matching 'beaconid'
    (case-insensitive) - the one field the GA4GH Beacon v2 Framework spec guarantees on
    every compliant Beacon's info response (meta.beaconId), regardless of which entity
    types or extensions a particular implementation supports."""
    if depth > 4:
        return False
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and k.lower() == "beaconid":
                return True
            if _contains_beacon_id_key(v, depth + 1):
                return True
    elif isinstance(value, list):
        return any(_contains_beacon_id_key(item, depth + 1) for item in value)
    return False


def probe_looks_like_beacon(url: str, timeout: int = PROBE_TIMEOUT) -> tuple[bool, str]:
    """Best-effort, read-only GET against a DataService's own endpoint to see if it
    *behaves* like a Beacon (GA4GH Beacon v2 Framework), rather than just guessing from its
    name. Never raises - any failure just means "couldn't tell", not "is a Beacon".

    Returns (looks_like_beacon, detail).
    """
    try:
        r = requests.get(
            url,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
            timeout=timeout,
        )
    except requests.RequestException as ex:
        return False, f"probe failed: {ex.__class__.__name__}: {ex}"

    if r.status_code != 200:
        return False, f"probe got HTTP {r.status_code}, not a 200 JSON info response"

    try:
        data = r.json()
    except ValueError:
        return False, "probe response was not JSON"

    if _contains_beacon_id_key(data):
        return True, "response contains a beaconId field - looks like a real Beacon v2 info response"
    return False, "response is JSON but has no beaconId field"
