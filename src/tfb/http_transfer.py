"""File downloads (Range/206, ETag, sendfile) and streaming archive downloads."""

from __future__ import annotations

from email.utils import formatdate
from http import HTTPStatus
import os
from pathlib import Path
from urllib.parse import quote

from .archive import build_archive_basename, preflight_archive_items, stream_tar_archive, stream_zip_archive
from .fs import (
    _FS_ETAG_HASH_MAX_BYTES,
    compute_open_file_sha256,
    guess_mime,
    make_etag,
    parse_range_header,
    resolve_browse_path,
)
from .http_base import _etag_matches


SANDBOXED_INLINE_EXTENSIONS = frozenset({".html", ".htm", ".xhtml", ".svg", ".xml"})


class _HttpTransferMixin:
    """Download streaming (sendfile/Range/ETag) and zero-temp-disk archive handlers."""

    def _serve_file_path(self, raw_path: str, disposition: str, head_only: bool) -> None:
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks, encoded=True)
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
            file_size = st.st_size
            if file_size <= _FS_ETAG_HASH_MAX_BYTES:
                sha, st_after, stable = compute_open_file_sha256(file_obj, chunk_size=self.cfg.chunk_size)
                file_obj.seek(0)
                st = st_after
                file_size = st.st_size
                etag = make_etag(st, content_sha256=sha) if stable else make_etag(st, weak=True)
            else:
                etag = make_etag(st, weak=True)
        except OSError as exc:
            self.send_error_page(HTTPStatus.FORBIDDEN, "Cannot read file", str(exc), head_only=head_only)
            return

        last_modified = formatdate(st.st_mtime, usegmt=True)
        content_type = guess_mime(target)
        strong_etag = etag.startswith('"') and etag.endswith('"')
        if_match = self.headers.get("If-Match", "").strip()
        if if_match and if_match != "*":
            matched = strong_etag and any(part.strip() == etag for part in if_match.split(","))
            if not matched:
                file_obj.close()
                self.send_response(HTTPStatus.PRECONDITION_FAILED)
                self.send_header("ETag", etag)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        range_header = self.headers.get("Range", "")
        if_range = self.headers.get("If-Range", "").strip()
        if_none_match = self.headers.get("If-None-Match", "").strip()

        # Conditional GET (304) when no Range requested and server ETag is strong.
        if not range_header and if_none_match and strong_etag and _etag_matches(if_none_match, etag):
            file_obj.close()
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Last-Modified", last_modified)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        # Strict RFC 9110 If-Range guard: authorize 206 ONLY on exact strong quoted ETag match.
        if range_header and if_range:
            strong_if_range = len(if_range) >= 2 and if_range.startswith('"') and if_range.endswith('"')
            strong_etag = etag.startswith('"') and etag.endswith('"')
            if not (strong_if_range and strong_etag and if_range == etag):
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
        except (BrokenPipeError, ConnectionResetError, EOFError, OSError):
            # Headers were already sent; cleanly terminate connection instead of emitting corrupt HTML.
            self.close_connection = True
        finally:
            file_obj.close()
            self._end_transfer()

    def _stream_open_file(self, file_obj: object, start: int, length: int) -> None:
        """Stream length bytes from file_obj starting at start, preferring os.sendfile on POSIX."""
        self.wfile.flush()
        offset = start
        remaining = length
        can_sendfile = hasattr(os, "sendfile") and hasattr(self.connection, "fileno")
        if can_sendfile:
            try:
                out_fd = self.connection.fileno()
                in_fd = file_obj.fileno()  # type: ignore[attr-defined]
                while remaining > 0:
                    sent = os.sendfile(out_fd, in_fd, offset, min(remaining, 1024 * 1024 * 4))
                    if sent == 0:
                        raise EOFError("premature EOF while streaming file via sendfile")
                    offset += sent
                    remaining -= sent
                return
            except (BrokenPipeError, ConnectionResetError, EOFError):
                raise
            except OSError:
                # Fall back to standard read/write loop from the exact unsent offset.
                pass

        file_obj.seek(offset)  # type: ignore[attr-defined]
        chunk_size = self.cfg.chunk_size
        while remaining > 0:
            chunk = file_obj.read(min(chunk_size, remaining))  # type: ignore[attr-defined]
            if not chunk:
                raise EOFError("premature EOF while streaming file")
            self.wfile.write(chunk)
            offset += len(chunk)
            remaining -= len(chunk)
        self.wfile.flush()

    # ---- Streaming Archive Downloads (ZIP / TAR) ----

    def handle_archive_get(self, raw_path: str, query: dict[str, list[str]], head_only: bool = False) -> None:
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks, encoded=True)
        if target is None:
            self.send_error_page(HTTPStatus.FORBIDDEN, "Forbidden", "That path is outside the browse root.", head_only=head_only)
            return
        if not target.exists():
            self.send_error_page(HTTPStatus.NOT_FOUND, "Not found", "That file or folder does not exist.", head_only=head_only)
            return
        fmt = query.get("format", ["zip"])[0].lower()
        compress = query.get("compress", ["0"])[0] in ("1", "true", "yes")
        archive_name = build_archive_basename(self.root, [target])
        self._send_archive([target], archive_name, fmt=fmt, compress=compress, head_only=head_only, json_errors=False)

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
            resolved = resolve_browse_path(self.root, str(raw), follow_symlinks=self.cfg.follow_symlinks, encoded=False)
            if resolved is None:
                self.send_json({"ok": False, "error": f"path is outside the browse root: {raw}"}, HTTPStatus.FORBIDDEN)
                return
            if not resolved.exists():
                self.send_json({"ok": False, "error": f"path does not exist: {raw}"}, HTTPStatus.NOT_FOUND)
                return
            targets.append(resolved)
        archive_name = build_archive_basename(self.root, targets)
        self._send_archive(targets, archive_name, fmt=fmt, compress=compress, head_only=False, json_errors=True)

    def _send_archive(
        self,
        targets: list[Path],
        base_name: str,
        fmt: str = "zip",
        compress: bool = False,
        head_only: bool = False,
        json_errors: bool = False,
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

        self._begin_transfer()
        transfer_active = True
        try:
            try:
                items = preflight_archive_items(self.root, targets, follow_symlinks=self.cfg.follow_symlinks)
            except FileNotFoundError as exc:
                self._end_transfer()
                transfer_active = False
                if json_errors:
                    self.send_json({"ok": False, "error": str(exc) or "file not found"}, HTTPStatus.NOT_FOUND, head_only=head_only)
                else:
                    self.send_error_page(HTTPStatus.NOT_FOUND, "Not found", str(exc) or "That file or folder does not exist.", head_only=head_only)
                return
            except OSError as exc:
                self._end_transfer()
                transfer_active = False
                if json_errors:
                    self.send_json({"ok": False, "error": str(exc) or "cannot read archive source"}, HTTPStatus.FORBIDDEN, head_only=head_only)
                else:
                    self.send_error_page(HTTPStatus.FORBIDDEN, "Forbidden", str(exc) or "Cannot read archive source.", head_only=head_only)
                return

            ascii_raw = "".join(
                ch if (32 <= ord(ch) < 127 and ch not in '"\\;') else "_"
                for ch in base_name
            )
            ascii_fallback = ascii_raw.strip(" ._") or "archive"
            filename_encoded = quote(f"{base_name}{ext}")
            if head_only:
                self._end_transfer()
                transfer_active = False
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

            try:
                if fmt == "zip":
                    stream_zip_archive(
                        self.wfile,
                        self.root,
                        targets,
                        follow_symlinks=self.cfg.follow_symlinks,
                        compress=compress,
                        chunk_size=self.cfg.chunk_size,
                        items=items,
                    )
                else:
                    stream_tar_archive(
                        self.wfile,
                        self.root,
                        targets,
                        follow_symlinks=self.cfg.follow_symlinks,
                        compress=compress,
                        chunk_size=self.cfg.chunk_size,
                        items=items,
                    )
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True
        finally:
            if transfer_active:
                self._end_transfer()
