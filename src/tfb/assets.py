"""Static asset loader for dev mode (replaced by embedded strings in single-file bundle)."""

from __future__ import annotations

import html
from pathlib import Path


_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _load_static_assets() -> tuple[str, str, str]:
    """Load HTML template, CSS, and JS from src/tfb/static during development."""
    index_html = (_STATIC_DIR / "index.html").read_text(encoding="utf-8")
    app_css = (_STATIC_DIR / "app.css").read_text(encoding="utf-8")
    app_js = (_STATIC_DIR / "app.js").read_text(encoding="utf-8")
    return index_html, app_css, app_js


def render_shell_html(app_name: str, version: str) -> str:
    """Render the self-contained SPA HTML shell with inlined CSS and JS."""
    index_html, app_css, app_js = _load_static_assets()
    return (
        index_html
        .replace("__APP_TITLE__", html.escape(app_name))
        .replace("__APP_VERSION__", html.escape(version))
        .replace("/*__APP_CSS__*/", app_css)
        .replace("/*__APP_JS__*/", app_js)
    )
