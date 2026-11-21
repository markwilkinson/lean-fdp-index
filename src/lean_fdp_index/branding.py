import os
from pathlib import Path


def _attr_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def load_branding() -> dict:
    """Operator-supplied branding (ARCHITECTURE.md decision #20) - a project-specific
    logo shown beside this generic project's own mark, and an arbitrary HTML block at
    the foot of the page (acknowledgements, grant numbers, links - whatever the
    deployer wants there, not just one fixed field). Nothing here is baked into this
    generic project; every value is optional and defaults to "not shown" when unset,
    same posture as preview_queries.py.

    LEAN_FDP_INDEX_LOGO_URL - any URL an <img> can use: a path under /assets (see the
    assets route in app.py, for a logo file the deployer drops into a mounted
    directory), or an external https:// URL if they'd rather host it elsewhere. Not
    required to be local.
    LEAN_FDP_INDEX_LOGO_LINK - optional, wraps the logo in a link (e.g. to the
    project's own homepage).
    LEAN_FDP_INDEX_LOGO_ALT - optional alt text, defaults to "Project logo".
    LEAN_FDP_INDEX_FOOTER_HTML - path to an HTML file (inside the container) whose
    contents are injected verbatim at the foot of the page. Trusted, operator-authored
    content - same trust level as their own preview-queries.json, not sanitized.
    """
    logo_url = os.environ.get("LEAN_FDP_INDEX_LOGO_URL", "")
    logo_link = os.environ.get("LEAN_FDP_INDEX_LOGO_LINK", "")
    logo_alt = os.environ.get("LEAN_FDP_INDEX_LOGO_ALT", "Project logo")

    logo_html = ""
    if logo_url:
        img = f'<img src="{_attr_escape(logo_url)}" alt="{_attr_escape(logo_alt)}" class="project-logo">'
        logo_html = f'<a href="{_attr_escape(logo_link)}" target="_blank" rel="noopener">{img}</a>' if logo_link else img

    footer_html = ""
    footer_path = os.environ.get("LEAN_FDP_INDEX_FOOTER_HTML")
    if footer_path and Path(footer_path).exists():
        try:
            footer_html = Path(footer_path).read_text()
        except OSError:
            footer_html = ""

    return {"logo_html": logo_html, "footer_html": footer_html}
