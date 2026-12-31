"""File downloads (Range/206, ETag, sendfile) and streaming archive downloads."""

from __future__ import annotations

from email.utils import formatdate
import hashlib
from http import HTTPStatus
import os
from pathlib import Path
from urllib.parse import quote

from .archive import (
    ArchiveUnsupportedMemberError,
    build_archive_basename,
    preflight_archive_items,
    stream_tar_archive,
    stream_zip_archive,
)
from .fs import (
    _FS_ETAG_HASH_MAX_BYTES,
    guess_mime,
    make_etag,
    parse_range_header,
    resolve_browse_path,
)
from .http_base import _etag_matches
from .integrity import (
    _fs_is_coarse_timestamp_dev,
    _fs_stat_sig,
    compute_open_file_sha256,
    should_double_pass_verify,
    verify_open_range_sha256,
)


SANDBOXED_INLINE_EXTENSIONS = frozenset({".html", ".htm", ".xhtml", ".svg", ".xml"})


class _HttpTransferModifiedError(OSError):
    pass


def _http_transfer_read_bounded(file_obj: object, limit: int) -> bytes:
    """Read up to limit bytes from an unbuffered or buffered binary stream until limit or EOF."""
    if limit <= 0:
        return b""
    chunks: list[bytes] = []
    remaining = limit
    while remaining > 0:
        part = file_obj.read(remaining)  # type: ignore[attr-defined]
        if not part:
            break
        chunks.append(part)
        remaining -= len(part)
    if not chunks:
        return b""
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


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

        if_match = self.headers.get("If-Match", "").strip()
        if_range = self.headers.get("If-Range", "").strip()
        snap: bytes | None = None
        csha: str | None = None
        coarse = False
        file_obj = None
        try:
            file_obj = target.open("rb", buffering=0)
            st = os.fstat(file_obj.fileno())
            file_size = st.st_size
            coarse = _fs_is_coarse_timestamp_dev(target.parent, allow_probe=False)
            if file_size <= _FS_ETAG_HASH_MAX_BYTES:
                sha, st2, ok = compute_open_file_sha256(file_obj, chunk_size=self.cfg.chunk_size)
                file_obj.seek(0)
                if ok and (if_match or if_range or coarse):
                    raw = _http_transfer_read_bounded(file_obj, _FS_ETAG_HASH_MAX_BYTES + 1)
                    st3 = os.fstat(file_obj.fileno())
                    ok = (
                        len(raw) == st2.st_size
                        and _fs_stat_sig(st2) == _fs_stat_sig(st3)
                        and hashlib.sha256(raw).hexdigest() == sha
                    )
                    st2 = st3
                    if ok:
                        snap = raw
                    else:
                        file_obj.seek(0)
                st, file_size = st2, st2.st_size
                if ok:
                    csha = sha
                    etag = make_etag(st, content_sha256=sha)
                else:
                    etag = make_etag(st, weak=True)
            else:
                etag = make_etag(st, weak=True)
        except OSError as exc:
            if file_obj is not None:
                try:
                    file_obj.close()
                except OSError:
                    pass
            self.send_error_page(HTTPStatus.FORBIDDEN, "Cannot read file", str(exc), head_only=head_only)
            return

        last_modified = formatdate(st.st_mtime, usegmt=True)
        content_type = guess_mime(target)
        strong_etag = etag.startswith('"') and etag.endswith('"')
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

        strict_coherence = bool(if_match or if_range)
        self._begin_transfer()
        try:
            if not strict_coherence:
                self._stream_open_file(
                    file_obj,
                    start,
                    send_len,
                    expected_st=None,
                    expected_sha=None,
                    double_pass=False,
                )
            elif snap is not None:
                step = self.cfg.chunk_size
                for pos in range(start, end + 1, step):
                    self.wfile.write(snap[pos : min(end + 1, pos + step)])
                self.wfile.flush()
            elif csha is not None:
                self._stream_open_file(
                    file_obj,
                    start,
                    send_len,
                    expected_st=st,
                    expected_sha=csha,
                    double_pass=False,
                )
            else:
                use_dp = (
                    coarse
                    or should_double_pass_verify(st, target.parent, allow_probe=False)
                    or (status == HTTPStatus.PARTIAL_CONTENT and send_len <= 64 * 1024 * 1024)
                )
                self._stream_open_file(
                    file_obj,
                    start,
                    send_len,
                    expected_st=st,
                    expected_sha=None,
                    double_pass=use_dp,
                )
        except (BrokenPipeError, ConnectionResetError, EOFError, OSError):
            self.close_connection = True
        finally:
            file_obj.close()
            self._end_transfer()

    def _stream_open_file(
        self,
        file_obj: object,
        start: int,
        length: int,
        expected_st: os.stat_result | None = None,
        expected_sha: str | None = None,
        *,
        double_pass: bool = False,
    ) -> None:
        self.wfile.flush()
        esig = (expected_st.st_dev, expected_st.st_ino, expected_st.st_size, expected_st.st_mtime_ns) if expected_st is not None else None
        ct, nl = (expected_st.st_ctime_ns, expected_st.st_nlink) if expected_st is not None else (0, 0)
        cur_valid_st = expected_st
        tail = (esig is not None or double_pass) and length >= 1
        rem, off = length - (1 if tail else 0), start
        cap = 512 * 1024 if esig is not None else 4 * 1024 * 1024
        h_sent = hashlib.sha256() if double_pass else None

        def vstat(cur: os.stat_result) -> None:
            nonlocal ct, nl, cur_valid_st
            if esig is None:
                return
            if (
                (cur.st_dev, cur.st_ino, cur.st_size, cur.st_mtime_ns) != esig
                or cur.st_nlink > nl
                or (cur.st_ctime_ns != ct and cur.st_nlink >= nl)
            ):
                raise _HttpTransferModifiedError("file modified during download")
            ct, nl, cur_valid_st = cur.st_ctime_ns, cur.st_nlink, cur

        def vfd(fd: int) -> None:
            if esig is not None:
                vstat(os.fstat(fd))

        if rem > 0 and not double_pass and hasattr(os, "sendfile") and hasattr(self.connection, "fileno"):
            try:
                out_fd, in_fd = self.connection.fileno(), file_obj.fileno()  # type: ignore[attr-defined]
                while rem > 0:
                    sent = os.sendfile(out_fd, in_fd, off, min(rem, cap))
                    if sent == 0:
                        raise EOFError("premature EOF while streaming file via sendfile")
                    vfd(in_fd)
                    off += sent
                    rem -= sent
            except (BrokenPipeError, ConnectionResetError, EOFError, _HttpTransferModifiedError):
                raise
            except OSError:
                pass
        if rem > 0:
            file_obj.seek(off)  # type: ignore[attr-defined]
            cs = self.cfg.chunk_size
            while rem > 0:
                chunk = file_obj.read(min(cs, rem))  # type: ignore[attr-defined]
                if not chunk:
                    raise EOFError("premature EOF while streaming file")
                vfd(file_obj.fileno())  # type: ignore[attr-defined]
                if h_sent is not None:
                    h_sent.update(chunk)
                self.wfile.write(chunk)
                off += len(chunk)
                rem -= len(chunk)
            self.wfile.flush()
        if tail:
            file_obj.seek(start + length - 1)  # type: ignore[attr-defined]
            last = file_obj.read(1)  # type: ignore[attr-defined]
            if len(last) != 1:
                raise EOFError("premature EOF while streaming file")
            vfd(file_obj.fileno())  # type: ignore[attr-defined]
            if double_pass and h_sent is not None:
                h_sent.update(last)
                sent_digest = h_sent.hexdigest()
                if expected_sha is not None and sent_digest != expected_sha:
                    raise _HttpTransferModifiedError("file modified during download")
                if not verify_open_range_sha256(
                    file_obj,
                    start,
                    length,
                    sent_digest,
                    cur_valid_st,
                    chunk_size=self.cfg.chunk_size,
                ):
                    raise _HttpTransferModifiedError("file modified during download")
            elif expected_sha is not None:
                for _ in range(2):
                    file_obj.seek(0)  # type: ignore[attr-defined]
                    s2, st2, ok2 = compute_open_file_sha256(file_obj, chunk_size=self.cfg.chunk_size)
                    retry = (not ok2) and s2 == expected_sha and st2.st_nlink < nl
                    vstat(st2)
                    if not retry:
                        break
                if not ok2 or s2 != expected_sha:
                    raise _HttpTransferModifiedError("file modified during download")
            self.wfile.write(last)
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
            except ArchiveUnsupportedMemberError as exc:
                self._end_transfer()
                transfer_active = False
                if json_errors:
                    self.send_json(
                        {
                            "ok": False,
                            "code": "unsupported_archive_member",
                            "error": str(exc),
                            "unsupported_entries": exc.unsupported_entries,
                        },
                        HTTPStatus.FORBIDDEN,
                        head_only=head_only,
                    )
                else:
                    self.send_error_page(HTTPStatus.FORBIDDEN, "Unsupported archive member", str(exc), head_only=head_only)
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
