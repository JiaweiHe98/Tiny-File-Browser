"""Atomic streaming raw single-file and multipart uploads for FileBrowserHandler."""

from __future__ import annotations

import errno
from http import HTTPStatus
import json
import os
from pathlib import Path
import stat as _stat
from urllib.parse import unquote

from .fs import (
    NoClobberUnsupportedError,
    close_fd_quiet,
    display_path_for,
    fsync_file_and_parent,
    get_dir_lock,
    make_dir_id,
    make_staging_path,
    open_dir_fd,
    publish_file_no_clobber,
    register_staging_inode,
    release_active_upload_ancestors,
    safe_upload_target,
    track_active_upload_ancestors,
    unlink_staging_by_dir_fd,
    unregister_staging_path,
)
from .multipart import (
    MultipartStreamReader,
    NullWriter,
    parse_content_disposition,
    parse_content_type_boundary,
)


class _HttpHardLinkSplitError(OSError):
    """Raised when overwriting a multi-linked regular file without opt-in acknowledgement."""

    def __init__(self, count: int) -> None:
        super().__init__(f"file has {count} hard links; overwriting will break link sharing")
        self.hard_link_count = count


class _HttpPathConflictError(OSError):
    """Raised when a file or non-directory entry blocks an upload parent or empty-dir path."""


class _HttpDestChangedError(OSError):
    """Raised when the upload destination directory identity changes before commit."""

    def __init__(self, current_dest_id: str = "") -> None:
        super().__init__("destination folder changed on disk; upload stopped")
        self.current_dest_id = current_dest_id


class _HttpPreconditionRequiredError(OSError):
    """Raised when mandatory X-TFB-Dest-Id header is omitted on upload."""


class _HttpInvalidUploadTargetError(OSError):
    """Raised when an upload target resolves to an invalid or symlinked destination."""


def _http_verify_dest_id(target: Path, pinned_dest_id: str) -> None:
    """Raise _HttpDestChangedError if target no longer exists as the pinned directory identity."""
    if not pinned_dest_id:
        return
    try:
        st = target.stat()
    except OSError as exc:
        raise _HttpDestChangedError("") from exc
    if not _stat.S_ISDIR(st.st_mode):
        raise _HttpDestChangedError("")
    cur_id = make_dir_id(target, st)
    if cur_id != pinned_dest_id:
        raise _HttpDestChangedError(cur_id)


def _http_has_padded_segment(raw_name: str) -> bool:
    """Return True if any non-empty POSIX path segment has leading or trailing whitespace."""
    return any(part != part.strip() for part in raw_name.strip("/").split("/") if part)


def _http_walk_upload_parent(parent: Path, stop_at: Path, create: bool, touched_dirs: set[Path] | None = None) -> None:
    try:
        stop_res = stop_at.resolve()
    except OSError:
        stop_res = stop_at
    chain: list[Path] = []
    cur = parent
    while True:
        chain.append(cur)
        if cur == stop_res or cur == cur.parent:
            break
        cur = cur.parent
    for node in reversed(chain):
        try:
            st = node.lstat()
        except FileNotFoundError:
            if not create:
                break
            try:
                node.mkdir(parents=False, exist_ok=True)
                if touched_dirs is not None and node != node.parent:
                    touched_dirs.add(node.parent)
            except OSError as exc:
                if exc.errno in (errno.EEXIST, errno.ENOTDIR):
                    raise _HttpPathConflictError(f"cannot create directory '{node.name}': blocked by existing entry") from exc
                raise
            continue
        if _stat.S_ISLNK(st.st_mode):
            if not node.is_dir():
                raise _HttpPathConflictError(f"path '{node.name}' is a non-directory symlink")
        elif not _stat.S_ISDIR(st.st_mode):
            raise _HttpPathConflictError(f"path '{node.name}' is not a directory")


def _http_check_upload_parent_conflict(parent: Path, stop_at: Path) -> None:
    _http_walk_upload_parent(parent, stop_at, False)


def _http_ensure_upload_parent(parent: Path, stop_at: Path, touched_dirs: set[Path] | None = None) -> None:
    _http_walk_upload_parent(parent, stop_at, True, touched_dirs)


class _HttpUploadMixin:
    """Atomic raw single-file and streaming multipart upload handlers."""

    def _commit_atomic_upload(
        self,
        tmp_path: Path,
        destination: Path,
        conflict: str,
        break_hard_links: bool = False,
        dest_root: Path | None = None,
        pinned_dest_id: str = "",
        parent_fd: int = -1,
        tmp_name: str = "",
        tmp_ino: tuple[int, int] | None = None,
    ) -> Path | None:
        """Move temp upload file into final destination respecting conflict policy and no-clobber guarantees."""
        staged_name = tmp_name or tmp_path.name

        def _check_parent() -> None:
            if dest_root is not None and pinned_dest_id:
                _http_verify_dest_id(dest_root, pinned_dest_id)
            if parent_fd < 0:
                return
            try:
                fd_st, cur_st = os.fstat(parent_fd), destination.parent.stat()
            except OSError as exc:
                raise _HttpDestChangedError("") from exc
            if (fd_st.st_dev, fd_st.st_ino) != (cur_st.st_dev, cur_st.st_ino):
                raise _HttpDestChangedError("")

        def _cleanup_tmp() -> None:
            unlink_staging_by_dir_fd(parent_fd, staged_name, tmp_ino, tmp_path)

        try:
            with get_dir_lock(destination.parent):
                try:
                    _check_parent()
                except _HttpDestChangedError:
                    _cleanup_tmp()
                    raise
                if conflict != "overwrite":
                    return publish_file_no_clobber(tmp_path, destination, conflict=conflict)
                orig_mode: int | None = None
                try:
                    dl = destination.lstat()
                    if _stat.S_ISDIR(dl.st_mode):
                        _cleanup_tmp()
                        raise OSError(f"cannot overwrite directory '{destination.name}' with a file")
                    if _stat.S_ISREG(dl.st_mode):
                        if dl.st_nlink > 1 and not break_hard_links:
                            _cleanup_tmp()
                            raise _HttpHardLinkSplitError(dl.st_nlink)
                        orig_mode = dl.st_mode & 0o777
                except FileNotFoundError:
                    pass
                if orig_mode is not None and os.name == "posix":
                    os.chmod(tmp_path, orig_mode)
                os.replace(tmp_path, destination)
                return destination
        finally:
            unregister_staging_path(tmp_path, tmp_ino)

    def upload_files(self, target: Path, conflict: str = "rename") -> None:
        """Receive raw octet-stream or multipart uploads with atomic temp-file commits."""
        if not target.is_dir():
            self.send_json({"ok": False, "error": "uploads must target a folder"}, HTTPStatus.BAD_REQUEST)
            return
        if conflict not in ("rename", "overwrite", "skip"):
            conflict = "rename"
        expected_dest_id = self.headers.get("X-TFB-Dest-Id", "").strip()
        try:
            cur_dest_id = make_dir_id(target)
        except (OSError, ValueError):
            self.send_json({"ok": False, "error": "uploads must target a folder"}, HTTPStatus.BAD_REQUEST)
            return
        if expected_dest_id and expected_dest_id != cur_dest_id:
            self.close_connection = True
            self.send_json(
                {
                    "ok": False,
                    "code": "dest_changed",
                    "error": "destination folder changed on disk; upload stopped",
                    "current_dest_id": cur_dest_id,
                },
                HTTPStatus.CONFLICT,
            )
            return
        pinned_dest_id = expected_dest_id or cur_dest_id
        break_hard_links = self.headers.get("X-TFB-Break-Hard-Links", "").strip().lower() in ("1", "true", "yes")

        content_type = self.headers.get("Content-Type", "")
        raw_filename_header = self.headers.get("X-TFB-Filename")
        if raw_filename_header is not None and "multipart/form-data" not in content_type.lower():
            self._upload_raw_single_file(
                target,
                unquote(raw_filename_header),
                conflict,
                break_hard_links=break_hard_links,
                pinned_dest_id=pinned_dest_id,
                expected_dest_id=expected_dest_id,
            )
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
        failed: list[str] = []
        results: list[dict[str, object]] = []
        created_dirs: list[str] = []
        dir_results: list[dict[str, object]] = []
        touched_dirs: set[Path] = set()
        current_filename = ""
        part_body_consumed = True
        done = False

        def _mp_fail(status: HTTPStatus, err: str, code: str = "", close: bool = False, **extra: object) -> None:
            if close:
                self.close_connection = True
            body: dict[str, object] = {
                "ok": False, "error": err, "saved": saved, "skipped": skipped, "failed": failed,
                "results": results, "submitted_count": len(results),
                "created_dirs": created_dirs, "dir_results": dir_results, "count": len(saved),
            }
            if code:
                body["code"] = code
            body.update(extra)
            self.send_json(body, status)

        def _parse_part_headers(raw_hdrs: bytes) -> dict[str, str]:
            hdrs: dict[str, str] = {}
            for line in raw_hdrs.decode("utf-8", "replace").split("\r\n"):
                key, _, value = line.partition(":")
                if key and value:
                    hdrs[key.lower().strip()] = value.strip()
            return hdrs

        def _read_part_json() -> object:
            nonlocal done, part_body_consumed
            buf = bytearray()

            class _Cap:
                def write(self, data: bytes | bytearray | memoryview) -> int:
                    if len(buf) < 1024 * 1024:
                        buf.extend(data)
                    return len(data)

            done = reader.stream_part_to(_Cap())
            part_body_consumed = True
            try:
                return json.loads(buf.decode("utf-8", "replace"))
            except ValueError:
                return None

        def _rec_fail(reason: str, err_msg: str) -> None:
            nonlocal current_filename
            if current_filename:
                failed.append(current_filename)
                results.append({"filename": current_filename, "status": "failed", "reason": reason, "error": err_msg})
                current_filename = ""

        def _drain_rem() -> None:
            nonlocal done, part_body_consumed
            if length > 16 * 1024 * 1024:
                return
            try:
                if not part_body_consumed:
                    done = reader.stream_part_to(NullWriter())
                    part_body_consumed = True
                while not done:
                    p = parse_content_disposition(_parse_part_headers(reader.read_until(b"\r\n\r\n", 1024 * 128)).get("content-disposition", ""))
                    rfn = p.get("filename")
                    if rfn:
                        done = reader.stream_part_to(NullWriter())
                        results.append({"filename": rfn, "status": "unattempted", "reason": "prior_part_failed"})
                    elif p.get("name", "") == "empty_dirs":
                        rd = _read_part_json()
                        if isinstance(rd, list):
                            dir_results.extend({"path": str(r), "status": "unattempted"} for r in rd)
                    else:
                        done = reader.stream_part_to(NullWriter())
            except Exception:
                pass

        target_ancestors = track_active_upload_ancestors(self.root, target)
        self._begin_transfer()
        try:
            try:
                if not reader.consume_first_boundary():
                    self.send_json({"ok": False, "error": "malformed multipart upload"}, HTTPStatus.BAD_REQUEST)
                    return

                while not done:
                    header_bytes = reader.read_until(b"\r\n\r\n", 1024 * 128)
                    part_body_consumed = False
                    params = parse_content_disposition(_parse_part_headers(header_bytes).get("content-disposition", ""))
                    field_name = params.get("name", "")
                    filename = params.get("filename")

                    if not filename:
                        if field_name == "empty_dirs":
                            dir_list = _read_part_json()
                            if isinstance(dir_list, list):
                                validated_dirs: list[tuple[str, Path | None]] = []
                                for rel_dir in dir_list:
                                    rel_dir_str = str(rel_dir)
                                    if "\\" in rel_dir_str:
                                        raise ValueError("backslashes are not allowed in upload paths")
                                    if _http_has_padded_segment(rel_dir_str):
                                        raise ValueError("upload paths must not contain segments with leading or trailing whitespace")
                                    validated_dirs.append((rel_dir_str, safe_upload_target(self.root, target, rel_dir_str, follow_symlinks=self.cfg.follow_symlinks)))
                                if not expected_dest_id:
                                    raise _HttpPreconditionRequiredError("X-TFB-Dest-Id precondition header is required")
                                for idx, (rel_dir_str, dir_target) in enumerate(validated_dirs):
                                    if dir_target is None:
                                        dir_results.append({"path": rel_dir_str, "status": "failed", "error": "invalid folder path"})
                                        dir_results.extend({"path": r, "status": "unattempted"} for r, _ in validated_dirs[idx + 1 :])
                                        raise _HttpInvalidUploadTargetError("invalid folder path")
                                    if dir_target.exists() or dir_target.is_symlink():
                                        if not dir_target.is_symlink() and dir_target.is_dir():
                                            dir_results.append({"path": display_path_for(self.root, dir_target), "status": "existing"})
                                            continue
                                        msg = f"cannot create directory '{dir_target.name}': blocked by existing entry"
                                        dir_results.append({"path": rel_dir_str, "status": "failed", "error": msg})
                                        dir_results.extend({"path": r, "status": "unattempted"} for r, _ in validated_dirs[idx + 1 :])
                                        raise _HttpPathConflictError(msg)
                                    try:
                                        _http_verify_dest_id(target, pinned_dest_id)
                                        _http_ensure_upload_parent(dir_target.parent, target, touched_dirs)
                                        dir_target.mkdir(parents=False, exist_ok=True)
                                        disp_dir = display_path_for(self.root, dir_target)
                                        created_dirs.append(disp_dir)
                                        dir_results.append({"path": disp_dir, "status": "created"})
                                        touched_dirs.add(dir_target.parent)
                                    except (_HttpDestChangedError, _HttpPathConflictError) as exc:
                                        dir_results.append({"path": rel_dir_str, "status": "failed", "error": str(exc)})
                                        dir_results.extend({"path": r, "status": "unattempted"} for r, _ in validated_dirs[idx + 1 :])
                                        raise
                                    except OSError as exc:
                                        dir_results.append({"path": rel_dir_str, "status": "failed", "error": str(exc)})
                        else:
                            done = reader.stream_part_to(NullWriter())
                            part_body_consumed = True
                        continue

                    current_filename = filename
                    if "\\" in filename:
                        raise ValueError("backslashes are not allowed in upload paths")
                    if _http_has_padded_segment(filename):
                        raise ValueError("upload paths must not contain segments with leading or trailing whitespace")
                    if not expected_dest_id:
                        raise _HttpPreconditionRequiredError("X-TFB-Dest-Id precondition header is required")
                    destination = safe_upload_target(self.root, target, filename, follow_symlinks=self.cfg.follow_symlinks)
                    if destination is None:
                        done = reader.stream_part_to(NullWriter())
                        part_body_consumed = True
                        raise _HttpInvalidUploadTargetError("invalid upload filename")

                    _http_verify_dest_id(target, pinned_dest_id)
                    if conflict == "skip" and (destination.exists() or destination.is_symlink()):
                        done = reader.stream_part_to(NullWriter())
                        part_body_consumed = True
                        disp = display_path_for(self.root, destination)
                        skipped.append(disp)
                        results.append({"filename": filename, "path": disp, "status": "skipped", "reason": "already_exists"})
                        current_filename = ""
                        continue

                    _http_ensure_upload_parent(destination.parent, target, touched_dirs)
                    part_ancestors = track_active_upload_ancestors(self.root, destination.parent) if destination.parent != target else []
                    parent_fd = open_dir_fd(destination.parent)
                    tmp_path = make_staging_path(destination.parent)
                    tmp_ino: tuple[int, int] | None = None
                    fd = -1
                    try:
                        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                        tmp_ino = register_staging_inode(tmp_path, os.fstat(fd))
                        with os.fdopen(fd, "wb") as output:
                            fd = -1
                            done = reader.stream_part_to(output)
                            part_body_consumed = True
                            output.flush()
                            fsync_file_and_parent(output.fileno(), destination.parent)
                        final_dest = self._commit_atomic_upload(
                            tmp_path, destination, conflict, break_hard_links=break_hard_links,
                            dest_root=target, pinned_dest_id=pinned_dest_id,
                            parent_fd=parent_fd, tmp_name=tmp_path.name, tmp_ino=tmp_ino,
                        )
                        if final_dest is not None:
                            disp = display_path_for(self.root, final_dest)
                            saved.append(disp)
                            results.append({"filename": filename, "path": disp, "status": "saved"})
                            touched_dirs.add(final_dest.parent)
                        else:
                            disp = display_path_for(self.root, destination)
                            skipped.append(disp)
                            results.append({"filename": filename, "path": disp, "status": "skipped", "reason": "already_exists"})
                        current_filename = ""
                    except BaseException:
                        close_fd_quiet(fd)
                        unlink_staging_by_dir_fd(parent_fd, tmp_path.name, tmp_ino, tmp_path)
                        raise
                    finally:
                        unregister_staging_path(tmp_path, tmp_ino)
                        close_fd_quiet(parent_fd)
                        release_active_upload_ancestors(part_ancestors)
                if not expected_dest_id:
                    raise _HttpPreconditionRequiredError("X-TFB-Dest-Id precondition header is required")
            except (_HttpPreconditionRequiredError, ValueError) as exc:
                pre = isinstance(exc, _HttpPreconditionRequiredError)
                _rec_fail("precondition_required" if pre else "invalid_path", str(exc))
                _mp_fail(HTTPStatus.PRECONDITION_REQUIRED if pre else HTTPStatus.BAD_REQUEST, str(exc), "precondition_required" if pre else "", True)
                return
            except (_HttpInvalidUploadTargetError, _HttpDestChangedError, _HttpPathConflictError, NoClobberUnsupportedError, _HttpHardLinkSplitError, OSError) as exc:
                extra: dict[str, object] = {}
                if isinstance(exc, _HttpInvalidUploadTargetError):
                    st_c, code, rsn = HTTPStatus.BAD_REQUEST, "invalid_upload_target", "invalid_target"
                elif isinstance(exc, _HttpDestChangedError):
                    st_c, code, rsn, extra = HTTPStatus.CONFLICT, "dest_changed", "dest_changed", {"current_dest_id": exc.current_dest_id}
                elif isinstance(exc, _HttpPathConflictError):
                    st_c, code, rsn = HTTPStatus.CONFLICT, "path_conflict", "path_conflict"
                elif isinstance(exc, NoClobberUnsupportedError):
                    st_c, code, rsn = HTTPStatus.CONFLICT, "no_clobber_unsupported", "no_clobber_unsupported"
                elif isinstance(exc, _HttpHardLinkSplitError):
                    st_c, code, rsn, extra = HTTPStatus.CONFLICT, "hard_link_split", "hard_link_split", {"hard_link_count": exc.hard_link_count}
                else:
                    st_c, code, rsn = HTTPStatus.FORBIDDEN, "", "io_error"
                _rec_fail(rsn, str(exc))
                _drain_rem()
                _mp_fail(st_c, str(exc), code, True, **extra)
                return
            else:
                self.send_json({
                    "ok": True, "saved": saved, "skipped": skipped, "failed": failed,
                    "results": results, "submitted_count": len(results),
                    "created_dirs": created_dirs, "dir_results": dir_results, "count": len(saved),
                })
        finally:
            release_active_upload_ancestors(target_ancestors)
            try:
                if saved or created_dirs or touched_dirs:
                    for p in sorted(touched_dirs or {target}, key=str):
                        self.broadcast_change("upload", p)
            finally:
                self._end_transfer()

    def _upload_raw_single_file(
        self,
        target: Path,
        raw_filename: str,
        conflict: str,
        break_hard_links: bool = False,
        pinned_dest_id: str = "",
        expected_dest_id: str = "",
    ) -> None:
        """Fast atomic raw-body single-file upload (no multipart framing overhead)."""
        length = self._parse_content_length()
        if length is None:
            return
        if "\\" in raw_filename:
            self.close_connection = True
            self.send_json({"ok": False, "error": "backslashes are not allowed in upload paths"}, HTTPStatus.BAD_REQUEST)
            return
        if _http_has_padded_segment(raw_filename):
            self.close_connection = True
            self.send_json(
                {"ok": False, "error": "upload paths must not contain segments with leading or trailing whitespace"},
                HTTPStatus.BAD_REQUEST,
            )
            return
        destination = safe_upload_target(self.root, target, raw_filename, follow_symlinks=self.cfg.follow_symlinks)
        if destination is None:
            self.close_connection = True
            self.send_json({"ok": False, "error": "invalid upload filename"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            _http_check_upload_parent_conflict(destination.parent, target)
        except _HttpPathConflictError as exc:
            self.close_connection = True
            self.send_json({"ok": False, "code": "path_conflict", "error": str(exc)}, HTTPStatus.CONFLICT)
            return
        if not expected_dest_id:
            self.close_connection = True
            self.send_json(
                {"ok": False, "code": "precondition_required", "error": "X-TFB-Dest-Id precondition header is required"},
                HTTPStatus.PRECONDITION_REQUIRED,
            )
            return

        if conflict == "skip" and (destination.exists() or destination.is_symlink()):
            self._begin_transfer()
            try:
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(self.cfg.chunk_size, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            finally:
                self._end_transfer()
            self.send_json({"ok": True, "saved": [], "skipped": [display_path_for(self.root, destination)], "count": 0})
            return

        tmp_path: Path | None = None
        tmp_ino: tuple[int, int] | None = None
        parent_fd = -1
        fd = -1
        touched_dirs: set[Path] = set()
        target_ancestors = track_active_upload_ancestors(self.root, target)
        extra_ancestors: list[tuple[int, int]] = []
        self._begin_transfer()
        try:
            try:
                _http_verify_dest_id(target, pinned_dest_id)
                _http_ensure_upload_parent(destination.parent, target, touched_dirs)
                if destination.parent != target:
                    extra_ancestors = track_active_upload_ancestors(self.root, destination.parent)
                parent_fd = open_dir_fd(destination.parent)
                tmp_path = make_staging_path(destination.parent)
                remaining = length
                fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                tmp_ino = register_staging_inode(tmp_path, os.fstat(fd))
                with os.fdopen(fd, "wb") as output:
                    fd = -1
                    while remaining > 0:
                        chunk = self.rfile.read(min(self.cfg.chunk_size, remaining))
                        if not chunk:
                            raise ValueError("unexpected EOF during upload")
                        output.write(chunk)
                        remaining -= len(chunk)
                    output.flush()
                    fsync_file_and_parent(output.fileno(), destination.parent)
                final_dest = self._commit_atomic_upload(
                    tmp_path, destination, conflict, break_hard_links=break_hard_links,
                    dest_root=target, pinned_dest_id=pinned_dest_id,
                    parent_fd=parent_fd, tmp_name=tmp_path.name, tmp_ino=tmp_ino,
                )
            except _HttpDestChangedError as exc:
                self.close_connection = True
                self.send_json({"ok": False, "code": "dest_changed", "error": str(exc), "current_dest_id": exc.current_dest_id}, HTTPStatus.CONFLICT)
                return
            except _HttpPathConflictError as exc:
                self.close_connection = True
                self.send_json({"ok": False, "code": "path_conflict", "error": str(exc)}, HTTPStatus.CONFLICT)
                return
            except NoClobberUnsupportedError as exc:
                self.close_connection = True
                self.send_json({"ok": False, "code": "no_clobber_unsupported", "error": str(exc)}, HTTPStatus.CONFLICT)
                return
            except _HttpHardLinkSplitError as exc:
                self.send_json({"ok": False, "code": "hard_link_split", "error": str(exc), "hard_link_count": exc.hard_link_count}, HTTPStatus.CONFLICT)
                return
            except ValueError as exc:
                close_fd_quiet(fd)
                if tmp_path is not None:
                    unlink_staging_by_dir_fd(parent_fd, tmp_path.name, tmp_ino, tmp_path)
                self.close_connection = True
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            except (BrokenPipeError, ConnectionResetError):
                close_fd_quiet(fd)
                if tmp_path is not None:
                    unlink_staging_by_dir_fd(parent_fd, tmp_path.name, tmp_ino, tmp_path)
                self.close_connection = True
                return
            except OSError as exc:
                close_fd_quiet(fd)
                if tmp_path is not None:
                    unlink_staging_by_dir_fd(parent_fd, tmp_path.name, tmp_ino, tmp_path)
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
                return
            else:
                saved = [display_path_for(self.root, final_dest)] if final_dest is not None else []
                skipped = [] if final_dest is not None else [display_path_for(self.root, destination)]
                if final_dest is not None:
                    touched_dirs.add(final_dest.parent)
                self.send_json({"ok": True, "saved": saved, "skipped": skipped, "count": len(saved)})
        finally:
            if tmp_path is not None:
                unregister_staging_path(tmp_path, tmp_ino)
            close_fd_quiet(parent_fd)
            release_active_upload_ancestors(extra_ancestors)
            release_active_upload_ancestors(target_ancestors)
            try:
                for p in sorted(touched_dirs, key=str):
                    self.broadcast_change("upload", p)
            finally:
                self._end_transfer()
