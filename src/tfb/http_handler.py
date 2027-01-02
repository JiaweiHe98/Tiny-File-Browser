"""HTTP/1.1 request handler composition, routing, and WebSocket upgrade."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .config import INTERNAL_PREFIX, __version__
from .fs import display_path_for, resolve_browse_path, resolve_entry_path
from .http_api_read import _HttpReadApiMixin
from .http_api_write import _HttpWriteApiMixin
from .http_base import _HttpBaseMixin
from .http_transfer import _HttpTransferMixin
from .http_upload import _HttpUploadMixin
from .watcher import _WATCH_MAX_ENTRIES
from .ws import WebSocketClient, read_ws_frame, ws_accept_key


class FileBrowserHandler(
    _HttpReadApiMixin,
    _HttpWriteApiMixin,
    _HttpTransferMixin,
    _HttpUploadMixin,
    _HttpBaseMixin,
    BaseHTTPRequestHandler,
):
    """HTTP/1.1 handler for Tiny File Browser v2.3.5."""

    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    server_version = f"TinyFileBrowser/{__version__}"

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
        if parsed.path == f"{INTERNAL_PREFIX}/api/entry-info":
            self.api_stat(query, head_only=head_only)
            return
        if parsed.path == f"{INTERNAL_PREFIX}/api/directory-summary":
            self.api_dir_stats(query, head_only=head_only)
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
        target = resolve_browse_path(self.root, parsed.path, follow_symlinks=self.cfg.follow_symlinks, encoded=True)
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
            target = resolve_browse_path(self.root, raw_dir, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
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
            target = resolve_browse_path(self.root, parsed.path, follow_symlinks=self.cfg.follow_symlinks, encoded=True)
            if target is None:
                self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
                return
            if not target.exists():
                self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
                return
            conflict = query.get("conflict", ["rename"])[0]
            self.upload_files(target, conflict=conflict)
            return

        entry = resolve_entry_path(self.root, parsed.path, follow_symlinks=self.cfg.follow_symlinks, encoded=True)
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
            exp_rev = (
                (form.get("expected_rev", [""])[0] or "").strip()
                or (query.get("expected_rev", [""])[0] or "").strip()
                or self.headers.get("If-Match", "").strip()
            )
            exp_kind = (
                (form.get("expected_kind", [""])[0] or "").strip()
                or (query.get("expected_kind", [""])[0] or "").strip()
            )
            self._perform_rename(entry, form.get("name", [""])[0], expected_rev=exp_rev, expected_kind=exp_kind)
            return
        if action == "delete":
            exp_rev = (
                (query.get("expected_rev", [""])[0] or "").strip()
                or self.headers.get("If-Match", "").strip()
            )
            exp_kind = (query.get("expected_kind", [""])[0] or "").strip()
            self._perform_delete([entry], expected_specs=[(exp_kind, exp_rev)])
            return

        self.send_json({"ok": False, "error": f"unknown action: {action}"}, HTTPStatus.BAD_REQUEST)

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
        client.send_json({
            "type": "hello",
            "version": __version__,
            "watch_backend": watcher.backend if watcher is not None else "none",
            "watch_entry_limit": _WATCH_MAX_ENTRIES,
        })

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
                        status = watcher.set_client_watch(client, str(msg.get("path", "/")))
                        if status is not None and (status.get("freshness") == "uncertain" or bool(msg.get("report_status"))):
                            client.send_json(status)
        except (OSError, ValueError):
            pass
        finally:
            if watcher is not None:
                watcher.remove_client(client)
            if hub is not None:
                hub.remove(client)
            client.close()
