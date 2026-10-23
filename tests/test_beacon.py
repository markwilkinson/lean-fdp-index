import requests

from frugal_fdp_index import beacon


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, raise_json_error=False):
        self.status_code = status_code
        self._json_data = json_data
        self._raise_json_error = raise_json_error

    def json(self):
        if self._raise_json_error:
            raise ValueError("not json")
        return self._json_data


def test_detects_beaconid_in_meta(mocker):
    mocker.patch(
        "frugal_fdp_index.beacon.requests.get",
        return_value=FakeResponse(json_data={"meta": {"beaconId": "org.example.beacon"}, "response": {}}),
    )

    looks_like_beacon, detail = beacon.probe_looks_like_beacon("https://example.org/beacon")

    assert looks_like_beacon is True
    assert "beaconId" in detail


def test_detects_beaconid_case_insensitively(mocker):
    mocker.patch(
        "frugal_fdp_index.beacon.requests.get",
        return_value=FakeResponse(json_data={"meta": {"BeaconID": "org.example.beacon"}}),
    )

    looks_like_beacon, _ = beacon.probe_looks_like_beacon("https://example.org/beacon")

    assert looks_like_beacon is True


def test_plain_json_with_no_beaconid_is_not_a_beacon(mocker):
    mocker.patch(
        "frugal_fdp_index.beacon.requests.get",
        return_value=FakeResponse(json_data={"hello": "world"}),
    )

    looks_like_beacon, detail = beacon.probe_looks_like_beacon("https://example.org/not-a-beacon")

    assert looks_like_beacon is False
    assert "no beaconId" in detail


def test_non_200_is_not_a_beacon(mocker):
    mocker.patch("frugal_fdp_index.beacon.requests.get", return_value=FakeResponse(status_code=404))

    looks_like_beacon, detail = beacon.probe_looks_like_beacon("https://example.org/missing")

    assert looks_like_beacon is False
    assert "404" in detail


def test_non_json_response_is_not_a_beacon(mocker):
    mocker.patch(
        "frugal_fdp_index.beacon.requests.get",
        return_value=FakeResponse(json_data=None, raise_json_error=True),
    )

    looks_like_beacon, detail = beacon.probe_looks_like_beacon("https://example.org/html-page")

    assert looks_like_beacon is False
    assert "not JSON" in detail


def test_connection_error_never_raises(mocker):
    mocker.patch(
        "frugal_fdp_index.beacon.requests.get",
        side_effect=requests.exceptions.ConnectionError("refused"),
    )

    looks_like_beacon, detail = beacon.probe_looks_like_beacon("https://example.org/down")

    assert looks_like_beacon is False
    assert "probe failed" in detail


def test_deeply_nested_beaconid_is_found(mocker):
    mocker.patch(
        "frugal_fdp_index.beacon.requests.get",
        return_value=FakeResponse(json_data={"a": {"b": {"c": [{"beaconId": "x"}]}}}),
    )

    looks_like_beacon, _ = beacon.probe_looks_like_beacon("https://example.org/nested")

    assert looks_like_beacon is True
