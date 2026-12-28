"""Shared HTTP/1.1 transport helpers, auth/CSRF/writable guards, and response writers."""

from __future__ import annotations

import gzip
import hmac
import html
from http import HTTPStatus
from http.cookies import SimpleCookie
import json
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlencode, urlsplit

from .assets import get_shell_asset
from .config import APP_NAME, INTERNAL_PREFIX, ServerConfig, __version__


JSON_GZIP_MIN_BYTES = 1024


def _client_accepts_gzip(header: str) -> bool:
    """Return True if Accept-Encoding allows gzip per RFC 9110 quality rules."""
    if not header:
        return False
    explicit_gzip: float | None = None
    wildcard_q: float | None = None
    for part in header.split(","):
        item = part.strip().lower()
        if not item:
            continue
        pieces = [p.strip() for p in item.split(";")]
        token = pieces[0]
        q_val = 1.0
        valid = True
        for param in pieces[1:]:
            if param.startswith("q="):
                try:
                    q_val = float(param[2:].strip())
                except ValueError:
                    valid = False
                    break
        if not valid:
            continue
        if token in ("gzip", "x-gzip"):
            if explicit_gzip is None or q_val > explicit_gzip:
                explicit_gzip = q_val
        elif token == "*":
            wildcard_q = q_val
    if explicit_gzip is not None:
        return explicit_gzip > 0.0
    if wildcard_q is not None:
        return wildcard_q > 0.0
    return False


def _etag_matches(if_none_match: str, etag: str) -> bool:
    """Match If-None-Match (exact, weak W/, comma-separated list, or *) against etag."""
    raw = if_none_match.strip()
    if not raw:
        return False
    if raw == "*":
        return True

    def _norm(tag: str) -> str:
        t = tag.strip()
        if t.startswith("W/") or t.startswith("w/"):
            t = t[2:].strip()
        return t

    target = _norm(etag)
    return any(_norm(candidate) == target for candidate in raw.split(",") if candidate.strip())


class _HttpBaseMixin:
    """Core properties, activity tracking, auth/CSRF/writable guards, and body/response helpers."""

    @property
    def cfg(self) -> ServerConfig:
        return self.server.config  # type: ignore[attr-defined]

    @property
    def root(self) -> Path:
        return self.cfg.root

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stderr.write("%s - - [%s] %s\n" % (
            self.address_string(),
            self.log_date_time_string(),
            fmt % args,
        ))

    def _touch(self) -> None:
        if hasattr(self.server, "touch_activity"):
            self.server.touch_activity()  # type: ignore[attr-defined]

    def _begin_transfer(self) -> None:
        if hasattr(self.server, "begin_transfer"):
            self.server.begin_transfer()  # type: ignore[attr-defined]

    def _end_transfer(self) -> None:
        if hasattr(self.server, "end_transfer"):
            self.server.end_transfer()  # type: ignore[attr-defined]

    # ---- Auth & CSRF guards ----

    def _extract_cookie_token(self) -> str:
        raw = self.headers.get("Cookie", "")
        if not raw:
            return ""
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return ""
        morsel = jar.get("tfb_token")
        return morsel.value if morsel else ""

    def _check_auth(self, parsed_path: str, query: dict[str, list[str]], is_api: bool) -> str:
        """Verify optional --token auth.

        Returns:
            'ok' if authorized,
            'redirected' if ?token=... was valid and redirected to clean URL with cookie,
            'denied' if 401 response was already sent.
        """
        expected = self.cfg.token
        if not expected:
            return "ok"

        query_token = query.get("token", [""])[0]
        if query_token and hmac.compare_digest(query_token, expected):
            # Redirect GET browser visits to strip token from URL bar while setting cookie.
            if self.command == "GET" and not is_api and parsed_path not in (f"{INTERNAL_PREFIX}/ws", "/__ws"):
                remaining = {k: v for k, v in query.items() if k != "token"}
                clean_qs = urlencode(remaining, doseq=True)
                location = parsed_path + (f"?{clean_qs}" if clean_qs else "")
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Set-Cookie", f"tfb_token={expected}; HttpOnly; SameSite=Lax; Path=/")
                self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return "redirected"
            return "ok"

        auth_header = self.headers.get("Authorization", "")
        bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        header_token = self.headers.get("X-TFB-Token", "").strip()
        cookie_token = self._extract_cookie_token()

        for candidate in (bearer, header_token, cookie_token):
            if candidate and hmac.compare_digest(candidate, expected):
                return "ok"

        if is_api or self.command == "POST":
            self.send_json({"ok": False, "error": "unauthorized: valid token required"}, HTTPStatus.UNAUTHORIZED)
        else:
            self.send_error_page(
                HTTPStatus.UNAUTHORIZED,
                "Unauthorized",
                "This server requires an access token. Open the tokenized URL printed in the server terminal.",
            )
        return "denied"

    def _check_csrf(self) -> bool:
        """Block cross-site browser POSTs while allowing same-origin browser calls and CLI tools."""
        sec_fetch_site = self.headers.get("Sec-Fetch-Site", "").strip().lower()
        if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
            self.send_json({"ok": False, "error": "cross-site request blocked"}, HTTPStatus.FORBIDDEN)
            return False

        origin = self.headers.get("Origin", "").strip()
        if origin:
            if origin.lower() == "null":
                self.send_json({"ok": False, "error": "cross-origin request blocked"}, HTTPStatus.FORBIDDEN)
                return False
            origin_host = urlsplit(origin).netloc.lower()
            host_header = self.headers.get("Host", "").strip().lower()
            if not host_header or origin_host != host_header:
                self.send_json({"ok": False, "error": "cross-origin request blocked"}, HTTPStatus.FORBIDDEN)
                return False
        return True

    def _check_writable(self) -> bool:
        if self.cfg.read_only:
            self.send_json({"ok": False, "error": "server is running in read-only mode"}, HTTPStatus.FORBIDDEN)
            return False
        return True

    # ---- Request body & response helpers ----

    def _parse_content_length(self) -> int | None:
        raw = self.headers.get("Content-Length")
        if raw is None:
            self.send_json({"ok": False, "error": "Content-Length header is required"}, HTTPStatus.LENGTH_REQUIRED)
            return None
        try:
            length = int(raw.strip())
        except ValueError:
            self.send_json({"ok": False, "error": "invalid Content-Length header"}, HTTPStatus.BAD_REQUEST)
            return None
        if length < 0:
            self.send_json({"ok": False, "error": "invalid Content-Length header"}, HTTPStatus.BAD_REQUEST)
            return None
        return length

    def read_urlencoded_form(self) -> dict[str, list[str]] | None:
        length = self._parse_content_length()
        if length is None:
            return None
        if length > self.cfg.max_json_body_bytes:
            self.send_json({"ok": False, "error": "request body too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return None
        data = self.rfile.read(length).decode("utf-8", "replace")
        return parse_qs(data)

    def read_json_body(self, max_bytes: int | None = None) -> dict[str, object] | None:
        length = self._parse_content_length()
        if length is None:
            return None
        limit = self.cfg.max_json_body_bytes if max_bytes is None else max_bytes
        if length > limit:
            self.send_json({"ok": False, "error": "request body too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except ValueError:
            self.send_json({"ok": False, "error": "invalid JSON body"}, HTTPStatus.BAD_REQUEST)
            return None
        if not isinstance(parsed, dict):
            self.send_json({"ok": False, "error": "JSON body must be an object"}, HTTPStatus.BAD_REQUEST)
            return None
        return parsed

    def send_json(
        self,
        data: dict[str, object],
        status: HTTPStatus = HTTPStatus.OK,
        head_only: bool = False,
    ) -> None:
        if int(status) >= 400 and self.command == "POST":
            self.close_connection = True
        encoded = json.dumps(data).encode("utf-8")
        body = encoded
        eligible = len(encoded) >= JSON_GZIP_MIN_BYTES
        use_gzip = False
        if eligible and _client_accepts_gzip(self.headers.get("Accept-Encoding", "")):
            compressed = gzip.compress(encoded, compresslevel=6, mtime=0)
            if len(compressed) < len(encoded):
                body = compressed
                use_gzip = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if eligible:
            self.send_header("Vary", "Accept-Encoding")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def send_shell_response(self, head_only: bool = False) -> None:
        """Serve the SPA shell with pre-gzipped bytes, distinct ETags, and 304 revalidation."""
        asset = get_shell_asset(APP_NAME, __version__)
        use_gzip = _client_accepts_gzip(self.headers.get("Accept-Encoding", ""))
        body = asset.gzip if use_gzip else asset.plain
        etag = asset.etag_gzip if use_gzip else asset.etag_plain

        if _etag_matches(self.headers.get("If-None-Match", ""), etag):
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, private")
        self.send_header("ETag", etag)
        self.send_header("Vary", "Accept-Encoding")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def send_html(self, body: str, status: HTTPStatus = HTTPStatus.OK, head_only: bool = False) -> None:
        if int(status) >= 400 and self.command == "POST":
            self.close_connection = True
        encoded = body.encode("utf-8", "replace")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if not head_only:
            self.wfile.write(encoded)

    def send_error_page(
        self,
        status: HTTPStatus,
        title: str,
        message: str,
        head_only: bool = False,
    ) -> None:
        body = (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)} - {html.escape(APP_NAME)}</title>"
            "<style>body{font:15px/1.5 system-ui,sans-serif;margin:48px auto;max-width:560px;padding:0 20px;"
            "color:#17212b;background:#f4f6f8}@media(prefers-color-scheme:dark){body{color:#edf2f7;background:#101418}}"
            "a{color:#1267a8}@media(prefers-color-scheme:dark){a{color:#6fb7f1}}</style>"
            f"</head><body><h1>{html.escape(title)}</h1><p>{html.escape(message)}</p>"
            "<p><a href='/'>Back to root</a></p></body></html>"
        )
        self.send_html(body, status=status, head_only=head_only)
