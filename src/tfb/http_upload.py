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
    display_path_for,
    fsync_file_and_parent,
    get_dir_lock,
    make_dir_id,
    make_staging_path,
    publish_file_no_clobber,
    safe_upload_target,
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


def _http_check_upload_parent_conflict(parent: Path, stop_at: Path) -> None:
    """Read-only check for non-directory blockers along upload parent path without creating dirs."""
    try:
        stop_resolved = stop_at.resolve()
    except OSError:
        stop_resolved = stop_at
    chain: list[Path] = []
    cur = parent
    while True:
        chain.append(cur)
        if cur == stop_resolved or cur == cur.parent:
            break
        cur = cur.parent
    for node in reversed(chain):
        try:
            st = node.lstat()
        except FileNotFoundError:
            break
        if _stat.S_ISLNK(st.st_mode):
            if not node.is_dir():
                raise _HttpPathConflictError(f"path '{node.name}' is a non-directory symlink")
        elif not _stat.S_ISDIR(st.st_mode):
            raise _HttpPathConflictError(f"path '{node.name}' is not a directory")


def _http_ensure_upload_parent(
    parent: Path,
    stop_at: Path,
    touched_dirs: set[Path] | None = None,
) -> None:
    """Create missing upload parent directories, raising _HttpPathConflictError if blocked by a non-directory."""
    try:
        stop_resolved = stop_at.resolve()
    except OSError:
        stop_resolved = stop_at
    chain: list[Path] = []
    cur = parent
    while True:
        chain.append(cur)
        if cur == stop_resolved or cur == cur.parent:
            break
        cur = cur.parent
    for node in reversed(chain):
        try:
            st = node.lstat()
            if _stat.S_ISLNK(st.st_mode):
                if not node.is_dir():
                    raise _HttpPathConflictError(f"path '{node.name}' is a non-directory symlink")
            elif not _stat.S_ISDIR(st.st_mode):
                raise _HttpPathConflictError(f"path '{node.name}' is not a directory")
        except FileNotFoundError:
            try:
                node.mkdir(parents=False, exist_ok=True)
                if touched_dirs is not None and node != node.parent:
                    touched_dirs.add(node.parent)
            except (FileExistsError, NotADirectoryError) as exc:
                raise _HttpPathConflictError(f"cannot create directory '{node.name}': blocked by existing entry") from exc
            except OSError as exc:
                if exc.errno in (errno.EEXIST, errno.ENOTDIR):
                    raise _HttpPathConflictError(f"cannot create directory '{node.name}': blocked by existing entry") from exc
                raise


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
    ) -> Path | None:
        """Move temp upload file into final destination respecting conflict policy and no-clobber guarantees."""
        if conflict == "overwrite":
            try:
                with get_dir_lock(destination.parent):
                    if dest_root is not None and pinned_dest_id:
                        try:
                            _http_verify_dest_id(dest_root, pinned_dest_id)
                        except _HttpDestChangedError:
                            tmp_path.unlink(missing_ok=True)
                            raise
                    orig_mode: int | None = None
                    try:
                        dest_lstat = destination.lstat()
                        if _stat.S_ISDIR(dest_lstat.st_mode):
                            tmp_path.unlink(missing_ok=True)
                            raise OSError(f"cannot overwrite directory '{destination.name}' with a file")
                        if _stat.S_ISREG(dest_lstat.st_mode):
                            if dest_lstat.st_nlink > 1 and not break_hard_links:
                                tmp_path.unlink(missing_ok=True)
                                raise _HttpHardLinkSplitError(dest_lstat.st_nlink)
                            orig_mode = dest_lstat.st_mode & 0o777
                    except FileNotFoundError:
                        pass
                    if orig_mode is not None and os.name == "posix":
                        os.chmod(tmp_path, orig_mode)
                    os.replace(tmp_path, destination)
                    return destination
            finally:
                unregister_staging_path(tmp_path)
        if dest_root is not None and pinned_dest_id:
            try:
                with get_dir_lock(destination.parent):
                    try:
                        _http_verify_dest_id(dest_root, pinned_dest_id)
                    except _HttpDestChangedError:
                        tmp_path.unlink(missing_ok=True)
                        raise
                    return publish_file_no_clobber(tmp_path, destination, conflict=conflict)
            finally:
                unregister_staging_path(tmp_path)
        return publish_file_no_clobber(tmp_path, destination, conflict=conflict)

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
        created_dirs: list[str] = []
        dir_results: list[dict[str, object]] = []
        touched_dirs: set[Path] = set()

        self._begin_transfer()
        try:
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
                            except ValueError:
                                dir_list = None
                            if isinstance(dir_list, list):
                                validated_dirs: list[tuple[str, Path | None]] = []
                                for rel_dir in dir_list:
                                    rel_dir_str = str(rel_dir)
                                    if "\\" in rel_dir_str:
                                        raise ValueError("backslashes are not allowed in upload paths")
                                    if _http_has_padded_segment(rel_dir_str):
                                        raise ValueError("upload paths must not contain segments with leading or trailing whitespace")
                                    dir_target = safe_upload_target(
                                        self.root, target, rel_dir_str, follow_symlinks=self.cfg.follow_symlinks
                                    )
                                    validated_dirs.append((rel_dir_str, dir_target))
                                if not expected_dest_id:
                                    raise _HttpPreconditionRequiredError("X-TFB-Dest-Id precondition header is required")
                                for idx, (rel_dir_str, dir_target) in enumerate(validated_dirs):
                                    if dir_target is None:
                                        dir_results.append({"path": rel_dir_str, "status": "failed", "error": "invalid folder path"})
                                        continue
                                    if dir_target.exists() or dir_target.is_symlink():
                                        if not dir_target.is_symlink() and dir_target.is_dir():
                                            dir_results.append({"path": display_path_for(self.root, dir_target), "status": "existing"})
                                            continue
                                        msg = f"cannot create directory '{dir_target.name}': blocked by existing entry"
                                        dir_results.append({"path": rel_dir_str, "status": "failed", "error": msg})
                                        for rem_rel, _rem_tgt in validated_dirs[idx + 1 :]:
                                            dir_results.append({"path": rem_rel, "status": "unattempted"})
                                        raise _HttpPathConflictError(msg)
                                    try:
                                        _http_verify_dest_id(target, pinned_dest_id)
                                        _http_ensure_upload_parent(dir_target.parent, target, touched_dirs)
                                        dir_target.mkdir(parents=False, exist_ok=True)
                                        disp_dir = display_path_for(self.root, dir_target)
                                        created_dirs.append(disp_dir)
                                        dir_results.append({"path": disp_dir, "status": "created"})
                                        touched_dirs.add(dir_target.parent)
                                    except _HttpDestChangedError:
                                        dir_results.append({"path": rel_dir_str, "status": "failed", "error": "destination folder changed on disk; upload stopped"})
                                        for rem_rel, _rem_tgt in validated_dirs[idx + 1 :]:
                                            dir_results.append({"path": rem_rel, "status": "unattempted"})
                                        raise
                                    except _HttpPathConflictError as exc:
                                        dir_results.append({"path": rel_dir_str, "status": "failed", "error": str(exc)})
                                        for rem_rel, _rem_tgt in validated_dirs[idx + 1 :]:
                                            dir_results.append({"path": rem_rel, "status": "unattempted"})
                                        raise
                                    except OSError as exc:
                                        dir_results.append({"path": rel_dir_str, "status": "failed", "error": str(exc)})
                        else:
                            done = reader.stream_part_to(NullWriter())
                        continue

                    if "\\" in filename:
                        raise ValueError("backslashes are not allowed in upload paths")
                    if _http_has_padded_segment(filename):
                        raise ValueError("upload paths must not contain segments with leading or trailing whitespace")
                    if not expected_dest_id:
                        raise _HttpPreconditionRequiredError("X-TFB-Dest-Id precondition header is required")
                    destination = safe_upload_target(self.root, target, filename, follow_symlinks=self.cfg.follow_symlinks)
                    if destination is None:
                        done = reader.stream_part_to(NullWriter())
                        continue

                    _http_verify_dest_id(target, pinned_dest_id)
                    if conflict == "skip" and (destination.exists() or destination.is_symlink()):
                        done = reader.stream_part_to(NullWriter())
                        skipped.append(display_path_for(self.root, destination))
                        continue

                    _http_ensure_upload_parent(destination.parent, target, touched_dirs)
                    tmp_path = make_staging_path(destination.parent)
                    fd = -1
                    try:
                        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                        with os.fdopen(fd, "wb") as output:
                            fd = -1
                            done = reader.stream_part_to(output)
                            output.flush()
                            fsync_file_and_parent(output.fileno(), destination.parent)
                        final_dest = self._commit_atomic_upload(
                            tmp_path,
                            destination,
                            conflict,
                            break_hard_links=break_hard_links,
                            dest_root=target,
                            pinned_dest_id=pinned_dest_id,
                        )
                        if final_dest is not None:
                            saved.append(display_path_for(self.root, final_dest))
                            touched_dirs.add(final_dest.parent)
                        else:
                            skipped.append(display_path_for(self.root, destination))
                    except BaseException:
                        if fd >= 0:
                            try:
                                os.close(fd)
                            except OSError:
                                pass
                        try:
                            tmp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        unregister_staging_path(tmp_path)
                        raise
                if not expected_dest_id:
                    raise _HttpPreconditionRequiredError("X-TFB-Dest-Id precondition header is required")
            except _HttpPreconditionRequiredError as exc:
                self.close_connection = True
                self.send_json(
                    {
                        "ok": False,
                        "code": "precondition_required",
                        "error": str(exc),
                        "saved": saved,
                        "skipped": skipped,
                        "created_dirs": created_dirs,
                        "dir_results": dir_results,
                        "count": len(saved),
                    },
                    HTTPStatus.PRECONDITION_REQUIRED,
                )
                return
            except _HttpDestChangedError as exc:
                self.close_connection = True
                self.send_json(
                    {
                        "ok": False,
                        "code": "dest_changed",
                        "error": str(exc),
                        "current_dest_id": exc.current_dest_id,
                        "saved": saved,
                        "skipped": skipped,
                        "created_dirs": created_dirs,
                        "dir_results": dir_results,
                        "count": len(saved),
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            except _HttpPathConflictError as exc:
                self.close_connection = True
                self.send_json(
                    {
                        "ok": False,
                        "code": "path_conflict",
                        "error": str(exc),
                        "saved": saved,
                        "skipped": skipped,
                        "created_dirs": created_dirs,
                        "dir_results": dir_results,
                        "count": len(saved),
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            except _HttpHardLinkSplitError as exc:
                self.send_json(
                    {
                        "ok": False,
                        "code": "hard_link_split",
                        "error": str(exc),
                        "hard_link_count": exc.hard_link_count,
                        "saved": saved,
                        "skipped": skipped,
                        "created_dirs": created_dirs,
                        "dir_results": dir_results,
                        "count": len(saved),
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            except ValueError as exc:
                self.close_connection = True
                self.send_json(
                    {
                        "ok": False,
                        "error": str(exc),
                        "saved": saved,
                        "skipped": skipped,
                        "created_dirs": created_dirs,
                        "dir_results": dir_results,
                        "count": len(saved),
                    },
                    HTTPStatus.BAD_REQUEST,
                )
                return
            except OSError as exc:
                self.send_json(
                    {
                        "ok": False,
                        "error": str(exc),
                        "saved": saved,
                        "skipped": skipped,
                        "created_dirs": created_dirs,
                        "dir_results": dir_results,
                        "count": len(saved),
                    },
                    HTTPStatus.FORBIDDEN,
                )
                return
            else:
                self.send_json({
                    "ok": True,
                    "saved": saved,
                    "skipped": skipped,
                    "created_dirs": created_dirs,
                    "dir_results": dir_results,
                    "count": len(saved),
                })
        finally:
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
            # Drain body cleanly under transfer tracking so idle shutdown cannot fire mid-drain.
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
        fd = -1
        touched_dirs: set[Path] = set()
        self._begin_transfer()
        try:
            try:
                _http_verify_dest_id(target, pinned_dest_id)
                _http_ensure_upload_parent(destination.parent, target, touched_dirs)
                tmp_path = make_staging_path(destination.parent)
                remaining = length
                fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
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
                    tmp_path,
                    destination,
                    conflict,
                    break_hard_links=break_hard_links,
                    dest_root=target,
                    pinned_dest_id=pinned_dest_id,
                )
            except _HttpDestChangedError as exc:
                self.close_connection = True
                self.send_json(
                    {"ok": False, "code": "dest_changed", "error": str(exc), "current_dest_id": exc.current_dest_id},
                    HTTPStatus.CONFLICT,
                )
                return
            except _HttpPathConflictError as exc:
                self.close_connection = True
                self.send_json({"ok": False, "code": "path_conflict", "error": str(exc)}, HTTPStatus.CONFLICT)
                return
            except _HttpHardLinkSplitError as exc:
                self.send_json(
                    {"ok": False, "code": "hard_link_split", "error": str(exc), "hard_link_count": exc.hard_link_count},
                    HTTPStatus.CONFLICT,
                )
                return
            except ValueError as exc:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
                self.close_connection = True
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            except (BrokenPipeError, ConnectionResetError):
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
                self.close_connection = True
                return
            except OSError as exc:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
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
                unregister_staging_path(tmp_path)
            try:
                for p in sorted(touched_dirs, key=str):
                    self.broadcast_change("upload", p)
            finally:
                self._end_transfer()
