import rdflib
from rdflib.namespace import RDF

from lean_fdp_index import champion_qc, qc

DCAT_DATASERVICE = "http://www.w3.org/ns/dcat#DataService"
DCAT_CATALOG = "http://www.w3.org/ns/dcat#Catalog"
ENTITY_URI = "https://example.org/thing/1"

CONFIG_JSON = """
{
  "algorithm_endpoint": "https://champion.example/assess/algorithm/d/abc123",
  "landing_page": "https://champion.example/algorithms/abc123",
  "conditions": [
    {"ref": "C1", "severity": "mandatory", "types": ["%s", "default"]},
    {"ref": "C2", "severity": "warn", "types": ["%s"]}
  ]
}
""" % (DCAT_CATALOG, DCAT_DATASERVICE)


def _graph_with_type(type_uri: str) -> rdflib.Graph:
    g = rdflib.Graph()
    g.add((rdflib.URIRef(ENTITY_URI), RDF.type, rdflib.URIRef(type_uri)))
    return g


def _champion_response(conditions, narratives, guidances):
    return {"conditions": conditions, "narratives": narratives, "guidances": guidances}


def test_load_qc_config_absent_by_default(monkeypatch):
    monkeypatch.delenv("LEAN_FDP_INDEX_QC_CONFIG", raising=False)
    assert champion_qc.load_qc_config() is None


def test_load_qc_config_missing_file_is_none(monkeypatch, tmp_path):
    monkeypatch.setenv("LEAN_FDP_INDEX_QC_CONFIG", str(tmp_path / "nope.json"))
    assert champion_qc.load_qc_config() is None


def test_load_qc_config_malformed_json_is_none(monkeypatch, tmp_path):
    path = tmp_path / "qc.json"
    path.write_text("not valid json {")
    monkeypatch.setenv("LEAN_FDP_INDEX_QC_CONFIG", str(path))
    assert champion_qc.load_qc_config() is None


def test_load_qc_config_missing_required_key_is_none(monkeypatch, tmp_path):
    path = tmp_path / "qc.json"
    path.write_text('{"conditions": []}')  # no algorithm_endpoint
    monkeypatch.setenv("LEAN_FDP_INDEX_QC_CONFIG", str(path))
    assert champion_qc.load_qc_config() is None


def test_load_qc_config_valid(monkeypatch, tmp_path):
    path = tmp_path / "qc.json"
    path.write_text(CONFIG_JSON)
    monkeypatch.setenv("LEAN_FDP_INDEX_QC_CONFIG", str(path))

    config = champion_qc.load_qc_config()

    assert config.algorithm_endpoint == "https://champion.example/assess/algorithm/d/abc123"
    assert config.landing_page == "https://champion.example/algorithms/abc123"
    assert [c.ref for c in config.conditions] == ["C1", "C2"]
    assert config.conditions[1].severity == "warn"
    assert config.conditions[1].types == [DCAT_DATASERVICE]


def _config():
    """Mirrors the real production qc-config.json shape: C0 and C1 both apply to every
    resource type (severity mandatory), C2 is only ever relevant to a DataService
    (severity warn) - so more than one condition can be simultaneously relevant to the
    same resource (C0 and C1 for anything; C0, C1 and C2 together for a DataService)."""
    return champion_qc.ChampionQcConfig(
        algorithm_endpoint="https://champion.example/assess/algorithm/d/abc123",
        landing_page="https://champion.example/algorithms/abc123",
        conditions=[
            champion_qc.ConditionRule(ref="C0", severity="mandatory", types=["default"]),
            champion_qc.ConditionRule(ref="C1", severity="mandatory", types=["default"]),
            champion_qc.ConditionRule(ref="C2", severity="warn", types=[DCAT_DATASERVICE]),
        ],
    )


def test_run_champion_qc_no_config_is_noop():
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_CATALOG), ENTITY_URI, None)
    assert result == champion_qc.ChampionQcResult()


def _mock_post(mocker, response):
    """Patches the redirect-following POST helper directly, not requests.post - what
    run_champion_qc actually calls is _post_following_redirects (see the dedicated
    redirect tests below for coverage of that helper itself)."""
    return mocker.patch("lean_fdp_index.champion_qc._post_following_redirects", return_value=response)


def test_run_champion_qc_no_matching_condition_and_no_default_is_noop(mocker):
    post = mocker.patch("lean_fdp_index.champion_qc._post_following_redirects")
    config = champion_qc.ChampionQcConfig(
        algorithm_endpoint="https://champion.example/assess",
        landing_page=None,
        conditions=[champion_qc.ConditionRule(ref="C2", severity="warn", types=[DCAT_DATASERVICE])],
    )
    # entity is a Catalog, only C2/DataService is configured, no "default" anywhere
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_CATALOG), ENTITY_URI, config)
    assert result == champion_qc.ChampionQcResult()
    post.assert_not_called()


def test_run_champion_qc_default_applies_universally(mocker):
    _mock_post(mocker, mocker.Mock(
        raise_for_status=lambda: None,
        json=lambda: _champion_response(
            [{"condition": "C1"}, {"condition": "C2"}],
            ["C1 ok", "C2 ok"],
            [[], []],
        ),
    ))
    # entity's own type (Dataset) matches no explicit type - C0/C1 ("default") are still
    # relevant (C0 isn't in this mocked response, so it's gracefully skipped), C2 isn't
    # relevant at all (DataService-only); both C1 and (skipped) C0 pass -> no-op overall.
    result = champion_qc.run_champion_qc(
        _graph_with_type("http://www.w3.org/ns/dcat#Dataset"), ENTITY_URI, _config()
    )
    assert result == champion_qc.ChampionQcResult()


def test_run_champion_qc_mandatory_failure_rejects(mocker):
    _mock_post(mocker, mocker.Mock(
        raise_for_status=lambda: None,
        json=lambda: _champion_response(
            [{"condition": "C1"}, {"condition": "C2"}],
            ["C1 failed: no title", "C2 ok"],
            [[["https://champion.example/guidance/c1", "fix your title"]], []],
        ),
    ))
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_CATALOG), ENTITY_URI, _config())

    assert result.verdict_override == qc.Verdict.REJECT
    assert "C1 failed: no title" in result.warning
    assert "guidance: https://champion.example/guidance/c1" in result.warning


def test_run_champion_qc_warn_failure_does_not_reject(mocker):
    _mock_post(mocker, mocker.Mock(
        raise_for_status=lambda: None,
        json=lambda: _champion_response(
            [{"condition": "C1"}, {"condition": "C2"}],
            ["C1 ok", "C2 failed: dead endpoint"],
            [[], [["https://champion.example/guidance/c2", "check your endpoint"]]],
        ),
    ))
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_DATASERVICE), ENTITY_URI, _config())

    assert result.verdict_override is None
    assert "C2 failed: dead endpoint" in result.warning
    assert "guidance: https://champion.example/guidance/c2" in result.warning


def test_run_champion_qc_multiple_guidance_pairs_all_appear(mocker):
    _mock_post(mocker, mocker.Mock(
        raise_for_status=lambda: None,
        json=lambda: _champion_response(
            [{"condition": "C1"}],
            ["C1 failed"],
            [[["https://champion.example/g1", "a"], ["https://champion.example/g2", "b"]]],
        ),
    ))
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_CATALOG), ENTITY_URI, _config())

    assert "guidance: https://champion.example/g1" in result.warning
    assert "guidance: https://champion.example/g2" in result.warning


def test_run_champion_qc_surfaces_other_failing_conditions_too(mocker):
    """C1's own formula can be a compound AND over sub-checks (e.g. "(C0 > 0) AND (T1 >
    0)") - if C0 is what actually failed, its own diagnostic text/guidance must show up
    too, not just C1's generic one, even though C0 itself isn't in the config at all."""
    _mock_post(mocker, mocker.Mock(
        raise_for_status=lambda: None,
        json=lambda: _champion_response(
            [{"condition": "C0"}, {"condition": "C1"}, {"condition": "C2"}],
            ["C0 failed: no distinctive words", "C1 failed", "C2 ok"],
            [
                [["https://champion.example/core-guidance", "fix your title"]],
                [["https://champion.example/l1-guidance", "fix your schema"]],
                [],
            ],
        ),
    ))
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_CATALOG), ENTITY_URI, _config())

    assert result.verdict_override == qc.Verdict.REJECT
    assert "C1 failed" in result.warning
    assert "guidance: https://champion.example/l1-guidance" in result.warning
    assert "C0 failed: no distinctive words" in result.warning
    assert "guidance: https://champion.example/core-guidance" in result.warning
    # C2 passed (empty guidance) - must not be mentioned at all.
    assert "C2 ok" not in result.warning


def test_run_champion_qc_mandatory_wins_over_warn_among_relevant_conditions(mocker):
    """For a DataService, C0/C1 (mandatory, universal) and C2 (warn, DataService-only)
    are all relevant at once. If a warn-severity condition fails but a mandatory one
    also fails, the overall result must still be a rejection, not just a warning - and
    the text should mention both, not just whichever one decided the verdict."""
    _mock_post(mocker, mocker.Mock(
        raise_for_status=lambda: None,
        json=lambda: _champion_response(
            [{"condition": "C0"}, {"condition": "C1"}, {"condition": "C2"}],
            ["C0 failed", "C1 ok", "C2 failed: dead endpoint"],
            [["anything"], [], ["anything"]],
        ),
    ))
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_DATASERVICE), ENTITY_URI, _config())

    assert result.verdict_override == qc.Verdict.REJECT
    assert "C0 failed" in result.warning
    assert "C2 failed: dead endpoint" in result.warning
    # C1 passed - must not be mentioned.
    assert "C1 ok" not in result.warning


def test_run_champion_qc_condition_passes_is_noop(mocker):
    _mock_post(mocker, mocker.Mock(
        raise_for_status=lambda: None,
        json=lambda: _champion_response([{"condition": "C2"}], ["C2 ok"], [[]]),
    ))
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_DATASERVICE), ENTITY_URI, _config())
    assert result == champion_qc.ChampionQcResult()


def test_run_champion_qc_condition_missing_from_response_is_noop(mocker):
    _mock_post(mocker, mocker.Mock(
        raise_for_status=lambda: None,
        json=lambda: _champion_response([{"condition": "C_OTHER"}], ["..."], [[]]),
    ))
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_DATASERVICE), ENTITY_URI, _config())
    assert result == champion_qc.ChampionQcResult()


def test_run_champion_qc_network_error_degrades_gracefully(mocker):
    import requests

    mocker.patch(
        "lean_fdp_index.champion_qc._post_following_redirects", side_effect=requests.ConnectionError("refused")
    )
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_DATASERVICE), ENTITY_URI, _config())
    assert result == champion_qc.ChampionQcResult()


def test_run_champion_qc_http_error_degrades_gracefully(mocker):
    import requests

    response = mocker.Mock()
    response.raise_for_status.side_effect = requests.HTTPError("500")
    _mock_post(mocker, response)
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_DATASERVICE), ENTITY_URI, _config())
    assert result == champion_qc.ChampionQcResult()


def test_run_champion_qc_unparseable_json_degrades_gracefully(mocker):
    response = mocker.Mock(raise_for_status=lambda: None)
    response.json.side_effect = ValueError("not json")
    _mock_post(mocker, response)
    result = champion_qc.run_champion_qc(_graph_with_type(DCAT_DATASERVICE), ENTITY_URI, _config())
    assert result == champion_qc.ChampionQcResult()


# --- _post_following_redirects: the redirect-handling helper itself ---
# requests.post(..., allow_redirects=True) (the default) silently demotes a 301/302/303
# retry to GET, dropping the POST body - exactly what Champion's own w3id.org algorithm
# PIDs trigger (a 302 to their real host). Confirmed live during this session: that
# bug made every Champion QC call silently hit the wrong (GET-only) route and return a
# no-op result for 100% of entries, with no exception anywhere - caught by sanity-
# checking a known-bad example against production rather than trusting a suspiciously
# clean "0 rejected" audit result.

def test_post_following_redirects_follows_a_302_and_preserves_post(mocker):
    redirect_response = mocker.Mock(is_redirect=True, headers={"Location": "https://real-host.example/assess"})
    final_response = mocker.Mock(is_redirect=False, headers={})
    post = mocker.patch(
        "lean_fdp_index.champion_qc.requests.post", side_effect=[redirect_response, final_response]
    )

    result = champion_qc._post_following_redirects("https://w3id.example/assess", {"guid": "x"}, 60)

    assert result is final_response
    assert post.call_count == 2
    first_call, second_call = post.call_args_list
    assert first_call.args[0] == "https://w3id.example/assess"
    assert second_call.args[0] == "https://real-host.example/assess"
    # Every hop re-sends the same POST body, not a demoted GET.
    assert first_call.kwargs["json"] == {"guid": "x"}
    assert second_call.kwargs["json"] == {"guid": "x"}
    assert post.call_args_list[0].kwargs["allow_redirects"] is False


def test_post_following_redirects_no_redirect_returns_first_response(mocker):
    response = mocker.Mock(is_redirect=False, headers={})
    mocker.patch("lean_fdp_index.champion_qc.requests.post", return_value=response)

    result = champion_qc._post_following_redirects("https://real-host.example/assess", {"guid": "x"}, 60)

    assert result is response


def test_post_following_redirects_stops_after_max_hops(mocker):
    redirect_response = mocker.Mock(is_redirect=True, headers={"Location": "https://real-host.example/assess"})
    post = mocker.patch("lean_fdp_index.champion_qc.requests.post", return_value=redirect_response)

    result = champion_qc._post_following_redirects("https://loop.example/assess", {"guid": "x"}, 60)

    assert result is redirect_response
    assert post.call_count == champion_qc.MAX_REDIRECTS
