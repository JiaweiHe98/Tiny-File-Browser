"""Static asset loader for dev mode (replaced by pre-gzipped embedded shell in bundle)."""

from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
import html
from pathlib import Path
import threading


_STATIC_DIR = Path(__file__).resolve().parent / "static"


@dataclass(frozen=True)
class ShellAsset:
    """Plain and pre-gzipped SPA shell representations with distinct ETags."""

    plain: bytes
    gzip: bytes
    etag_plain: str
    etag_gzip: str


_DEV_CACHE_LOCK = threading.Lock()
_DEV_CACHE: dict[tuple[str, str], tuple[tuple[tuple[str, int, int], ...], ShellAsset]] = {}


def _iter_static_paths() -> list[Path]:
    """Return index.html plus deterministically ordered CSS and JS module paths."""
    css_files = sorted((_STATIC_DIR / "css").glob("*.css"), key=lambda p: p.name)
    js_files = sorted((_STATIC_DIR / "js").glob("*.js"), key=lambda p: p.name)
    return [_STATIC_DIR / "index.html", *css_files, *js_files]


def _load_static_assets() -> tuple[str, str, str]:
    """Load unminified HTML template, assembled CSS, and single-IIFE JS during development."""
    index_html = (_STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css_files = sorted((_STATIC_DIR / "css").glob("*.css"), key=lambda p: p.name)
    js_files = sorted((_STATIC_DIR / "js").glob("*.js"), key=lambda p: p.name)
    app_css = "\n".join(p.read_text(encoding="utf-8") for p in css_files)
    js_body = "\n".join(p.read_text(encoding="utf-8") for p in js_files)
    app_js = f'(function () {{\n"use strict";\n{js_body}\n}}());\n'
    return index_html, app_css, app_js


def _static_signature() -> tuple[tuple[str, int, int], ...]:
    """Return (rel_path, mtime_ns, size) signature for every static asset to invalidate dev cache."""
    sig: list[tuple[str, int, int]] = []
    for path in _iter_static_paths():
        st = path.stat()
        sig.append((path.relative_to(_STATIC_DIR).as_posix(), st.st_mtime_ns, st.st_size))
    return tuple(sig)


def get_shell_asset(app_name: str, version: str) -> ShellAsset:
    """Return cached unminified SPA shell (plain + gzip + ETags) for dev mode."""
    key = (app_name, version)
    sig = _static_signature()
    with _DEV_CACHE_LOCK:
        cached = _DEV_CACHE.get(key)
        if cached is not None and cached[0] == sig:
            return cached[1]
        index_html, app_css, app_js = _load_static_assets()
        rendered = (
            index_html
            .replace("__APP_TITLE__", html.escape(app_name))
            .replace("__APP_VERSION__", html.escape(version))
            .replace("/*__APP_CSS__*/", app_css)
            .replace("/*__APP_JS__*/", app_js)
        )
        plain = rendered.encode("utf-8")
        gz = gzip.compress(plain, compresslevel=9, mtime=0)
        digest = hashlib.sha256(plain).hexdigest()[:16]
        asset = ShellAsset(
            plain=plain,
            gzip=gz,
            etag_plain=f'"{digest}"',
            etag_gzip=f'"{digest}-gz"',
        )
        _DEV_CACHE[key] = (sig, asset)
        return asset


def render_shell_html(app_name: str, version: str) -> str:
    """Render the self-contained SPA HTML shell with inlined CSS and JS."""
    return get_shell_asset(app_name, version).plain.decode("utf-8")
