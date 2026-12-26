"""HTTP/1.1 request handler with Range/HEAD/sendfile, CSRF/token guards, JSON API, and legacy routes."""

from __future__ import annotations

from email.utils import formatdate
import gzip
import hmac
import html
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from .archive import build_archive_basename, stream_tar_archive, stream_zip_archive
from .assets import get_shell_asset
from .config import APP_NAME, INTERNAL_PREFIX, ServerConfig, __version__
from .diff import compute_file_diff, slice_diff_gap
from .exif import extract_image_exif, extract_jpeg_thumbnail
from .fs import (
    breadcrumbs_for,
    compute_sha256,
    disk_usage_info,
    display_path_for,
    guess_mime,
    is_binary_bytes,
    list_directory,
    make_etag,
    parse_range_header,
    plan_copy_operations,
    plan_move_operations,
    resolve_browse_path,
    resolve_entry_path,
    safe_child,
    safe_upload_target,
    search_entries,
    unique_path,
    web_path_for,
)
from .multipart import (
    MultipartStreamReader,
    NullWriter,
    parse_content_disposition,
    parse_content_type_boundary,
)
from .ws import WebSocketClient, read_ws_frame, ws_accept_key


SANDBOXED_INLINE_EXTENSIONS = frozenset({".html", ".htm", ".xhtml", ".svg", ".xml"})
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


class FileBrowserHandler(BaseHTTPRequestHandler):
    """HTTP/1.1 handler for Tiny File Browser v2.2.1."""

    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    server_version = f"TinyFileBrowser/{__version__}"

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

    # ---- Top-level HTTP verbs ----

    def do_HEAD(self) -> None:
        self._touch()
        try:
            self._route_get(head_only=True)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:
            self.send_error_page(HTTPStatus.INTERNAL_SERVER_ERROR, "Server error", str(exc), head_only=True)

    def do_GET(self) -> None:
        self._touch()
        try:
            self._route_get(head_only=False)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:
            self.send_error_page(HTTPStatus.INTERNAL_SERVER_ERROR, "Server error", str(exc))

    def do_POST(self) -> None:
        self._touch()
        try:
            self._route_post()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    # ---- Routing ----

    def _route_get(self, head_only: bool) -> None:
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)
        is_api = parsed.path.startswith(f"{INTERNAL_PREFIX}/api/")

        auth_state = self._check_auth(parsed.path, query, is_api=is_api)
        if auth_state != "ok":
            return

        if parsed.path in (f"{INTERNAL_PREFIX}/ws", "/__ws"):
            if head_only:
                self.send_error_page(HTTPStatus.BAD_REQUEST, "Bad request", "HEAD not supported for WebSocket", head_only=True)
                return
            self.handle_websocket()
            return

        if parsed.path == f"{INTERNAL_PREFIX}/api/info":
            self.api_info(head_only=head_only)
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/list":
            self.api_list(query, head_only=head_only)
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/search":
            self.api_search(query, head_only=head_only)
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/checksum":
            self.api_checksum(query, head_only=head_only)
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/text":
            self.api_text(query, head_only=head_only)
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/exif":
            self.api_exif(query, head_only=head_only)
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/thumb":
            self.api_thumb(query, head_only=head_only)
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/diff":
            self.api_diff(query, head_only=head_only)
            return

        if parsed.path.startswith(f"{INTERNAL_PREFIX}/download"):
            rel = parsed.path[len(f"{INTERNAL_PREFIX}/download"):] or "/"
            self._serve_file_path(rel, disposition="attachment", head_only=head_only)
            return

        if parsed.path.startswith(f"{INTERNAL_PREFIX}/raw"):
            rel = parsed.path[len(f"{INTERNAL_PREFIX}/raw"):] or "/"
            self._serve_file_path(rel, disposition="inline", head_only=head_only)
            return

        if parsed.path.startswith(f"{INTERNAL_PREFIX}/archive"):
            rel = parsed.path[len(f"{INTERNAL_PREFIX}/archive"):] or "/"
            self.handle_archive_get(rel, query, head_only=head_only)
            return

        # Direct filesystem path routing (preserves direct download links & folder SPA URLs)
        target = resolve_browse_path(self.root, parsed.path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_error_page(HTTPStatus.FORBIDDEN, "Forbidden", "That path is outside the browse root.", head_only=head_only)
            return
        if not target.exists():
            self.send_error_page(HTTPStatus.NOT_FOUND, "Not found", "That file or folder does not exist.", head_only=head_only)
            return

        action = query.get("action", ["browse"])[0]
        if action == "download":
            self.send_file_response(target, disposition="attachment", head_only=head_only)
            return
        if action == "raw":
            self.send_file_response(target, disposition="inline", head_only=head_only)
            return
        if action != "browse":
            self.send_error_page(HTTPStatus.BAD_REQUEST, "Bad request", f"Unknown action: {action}", head_only=head_only)
            return

        if target.is_file():
            self.send_file_response(target, disposition="attachment", head_only=head_only)
            return
        if not target.is_dir():
            self.send_error_page(HTTPStatus.BAD_REQUEST, "Unsupported", "This path is not a regular file or folder.", head_only=head_only)
            return

        self.send_shell_response(head_only=head_only)

    def _route_post(self) -> None:
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)
        is_api = parsed.path.startswith(f"{INTERNAL_PREFIX}/")

        if self._check_auth(parsed.path, query, is_api=True) != "ok":
            return
        if not self._check_csrf():
            return

        # Archive POST is read-only safe!
        if parsed.path == f"{INTERNAL_PREFIX}/api/archive":
            self.api_archive_post()
            return

        if not self._check_writable():
            return

        if parsed.path == f"{INTERNAL_PREFIX}/api/upload":
            raw_dir = query.get("path", ["/"])[0]
            conflict = query.get("conflict", ["rename"])[0]
            target = resolve_browse_path(self.root, raw_dir, follow_symlinks=self.cfg.follow_symlinks)
            if target is None:
                self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
                return
            if not target.exists():
                self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
                return
            self.upload_files(target, conflict=conflict)
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/mkdir":
            self.api_mkdir()
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/rename":
            self.api_rename()
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/move":
            self.api_move()
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/copy":
            self.api_copy()
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/delete":
            self.api_delete()
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/save":
            self.api_save_text()
            return

        if is_api:
            self.send_json({"ok": False, "error": f"unknown endpoint: {parsed.path}"}, HTTPStatus.NOT_FOUND)
            return

        # Legacy v1 POST /<path>?action=upload|rename|delete
        action = query.get("action", [""])[0]
        if action == "upload":
            target = resolve_browse_path(self.root, parsed.path, follow_symlinks=self.cfg.follow_symlinks)
            if target is None:
                self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
                return
            if not target.exists():
                self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
                return
            conflict = query.get("conflict", ["rename"])[0]
            self.upload_files(target, conflict=conflict)
            return

        entry = resolve_entry_path(self.root, parsed.path, follow_symlinks=self.cfg.follow_symlinks)
        if entry is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not entry.exists() and not entry.is_symlink():
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
            return

        if action == "rename":
            form = self.read_urlencoded_form()
            if form is None:
                return
            self._perform_rename(entry, form.get("name", [""])[0])
            return
        if action == "delete":
            self._perform_delete([entry])
            return

        self.send_json({"ok": False, "error": f"unknown action: {action}"}, HTTPStatus.BAD_REQUEST)

    # ---- JSON API endpoints ----

    def _build_info_payload(self, disk: dict[str, object] | None = None) -> dict[str, object]:
        return {
            "ok": True,
            "app_name": APP_NAME,
            "version": __version__,
            "hostname": socket.gethostname(),
            "root_name": self.root.name or "/",
            "read_only": self.cfg.read_only,
            "follow_symlinks": self.cfg.follow_symlinks,
            "max_preview_bytes": self.cfg.max_preview_bytes,
            "max_edit_bytes": self.cfg.max_edit_bytes,
            "disk": disk if disk is not None else disk_usage_info(self.root),
        }

    def api_info(self, head_only: bool = False) -> None:
        self.send_json(self._build_info_payload(), head_only=head_only)

    def api_list(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", ["/"])[0]
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if not target.exists():
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND, head_only=head_only)
            return
        if not target.is_dir():
            self.send_json({"ok": False, "error": "path is not a directory"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
            return
        try:
            entries = list_directory(self.root, target, follow_symlinks=self.cfg.follow_symlinks)
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return

        parent = target.parent if target != self.root else None
        disk = disk_usage_info(self.root)
        payload: dict[str, object] = {
            "ok": True,
            "path": display_path_for(self.root, target),
            "href": web_path_for(self.root, target),
            "parent": display_path_for(self.root, parent) if parent is not None else None,
            "parent_href": web_path_for(self.root, parent) if parent is not None else None,
            "breadcrumbs": breadcrumbs_for(self.root, target),
            "entries": entries,
            "disk": disk,
        }
        include_info = query.get("include_info", ["0"])[0].lower() in ("1", "true", "yes")
        if include_info:
            payload["info"] = self._build_info_payload(disk=disk)
        self.send_json(payload, head_only=head_only)

    def api_search(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", ["/"])[0]
        needle = query.get("q", [""])[0]
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if not target.exists() or not target.is_dir():
            self.send_json({"ok": False, "error": "search path must be an existing directory"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
            return
        results, truncated = search_entries(
            self.root,
            target,
            needle,
            follow_symlinks=self.cfg.follow_symlinks,
        )
        self.send_json(
            {
                "ok": True,
                "query": needle,
                "path": display_path_for(self.root, target),
                "entries": results,
                "truncated": truncated,
            },
            head_only=head_only,
        )

    def api_checksum(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", [""])[0]
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if not target.exists() or not target.is_file():
            self.send_json({"ok": False, "error": "checksum requires an existing regular file"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
            return
        self._begin_transfer()
        try:
            digest = compute_sha256(target, chunk_size=self.cfg.chunk_size)
            size = target.stat().st_size
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        finally:
            self._end_transfer()
        self.send_json(
            {
                "ok": True,
                "path": display_path_for(self.root, target),
                "algorithm": "sha256",
                "digest": digest,
                "size": size,
            },
            head_only=head_only,
        )

    def api_text(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", [""])[0]
        tail_mode = query.get("tail", ["0"])[0] in ("1", "true", "yes")
        snippet_mode = query.get("snippet", ["0"])[0].lower() in ("1", "true", "yes")
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if not target.exists() or not target.is_file():
            self.send_json({"ok": False, "error": "file not found"}, HTTPStatus.NOT_FOUND, head_only=head_only)
            return

        limit = 1024 if snippet_mode else self.cfg.max_preview_bytes
        try:
            st = target.stat()
            total_size = st.st_size
            truncated = total_size > limit
            with target.open("rb") as f:
                if truncated and tail_mode and not snippet_mode:
                    f.seek(max(0, total_size - limit))
                    raw = f.read(limit)
                else:
                    raw = f.read(limit)
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return

        check_raw = raw
        if truncated and tail_mode and not snippet_mode:
            lead = 0
            while lead < 3 and lead < len(check_raw) and 0x80 <= check_raw[lead] < 0xC0:
                lead += 1
            if lead:
                check_raw = check_raw[lead:]
        is_binary = is_binary_bytes(check_raw)
        content = "" if is_binary else raw.decode("utf-8", errors="replace")
        if snippet_mode and not is_binary:
            lines = content.splitlines()
            if len(lines) > 10:
                lines = lines[:10]
                truncated = True
            content = "\n".join(lines)
        self.send_json(
            {
                "ok": True,
                "path": display_path_for(self.root, target),
                "name": target.name,
                "size": total_size,
                "truncated": truncated,
                "tail": False if snippet_mode else tail_mode,
                "snippet": snippet_mode,
                "binary": is_binary,
                "editable": (not snippet_mode) and (not is_binary) and (not self.cfg.read_only) and total_size <= self.cfg.max_edit_bytes,
                "content": content,
                "etag": make_etag(st),
            },
            head_only=head_only,
        )

    def api_exif(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", [""])[0]
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if not target.exists() or not target.is_file():
            self.send_json({"ok": False, "error": "file not found"}, HTTPStatus.NOT_FOUND, head_only=head_only)
            return
        meta = extract_image_exif(target)
        payload: dict[str, object] = {
            "ok": True,
            "path": display_path_for(self.root, target),
        }
        payload.update(meta)
        self.send_json(payload, head_only=head_only)

    def api_thumb(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", [""])[0]
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if not target.exists():
            self.send_json({"ok": False, "error": "file not found"}, HTTPStatus.NOT_FOUND, head_only=head_only)
            return
        if not target.is_file():
            self.send_json({"ok": False, "error": "thumbnail requires a regular file"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
            return
        try:
            st = target.stat()
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}-th"'
        if _etag_matches(self.headers.get("If-None-Match", ""), etag):
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "private, max-age=60")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        thumb = extract_jpeg_thumbnail(target)
        if thumb is None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Cache-Control", "private, max-age=60")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(thumb)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "private, max-age=60")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.end_headers()
        if not head_only:
            self.wfile.write(thumb)

    def api_diff(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_a = query.get("a", [""])[0]
        raw_b = query.get("b", [""])[0]
        if not raw_a or not raw_b:
            self.send_json({"ok": False, "error": "both 'a' and 'b' paths are required"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
            return
        path_a = resolve_browse_path(self.root, raw_a, follow_symlinks=self.cfg.follow_symlinks)
        path_b = resolve_browse_path(self.root, raw_b, follow_symlinks=self.cfg.follow_symlinks)
        if path_a is None or path_b is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if not path_a.exists() or not path_b.exists():
            self.send_json({"ok": False, "error": "one or both files do not exist"}, HTTPStatus.NOT_FOUND, head_only=head_only)
            return
        if not path_a.is_file() or not path_b.is_file():
            self.send_json({"ok": False, "error": "diff requires two regular files"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
            return

        tail_mode = query.get("tail", ["0"])[0].lower() in ("1", "true", "yes")
        slice_a_raw = query.get("slice_a", [""])[0].strip()
        slice_b_raw = query.get("slice_b", [""])[0].strip()
        if slice_a_raw and slice_b_raw:
            try:
                sa1, sa2 = (int(x) for x in slice_a_raw.split(":", 1))
                sb1, sb2 = (int(x) for x in slice_b_raw.split(":", 1))
            except ValueError:
                self.send_json({"ok": False, "error": "invalid slice parameters"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
                return
            try:
                res, err = slice_diff_gap(path_a, path_b, (sa1, sa2), (sb1, sb2), tail=tail_mode)
            except OSError as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
                return
            if err is not None or res is None:
                self.send_json({"ok": False, "error": err or "invalid slice"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
                return
            self.send_json(res, head_only=head_only)
            return

        try:
            ctx = int(query.get("context", ["3"])[0])
        except ValueError:
            ctx = 3
        ctx = -1 if ctx < 0 else min(ctx, 50)
        ignore_ws = query.get("ignore_ws", ["0"])[0].lower() in ("1", "true", "yes")

        self._begin_transfer()
        try:
            result = compute_file_diff(
                self.root,
                path_a,
                path_b,
                context=ctx,
                ignore_ws=ignore_ws,
                tail=tail_mode,
            )
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        finally:
            self._end_transfer()
        self.send_json(result, head_only=head_only)

    def api_save_text(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        raw_path = str(payload.get("path", ""))
        content = payload.get("content")
        if not isinstance(content, str):
            self.send_json({"ok": False, "error": "content must be a string"}, HTTPStatus.BAD_REQUEST)
            return
        encoded = content.encode("utf-8")
        if len(encoded) > self.cfg.max_edit_bytes:
            self.send_json({"ok": False, "error": "file exceeds inline edit size limit"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return

        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not target.exists() or not target.is_file():
            self.send_json({"ok": False, "error": "target must be an existing regular file"}, HTTPStatus.NOT_FOUND)
            return

        tmp_path = target.parent / f".tfb-tmp-{secrets.token_hex(8)}"
        try:
            with tmp_path.open("wb") as out:
                out.write(encoded)
            os.replace(tmp_path, target)
        except OSError as exc:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return

        self.send_json({"ok": True, "path": display_path_for(self.root, target), "size": len(encoded)})
        self.broadcast_change("save", target.parent)

    def api_mkdir(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        raw_parent = str(payload.get("path", "/"))
        raw_name = str(payload.get("name", ""))
        parent = resolve_browse_path(self.root, raw_parent, follow_symlinks=self.cfg.follow_symlinks)
        if parent is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not parent.exists() or not parent.is_dir():
            self.send_json({"ok": False, "error": "parent folder does not exist"}, HTTPStatus.NOT_FOUND)
            return
        destination = safe_child(parent, raw_name)
        if destination is None:
            self.send_json({"ok": False, "error": "folder name must be a plain name without slashes"}, HTTPStatus.BAD_REQUEST)
            return
        if destination.exists() or destination.is_symlink():
            self.send_json({"ok": False, "error": "a file or folder with that name already exists"}, HTTPStatus.CONFLICT)
            return
        try:
            destination.mkdir(parents=False, exist_ok=False)
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        self.send_json({"ok": True, "path": display_path_for(self.root, destination), "href": web_path_for(self.root, destination)})
        self.broadcast_change("mkdir", parent)

    def api_rename(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        raw_path = str(payload.get("path", ""))
        new_name = str(payload.get("new_name", payload.get("name", "")))
        entry = resolve_entry_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if entry is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not entry.exists() and not entry.is_symlink():
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
            return
        self._perform_rename(entry, new_name)

    def _perform_rename(self, entry: Path, new_name: str) -> None:
        if entry == self.root:
            self.send_json({"ok": False, "error": "cannot rename the browse root"}, HTTPStatus.BAD_REQUEST)
            return
        destination = safe_child(entry.parent, new_name)
        if destination is None:
            self.send_json({"ok": False, "error": "new name must be a plain file or folder name"}, HTTPStatus.BAD_REQUEST)
            return
        if destination.exists() or destination.is_symlink():
            self.send_json({"ok": False, "error": "a file or folder with that name already exists"}, HTTPStatus.CONFLICT)
            return
        try:
            entry.rename(destination)
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        self.send_json({"ok": True, "path": web_path_for(self.root, destination), "display_path": display_path_for(self.root, destination)})
        self.broadcast_change("rename", entry.parent)

    def api_move(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        sources_raw = payload.get("sources")
        dest_raw = str(payload.get("destination", ""))
        if not isinstance(sources_raw, list) or not sources_raw:
            self.send_json({"ok": False, "error": "sources must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        dest_dir = resolve_browse_path(self.root, dest_raw, follow_symlinks=self.cfg.follow_symlinks)
        if dest_dir is None:
            self.send_json({"ok": False, "error": "destination is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not dest_dir.exists() or not dest_dir.is_dir():
            self.send_json({"ok": False, "error": "destination must be an existing directory"}, HTTPStatus.BAD_REQUEST)
            return

        operations, err = plan_move_operations(
            self.root,
            dest_dir,
            sources_raw,
            follow_symlinks=self.cfg.follow_symlinks,
        )
        if err is not None:
            code, message = err
            self.send_json({"ok": False, "error": message}, HTTPStatus(code))
            return

        moved: list[str] = []
        touched_parents: set[Path] = set()
        error_exc: OSError | None = None
        try:
            for entry, target in operations:
                src_parent = entry.parent
                shutil.move(str(entry), str(target))
                touched_parents.add(src_parent)
                touched_parents.add(dest_dir)
                moved.append(display_path_for(self.root, target))
        except OSError as exc:
            error_exc = exc
        finally:
            if error_exc is not None:
                self.send_json({"ok": False, "error": str(error_exc)}, HTTPStatus.FORBIDDEN)
            else:
                self.send_json({"ok": True, "moved": moved, "count": len(moved)})
            if moved:
                for parent in touched_parents:
                    self.broadcast_change("move", parent)

    def api_copy(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        sources_raw = payload.get("sources")
        dest_raw = str(payload.get("destination", ""))
        if not isinstance(sources_raw, list) or not sources_raw:
            self.send_json({"ok": False, "error": "sources must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        dest_dir = resolve_browse_path(self.root, dest_raw, follow_symlinks=self.cfg.follow_symlinks)
        if dest_dir is None:
            self.send_json({"ok": False, "error": "destination is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not dest_dir.exists() or not dest_dir.is_dir():
            self.send_json({"ok": False, "error": "destination must be an existing directory"}, HTTPStatus.BAD_REQUEST)
            return

        entries, err = plan_copy_operations(
            self.root,
            dest_dir,
            sources_raw,
            follow_symlinks=self.cfg.follow_symlinks,
        )
        if err is not None:
            code, message = err
            self.send_json({"ok": False, "error": message}, HTTPStatus(code))
            return

        copied: list[str] = []
        error_exc: OSError | None = None
        try:
            for entry in entries:
                target = unique_path(dest_dir / entry.name)
                if entry.is_symlink():
                    os.symlink(os.readlink(entry), target)
                elif entry.is_dir():
                    shutil.copytree(entry, target, symlinks=True)
                else:
                    shutil.copy2(entry, target)
                copied.append(display_path_for(self.root, target))
        except OSError as exc:
            error_exc = exc
        finally:
            if error_exc is not None:
                self.send_json({"ok": False, "error": str(error_exc)}, HTTPStatus.FORBIDDEN)
            else:
                self.send_json({"ok": True, "copied": copied, "count": len(copied)})
            if copied:
                self.broadcast_change("copy", dest_dir)

    def api_delete(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        paths_raw = payload.get("paths")
        if not isinstance(paths_raw, list) or not paths_raw:
            self.send_json({"ok": False, "error": "paths must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        entries: list[Path] = []
        for raw in paths_raw:
            entry = resolve_entry_path(self.root, str(raw), follow_symlinks=self.cfg.follow_symlinks)
            if entry is None:
                self.send_json({"ok": False, "error": f"path is outside the browse root: {raw}"}, HTTPStatus.FORBIDDEN)
                return
            if not entry.exists() and not entry.is_symlink():
                self.send_json({"ok": False, "error": f"path does not exist: {raw}"}, HTTPStatus.NOT_FOUND)
                return
            entries.append(entry)
        self._perform_delete(entries)

    def _perform_delete(self, entries: list[Path]) -> None:
        touched_parents: set[Path] = set()
        deleted = 0
        for entry in entries:
            if entry == self.root:
                self.send_json({"ok": False, "error": "cannot delete the browse root"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                parent = entry.parent
                if entry.is_symlink():
                    entry.unlink()
                elif entry.is_dir():
                    shutil.rmtree(entry)
                elif entry.is_file():
                    entry.unlink()
                else:
                    self.send_json({"ok": False, "error": "can only delete files, symlinks, or folders"}, HTTPStatus.BAD_REQUEST)
                    return
                touched_parents.add(parent)
                deleted += 1
            except OSError as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
                return
        self.send_json({"ok": True, "deleted": deleted})
        for parent in touched_parents:
            self.broadcast_change("delete", parent)

    # ---- Downloads (HTTP/1.1, HEAD, Range/206, ETag, sendfile) ----

    def _serve_file_path(self, raw_path: str, disposition: str, head_only: bool) -> None:
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_error_page(HTTPStatus.FORBIDDEN, "Forbidden", "That path is outside the browse root.", head_only=head_only)
            return
        if not target.exists():
            self.send_error_page(HTTPStatus.NOT_FOUND, "Not found", "That file does not exist.", head_only=head_only)
            return
        self.send_file_response(target, disposition=disposition, head_only=head_only)

    def send_file_response(self, target: Path, disposition: str = "attachment", head_only: bool = False) -> None:
        """Stream a regular file with Range/206, ETag, Last-Modified, CSP sandbox, and sendfile."""
        if not target.is_file():
            self.send_error_page(HTTPStatus.BAD_REQUEST, "Cannot download", "Only regular files can be downloaded.", head_only=head_only)
            return

        # Open and fstat BEFORE sending any response headers so errors are clean.
        try:
            file_obj = target.open("rb")
            st = os.fstat(file_obj.fileno())
        except OSError as exc:
            self.send_error_page(HTTPStatus.FORBIDDEN, "Cannot read file", str(exc), head_only=head_only)
            return

        file_size = st.st_size
        etag = make_etag(st)
        last_modified = formatdate(st.st_mtime, usegmt=True)
        content_type = guess_mime(target)
        range_header = self.headers.get("Range", "")
        if_range = self.headers.get("If-Range", "").strip()
        if_none_match = self.headers.get("If-None-Match", "").strip()

        # Conditional GET (304) when no Range requested.
        if not range_header and if_none_match and if_none_match == etag:
            file_obj.close()
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Last-Modified", last_modified)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        # If-Range guard: ignore Range if ETag no longer matches.
        if range_header and if_range and if_range.startswith('"') and if_range != etag:
            range_header = ""

        parsed_range = parse_range_header(range_header, file_size)
        if parsed_range == "unsatisfiable":
            file_obj.close()
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", f"bytes */{file_size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if isinstance(parsed_range, tuple):
            start, end = parsed_range
            send_len = end - start + 1
            status = HTTPStatus.PARTIAL_CONTENT
        else:
            start = 0
            end = max(0, file_size - 1)
            send_len = file_size
            status = HTTPStatus.OK

        filename_encoded = quote(target.name)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(send_len))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", etag)
        self.send_header("Last-Modified", last_modified)
        self.send_header("X-Content-Type-Options", "nosniff")
        if disposition == "inline":
            self.send_header("Content-Disposition", f"inline; filename*=UTF-8''{filename_encoded}")
            if target.suffix.lower() in SANDBOXED_INLINE_EXTENSIONS:
                self.send_header("Content-Security-Policy", "sandbox")
            else:
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'",
                )
        else:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{filename_encoded}")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()

        if head_only or send_len == 0:
            file_obj.close()
            return

        self._begin_transfer()
        try:
            self._stream_open_file(file_obj, start, send_len)
        except (BrokenPipeError, ConnectionResetError, OSError):
            # Headers were already sent; cleanly terminate connection instead of emitting corrupt HTML.
            self.close_connection = True
        finally:
            file_obj.close()
            self._end_transfer()

    def _stream_open_file(self, file_obj: object, start: int, length: int) -> None:
        """Stream length bytes from file_obj starting at start, preferring os.sendfile on POSIX."""
        self.wfile.flush()
        can_sendfile = hasattr(os, "sendfile") and hasattr(self.connection, "fileno")
        if can_sendfile:
            try:
                out_fd = self.connection.fileno()
                in_fd = file_obj.fileno()  # type: ignore[attr-defined]
                offset = start
                remaining = length
                while remaining > 0:
                    sent = os.sendfile(out_fd, in_fd, offset, min(remaining, 1024 * 1024 * 4))
                    if sent == 0:
                        break
                    offset += sent
                    remaining -= sent
                return
            except OSError:
                # Fall back to standard read/write loop (e.g. non-socket test streams or unsupported FS).
                pass

        file_obj.seek(start)  # type: ignore[attr-defined]
        remaining = length
        chunk_size = self.cfg.chunk_size
        while remaining > 0:
            chunk = file_obj.read(min(chunk_size, remaining))  # type: ignore[attr-defined]
            if not chunk:
                break
            self.wfile.write(chunk)
            remaining -= len(chunk)
        self.wfile.flush()

    # ---- Streaming Archive Downloads (ZIP / TAR) ----

    def handle_archive_get(self, raw_path: str, query: dict[str, list[str]], head_only: bool = False) -> None:
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_error_page(HTTPStatus.FORBIDDEN, "Forbidden", "That path is outside the browse root.", head_only=head_only)
            return
        if not target.exists():
            self.send_error_page(HTTPStatus.NOT_FOUND, "Not found", "That file or folder does not exist.", head_only=head_only)
            return
        fmt = query.get("format", ["zip"])[0].lower()
        compress = query.get("compress", ["0"])[0] in ("1", "true", "yes")
        archive_name = build_archive_basename(self.root, [target])
        self._send_archive([target], archive_name, fmt=fmt, compress=compress, head_only=head_only)

    def api_archive_post(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        paths_raw = payload.get("paths")
        if not isinstance(paths_raw, list) or not paths_raw:
            self.send_json({"ok": False, "error": "paths must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        fmt = str(payload.get("format", "zip")).lower()
        compress = bool(payload.get("compress", False))
        targets: list[Path] = []
        for raw in paths_raw:
            resolved = resolve_browse_path(self.root, str(raw), follow_symlinks=self.cfg.follow_symlinks)
            if resolved is None:
                self.send_json({"ok": False, "error": f"path is outside the browse root: {raw}"}, HTTPStatus.FORBIDDEN)
                return
            if not resolved.exists():
                self.send_json({"ok": False, "error": f"path does not exist: {raw}"}, HTTPStatus.NOT_FOUND)
                return
            targets.append(resolved)
        archive_name = build_archive_basename(self.root, targets)
        self._send_archive(targets, archive_name, fmt=fmt, compress=compress, head_only=False)

    def _send_archive(
        self,
        targets: list[Path],
        base_name: str,
        fmt: str = "zip",
        compress: bool = False,
        head_only: bool = False,
    ) -> None:
        if fmt not in ("zip", "tar"):
            self.send_json({"ok": False, "error": f"unsupported archive format: {fmt}"}, HTTPStatus.BAD_REQUEST)
            return
        if fmt == "zip":
            ext = ".zip"
            mime = "application/zip"
        else:
            ext = ".tar.gz" if compress else ".tar"
            mime = "application/gzip" if compress else "application/x-tar"

        ascii_raw = "".join(
            ch if (32 <= ord(ch) < 127 and ch not in '"\\;') else "_"
            for ch in base_name
        )
        ascii_fallback = ascii_raw.strip(" ._") or "archive"
        filename_encoded = quote(f"{base_name}{ext}")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header(
            "Content-Disposition",
            f'attachment; filename="{ascii_fallback}{ext}"; filename*=UTF-8\'\'{filename_encoded}',
        )
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if head_only:
            return

        self._begin_transfer()
        try:
            if fmt == "zip":
                stream_zip_archive(
                    self.wfile,
                    self.root,
                    targets,
                    follow_symlinks=self.cfg.follow_symlinks,
                    compress=compress,
                    chunk_size=self.cfg.chunk_size,
                )
            else:
                stream_tar_archive(
                    self.wfile,
                    self.root,
                    targets,
                    follow_symlinks=self.cfg.follow_symlinks,
                    compress=compress,
                    chunk_size=self.cfg.chunk_size,
                )
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
        finally:
            self._end_transfer()

    # ---- Atomic Streaming Uploads (Raw Single-File & Multipart) ----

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

    def _commit_atomic_upload(self, tmp_path: Path, destination: Path, conflict: str) -> Path | None:
        """Move temp upload file into final destination respecting conflict policy."""
        if conflict == "skip":
            if destination.exists() or destination.is_symlink():
                tmp_path.unlink(missing_ok=True)
                return None
            os.replace(tmp_path, destination)
            return destination
        if conflict == "overwrite":
            if destination.is_dir() and not destination.is_symlink():
                tmp_path.unlink(missing_ok=True)
                raise OSError(f"cannot overwrite directory '{destination.name}' with a file")
            os.replace(tmp_path, destination)
            return destination
        # Default: 'rename'
        final_dest = unique_path(destination)
        os.replace(tmp_path, final_dest)
        return final_dest

    def upload_files(self, target: Path, conflict: str = "rename") -> None:
        """Receive raw octet-stream or multipart uploads with atomic temp-file commits."""
        if not target.is_dir():
            self.send_json({"ok": False, "error": "uploads must target a folder"}, HTTPStatus.BAD_REQUEST)
            return
        if conflict not in ("rename", "overwrite", "skip"):
            conflict = "rename"

        content_type = self.headers.get("Content-Type", "")
        raw_filename_header = self.headers.get("X-TFB-Filename")
        if raw_filename_header is not None and "multipart/form-data" not in content_type.lower():
            self._upload_raw_single_file(target, unquote(raw_filename_header), conflict)
            return

        boundary = parse_content_type_boundary(content_type)
        if not boundary:
            self.send_json({"ok": False, "error": "expected multipart/form-data with boundary"}, HTTPStatus.BAD_REQUEST)
            return

        length = self._parse_content_length()
        if length is None:
            return
        if length == 0:
            self.send_json({"ok": False, "error": "empty upload"}, HTTPStatus.BAD_REQUEST)
            return

        reader = MultipartStreamReader(self.rfile, length, boundary, chunk_size=self.cfg.chunk_size)
        saved: list[str] = []
        skipped: list[str] = []
        created_dirs: list[str] = []

        self._begin_transfer()
        try:
            if not reader.consume_first_boundary():
                self.send_json({"ok": False, "error": "malformed multipart upload"}, HTTPStatus.BAD_REQUEST)
                return

            done = False
            while not done:
                header_bytes = reader.read_until(b"\r\n\r\n", 1024 * 128)
                headers: dict[str, str] = {}
                for line in header_bytes.decode("utf-8", "replace").split("\r\n"):
                    key, _, value = line.partition(":")
                    if key and value:
                        headers[key.lower().strip()] = value.strip()
                params = parse_content_disposition(headers.get("content-disposition", ""))
                field_name = params.get("name", "")
                filename = params.get("filename")

                if not filename:
                    if field_name == "empty_dirs":
                        buf = bytearray()

                        class _BytesCollector:
                            def write(self, data: bytes | bytearray | memoryview) -> int:
                                if len(buf) < 1024 * 1024:
                                    buf.extend(data)
                                return len(data)

                        done = reader.stream_part_to(_BytesCollector())
                        try:
                            dir_list = json.loads(buf.decode("utf-8", "replace"))
                            if isinstance(dir_list, list):
                                for rel_dir in dir_list:
                                    dir_target = safe_upload_target(
                                        self.root, target, str(rel_dir), follow_symlinks=self.cfg.follow_symlinks
                                    )
                                    if dir_target is not None:
                                        dir_target.mkdir(parents=True, exist_ok=True)
                                        created_dirs.append(display_path_for(self.root, dir_target))
                        except (ValueError, OSError):
                            pass
                    else:
                        done = reader.stream_part_to(NullWriter())
                    continue

                destination = safe_upload_target(self.root, target, filename, follow_symlinks=self.cfg.follow_symlinks)
                if destination is None:
                    done = reader.stream_part_to(NullWriter())
                    continue

                if conflict == "skip" and (destination.exists() or destination.is_symlink()):
                    done = reader.stream_part_to(NullWriter())
                    skipped.append(display_path_for(self.root, destination))
                    continue

                destination.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = destination.parent / f".tfb-tmp-{secrets.token_hex(8)}"
                try:
                    with tmp_path.open("wb") as output:
                        done = reader.stream_part_to(output)
                    final_dest = self._commit_atomic_upload(tmp_path, destination, conflict)
                    if final_dest is not None:
                        saved.append(display_path_for(self.root, final_dest))
                    else:
                        skipped.append(display_path_for(self.root, destination))
                except BaseException:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise
        except ValueError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        finally:
            self._end_transfer()

        self.send_json({
            "ok": True,
            "saved": saved,
            "skipped": skipped,
            "created_dirs": created_dirs,
            "count": len(saved),
        })
        if saved or created_dirs:
            self.broadcast_change("upload", target)

    def _upload_raw_single_file(self, target: Path, raw_filename: str, conflict: str) -> None:
        """Fast atomic raw-body single-file upload (no multipart framing overhead)."""
        length = self._parse_content_length()
        if length is None:
            return
        destination = safe_upload_target(self.root, target, raw_filename, follow_symlinks=self.cfg.follow_symlinks)
        if destination is None:
            self.send_json({"ok": False, "error": "invalid upload filename"}, HTTPStatus.BAD_REQUEST)
            return

        if conflict == "skip" and (destination.exists() or destination.is_symlink()):
            # Drain body cleanly so HTTP/1.1 keep-alive stays synchronized.
            remaining = length
            while remaining > 0:
                chunk = self.rfile.read(min(self.cfg.chunk_size, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            self.send_json({"ok": True, "saved": [], "skipped": [display_path_for(self.root, destination)], "count": 0})
            return

        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = destination.parent / f".tfb-tmp-{secrets.token_hex(8)}"
        self._begin_transfer()
        try:
            remaining = length
            with tmp_path.open("wb") as output:
                while remaining > 0:
                    chunk = self.rfile.read(min(self.cfg.chunk_size, remaining))
                    if not chunk:
                        raise ValueError("unexpected EOF during upload")
                    output.write(chunk)
                    remaining -= len(chunk)
            final_dest = self._commit_atomic_upload(tmp_path, destination, conflict)
        except ValueError as exc:
            tmp_path.unlink(missing_ok=True)
            self.close_connection = True
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except (BrokenPipeError, ConnectionResetError):
            tmp_path.unlink(missing_ok=True)
            self.close_connection = True
            return
        except OSError as exc:
            tmp_path.unlink(missing_ok=True)
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        finally:
            self._end_transfer()

        saved = [display_path_for(self.root, final_dest)] if final_dest is not None else []
        skipped = [] if final_dest is not None else [display_path_for(self.root, destination)]
        self.send_json({"ok": True, "saved": saved, "skipped": skipped, "count": len(saved)})
        if saved:
            self.broadcast_change("upload", target)

    # ---- WebSocket ----

    def broadcast_change(self, action: str, path: Path) -> None:
        watcher = getattr(self.server, "fs_watcher", None)
        if watcher is not None:
            watcher.mark_internal_change(path)
        hub = getattr(self.server, "ws_hub", None)
        if hub is not None:
            hub.broadcast({
                "type": "changed",
                "action": action,
                "path": display_path_for(self.root, path),
                "client_id": self.headers.get("X-TFB-Client", ""),
            })

    def handle_websocket(self) -> None:
        key = self.headers.get("Sec-WebSocket-Key")
        if not key:
            self.send_error_page(HTTPStatus.BAD_REQUEST, "Bad request", "Missing Sec-WebSocket-Key header")
            return
        accept = ws_accept_key(key.strip())
        self.send_response(HTTPStatus.SWITCHING_PROTOCOLS)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True

        hub = getattr(self.server, "ws_hub", None)
        watcher = getattr(self.server, "fs_watcher", None)
        client = WebSocketClient(self.request)
        if hub is not None:
            hub.add(client)
        client.send_json({"type": "hello", "version": __version__})

        try:
            while not client.closed:
                frame = read_ws_frame(self.request, max_payload_size=self.cfg.max_ws_frame_bytes)
                if frame is None:
                    break
                opcode = frame["opcode"]
                if opcode == 8:
                    client.send_frame(b"", opcode=8)
                    break
                if opcode == 9:
                    client.send_frame(bytes(frame["payload"]), opcode=10)  # type: ignore[arg-type]
                elif opcode == 1 and watcher is not None:
                    try:
                        msg = json.loads(bytes(frame["payload"]).decode("utf-8"))  # type: ignore[arg-type]
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if isinstance(msg, dict) and msg.get("type") == "watch":
                        watcher.set_client_watch(client, str(msg.get("path", "/")))
        except (OSError, ValueError):
            pass
        finally:
            if watcher is not None:
                watcher.remove_client(client)
            if hub is not None:
                hub.remove(client)
            client.close()

    # ---- Request body & response helpers ----

    def read_urlencoded_form(self) -> dict[str, list[str]] | None:
        length = self._parse_content_length()
        if length is None:
            return None
        if length > self.cfg.max_json_body_bytes:
            self.send_json({"ok": False, "error": "request body too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return None
        data = self.rfile.read(length).decode("utf-8", "replace")
        return parse_qs(data)

    def read_json_body(self) -> dict[str, object] | None:
        length = self._parse_content_length()
        if length is None:
            return None
        if length > self.cfg.max_json_body_bytes:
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
