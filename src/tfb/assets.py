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
_DEV_CACHE: dict[tuple[str, str], tuple[tuple[tuple[int, int], ...], ShellAsset]] = {}


def _load_static_assets() -> tuple[str, str, str]:
    """Load unminified HTML template, CSS, and JS from src/tfb/static during development."""
    index_html = (_STATIC_DIR / "index.html").read_text(encoding="utf-8")
    app_css = (_STATIC_DIR / "app.css").read_text(encoding="utf-8")
    app_js = (_STATIC_DIR / "app.js").read_text(encoding="utf-8")
    return index_html, app_css, app_js


def _static_signature() -> tuple[tuple[int, int], ...]:
    """Return (mtime_ns, size) signature for static assets to invalidate dev cache on edits."""
    sig: list[tuple[int, int]] = []
    for name in ("index.html", "app.css", "app.js"):
        st = (_STATIC_DIR / name).stat()
        sig.append((st.st_mtime_ns, st.st_size))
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
