import requests

from frugal_fdp_index import fetch


class FakeResponse:
    def __init__(self, status_code=200, content=b"@prefix dcat: <x> .", text=""):
        self.status_code = status_code
        self.content = content
        self.text = text or content.decode()

    def close(self):
        pass


def test_fetch_rdf_prefers_turtle(mocker):
    mock_get = mocker.patch("frugal_fdp_index.fetch.requests.get", return_value=FakeResponse())

    text, fmt = fetch.fetch_rdf("https://example.org/data")

    assert fmt == "turtle"
    assert mock_get.call_args.kwargs["headers"]["Accept"] == "text/turtle"


def test_fetch_rdf_falls_back_to_json_ld_when_turtle_empty(mocker):
    def side_effect(url, headers, timeout):
        if headers["Accept"] == "text/turtle":
            return FakeResponse(status_code=200, content=b"")
        return FakeResponse(status_code=200, content=b'{"@context": {}}')

    mocker.patch("frugal_fdp_index.fetch.requests.get", side_effect=side_effect)

    text, fmt = fetch.fetch_rdf("https://example.org/data")

    assert fmt == "json-ld"


def test_fetch_rdf_raises_when_every_format_fails(mocker):
    mocker.patch(
        "frugal_fdp_index.fetch.requests.get",
        side_effect=requests.exceptions.ConnectionError("refused"),
    )

    try:
        fetch.fetch_rdf("https://example.org/data")
        assert False, "expected FetchError"
    except fetch.FetchError as ex:
        assert "refused" in str(ex)


def test_check_url_liveness_404_is_dead(mocker):
    mocker.patch("frugal_fdp_index.fetch.requests.get", return_value=FakeResponse(status_code=404))

    alive, detail = fetch.check_url_liveness("https://example.org/gone")

    assert alive is False
    assert "404" in detail


def test_check_url_liveness_500_is_alive(mocker):
    mocker.patch("frugal_fdp_index.fetch.requests.get", return_value=FakeResponse(status_code=500))

    alive, detail = fetch.check_url_liveness("https://example.org/broken")

    assert alive is True
    assert "500" in detail


def test_check_url_liveness_connection_error_is_dead(mocker):
    mocker.patch(
        "frugal_fdp_index.fetch.requests.get",
        side_effect=requests.exceptions.ConnectionError("refused"),
    )

    alive, detail = fetch.check_url_liveness("https://example.org/down", attempts=1)

    assert alive is False
    assert "ConnectionError" in detail


def test_check_url_liveness_timeout_is_dead(mocker):
    mocker.patch(
        "frugal_fdp_index.fetch.requests.get",
        side_effect=requests.exceptions.Timeout("too slow"),
    )

    alive, detail = fetch.check_url_liveness("https://example.org/slow", attempts=1)

    assert alive is False
    assert "Timeout" in detail
