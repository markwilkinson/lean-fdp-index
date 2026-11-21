from lean_fdp_index import branding


def test_load_branding_empty_by_default(monkeypatch):
    monkeypatch.delenv("LEAN_FDP_INDEX_LOGO_URL", raising=False)
    monkeypatch.delenv("LEAN_FDP_INDEX_FOOTER_HTML", raising=False)

    result = branding.load_branding()

    assert result == {"logo_html": "", "footer_html": ""}


def test_load_branding_logo_without_link(monkeypatch):
    monkeypatch.setenv("LEAN_FDP_INDEX_LOGO_URL", "/assets/logo.png")
    monkeypatch.delenv("LEAN_FDP_INDEX_LOGO_LINK", raising=False)

    result = branding.load_branding()

    assert result["logo_html"] == '<img src="/assets/logo.png" alt="Project logo" class="project-logo">'


def test_load_branding_logo_with_link_and_alt(monkeypatch):
    monkeypatch.setenv("LEAN_FDP_INDEX_LOGO_URL", "/assets/logo.png")
    monkeypatch.setenv("LEAN_FDP_INDEX_LOGO_LINK", "https://example.org")
    monkeypatch.setenv("LEAN_FDP_INDEX_LOGO_ALT", "Example Project")

    result = branding.load_branding()

    assert result["logo_html"] == (
        '<a href="https://example.org" target="_blank" rel="noopener">'
        '<img src="/assets/logo.png" alt="Example Project" class="project-logo"></a>'
    )


def test_load_branding_escapes_attribute_values(monkeypatch):
    monkeypatch.setenv("LEAN_FDP_INDEX_LOGO_URL", '/assets/a"b.png')
    monkeypatch.delenv("LEAN_FDP_INDEX_LOGO_LINK", raising=False)

    result = branding.load_branding()

    assert '"/assets/a&quot;b.png"' in result["logo_html"]


def test_load_branding_footer_from_file(monkeypatch, tmp_path):
    footer = tmp_path / "footer.html"
    footer.write_text("<p>Funded by Example Grant 123.</p>")
    monkeypatch.setenv("LEAN_FDP_INDEX_FOOTER_HTML", str(footer))

    result = branding.load_branding()

    assert result["footer_html"] == "<p>Funded by Example Grant 123.</p>"


def test_load_branding_footer_missing_file_is_empty(monkeypatch, tmp_path):
    monkeypatch.setenv("LEAN_FDP_INDEX_FOOTER_HTML", str(tmp_path / "nope.html"))

    result = branding.load_branding()

    assert result["footer_html"] == ""
