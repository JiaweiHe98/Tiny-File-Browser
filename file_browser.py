#!/usr/bin/env python3
"""
Tiny standard-library file browser.

Run:
    python3 file_browser.py --root . --port 8000

Then open:
    http://127.0.0.1:8000/

Bind to a specific interface/IP:
    python3 file_browser.py --root . --bind 192.168.1.25 --port 8000

Listen on every IPv4 interface:
    python3 file_browser.py --root . --bind 0.0.0.0 --port 8000

Over SSH:
    ssh -L 8000:127.0.0.1:8000 user@server
    python3 file_browser.py --root /path/to/browse --port 8000
"""

from __future__ import annotations

import argparse
import base64
import datetime as _dt
import hashlib
import html
import json
import mimetypes
from pathlib import Path
import posixpath
import shutil
import socketserver
import struct
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, quote, unquote, urlsplit


APP_NAME = "Tiny File Browser"
__version__ = "1.0.0"


def human_size(size: int) -> str:
    """Return a compact human-readable file size."""
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def safe_join(root: Path, raw_path: str) -> Path | None:
    """Resolve a URL path under root, rejecting symlink/path escapes."""
    decoded = unquote(raw_path or "/")
    if not decoded.startswith("/"):
        decoded = "/" + decoded
    normalized = posixpath.normpath(decoded)
    if normalized == "/":
        candidate = root
    else:
        candidate = root.joinpath(*normalized.lstrip("/").split("/"))

    try:
        resolved = candidate.resolve()
        resolved.relative_to(root)
        return resolved
    except (OSError, ValueError):
        return None


def safe_child(parent: Path, raw_name: str) -> Path | None:
    """Resolve a rename target that must be a single plain child name."""
    name = raw_name.strip()
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    try:
        candidate = parent.joinpath(name).resolve()
        candidate.relative_to(parent.resolve())
        return candidate
    except (OSError, ValueError):
        return None


def safe_upload_target(root: Path, directory: Path, raw_name: str) -> Path | None:
    """Resolve an uploaded filename, allowing nested folders but no escapes."""
    name = raw_name.replace("\\", "/").strip("/")
    parts = [part for part in name.split("/") if part and part not in (".", "..")]
    if not parts:
        return None
    try:
        candidate = directory.joinpath(*parts).resolve()
        candidate.relative_to(root)
        return candidate
    except (OSError, ValueError):
        return None


def unique_path(path: Path) -> Path:
    """Return path, or add ' (n)' before the suffix until it is unused."""
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    for index in range(1, 10000):
        candidate = path.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"cannot choose a unique name for {path.name}")


def web_path_for(root: Path, path: Path) -> str:
    """Return a URL-encoded path relative to the browse root."""
    try:
        relative = path.resolve().relative_to(root)
    except (OSError, ValueError):
        return "/"
    if str(relative) == ".":
        return "/"
    return "/" + quote(relative.as_posix())


def display_path_for(root: Path, path: Path) -> str:
    """Return a readable, non-URL-encoded path for user-facing messages."""
    try:
        relative = path.resolve().relative_to(root)
    except (OSError, ValueError):
        return "/"
    if str(relative) == ".":
        return "/"
    return "/" + relative.as_posix()


def breadcrumb_html(root: Path, path: Path) -> str:
    """Build clickable breadcrumb HTML for a path under root."""
    try:
        relative = path.resolve().relative_to(root)
    except (OSError, ValueError):
        return '<a href="/">/</a>'
    parts = [] if str(relative) == "." else list(relative.parts)
    crumbs = ['<a href="/">/</a>']
    current_parts = []
    for part in parts:
        current_parts.append(part)
        href = "/" + quote(posixpath.join(*current_parts))
        separator = "" if len(current_parts) == 1 else '<span class="crumb-separator">/</span>'
        crumbs.append(f'{separator}<a href="{html.escape(href, quote=True)}">{html.escape(part)}</a>')
    return "".join(crumbs)


def format_time(timestamp: float) -> str:
    """Format a filesystem timestamp for table display."""
    dt = _dt.datetime.fromtimestamp(timestamp)
    return dt.strftime("%Y-%m-%d %H:%M")


class MultipartStreamReader:
    """Small streaming multipart reader for large standard-library uploads.

    The standard library can parse multipart data, but the common convenient
    path reads the full request into memory first. This reader keeps only a
    rolling buffer large enough to find boundaries while writing file bytes
    directly to disk.
    """

    def __init__(self, stream: object, length: int, boundary: str) -> None:
        self.stream = stream
        self.remaining = length
        self.boundary = boundary.encode("utf-8")
        self.buffer = bytearray()

    def fill(self) -> bool:
        """Read the next chunk from the request stream into the buffer."""
        if self.remaining <= 0:
            return False
        chunk = self.stream.read(min(1024 * 128, self.remaining))
        if not chunk:
            self.remaining = 0
            return False
        self.remaining -= len(chunk)
        self.buffer.extend(chunk)
        return True

    def read_until(self, delimiter: bytes, limit: int | None = None) -> bytes:
        """Read buffered bytes up to delimiter, enforcing an optional cap."""
        while True:
            index = self.buffer.find(delimiter)
            if index >= 0:
                data = bytes(self.buffer[:index])
                del self.buffer[:index + len(delimiter)]
                return data
            if limit is not None and len(self.buffer) > limit:
                raise ValueError("multipart section is too large")
            if not self.fill():
                raise ValueError("malformed multipart upload")

    def consume_first_boundary(self) -> bool:
        """Consume the opening multipart boundary."""
        line = self.read_until(b"\r\n", 4096)
        return line == b"--" + self.boundary

    def stream_part_to(self, output: object) -> bool:
        """Stream one multipart part to output; return True at final boundary."""
        delimiter = b"\r\n--" + self.boundary
        keep = len(delimiter) - 1
        while True:
            index = self.buffer.find(delimiter)
            if index >= 0:
                output.write(self.buffer[:index])
                del self.buffer[:index + len(delimiter)]
                return self.consume_boundary_suffix()
            if len(self.buffer) > keep:
                # Keep the boundary-sized suffix in memory so a delimiter split
                # across network chunks can still be detected.
                writable = len(self.buffer) - keep
                output.write(self.buffer[:writable])
                del self.buffer[:writable]
            if not self.fill():
                raise ValueError("multipart boundary not found")

    def consume_boundary_suffix(self) -> bool:
        """Consume CRLF or '--' after a boundary; True means final boundary."""
        while len(self.buffer) < 2 and self.fill():
            pass
        if self.buffer.startswith(b"--"):
            del self.buffer[:2]
            if self.buffer.startswith(b"\r\n"):
                del self.buffer[:2]
            return True
        if self.buffer.startswith(b"\r\n"):
            del self.buffer[:2]
            return False
        raise ValueError("malformed multipart boundary")


class NullWriter:
    """Discard streamed bytes for multipart parts we do not need."""

    def write(self, data: bytes) -> int:
        return len(data)


def parse_content_disposition(value: str) -> dict[str, str]:
    """Parse a simple Content-Disposition header into lowercase parameters."""
    params = {}
    for piece in value.split(";"):
        piece = piece.strip()
        if "=" not in piece:
            continue
        key, raw = piece.split("=", 1)
        raw = raw.strip()
        if raw.startswith('"') and raw.endswith('"'):
            raw = raw[1:-1].replace('\\"', '"')
        params[key.lower()] = raw
    return params


class FileBrowserHandler(BaseHTTPRequestHandler):
    """HTTP handler for browsing, downloading, mutating, uploading, and sync."""

    root: Path = Path.cwd()

    def log_message(self, fmt: str, *args: object) -> None:
        """Keep BaseHTTPRequestHandler-style logs on stderr."""
        sys.stderr.write("%s - - [%s] %s\n" % (
            self.address_string(),
            self.log_date_time_string(),
            fmt % args,
        ))

    def do_GET(self) -> None:
        """Route all GET requests without letting one failure kill the server."""
        try:
            self.route_get()
        except BrokenPipeError:
            return
        except Exception as exc:  # Keep the server alive on unexpected errors.
            self.send_error_page(HTTPStatus.INTERNAL_SERVER_ERROR, "Server error", str(exc))

    def do_POST(self) -> None:
        """Route all POST requests and return JSON on unexpected failures."""
        try:
            self.route_post()
        except BrokenPipeError:
            return
        except Exception as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def route_get(self) -> None:
        """Dispatch browse/download requests and the WebSocket endpoint."""
        parsed = urlsplit(self.path)
        if parsed.path == "/__ws":
            self.handle_websocket()
            return

        query = parse_qs(parsed.query)
        target = safe_join(self.root, parsed.path)

        if target is None:
            self.send_error_page(HTTPStatus.FORBIDDEN, "Forbidden", "That path is outside the browse root.")
            return
        if not target.exists():
            self.send_error_page(HTTPStatus.NOT_FOUND, "Not found", "That file or folder does not exist.")
            return

        action = query.get("action", ["browse"])[0]
        actions = {
            "browse": self.render_directory,
            "download": self.send_download,
        }
        handler = actions.get(action)
        if handler is None:
            self.send_error_page(HTTPStatus.BAD_REQUEST, "Bad request", f"Unknown action: {action}")
            return
        handler(target)

    def route_post(self) -> None:
        """Dispatch mutating actions: rename, delete, and upload."""
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)
        target = safe_join(self.root, parsed.path)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not target.exists():
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
            return

        action = query.get("action", [""])[0]
        actions = {
            "rename": self.rename_path,
            "delete": self.delete_path,
            "upload": self.upload_files,
        }
        handler = actions.get(action)
        if handler is None:
            self.send_json({"ok": False, "error": f"unknown action: {action}"}, HTTPStatus.BAD_REQUEST)
            return
        handler(target)

    def render_directory(self, target: Path) -> None:
        """Render the main file-browser page for a directory."""
        if target.is_file():
            self.send_download(target)
            return
        if not target.is_dir():
            self.send_error_page(HTTPStatus.BAD_REQUEST, "Unsupported", "This path is not a regular file or folder.")
            return

        try:
            entries = sorted(
                target.iterdir(),
                key=lambda item: (not item.is_dir(), item.name.lower()),
            )
        except OSError as exc:
            self.send_error_page(HTTPStatus.FORBIDDEN, "Cannot read folder", str(exc))
            return

        current_path = web_path_for(self.root, target)
        current_href = html.escape(current_path, quote=True)
        parent = target.parent if target != self.root else None
        parent_href = web_path_for(self.root, parent) if parent is not None else ""
        back_control = (
            f'<a class="back-button" href="{html.escape(parent_href, quote=True)}" aria-label="Back one folder">&larr;</a>'
            if parent is not None
            else '<button class="back-button" type="button" disabled aria-label="Already at root">&larr;</button>'
        )
        breadcrumbs = breadcrumb_html(self.root, target)
        rows = []

        for entry in entries:
            try:
                stat = entry.stat()
                is_dir = entry.is_dir()
            except OSError:
                continue

            href = web_path_for(self.root, entry)
            name = entry.name
            size = "" if is_dir else human_size(stat.st_size)
            modified = format_time(stat.st_mtime)
            rows.append(self.entry_row(name, href, size, modified, is_dir=is_dir))

        body = self.page(
            title=APP_NAME,
            content=f"""
                <header>
                    <div class="title-row">
                        <h1>{html.escape(APP_NAME)}</h1>
                        <div id="sync-status" class="sync-status offline" title="Sync offline">
                            <span class="sync-light"></span>
                            <span class="sync-label">Offline</span>
                        </div>
                    </div>
                    <div class="header-row">
                        {back_control}
                        <nav class="path" aria-label="Current folder">{breadcrumbs}</nav>
                    </div>
                </header>
                <main>
                    <section class="upload-panel" data-upload-url="{current_href}?action=upload">
                        <div id="drop-zone" class="drop-zone">
                            <strong>Drop files or folders here</strong>
                            <span>Release to upload into this folder.</span>
                        </div>
                        <div class="toolbar">
                            <div class="upload-button-group">
                                <button class="button upload-main-button" id="choose-files" type="button">Upload</button>
                                <details class="upload-more-menu">
                                    <summary aria-label="More upload options"><span class="down-arrow" aria-hidden="true"></span></summary>
                                    <div class="upload-more-popover">
                                        <button class="menu-item" id="choose-folder" type="button">Upload folder</button>
                                    </div>
                                </details>
                            </div>
                            <input id="file-input" type="file" multiple hidden>
                            <input id="folder-input" type="file" multiple webkitdirectory directory hidden>
                        </div>
                        <div id="upload-status" class="upload-status" hidden>
                            <div class="status-line">
                                <span id="upload-label">Preparing upload</span>
                                <span id="upload-speed"></span>
                                <button class="icon-button" id="close-upload-status" type="button" aria-label="Close upload status">x</button>
                            </div>
                            <progress id="upload-progress" value="0" max="100"></progress>
                            <ul id="upload-results" class="upload-results"></ul>
                        </div>
                    </section>
                    <div class="table-wrap">
                        <table class="file-table">
                            <colgroup>
                                <col class="col-name" style="width: 58%">
                                <col class="col-size" style="width: 14%">
                                <col class="col-modified" style="width: 28%">
                                <col class="col-actions" style="width: 112px">
                            </colgroup>
                            <thead>
                                <tr>
                                    <th class="resizable-header" data-min-width="260"><span>Name</span><button class="column-resizer" type="button" aria-label="Resize between Name and Size"></button></th>
                                    <th class="resizable-header" data-min-width="90"><span>Size</span><button class="column-resizer" type="button" aria-label="Resize between Size and Modified"></button></th>
                                    <th data-min-width="150"><span>Modified</span></th>
                                    <th class="actions-header" data-min-width="112"><span>Actions</span></th>
                                </tr>
                            </thead>
                            <tbody>
                                {''.join(rows) if rows else '<tr><td colspan="4" class="empty">This folder is empty.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </main>
            """,
        )
        self.send_html(body)

    def entry_row(
        self,
        name: str,
        href: str,
        size: str,
        modified: str,
        is_dir: bool = True,
    ) -> str:
        """Render one table row for a file or folder."""
        safe_name = html.escape(name)
        safe_href = html.escape(href, quote=True)
        icon = "folder" if is_dir else "file"
        clean_name = name.rstrip("/")
        action = ""
        if clean_name != "..":
            kind = "folder" if is_dir else "file"
            delete = f'<button class="menu-item danger" type="button" data-delete="{safe_href}" data-kind="{kind}" data-name="{html.escape(clean_name, quote=True)}">Delete</button>'
            download = "" if is_dir else f'<a class="menu-item" href="{safe_href}?action=download">Download</a>'
            rename = f'<button class="menu-item" type="button" data-rename="{safe_href}" data-name="{html.escape(clean_name, quote=True)}">Rename</button>'
            action = f"""
                <details class="action-menu">
                    <summary aria-label="Actions for {html.escape(clean_name, quote=True)}">...</summary>
                    <div class="menu-popover">{download}{rename}{delete}</div>
                </details>
            """
        return f"""
            <tr>
                <td><a class="name {icon}" href="{safe_href}"><span class="item-icon" aria-hidden="true"></span>{safe_name}</a></td>
                <td>{html.escape(size)}</td>
                <td>{html.escape(modified)}</td>
                <td class="actions-cell">{action}</td>
            </tr>
        """

    def send_download(self, target: Path) -> None:
        """Stream a regular file as an attachment download."""
        if not target.is_file():
            self.send_error_page(HTTPStatus.BAD_REQUEST, "Cannot download", "Only regular files can be downloaded.")
            return
        try:
            stat = target.stat()
            content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            filename = quote(target.name)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(stat.st_size))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{filename}")
            self.end_headers()
            with target.open("rb") as file_obj:
                while True:
                    chunk = file_obj.read(1024 * 128)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except OSError as exc:
            self.send_error_page(HTTPStatus.FORBIDDEN, "Cannot download", str(exc))

    def rename_path(self, target: Path) -> None:
        """Rename a file or directory inside its current parent folder."""
        form = self.read_urlencoded_form()
        new_name = form.get("name", [""])[0]
        destination = safe_child(target.parent, new_name)
        if destination is None:
            self.send_json({"ok": False, "error": "new name must be a plain file or folder name"}, HTTPStatus.BAD_REQUEST)
            return
        if target == self.root:
            self.send_json({"ok": False, "error": "cannot rename the browse root"}, HTTPStatus.BAD_REQUEST)
            return
        if destination.exists():
            self.send_json({"ok": False, "error": "a file or folder with that name already exists"}, HTTPStatus.CONFLICT)
            return
        try:
            target.rename(destination)
            self.send_json({"ok": True, "path": web_path_for(self.root, destination)})
            self.broadcast_change("rename", destination)
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)

    def delete_path(self, target: Path) -> None:
        """Delete a file or directory tree inside the browse root."""
        if target == self.root:
            self.send_json({"ok": False, "error": "cannot delete the browse root"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            old_parent = target.parent
            if target.is_dir():
                shutil.rmtree(target)
            elif target.is_file():
                target.unlink()
            else:
                self.send_json({"ok": False, "error": "can only delete files or folders"}, HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True})
            self.broadcast_change("delete", old_parent)
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)

    def upload_files(self, target: Path) -> None:
        """Receive multipart uploads and stream file parts into target."""
        if not target.is_dir():
            self.send_json({"ok": False, "error": "uploads must target a folder"}, HTTPStatus.BAD_REQUEST)
            return
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type or "boundary=" not in content_type:
            self.send_json({"ok": False, "error": "expected multipart/form-data"}, HTTPStatus.BAD_REQUEST)
            return
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            self.send_json({"ok": False, "error": "empty upload"}, HTTPStatus.BAD_REQUEST)
            return
        boundary = content_type.split("boundary=", 1)[1].strip().strip('"')
        reader = MultipartStreamReader(self.rfile, length, boundary)
        saved = []
        try:
            # Every accepted uploaded filename is resolved under root before
            # writing. Relative folder paths are allowed for folder uploads.
            if not reader.consume_first_boundary():
                self.send_json({"ok": False, "error": "malformed multipart upload"}, HTTPStatus.BAD_REQUEST)
                return

            done = False
            while not done:
                header_bytes = reader.read_until(b"\r\n\r\n", 1024 * 128)
                headers = {}
                for line in header_bytes.decode("utf-8", "replace").split("\r\n"):
                    key, _, value = line.partition(":")
                    if key and value:
                        headers[key.lower()] = value.strip()
                params = parse_content_disposition(headers.get("content-disposition", ""))
                filename = params.get("filename")
                if not filename:
                    done = reader.stream_part_to(NullWriter())
                    continue
                destination = safe_upload_target(self.root, target, filename)
                if destination is None:
                    done = reader.stream_part_to(NullWriter())
                    continue
                destination = unique_path(destination)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open("wb") as output:
                    done = reader.stream_part_to(output)
                saved.append(display_path_for(self.root, destination))
        except ValueError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        self.send_json({"ok": True, "saved": saved, "count": len(saved)})
        if saved:
            self.broadcast_change("upload", target)

    def broadcast_change(self, action: str, path: Path) -> None:
        """Notify connected browser tabs that the file listing changed."""
        server = self.server
        if hasattr(server, "broadcast"):
            server.broadcast({
                "type": "changed",
                "action": action,
                "path": display_path_for(self.root, path),
            })

    def handle_websocket(self) -> None:
        """Upgrade to WebSocket and keep the client registered for broadcasts."""
        key = self.headers.get("Sec-WebSocket-Key")
        if not key:
            self.send_error(HTTPStatus.BAD_REQUEST, "Missing WebSocket key")
            return
        accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        self.send_response(HTTPStatus.SWITCHING_PROTOCOLS)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True

        server = self.server
        if hasattr(server, "add_ws_client"):
            server.add_ws_client(self.request)
            server.send_ws_json(self.request, {"type": "hello"})
        try:
            while True:
                frame = self.read_ws_frame()
                if frame is None or frame["opcode"] == 8:
                    break
                # Browsers may ping. Reply with pong so the connection stays
                # healthy without implementing full bidirectional messaging.
                if frame["opcode"] == 9 and hasattr(server, "send_ws_frame"):
                    server.send_ws_frame(self.request, frame["payload"], opcode=10)
        except OSError:
            pass
        finally:
            if hasattr(server, "remove_ws_client"):
                server.remove_ws_client(self.request)

    def read_ws_frame(self) -> dict[str, object] | None:
        """Read one minimal WebSocket frame from the client."""
        header = self.request.recv(2)
        if len(header) < 2:
            return None
        first, second = header
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", self.recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self.recv_exact(8))[0]
        mask = self.recv_exact(4) if masked else b""
        payload = self.recv_exact(length) if length else b""
        if masked:
            payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        return {"opcode": opcode, "payload": payload}

    def recv_exact(self, size: int) -> bytes:
        """Read exactly size bytes from the raw socket."""
        chunks = []
        remaining = size
        while remaining:
            chunk = self.request.recv(remaining)
            if not chunk:
                raise OSError("socket closed")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def read_urlencoded_form(self) -> dict[str, list[str]]:
        """Read an application/x-www-form-urlencoded request body."""
        length = int(self.headers.get("Content-Length", "0") or "0")
        data = self.rfile.read(length).decode("utf-8", "replace")
        return parse_qs(data)

    def send_json(self, data: dict[str, object], status: HTTPStatus = HTTPStatus.OK) -> None:
        """Send a JSON response with a known content length."""
        encoded = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def send_error_page(self, status: HTTPStatus, title: str, message: str) -> None:
        """Send a small HTML error page that preserves the app styling."""
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        body = self.page(
            title=title,
            content=f"""
                <header>
                    <h1>{html.escape(title)}</h1>
                    <p class="path">{html.escape(message)}</p>
                </header>
                <main>
                    <p><a class="button" href="/">Back to root</a></p>
                </main>
            """,
        )
        self.wfile.write(body.encode("utf-8", "replace"))

    def send_html(self, body: str) -> None:
        """Send a rendered HTML document."""
        encoded = body.encode("utf-8", "replace")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def page(self, title: str, content: str) -> str:
        """Wrap page content with the app CSS and browser-side JavaScript."""
        return f"""<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{html.escape(title)}</title>
    <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cpath fill='%233974d8' d='M16 6h24l12 12v40H16z'/%3E%3Cpath fill='%23d9e6ff' d='M40 6v14h12z'/%3E%3Cpath fill='%23fff' d='M24 32h20v4H24zm0 10h20v4H24z' opacity='.9'/%3E%3C/svg%3E">
    <style>
        :root {{
            color-scheme: light dark;
            --bg: #f4f6f8;
            --text: #17212b;
            --muted: #667382;
            --line: #d9e0e7;
            --surface: #ffffff;
            --surface-soft: #f9fbfc;
            --accent: #1267a8;
            --accent-hover: #0d4f83;
            --accent-soft: #e9f3fb;
            --danger: #b23333;
            --danger-hover: #8f2525;
            --folder-icon: #d18a00;
            --folder-icon-tab: #f0b436;
            --file-icon: #3974d8;
            --file-icon-fold: #d9e6ff;
            --shadow: 0 12px 32px rgba(21, 31, 43, 0.10);
        }}
        @media (prefers-color-scheme: dark) {{
            :root {{
                --bg: #101418;
                --text: #edf2f7;
                --muted: #9ba8b6;
                --line: #2d3742;
                --surface: #171d23;
                --surface-soft: #1d252d;
                --accent: #6fb7f1;
                --accent-hover: #9cd0f7;
                --accent-soft: #162b3d;
                --danger: #ff8989;
                --danger-hover: #ffaaaa;
                --folder-icon: #f2b84b;
                --folder-icon-tab: #ffd982;
                --file-icon: #7da9ff;
                --file-icon-fold: #263d66;
                --shadow: 0 16px 40px rgba(0, 0, 0, 0.32);
            }}
        }}
        * {{ box-sizing: border-box; }}
        html {{
            height: 100%;
            overflow: hidden;
        }}
        body {{
            margin: 0;
            height: 100%;
            overflow: hidden;
            display: flex;
            flex-direction: column;
            background: var(--bg);
            color: var(--text);
            font: 15px/1.45 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        }}
        header {{
            flex: 0 0 auto;
            position: relative;
            padding: 12px clamp(16px, 4vw, 44px) 9px;
            border-bottom: 1px solid var(--line);
            background: var(--surface);
        }}
        h1 {{
            margin: 0;
            font-size: 20px;
            font-weight: 650;
            letter-spacing: 0;
            line-height: 1.2;
        }}
        .title-row {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 10px;
            margin: 0 0 5px;
        }}
        .header-row {{
            display: flex;
            align-items: center;
            gap: 6px;
        }}
        .back-button {{
            display: inline-flex;
            width: 30px;
            height: 28px;
            align-items: center;
            justify-content: center;
            border: 1px solid var(--line);
            border-radius: 8px;
            background: var(--surface-soft);
            color: var(--accent);
            font: inherit;
            font-weight: 700;
            text-decoration: none;
            cursor: pointer;
        }}
        .back-button:hover {{
            background: var(--accent-soft);
            text-decoration: none;
        }}
        .back-button:disabled {{
            color: var(--muted);
            opacity: 0.45;
            cursor: not-allowed;
        }}
        .path {{
            margin: 0;
            color: var(--muted);
            overflow-wrap: anywhere;
            font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
            font-size: 13px;
        }}
        .path a {{
            color: var(--accent);
        }}
        .crumb-separator {{
            color: var(--muted);
            margin: 0 2px;
        }}
        .sync-status {{
            flex: 0 0 auto;
            display: inline-flex;
            align-items: center;
            gap: 6px;
            color: var(--muted);
            font-size: 12px;
            padding: 4px 7px;
            border: 1px solid var(--line);
            border-radius: 999px;
            background: var(--surface-soft);
        }}
        .sync-light {{
            width: 9px;
            height: 9px;
            border-radius: 999px;
            background: #b72f2f;
            box-shadow: 0 0 0 3px rgba(183, 47, 47, 0.12);
        }}
        .sync-status.live .sync-light {{
            background: #238852;
            box-shadow: 0 0 0 3px rgba(35, 136, 82, 0.14);
        }}
        .sync-status.live .sync-label::before {{
            content: "Live";
        }}
        .sync-status.offline .sync-label::before {{
            content: "Offline";
        }}
        .sync-label {{
            font-size: 0;
        }}
        .sync-label::before {{
            font-size: 12px;
        }}
        main {{
            flex: 1 1 auto;
            min-height: 0;
            display: flex;
            flex-direction: column;
            padding: 8px clamp(16px, 4vw, 44px) 18px;
            overflow: visible;
        }}
        .upload-panel {{
            flex: 0 0 auto;
            margin-bottom: 10px;
            max-width: 960px;
        }}
        .drop-zone {{
            display: none;
            position: fixed;
            inset: 16px;
            z-index: 20;
            min-height: 104px;
            align-items: center;
            justify-content: center;
            flex-direction: column;
            gap: 4px;
            border: 2px dashed var(--line);
            background: var(--surface);
            color: var(--muted);
            text-align: center;
            padding: 18px;
            border-radius: 14px;
            box-shadow: var(--shadow);
        }}
        .drop-zone strong {{
            color: var(--text);
            font-size: 16px;
            font-weight: 650;
        }}
        .drop-zone.dragging {{
            display: flex;
            border-color: var(--accent);
            color: var(--accent);
        }}
        .toolbar {{
            display: flex;
            gap: 8px;
            flex-wrap: wrap;
            margin: 4px 0 0;
        }}
        .upload-button-group {{
            position: relative;
            display: inline-flex;
            align-items: stretch;
            width: 132px;
        }}
        .button.upload-main-button {{
            flex: 1 1 auto;
            border-radius: 8px 0 0 8px;
            border-right: 0;
            min-width: 0;
        }}
        .upload-more-menu {{
            position: static;
            display: inline-block;
            flex: 0 0 36px;
        }}
        .upload-more-menu summary {{
            display: inline-flex;
            width: 36px;
            height: 100%;
            min-height: 34px;
            align-items: center;
            justify-content: center;
            border: 1px solid var(--line);
            border-radius: 0 8px 8px 0;
            background: var(--surface);
            color: var(--accent);
            cursor: pointer;
            list-style: none;
            font-size: 12px;
            font-weight: 700;
            user-select: none;
            -webkit-user-select: none;
        }}
        .upload-more-menu summary::-webkit-details-marker {{
            display: none;
        }}
        .down-arrow {{
            width: 0;
            height: 0;
            border-left: 5px solid transparent;
            border-right: 5px solid transparent;
            border-top: 6px solid currentColor;
        }}
        .upload-more-menu[open] summary,
        .upload-more-menu summary:hover {{
            background: var(--accent-soft);
        }}
        .upload-button-group:has(.upload-more-menu[open]) .button.upload-main-button {{
            border-bottom-left-radius: 0;
        }}
        .upload-more-menu[open] summary {{
            border-bottom-right-radius: 0;
        }}
        .upload-more-popover {{
            position: absolute;
            left: 0;
            right: 0;
            top: calc(100% - 1px);
            z-index: 12;
            min-width: 100%;
            border: 1px solid var(--line);
            background: var(--surface);
            border-radius: 0 0 8px 8px;
            box-shadow: var(--shadow);
            padding: 4px;
        }}
        .upload-status {{
            max-width: 960px;
            margin-top: 12px;
            padding: 12px;
            border: 1px solid var(--line);
            border-radius: 10px;
            background: var(--surface);
            max-height: 150px;
            overflow: hidden;
        }}
        .status-line {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            margin-bottom: 6px;
            color: var(--muted);
            font-size: 13px;
        }}
        progress {{
            width: 100%;
            height: 12px;
        }}
        .table-wrap {{
            flex: 1 1 auto;
            min-height: 0;
            overflow-x: auto;
            overflow-y: auto;
            scroll-behavior: smooth;
            -webkit-overflow-scrolling: touch;
            border: 1px solid var(--line);
            border-radius: 10px;
            background: var(--surface);
            box-shadow: var(--shadow);
        }}
        .table-wrap::-webkit-scrollbar,
        .upload-results::-webkit-scrollbar {{
            width: 10px;
            height: 10px;
        }}
        .table-wrap::-webkit-scrollbar-track,
        .upload-results::-webkit-scrollbar-track {{
            background: transparent;
        }}
        .table-wrap::-webkit-scrollbar-thumb,
        .upload-results::-webkit-scrollbar-thumb {{
            background: var(--line);
            border: 3px solid transparent;
            border-radius: 999px;
            background-clip: content-box;
        }}
        .table-wrap::-webkit-scrollbar-thumb:hover,
        .upload-results::-webkit-scrollbar-thumb:hover {{
            background: var(--muted);
            border: 3px solid transparent;
            background-clip: content-box;
        }}
        .table-wrap::after {{
            content: "";
            display: block;
            height: 1px;
        }}
        table {{
            width: 100%;
            min-width: 720px;
            border-collapse: collapse;
            background: transparent;
            border: 0;
            table-layout: fixed;
        }}
        .col-name {{ min-width: 260px; }}
        .col-size {{ min-width: 90px; }}
        .col-modified {{ min-width: 150px; }}
        .col-actions {{
            width: 112px;
            min-width: 112px;
            max-width: 112px;
        }}
        th, td {{
            padding: 11px 12px;
            border-bottom: 1px solid var(--line);
            text-align: left;
            vertical-align: middle;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }}
        th {{
            position: sticky;
            top: 0;
            z-index: 5;
            background: var(--surface-soft);
            color: var(--muted);
            font-size: 12px;
            font-weight: 650;
            text-transform: uppercase;
            user-select: none;
        }}
        .resizable-header {{
            padding-right: 18px;
        }}
        .actions-header {{
            text-align: right;
        }}
        .actions-cell {{
            text-align: right;
        }}
        .column-resizer {{
            position: absolute;
            top: 0;
            right: 0;
            width: 12px;
            height: 100%;
            border: 0;
            border-left: 1px solid var(--line);
            border-right: 1px solid var(--line);
            background: transparent;
            cursor: col-resize;
        }}
        .column-resizer::before {{
            content: "";
            position: absolute;
            top: 8px;
            bottom: 8px;
            left: 5px;
            border-left: 2px solid var(--muted);
            opacity: 0.65;
        }}
        .column-resizer:hover,
        .column-resizer:focus {{
            background: var(--bg);
            border-left-color: var(--accent);
            border-right-color: var(--accent);
            outline: 0;
        }}
        .column-resizer:hover::before,
        .column-resizer:focus::before {{
            border-left-color: var(--accent);
            opacity: 1;
        }}
        body.resizing-columns {{
            cursor: col-resize;
            user-select: none;
        }}
        tbody tr:hover {{
            background: var(--surface-soft);
        }}
        a {{
            color: var(--accent);
            text-decoration: none;
        }}
        a:hover {{ color: var(--accent-hover); text-decoration: underline; }}
        .name {{
            display: inline-flex;
            align-items: center;
            gap: 8px;
            min-width: 0;
            max-width: 100%;
            white-space: normal;
            overflow-wrap: anywhere;
            font-weight: 560;
        }}
        .item-icon {{
            position: relative;
            display: inline-block;
            width: 18px;
            height: 14px;
            flex: 0 0 18px;
        }}
        .folder .item-icon {{
            border: 1px solid var(--folder-icon);
            border-radius: 2px;
            background: var(--folder-icon);
            box-shadow: inset 0 -5px 0 rgba(255, 255, 255, 0.28);
        }}
        .folder .item-icon::before {{
            content: "";
            position: absolute;
            left: 1px;
            top: -5px;
            width: 8px;
            height: 5px;
            border: 1px solid var(--folder-icon);
            border-bottom: 0;
            border-radius: 2px 2px 0 0;
            background: var(--folder-icon-tab);
        }}
        .file .item-icon {{
            border: 1px solid var(--file-icon);
            border-radius: 2px;
            background: var(--file-icon);
            box-shadow: inset 0 0 0 3px rgba(255, 255, 255, 0.28);
        }}
        .file .item-icon::after {{
            content: "";
            position: absolute;
            right: -1px;
            top: -1px;
            width: 6px;
            height: 6px;
            border-left: 1px solid var(--file-icon);
            border-bottom: 1px solid var(--file-icon);
            background: var(--file-icon-fold);
        }}
        .button {{
            display: inline-block;
            border: 1px solid var(--line);
            border-radius: 8px;
            padding: 6px 12px;
            background: var(--surface);
            color: var(--accent);
            font-size: 13px;
            font: inherit;
            cursor: pointer;
        }}
        .button:hover {{
            background: var(--accent-soft);
        }}
        .icon-button {{
            width: 28px;
            height: 28px;
            border: 1px solid var(--line);
            border-radius: 7px;
            background: transparent;
            color: var(--muted);
            cursor: pointer;
        }}
        .danger {{ color: var(--danger); }}
        .danger:hover {{ color: var(--danger-hover); }}
        .action-menu {{
            position: relative;
            display: inline-flex;
            justify-content: flex-end;
        }}
        .action-menu summary {{
            display: inline-flex;
            width: 32px;
            height: 28px;
            align-items: center;
            justify-content: center;
            border: 1px solid var(--line);
            border-radius: 8px;
            color: var(--muted);
            background: var(--surface);
            cursor: pointer;
            list-style: none;
            font-weight: 700;
            user-select: none;
            -webkit-user-select: none;
        }}
        .action-menu[open] summary,
        .action-menu summary:hover {{
            background: var(--accent-soft);
            color: var(--accent);
        }}
        .action-menu summary::-webkit-details-marker {{
            display: none;
        }}
        .menu-popover {{
            display: none;
            position: fixed;
            z-index: 30;
            min-width: 132px;
            border: 1px solid var(--line);
            background: var(--surface);
            border-radius: 8px;
            box-shadow: var(--shadow);
            padding: 4px;
            user-select: none;
            -webkit-user-select: none;
        }}
        .action-menu[open] .menu-popover {{
            display: block;
            visibility: hidden;
        }}
        .action-menu.menu-positioned[open] .menu-popover {{
            visibility: visible;
        }}
        .menu-item {{
            display: block;
            width: 100%;
            border: 0;
            border-radius: 6px;
            background: transparent;
            color: var(--accent);
            font: inherit;
            font-size: 13px;
            text-align: left;
            padding: 7px 9px;
            cursor: pointer;
            user-select: none;
            -webkit-user-select: none;
        }}
        .menu-item:hover {{
            background: var(--bg);
            text-decoration: none;
        }}
        .upload-results {{
            margin: 10px 0 0;
            padding: 0 8px 12px 20px;
            color: var(--muted);
            font-size: 13px;
            overflow-wrap: anywhere;
            max-height: 78px;
            overflow: auto;
            scroll-behavior: smooth;
            scrollbar-gutter: stable;
            -webkit-overflow-scrolling: touch;
        }}
        .empty {{
            color: var(--muted);
            text-align: center;
            padding: 28px 12px;
        }}
        @media (max-width: 640px) {{
            table {{
                min-width: 0;
                width: 100%;
            }}
            .col-name {{
                width: auto !important;
                min-width: 0;
            }}
            .col-size {{
                width: 76px !important;
                min-width: 76px;
            }}
            .col-modified {{
                display: none;
                width: 0 !important;
                min-width: 0;
                max-width: 0;
            }}
            .col-actions {{
                width: 72px !important;
                min-width: 72px;
                max-width: 72px;
            }}
            th:nth-child(3), td:nth-child(3) {{
                display: none;
            }}
            th, td {{
                padding: 10px 8px;
            }}
            .resizable-header {{
                padding-right: 8px;
            }}
            .column-resizer {{
                display: none;
            }}
            .name {{
                min-width: 0;
                max-width: 100%;
            }}
            .title-row {{
                align-items: flex-start;
            }}
        }}
    </style>
</head>
<body>
{content}
<script>
(function () {{
    const panel = document.querySelector(".upload-panel");
    if (!panel) return;

    const uploadUrl = panel.dataset.uploadUrl;
    const dropZone = document.getElementById("drop-zone");
    const fileInput = document.getElementById("file-input");
    const folderInput = document.getElementById("folder-input");
    const chooseFiles = document.getElementById("choose-files");
    const chooseFolder = document.getElementById("choose-folder");
    const statusBox = document.getElementById("upload-status");
    const statusLabel = document.getElementById("upload-label");
    const statusSpeed = document.getElementById("upload-speed");
    const closeUploadStatus = document.getElementById("close-upload-status");
    const progress = document.getElementById("upload-progress");
    const uploadResults = document.getElementById("upload-results");
    const syncStatus = document.getElementById("sync-status");
    let dragDepth = 0;
    let reconnectTimer = null;

    function hasDraggedFiles(event) {{
        return Array.from(event.dataTransfer && event.dataTransfer.types || []).includes("Files");
    }}

    function setSyncLive(isLive) {{
        if (!syncStatus) return;
        syncStatus.classList.toggle("live", isLive);
        syncStatus.classList.toggle("offline", !isLive);
        syncStatus.title = isLive ? "Sync live" : "Sync offline";
    }}

    async function refreshListing() {{
        const response = await fetch(window.location.href, {{ cache: "no-store" }});
        if (!response.ok) {{
            window.location.reload();
            return;
        }}
        const htmlText = await response.text();
        const doc = new DOMParser().parseFromString(htmlText, "text/html");
        const nextTable = doc.querySelector(".table-wrap");
        const currentTable = document.querySelector(".table-wrap");
        if (nextTable && currentTable) {{
            currentTable.replaceWith(nextTable);
            initResizableColumns();
            initActionMenus();
        }} else {{
            window.location.reload();
        }}
    }}

    function initResizableColumns() {{
        const table = document.querySelector(".file-table");
        if (!table || table.dataset.resizableReady === "1") return;
        table.dataset.resizableReady = "1";
        const columns = Array.from(table.querySelectorAll("col"));
        const headers = Array.from(table.querySelectorAll("th"));
        const minimums = headers.map((header) => Number(header.dataset.minWidth || 80));

        function freezeColumnWidths() {{
            const rects = headers.map((header) => header.getBoundingClientRect());
            for (let index = 0; index < columns.length; index += 1) {{
                columns[index].style.width = Math.max(minimums[index], Math.round(rects[index].width)) + "px";
            }}
            table.style.width = Math.max(table.getBoundingClientRect().width, minimums.reduce((a, b) => a + b, 0)) + "px";
        }}

        for (const handle of table.querySelectorAll(".column-resizer")) {{
            handle.addEventListener("mousedown", (event) => {{
                event.preventDefault();
                freezeColumnWidths();
                const header = handle.closest("th");
                const index = headers.indexOf(header);
                if (index < 0) return;
                const nextIndex = index + 1;
                if (nextIndex >= columns.length) return;
                const startX = event.clientX;
                const startWidth = parseFloat(columns[index].style.width);
                const nextStartWidth = parseFloat(columns[nextIndex].style.width);
                document.body.classList.add("resizing-columns");

                const move = (moveEvent) => {{
                    const delta = moveEvent.clientX - startX;
                    let newWidth = Math.max(minimums[index], startWidth + delta);
                    const maxWidth = startWidth + nextStartWidth - minimums[nextIndex];
                    newWidth = Math.min(newWidth, maxWidth);
                    columns[index].style.width = newWidth + "px";
                    columns[nextIndex].style.width = (startWidth + nextStartWidth - newWidth) + "px";
                }};
                const stop = () => {{
                    document.body.classList.remove("resizing-columns");
                    window.removeEventListener("mousemove", move);
                    window.removeEventListener("mouseup", stop);
                }};
                window.addEventListener("mousemove", move);
                window.addEventListener("mouseup", stop);
            }});
        }}
    }}

    function positionActionMenu(menu) {{
        const summary = menu.querySelector("summary");
        const popover = menu.querySelector(".menu-popover");
        if (!summary || !popover) return;
        const rect = summary.getBoundingClientRect();
        const width = Math.max(132, popover.offsetWidth || 132);
        let left = rect.right - width;
        left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
        let top = rect.bottom + 4;
        if (top + popover.offsetHeight > window.innerHeight - 8) {{
            top = Math.max(8, rect.top - popover.offsetHeight - 4);
        }}
        popover.style.left = left + "px";
        popover.style.top = top + "px";
        menu.classList.add("menu-positioned");
    }}

    function closeActionMenus() {{
        for (const openMenu of document.querySelectorAll(".action-menu[open]")) {{
            openMenu.classList.remove("menu-positioned");
            openMenu.removeAttribute("open");
        }}
    }}

    function initActionMenus() {{
        const wrap = document.querySelector(".table-wrap");
        if (wrap && wrap.dataset.actionScrollReady !== "1") {{
            wrap.dataset.actionScrollReady = "1";
            wrap.addEventListener("scroll", closeActionMenus);
        }}
        if (document.body.dataset.actionResizeReady !== "1") {{
            document.body.dataset.actionResizeReady = "1";
            window.addEventListener("resize", closeActionMenus);
        }}
        for (const menu of document.querySelectorAll(".action-menu")) {{
            if (menu.dataset.actionMenuReady === "1") continue;
            menu.dataset.actionMenuReady = "1";
            menu.addEventListener("toggle", () => {{
                if (menu.open) {{
                    menu.classList.remove("menu-positioned");
                    for (const openMenu of document.querySelectorAll(".action-menu[open]")) {{
                        if (openMenu !== menu) {{
                            openMenu.classList.remove("menu-positioned");
                            openMenu.removeAttribute("open");
                        }}
                    }}
                    positionActionMenu(menu);
                }} else {{
                    menu.classList.remove("menu-positioned");
                }}
            }});
        }}
    }}

    function connectSyncSocket() {{
        if (!("WebSocket" in window)) return;
        const scheme = window.location.protocol === "https:" ? "wss" : "ws";
        const socket = new WebSocket(scheme + "://" + window.location.host + "/__ws");
        socket.addEventListener("open", () => {{
            setSyncLive(true);
            if (reconnectTimer) {{
                clearTimeout(reconnectTimer);
                reconnectTimer = null;
            }}
        }});
        socket.addEventListener("message", async (event) => {{
            let data = {{}};
            try {{
                data = JSON.parse(event.data || "{{}}");
            }} catch (error) {{}}
            if (data.type === "changed") {{
                try {{
                    await refreshListing();
                }} catch (error) {{
                    window.location.reload();
                }}
            }}
        }});
        const scheduleReconnect = () => {{
            setSyncLive(false);
            if (!reconnectTimer) {{
                reconnectTimer = setTimeout(() => {{
                    reconnectTimer = null;
                    connectSyncSocket();
                }}, 1500);
            }}
        }};
        socket.addEventListener("close", scheduleReconnect);
        socket.addEventListener("error", scheduleReconnect);
    }}

    function humanSize(size) {{
        const units = ["B", "KB", "MB", "GB", "TB"];
        let value = size;
        for (const unit of units) {{
            if (value < 1024 || unit === units[units.length - 1]) {{
                return unit === "B" ? Math.round(value) + " " + unit : value.toFixed(1) + " " + unit;
            }}
            value /= 1024;
        }}
        return size + " B";
    }}

    function setUploadStatus(label, loaded, total, startedAt) {{
        statusBox.hidden = false;
        statusLabel.textContent = label;
        if (total > 0) {{
            progress.value = Math.round((loaded / total) * 100);
        }} else {{
            progress.removeAttribute("value");
        }}
        const seconds = Math.max((Date.now() - startedAt) / 1000, 0.001);
        statusSpeed.textContent = humanSize(loaded / seconds) + "/s";
    }}

    function showUploadResults(files, saved, total, startedAt) {{
        const seconds = Math.max((Date.now() - startedAt) / 1000, 0.001);
        const averageSpeed = humanSize(total / seconds) + "/s average";
        statusBox.hidden = false;
        statusLabel.textContent = "Uploaded " + saved.length + " item" + (saved.length === 1 ? "" : "s");
        statusSpeed.textContent = averageSpeed;
        progress.value = 100;
        uploadResults.innerHTML = "";
        const names = saved.length ? saved : files.map((file) => cleanRelativePath(file.relativePath || file.webkitRelativePath || file.name, file.name));
        for (const name of names) {{
            const item = document.createElement("li");
            item.textContent = name;
            uploadResults.appendChild(item);
        }}
    }}

    function cleanRelativePath(path, fallback) {{
        const raw = (path || fallback || "upload").replace(/\\\\/g, "/");
        const parts = raw.split("/").filter((part) => part && part !== "." && part !== "..");
        return parts.join("/") || fallback || "upload";
    }}

    function uploadFiles(files) {{
        if (!files.length) return;
        const form = new FormData();
        let total = 0;
        for (const file of files) {{
            const name = cleanRelativePath(file.relativePath || file.webkitRelativePath || file.name, file.name);
            form.append("files", file, name);
            total += file.size || 0;
        }}

        const xhr = new XMLHttpRequest();
        const startedAt = Date.now();
        progress.value = 0;
        statusSpeed.textContent = "";
        uploadResults.innerHTML = "";
        setUploadStatus("Uploading " + files.length + " item" + (files.length === 1 ? "" : "s"), 0, total, startedAt);

        xhr.upload.addEventListener("progress", (event) => {{
            if (event.lengthComputable) {{
                setUploadStatus("Uploading " + humanSize(event.loaded) + " of " + humanSize(event.total), event.loaded, event.total, startedAt);
            }} else {{
                setUploadStatus("Uploading", event.loaded || 0, total, startedAt);
            }}
        }});
        xhr.addEventListener("load", () => {{
            let data = {{}};
            try {{
                data = JSON.parse(xhr.responseText || "{{}}");
            }} catch (error) {{}}
            if (xhr.status >= 200 && xhr.status < 300 && data.ok) {{
                showUploadResults(files, data.saved || [], total, startedAt);
                refreshListing().catch(() => {{}});
            }} else {{
                statusLabel.textContent = data.error || "Upload failed";
            }}
        }});
        xhr.addEventListener("error", () => {{
            statusLabel.textContent = "Upload failed";
        }});
        xhr.open("POST", uploadUrl);
        xhr.send(form);
    }}

    function traverseEntry(entry, prefix) {{
        return new Promise((resolve) => {{
            if (entry.isFile) {{
                entry.file((file) => {{
                    file.relativePath = cleanRelativePath(prefix + file.name, file.name);
                    resolve([file]);
                }}, () => resolve([]));
                return;
            }}
            if (entry.isDirectory) {{
                const reader = entry.createReader();
                const all = [];
                const readBatch = () => {{
                    reader.readEntries(async (entries) => {{
                        if (!entries.length) {{
                            resolve(all);
                            return;
                        }}
                        for (const child of entries) {{
                            const files = await traverseEntry(child, prefix + entry.name + "/");
                            all.push(...files);
                        }}
                        readBatch();
                    }}, () => resolve(all));
                }};
                readBatch();
                return;
            }}
            resolve([]);
        }});
    }}

    async function filesFromDrop(event) {{
        const items = Array.from(event.dataTransfer.items || []);
        if (!items.length) return Array.from(event.dataTransfer.files || []);
        const files = [];
        for (const item of items) {{
            const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
            if (entry) {{
                files.push(...await traverseEntry(entry, ""));
            }} else {{
                const file = item.getAsFile && item.getAsFile();
                if (file) files.push(file);
            }}
        }}
        return files;
    }}

    chooseFiles.addEventListener("click", () => fileInput.click());
    chooseFolder.addEventListener("click", () => {{
        const menu = chooseFolder.closest(".upload-more-menu");
        if (menu) menu.removeAttribute("open");
        folderInput.click();
    }});
    closeUploadStatus.addEventListener("click", () => {{
        statusBox.hidden = true;
        uploadResults.innerHTML = "";
        progress.value = 0;
    }});
    fileInput.addEventListener("change", () => {{
        uploadFiles(Array.from(fileInput.files || []));
        fileInput.value = "";
    }});
    folderInput.addEventListener("change", () => {{
        uploadFiles(Array.from(folderInput.files || []));
        folderInput.value = "";
    }});

    document.addEventListener("dragenter", (event) => {{
        if (!hasDraggedFiles(event)) return;
        event.preventDefault();
        dragDepth += 1;
        dropZone.classList.add("dragging");
    }});
    document.addEventListener("dragover", (event) => {{
        if (!hasDraggedFiles(event)) return;
        event.preventDefault();
        dropZone.classList.add("dragging");
    }});
    document.addEventListener("dragleave", (event) => {{
        if (!hasDraggedFiles(event)) return;
        event.preventDefault();
        dragDepth = Math.max(0, dragDepth - 1);
        if (dragDepth === 0) dropZone.classList.remove("dragging");
    }});
    document.addEventListener("drop", async (event) => {{
        if (!hasDraggedFiles(event)) return;
        event.preventDefault();
        dragDepth = 0;
        dropZone.classList.remove("dragging");
        uploadFiles(await filesFromDrop(event));
    }});

    document.addEventListener("click", async (event) => {{
        const menu = event.target.closest(".action-menu");
        for (const openMenu of document.querySelectorAll(".action-menu[open]")) {{
            if (openMenu !== menu) openMenu.removeAttribute("open");
        }}
        const uploadMenu = event.target.closest(".upload-more-menu");
        for (const openMenu of document.querySelectorAll(".upload-more-menu[open]")) {{
            if (openMenu !== uploadMenu) openMenu.removeAttribute("open");
        }}
        const renameButton = event.target.closest("[data-rename]");
        const deleteButton = event.target.closest("[data-delete]");
        if (renameButton) {{
            const currentName = renameButton.dataset.name || "";
            const newName = window.prompt("Rename to:", currentName);
            if (!newName || newName === currentName) return;
            const body = new URLSearchParams({{ name: newName }});
            const response = await fetch(renameButton.dataset.rename + "?action=rename", {{
                method: "POST",
                headers: {{ "Content-Type": "application/x-www-form-urlencoded" }},
                body
            }});
            const data = await response.json();
            if (data.ok) refreshListing().catch(() => window.location.reload());
            else window.alert(data.error || "Rename failed");
        }}
        if (deleteButton) {{
            const name = deleteButton.dataset.name || "this file";
            const kind = deleteButton.dataset.kind || "file";
            const message = kind === "folder"
                ? "Delete folder " + name + " and everything inside?"
                : "Delete " + name + "?";
            if (!window.confirm(message)) return;
            const response = await fetch(deleteButton.dataset.delete + "?action=delete", {{ method: "POST" }});
            const data = await response.json();
            if (data.ok) refreshListing().catch(() => window.location.reload());
            else window.alert(data.error || "Delete failed");
        }}
    }});
    initResizableColumns();
    initActionMenus();
    connectSyncSocket();
}}());
</script>
</body>
</html>"""


class ReusableTCPServer(socketserver.ThreadingTCPServer):
    """Threaded TCP server with a small WebSocket client registry."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, *args: object, **kwargs: object) -> None:
        """Initialize the base server plus state for live browser sync."""
        super().__init__(*args, **kwargs)
        self.ws_clients: set[object] = set()
        self.ws_lock = threading.Lock()

    def add_ws_client(self, client: object) -> None:
        """Register a WebSocket client socket for future broadcasts."""
        with self.ws_lock:
            self.ws_clients.add(client)

    def remove_ws_client(self, client: object) -> None:
        """Forget a WebSocket client socket."""
        with self.ws_lock:
            self.ws_clients.discard(client)

    def broadcast(self, data: dict[str, object]) -> None:
        """Send a JSON message to every currently connected browser tab."""
        encoded = json.dumps(data).encode("utf-8")
        with self.ws_lock:
            clients = list(self.ws_clients)
        for client in clients:
            try:
                self.send_ws_frame(client, encoded)
            except OSError:
                self.remove_ws_client(client)

    def send_ws_json(self, client: object, data: dict[str, object]) -> None:
        """Serialize a JSON WebSocket text frame."""
        self.send_ws_frame(client, json.dumps(data).encode("utf-8"))

    def send_ws_frame(self, client: object, payload: bytes, opcode: int = 1) -> None:
        """Send one unmasked server-to-client WebSocket frame."""
        first = 0x80 | opcode
        length = len(payload)
        if length < 126:
            header = struct.pack("!BB", first, length)
        elif length < 65536:
            header = struct.pack("!BBH", first, 126, length)
        else:
            header = struct.pack("!BBQ", first, 127, length)
        client.sendall(header + payload)


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse command-line options for root folder, bind address, and port."""
    parser = argparse.ArgumentParser(description="Browse and download files through a tiny web UI.")
    parser.add_argument("--root", default=".", help="folder to browse; defaults to current directory")
    parser.add_argument(
        "--bind",
        "--host",
        dest="bind",
        default="127.0.0.1",
        help="IP/address to listen on; use 127.0.0.1 for local-only, 0.0.0.0 for all IPv4 interfaces, or a NIC's IP",
    )
    parser.add_argument("--port", type=int, default=8000, help="port to listen on; defaults to 8000")
    parser.add_argument("-V", "--version", action="version", version=f"{APP_NAME} {__version__}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Validate arguments, start the server, and block until interrupted."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    root = Path(args.root).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        print(f"error: root must be an existing directory: {root}", file=sys.stderr)
        return 2

    FileBrowserHandler.root = root
    address = (args.bind, args.port)
    try:
        with ReusableTCPServer(address, FileBrowserHandler) as server:
            print(f"{APP_NAME} v{__version__} serving {root}")
            print(f"Listening on {args.bind}:{args.port}")
            if args.bind == "0.0.0.0":
                print(f"Open http://127.0.0.1:{args.port}/ locally, or use this machine's LAN IP from another device.")
            else:
                print(f"Open http://{args.bind}:{args.port}/")
            server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0
    except OSError as exc:
        print(f"error: cannot start server on {args.bind}:{args.port}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
