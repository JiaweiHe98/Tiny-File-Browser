"""Mutating JSON API endpoints for FileBrowserHandler."""

from __future__ import annotations

import contextlib
import errno
import hashlib
from http import HTTPStatus
import os
from pathlib import Path
import shutil
import stat as _stat
import sys
import unicodedata

from .fs import (
    _FS_ETAG_HASH_MAX_BYTES,
    _fs_active_staging_scope,
    _fs_check_batch_overlaps,
    _fs_move_context,
    _make_base_entry_rev,
    advisory_lock_fd,
    copy_file_verified,
    copy_tree_staged,
    display_path_for,
    entry_kind_from_mode,
    fsync_file_and_parent,
    get_dir_lock,
    inspect_text_bytes,
    make_coarse_entry_rev,
    make_content_rev,
    make_dir_id,
    make_entry_rev,
    make_etag,
    move_entry_no_clobber,
    plan_copy_operations,
    plan_move_operations,
    publish_file_no_clobber,
    reconstruct_text_bytes,
    rename_dir_no_clobber,
    resolve_browse_path,
    resolve_entry_path,
    rev_matches_entry,
    safe_child,
    web_path_for,
)
from .integrity import (
    BatchInodeTracker,
    CopyCoherenceError,
    CrossDevicePartialMoveError,
    HardLinkCrossVolumeUnsupportedError,
    NoClobberUnsupportedError,
    SecondaryDataUnsupportedError,
    StagingScope,
    _fs_is_coarse_timestamp_dev,
    close_fd_quiet,
    has_active_staging_in_dir,
    open_dir_fd,
    read_secondary_data,
    rmtree_staging_by_dir_fd,
    verify_open_file_sha256,
    verify_open_range_sha256,
    write_and_verify_secondary_data,
)


def _http_extract_expected_spec(expected_map: object, key: str) -> tuple[str, str]:
    if not isinstance(expected_map, dict):
        return "", ""
    item = expected_map.get(key)
    if isinstance(item, dict):
        return str(item.get("kind") or "").strip(), str(item.get("rev") or "").strip()
    if isinstance(item, str):
        return "", item.strip()
    return "", ""


def _http_lookup_expected(expected_map: object, rel_key: str, raw_key: str = "") -> tuple[str, str, str]:
    keys = (rel_key, raw_key, rel_key.lstrip("/")) if raw_key else (rel_key, rel_key.lstrip("/"))
    for k in keys:
        exp_kind, exp_rev = _http_extract_expected_spec(expected_map, k)
        if exp_kind or exp_rev:
            return exp_kind, exp_rev, k
    return "", "", rel_key


def _http_is_typed_rev_str(expected_map: object, key: str, exp_rev: str) -> bool:
    return (
        isinstance(expected_map, dict)
        and isinstance(expected_map.get(key), str)
        and exp_rev.startswith(("v1:file:", "v1:dir:", "v1:symlink:", "v1:other:"))
    )


def _http_is_quoted_etag(token: str) -> bool:
    """Return True if token looks like a strong or weak HTTP ETag rather than a TFB revision."""
    t = token.strip()
    if len(t) >= 2 and t.startswith('"') and t.endswith('"'):
        return True
    if len(t) >= 4 and (t.startswith('W/"') or t.startswith('w/"')) and t.endswith('"'):
        return True
    return False


def _http_stat_sig(st: os.stat_result) -> tuple[int, int, int, int, int]:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _http_dest_matches_id(root: Path, dest_raw: str, follow_symlinks: bool, pinned_dest_id: str) -> bool:
    dest_now = resolve_browse_path(root, dest_raw, follow_symlinks=follow_symlinks, encoded=False)
    if dest_now is None or not dest_now.is_dir():
        return False
    try:
        return make_dir_id(dest_now) == pinned_dest_id
    except (OSError, ValueError):
        return False


def _http_active_staging_conflict(st: os.stat_result, verb: str, name: str) -> tuple[str, str] | None:
    """Return (code, message) if an upload or copy/move/save operation is active inside this directory."""
    if not _stat.S_ISDIR(st.st_mode):
        return None
    active_kind = has_active_staging_in_dir(st)
    if active_kind == "upload":
        return ("active_upload_in_parent", f"cannot {verb} '{name}' while an upload is active inside it")
    if active_kind == "operation":
        return ("active_operation_in_parent", f"cannot {verb} '{name}' while a copy, move, or save operation is active inside it")
    return None


def _http_extract_rev_identity(exp_rev: str) -> tuple[str, int, int] | None:
    """Extract (kind, st_dev, st_ino) from a v1 revision token, or None if unparseable."""
    parts = exp_rev.split(":")
    if len(parts) < 4 or parts[0] != "v1" or parts[1] not in ("file", "dir", "symlink"):
        return None
    try:
        return (parts[1], int(parts[2], 16), int(parts[3], 16))
    except ValueError:
        return None


def _http_verify_entry_precondition(
    entry: Path,
    cur_lstat: os.stat_result,
    exp_kind: str,
    exp_rev: str,
    chunk_size: int,
    *,
    tracker: BatchInodeTracker | None = None,
    orig_st: os.stat_result | None = None,
    allow_probe: bool = False,
    force: bool = False,
) -> tuple[str, str, str, str] | None:
    """Verify (exp_kind, exp_rev) against cur_lstat.

    When force=True, still verifies identical (kind, st_dev, st_ino) to block
    swapped/replaced entries while permitting size/mtime/ctime drift on actively
    written files (such as live logs).
    """
    cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
    if exp_rev and _http_is_quoted_etag(exp_rev):
        return (
            "etag_not_revision",
            "download ETag cannot be used as a write revision token; supply a TFB revision token",
            cur_kind,
            make_entry_rev(entry, cur_lstat, allow_probe=allow_probe),
        )
    if exp_kind and exp_kind != cur_kind:
        return (
            "conflict",
            f"'{entry.name}' changed on disk; please refresh",
            cur_kind,
            make_entry_rev(entry, cur_lstat, allow_probe=allow_probe),
        )
    if cur_kind == "dir" and exp_rev.startswith(("v1:file:", "v1:symlink:")):
        return (
            "conflict",
            f"'{entry.name}' changed on disk; please refresh",
            cur_kind,
            make_entry_rev(entry, cur_lstat, allow_probe=allow_probe),
        )

    if force and exp_rev:
        ident = _http_extract_rev_identity(exp_rev)
        if ident is None or ident != (cur_kind, cur_lstat.st_dev, cur_lstat.st_ino):
            return (
                "conflict",
                f"'{entry.name}' was replaced on disk; please refresh",
                cur_kind,
                make_entry_rev(entry, cur_lstat, allow_probe=allow_probe),
            )
        return None

    eff_exp_rev = exp_rev
    if tracker is not None and orig_st is not None and cur_kind == "file" and exp_rev:
        if not tracker.matches_tracked_stat(orig_st, cur_lstat):
            return (
                "conflict",
                f"'{entry.name}' changed on disk; please refresh",
                cur_kind,
                make_entry_rev(entry, cur_lstat, allow_probe=allow_probe),
            )
        if tracker.current_expected_stat((cur_lstat.st_dev, cur_lstat.st_ino)) is not None:
            adjusted = tracker.adjusted_expected_rev(exp_rev, orig_st, cur_lstat)
            if adjusted is None:
                return (
                    "conflict",
                    f"'{entry.name}' changed on disk; please refresh",
                    cur_kind,
                    make_entry_rev(entry, cur_lstat, allow_probe=allow_probe),
                )
            eff_exp_rev = adjusted

    if cur_kind == "file" and eff_exp_rev:
        coarse = _fs_is_coarse_timestamp_dev(entry.parent, allow_probe=allow_probe)
        exp_is_content = eff_exp_rev.startswith("v1:file:") and eff_exp_rev.count(":") == 7
        exp_is_coarse = eff_exp_rev.startswith("v1:file:") and eff_exp_rev.count(":") == 8 and ":h:" in eff_exp_rev
        if coarse or exp_is_content or exp_is_coarse:
            if cur_lstat.st_size > _FS_ETAG_HASH_MAX_BYTES:
                if exp_is_content:
                    exp_base = ":".join(eff_exp_rev.split(":")[:7])
                    if exp_base != _make_base_entry_rev(entry, cur_lstat):
                        return (
                            "conflict",
                            f"'{entry.name}' changed on disk; please refresh",
                            cur_kind,
                            make_entry_rev(entry, cur_lstat, allow_probe=allow_probe),
                        )
                    fd = -1
                    try:
                        fd = os.open(str(entry), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                        with os.fdopen(fd, "rb") as f:
                            fd = -1
                            sha, st_after, stable = verify_open_file_sha256(f, chunk_size=chunk_size)
                    except OSError as exc:
                        close_fd_quiet(fd)
                        return ("conflict", f"cannot verify '{entry.name}': {exc}", cur_kind, make_entry_rev(entry, cur_lstat, allow_probe=allow_probe))
                    if not stable or _http_stat_sig(st_after) != _http_stat_sig(cur_lstat) or eff_exp_rev != make_content_rev(st_after, sha):
                        return (
                            "conflict",
                            f"'{entry.name}' changed on disk; please refresh",
                            cur_kind,
                            make_content_rev(st_after, sha) if stable else make_entry_rev(entry, st_after, allow_probe=allow_probe),
                        )
                    return None
                if coarse:
                    exp_base = ":".join(eff_exp_rev.split(":")[:7]) if eff_exp_rev.count(":") >= 6 else eff_exp_rev
                    if exp_base != _make_base_entry_rev(entry, cur_lstat):
                        return (
                            "conflict",
                            f"'{entry.name}' changed on disk; please refresh",
                            cur_kind,
                            make_entry_rev(entry, cur_lstat, allow_probe=allow_probe),
                        )
                    return None
            else:
                fd = -1
                try:
                    fd = os.open(str(entry), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as f:
                        fd = -1
                        sha, st_after, stable = verify_open_file_sha256(f, chunk_size=chunk_size)
                except OSError as exc:
                    close_fd_quiet(fd)
                    return ("conflict", f"cannot verify '{entry.name}': {exc}", cur_kind, make_entry_rev(entry, cur_lstat, allow_probe=allow_probe))
                cur_rev = make_coarse_entry_rev(st_after, sha) if (coarse and stable) else make_entry_rev(entry, st_after, allow_probe=allow_probe)
                if not stable or _http_stat_sig(st_after) != _http_stat_sig(cur_lstat):
                    return ("conflict", f"'{entry.name}' changed during validation; please refresh", cur_kind, cur_rev)
                if exp_is_content:
                    matched = eff_exp_rev == make_content_rev(st_after, sha)
                elif exp_is_coarse:
                    matched = eff_exp_rev == make_coarse_entry_rev(st_after, sha)
                elif coarse:
                    matched = False
                else:
                    matched = rev_matches_entry(eff_exp_rev, entry, st_after, sha)
                if not matched:
                    return ("conflict", f"'{entry.name}' changed on disk; please refresh", cur_kind, cur_rev)
                return None

    cur_rev = make_entry_rev(entry, cur_lstat, allow_probe=allow_probe)
    if eff_exp_rev and eff_exp_rev != cur_rev:
        return ("conflict", f"'{entry.name}' changed on disk; please refresh", cur_kind, cur_rev)
    return None


class _HttpWriteApiMixin:
    """Mutating JSON API endpoint handlers."""

    def _send_precondition_conflict(self, pre_err: tuple[str, str, str, str]) -> None:
        err_code, err_msg, cur_kind, cur_rev = pre_err
        self.send_json(
            {"ok": False, "code": err_code, "error": err_msg, "current_kind": cur_kind, "current_rev": cur_rev},
            HTTPStatus.CONFLICT,
        )

    def api_save_text(self) -> None:
        payload = self.read_json_body(max_bytes=self.cfg.max_save_body_bytes)
        if payload is None:
            return
        raw_path = str(payload.get("path", ""))
        content = payload.get("content")
        if not isinstance(content, str):
            self.send_json({"ok": False, "error": "content must be a string"}, HTTPStatus.BAD_REQUEST)
            return
        eol_raw = payload.get("eol") if "eol" in payload else None
        eol_val = str(eol_raw) if eol_raw is not None else None
        bom_val = bool(payload.get("bom", False))
        try:
            encoded = reconstruct_text_bytes(content, eol=eol_val, bom=bom_val)
        except UnicodeEncodeError:
            self.send_json({"ok": False, "error": "content contains invalid Unicode surrogates"}, HTTPStatus.BAD_REQUEST)
            return
        if len(encoded) > self.cfg.max_edit_bytes:
            self.send_json({"ok": False, "error": "file exceeds inline edit size limit"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return

        entry = resolve_entry_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
        if entry is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        try:
            lstat_res = entry.lstat()
        except FileNotFoundError:
            self.send_json({"ok": False, "error": "target must be an existing regular file"}, HTTPStatus.NOT_FOUND)
            return
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        if _stat.S_ISLNK(lstat_res.st_mode):
            self.send_json(
                {
                    "ok": False,
                    "code": "symlink_edit_blocked",
                    "error": "cannot edit through a symlink; open the target file directly",
                },
                HTTPStatus.FORBIDDEN,
            )
            return
        if not _stat.S_ISREG(lstat_res.st_mode):
            self.send_json({"ok": False, "error": "target must be an existing regular file"}, HTTPStatus.NOT_FOUND)
            return

        expected_rev = str(payload.get("expected_rev") or "").strip() or self.headers.get("If-Match", "").strip()
        if not expected_rev:
            self.send_json(
                {"ok": False, "code": "precondition_required", "error": "expected_rev or If-Match precondition is required"},
                HTTPStatus.PRECONDITION_REQUIRED,
            )
            return
        break_hard_links = bool(payload.get("break_hard_links", False))
        ignore_secondary_data = bool(payload.get("ignore_secondary_data", False))

        saved_ok = False
        self._begin_transfer()
        try:
            with get_dir_lock(entry.parent):
                read_fd = -1
                write_fd = -1
                verify_fd = -1
                try:
                    parent_st = entry.parent.stat()
                    read_fd = os.open(str(entry), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(read_fd, "rb") as cur_f:
                        read_fd = -1
                        st_before = os.fstat(cur_f.fileno())
                        if not _stat.S_ISREG(st_before.st_mode):
                            self.send_json({"ok": False, "error": "target must be an existing regular file"}, HTTPStatus.NOT_FOUND)
                            return
                        if st_before.st_size > self.cfg.max_edit_bytes:
                            self.send_json({"ok": False, "error": "file exceeds inline edit size limit"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                            return
                        cur_raw = cur_f.read(self.cfg.max_edit_bytes + 1)
                        st_cur = os.fstat(cur_f.fileno())
                        if len(cur_raw) != st_before.st_size or _http_stat_sig(st_before) != _http_stat_sig(st_cur):
                            self.send_json({"ok": False, "code": "file_changed", "error": "file changed during validation; please retry"}, HTTPStatus.CONFLICT)
                            return
                        cur_sha = hashlib.sha256(cur_raw).hexdigest()
                        if not verify_open_range_sha256(cur_f, 0, st_before.st_size, cur_sha, st_before, chunk_size=self.cfg.chunk_size):
                            self.send_json({"ok": False, "code": "file_changed", "error": "file changed during validation; please retry"}, HTTPStatus.CONFLICT)
                            return
                    cur_rev = make_content_rev(st_cur, cur_sha)
                    if _http_is_quoted_etag(expected_rev):
                        self.send_json(
                            {
                                "ok": False,
                                "code": "etag_not_revision",
                                "error": "download ETag cannot be used as a save revision token; supply a full-edit rev",
                                "current_rev": cur_rev,
                                "current_size": st_cur.st_size,
                            },
                            HTTPStatus.CONFLICT,
                        )
                        return
                    cur_info = inspect_text_bytes(cur_raw)
                    if cur_info["raw_binary"] or cur_info["lossy"]:
                        self.send_json(
                            {"ok": False, "code": "not_utf8_editable", "error": "file is binary or contains invalid UTF-8 bytes and cannot be edited safely"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    if cur_info["eol"] == "Mixed":
                        self.send_json(
                            {"ok": False, "code": "mixed_eol", "error": "file has mixed line endings and is read-only to preserve exact terminators"},
                            HTTPStatus.CONFLICT,
                        )
                        return
                    is_content_rev = expected_rev.startswith("v1:file:") and expected_rev.count(":") == 7
                    if not is_content_rev:
                        self.send_json(
                            {
                                "ok": False,
                                "code": "conflict",
                                "reason": "edit_baseline_required",
                                "error": "full-edit content revision is required to save",
                                "current_rev": cur_rev,
                                "current_size": st_cur.st_size,
                            },
                            HTTPStatus.CONFLICT,
                        )
                        return
                    if not rev_matches_entry(expected_rev, entry, st_cur, cur_sha, require_content=True):
                        self.send_json(
                            {
                                "ok": False,
                                "code": "conflict",
                                "error": "file changed on disk since you loaded it",
                                "current_rev": cur_rev,
                                "current_size": st_cur.st_size,
                            },
                            HTTPStatus.CONFLICT,
                        )
                        return
                    if st_cur.st_nlink > 1 and not break_hard_links:
                        self.send_json(
                            {
                                "ok": False,
                                "code": "hard_link_split",
                                "error": f"file has {st_cur.st_nlink} hard links; saving will break link sharing",
                                "hard_link_count": st_cur.st_nlink,
                                "current_rev": cur_rev,
                            },
                            HTTPStatus.CONFLICT,
                        )
                        return

                    orig_secondary = read_secondary_data(entry)
                    save_err: tuple[dict[str, object], HTTPStatus] | None = None
                    with StagingScope(
                        entry.parent,
                        root=self.root,
                        prefix=".tfb-tmp-",
                        is_dir=False,
                        kind="operation",
                        mode=0o600,
                    ) as scope:
                        write_fd = scope.open_file()
                        try:
                            with os.fdopen(write_fd, "wb") as out:
                                write_fd = -1
                                try:
                                    out.write(encoded)
                                    out.flush()
                                    scope.bind_inode(os.fstat(out.fileno()))
                                    try:
                                        write_and_verify_secondary_data(scope.path, orig_secondary, entry)
                                    except SecondaryDataUnsupportedError:
                                        if not ignore_secondary_data:
                                            raise
                                    if os.name == "posix":
                                        os.fchmod(out.fileno(), st_cur.st_mode & 0o777)
                                    fsync_file_and_parent(out.fileno(), entry.parent)
                                finally:
                                    try:
                                        out.flush()
                                    except OSError:
                                        pass
                                    try:
                                        scope.bind_inode(os.fstat(out.fileno()))
                                    except OSError:
                                        pass
                        except SecondaryDataUnsupportedError as exc:
                            if not scope.verify_parent_unchanged():
                                save_err = (
                                    {"ok": False, "code": "conflict", "error": "file or folder changed during save; draft preserved"},
                                    HTTPStatus.CONFLICT,
                                )
                            else:
                                save_err = (
                                    {
                                        "ok": False,
                                        "code": "secondary_data_unsupported",
                                        "error": str(exc),
                                        "failed_attrs": exc.failed_attrs,
                                        "failed_paths": [display_path_for(self.root, Path(p)) for p in exc.failed_paths],
                                    },
                                    HTTPStatus.CONFLICT,
                                )
                        finally:
                            close_fd_quiet(write_fd)

                        if save_err is None:
                            if not scope.verify_parent_unchanged():
                                save_err = (
                                    {"ok": False, "code": "conflict", "error": "file or folder changed during save; draft preserved"},
                                    HTTPStatus.CONFLICT,
                                )
                            else:
                                try:
                                    verify_fd = os.open(str(entry), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                                except FileNotFoundError:
                                    save_err = (
                                        {"ok": False, "code": "conflict", "error": "file or folder changed during save; draft preserved"},
                                        HTTPStatus.CONFLICT,
                                    )
                                if save_err is None:
                                    with os.fdopen(verify_fd, "rb") as verify_f:
                                        verify_fd = -1
                                        with advisory_lock_fd(verify_f.fileno()):
                                            if not scope.verify_parent_unchanged():
                                                save_err = (
                                                    {"ok": False, "code": "conflict", "error": "file or folder changed during save; draft preserved"},
                                                    HTTPStatus.CONFLICT,
                                                )
                                            else:
                                                try:
                                                    parent_after = entry.parent.stat()
                                                    entry_after = entry.lstat()
                                                except FileNotFoundError:
                                                    save_err = (
                                                        {"ok": False, "code": "conflict", "error": "file or folder changed during save; draft preserved"},
                                                        HTTPStatus.CONFLICT,
                                                    )
                                                if save_err is None:
                                                    verify_sha, verify_st, verify_stable = verify_open_file_sha256(verify_f, chunk_size=self.cfg.chunk_size)
                                                    try:
                                                        entry_after2 = entry.lstat()
                                                        sec_after = read_secondary_data(entry) if verify_stable else None
                                                    except FileNotFoundError:
                                                        save_err = (
                                                            {"ok": False, "code": "conflict", "error": "file or folder changed during save; draft preserved"},
                                                            HTTPStatus.CONFLICT,
                                                        )
                                                    if save_err is None:
                                                        if (
                                                            not scope.verify_parent_unchanged()
                                                            or (parent_after.st_dev, parent_after.st_ino) != (parent_st.st_dev, parent_st.st_ino)
                                                            or not _stat.S_ISREG(entry_after.st_mode)
                                                            or not _stat.S_ISREG(entry_after2.st_mode)
                                                            or _http_stat_sig(entry_after) != _http_stat_sig(st_cur)
                                                            or _http_stat_sig(verify_st) != _http_stat_sig(st_cur)
                                                            or _http_stat_sig(entry_after2) != _http_stat_sig(st_cur)
                                                            or not verify_stable
                                                            or verify_sha != cur_sha
                                                            or sec_after != orig_secondary
                                                            or (verify_st.st_nlink > 1 and not break_hard_links)
                                                        ):
                                                            save_err = (
                                                                {
                                                                    "ok": False,
                                                                    "code": "conflict",
                                                                    "error": "file or folder changed during save; draft preserved",
                                                                    "current_rev": make_content_rev(verify_st, verify_sha) if verify_stable else make_entry_rev(entry, verify_st, allow_probe=False),
                                                                    "current_size": verify_st.st_size,
                                                                },
                                                                HTTPStatus.CONFLICT,
                                                            )
                                                        else:
                                                            try:
                                                                os.replace(scope.path, entry)
                                                                scope.commit_published()
                                                                saved_ok = True
                                                            except OSError:
                                                                if not scope.verify_parent_unchanged():
                                                                    save_err = (
                                                                        {"ok": False, "code": "conflict", "error": "file or folder changed during save; draft preserved"},
                                                                        HTTPStatus.CONFLICT,
                                                                    )
                                                                else:
                                                                    raise
                    if save_err is None:
                        new_st = entry.lstat()
                        new_sha = hashlib.sha256(encoded).hexdigest()
                except FileNotFoundError:
                    self.send_json({"ok": False, "error": "target must be an existing regular file"}, HTTPStatus.NOT_FOUND)
                    return
                except OSError as exc:
                    for open_fd in (read_fd, write_fd, verify_fd):
                        close_fd_quiet(open_fd)
                    self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
                    return

            if save_err is not None:
                self.send_json(save_err[0], save_err[1])
                return

            self.send_json({
                "ok": True,
                "path": display_path_for(self.root, entry),
                "size": len(encoded),
                "rev": make_content_rev(new_st, new_sha),
                "etag": make_etag(new_st, content_sha256=new_sha),
            })
        finally:
            try:
                if saved_ok:
                    self.broadcast_change("save", entry.parent)
            finally:
                self._end_transfer()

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
            self.send_json({"ok": False, "error": "folder name must be a plain name without slashes or leading/trailing whitespace"}, HTTPStatus.BAD_REQUEST)
            return
        if destination.exists() or destination.is_symlink():
            self.send_json({"ok": False, "error": "a file or folder with that name already exists"}, HTTPStatus.CONFLICT)
            return
        created = False
        self._begin_transfer()
        try:
            try:
                destination.mkdir(parents=False, exist_ok=False)
                created = True
            except OSError as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
                return
            self.send_json({"ok": True, "path": display_path_for(self.root, destination), "href": web_path_for(self.root, destination)})
        finally:
            try:
                if created:
                    self.broadcast_change("mkdir", parent)
            finally:
                self._end_transfer()

    def api_rename(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        raw_path = str(payload.get("path", ""))
        new_name = str(payload.get("new_name", payload.get("name", "")))
        exp_rev = str(payload.get("expected_rev") or "").strip() or self.headers.get("If-Match", "").strip()
        exp_kind = str(payload.get("expected_kind") or "").strip()
        force = bool(payload.get("force", False))
        entry = resolve_entry_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
        if entry is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not entry.exists() and not entry.is_symlink():
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
            return
        self._perform_rename(entry, new_name, expected_rev=exp_rev, expected_kind=exp_kind, force=force)

    def _perform_rename(
        self,
        entry: Path,
        new_name: str,
        expected_rev: str = "",
        expected_kind: str = "",
        force: bool = False,
    ) -> None:
        if entry == self.root:
            self.send_json({"ok": False, "error": "cannot rename the browse root"}, HTTPStatus.BAD_REQUEST)
            return
        destination = safe_child(entry.parent, new_name)
        if destination is None:
            self.send_json({"ok": False, "error": "new name must be a plain file or folder name without slashes or leading/trailing whitespace"}, HTTPStatus.BAD_REQUEST)
            return

        renamed = False
        self._begin_transfer()
        try:
            with get_dir_lock(entry.parent):
                try:
                    cur_lstat = entry.lstat()
                except FileNotFoundError:
                    self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
                    return
                except OSError as exc:
                    self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
                    return
                pre_err = _http_verify_entry_precondition(
                    entry, cur_lstat, expected_kind, expected_rev, self.cfg.chunk_size, force=force
                )
                if pre_err is not None:
                    self._send_precondition_conflict(pre_err)
                    return
                if not expected_rev or not expected_kind:
                    missing = "expected_rev or If-Match" if not expected_rev else "expected_kind"
                    self.send_json(
                        {"ok": False, "code": "precondition_required", "error": f"{missing} precondition is required"},
                        HTTPStatus.PRECONDITION_REQUIRED,
                    )
                    return
                active_err = _http_active_staging_conflict(cur_lstat, "rename", entry.name)
                if active_err is not None:
                    self.send_json(
                        {"ok": False, "code": active_err[0], "error": active_err[1]},
                        HTTPStatus.CONFLICT,
                    )
                    return

                case_only = False
                try:
                    dest_lstat = destination.lstat()
                    same_inode = (
                        entry.name != destination.name
                        and dest_lstat.st_dev == cur_lstat.st_dev
                        and dest_lstat.st_ino == cur_lstat.st_ino
                    )
                    if same_inode:
                        src_nfc = unicodedata.normalize("NFC", entry.name)
                        dst_nfc = unicodedata.normalize("NFC", destination.name)
                        fold_match = src_nfc != dst_nfc and src_nfc.casefold() == dst_nfc.casefold()
                        dest_literal_exists = True
                        if fold_match:
                            try:
                                with os.scandir(entry.parent) as scanner:
                                    dest_literal_exists = any(d.name == destination.name for d in scanner)
                            except OSError:
                                dest_literal_exists = True
                        if fold_match and not dest_literal_exists:
                            case_only = True
                    if not case_only:
                        self.send_json(
                            {"ok": False, "code": "conflict", "error": "a file or folder with that name already exists"},
                            HTTPStatus.CONFLICT,
                        )
                        return
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
                    return

                try:
                    if case_only:
                        with StagingScope(
                            entry.parent,
                            root=self.root,
                            prefix=".tfb-tmp-ren-",
                            is_dir=_stat.S_ISDIR(cur_lstat.st_mode),
                            kind="operation",
                            defer_create=True,
                        ) as scope:
                            entry.rename(scope.path)
                            try:
                                scope.bind_inode(scope.path.lstat())
                            except OSError:
                                pass
                            try:
                                if _stat.S_ISDIR(cur_lstat.st_mode):
                                    rename_dir_no_clobber(scope.path, destination)
                                else:
                                    move_entry_no_clobber(scope.path, destination)
                                scope.commit_published()
                            except BaseException:
                                try:
                                    scope.path.rename(entry)
                                finally:
                                    # Never let StagingScope.__exit__ delete the user's real renamed entry.
                                    scope.commit_published()
                                raise
                    else:
                        if _stat.S_ISDIR(cur_lstat.st_mode):
                            rename_dir_no_clobber(entry, destination)
                        else:
                            move_entry_no_clobber(entry, destination)
                    renamed = True
                    new_rev = make_entry_rev(destination, allow_probe=False)
                except FileExistsError:
                    self.send_json(
                        {"ok": False, "code": "conflict", "error": "a file or folder with that name already exists"},
                        HTTPStatus.CONFLICT,
                    )
                    return
                except NoClobberUnsupportedError as exc:
                    self.send_json(
                        {"ok": False, "code": "no_clobber_unsupported", "error": str(exc)},
                        HTTPStatus.CONFLICT,
                    )
                    return
                except OSError as exc:
                    self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
                    return

            self.send_json({
                "ok": True,
                "path": web_path_for(self.root, destination),
                "display_path": display_path_for(self.root, destination),
                "rev": new_rev,
            })
        finally:
            try:
                if renamed:
                    self.broadcast_change("rename", entry.parent)
            finally:
                self._end_transfer()

    def api_move(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        sources_raw = payload.get("sources")
        dest_raw = str(payload.get("destination", ""))
        expected_map = payload.get("expected")
        expected_dest_id = str(payload.get("expected_dest_id") or "").strip()
        force = bool(payload.get("force", False))
        ignore_secondary_data = bool(payload.get("ignore_secondary_data", False))
        break_hard_links = bool(payload.get("break_hard_links", False))
        if not isinstance(sources_raw, list) or not sources_raw:
            self.send_json({"ok": False, "error": "sources must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        dest_dir = resolve_browse_path(self.root, dest_raw, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
        if dest_dir is None:
            self.send_json({"ok": False, "error": "destination is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not dest_dir.exists() or not dest_dir.is_dir():
            self.send_json({"ok": False, "error": "destination must be an existing directory"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            cur_dest_id = make_dir_id(dest_dir)
        except (OSError, ValueError):
            self.send_json({"ok": False, "error": "destination must be an existing directory"}, HTTPStatus.BAD_REQUEST)
            return
        if expected_dest_id and expected_dest_id != cur_dest_id:
            self.send_json(
                {
                    "ok": False,
                    "code": "dest_changed",
                    "error": "destination folder changed on disk; please re-select destination",
                    "current_dest_id": cur_dest_id,
                },
                HTTPStatus.CONFLICT,
            )
            return
        pinned_dest_id = expected_dest_id or cur_dest_id

        operations, err = plan_move_operations(
            self.root,
            dest_dir,
            sources_raw,
            follow_symlinks=self.cfg.follow_symlinks,
            encoded=False,
        )
        if err is not None:
            code, message = err
            body: dict[str, object] = {"ok": False, "error": message}
            if code == int(HTTPStatus.CONFLICT):
                body["code"] = "conflict"
            self.send_json(body, HTTPStatus(code))
            return

        raw_key_by_display: dict[str, str] = {}
        for raw in sources_raw:
            raw_str = str(raw)
            ent = resolve_entry_path(self.root, raw_str, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
            if ent is not None:
                raw_key_by_display[display_path_for(self.root, ent)] = raw_str

        op_specs: list[tuple[Path, Path, str, str, os.stat_result]] = []
        preflight_stats: list[tuple[Path, os.stat_result]] = []
        for entry, target in operations:
            rel_key = display_path_for(self.root, entry)
            exp_kind, exp_rev, _ = _http_lookup_expected(expected_map, rel_key, raw_key_by_display.get(rel_key, ""))
            try:
                cur_lstat = entry.lstat()
            except FileNotFoundError:
                self.send_json({"ok": False, "code": "conflict", "error": f"'{entry.name}' no longer exists"}, HTTPStatus.CONFLICT)
                return
            pre_err = _http_verify_entry_precondition(entry, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size, force=force)
            if pre_err is not None:
                self._send_precondition_conflict(pre_err)
                return
            if not exp_rev or not exp_kind:
                self.send_json(
                    {"ok": False, "code": "precondition_required", "error": f"expected kind and rev preconditions are required for '{entry.name}'"},
                    HTTPStatus.PRECONDITION_REQUIRED,
                )
                return
            active_err = _http_active_staging_conflict(cur_lstat, "move", entry.name)
            if active_err is not None:
                self.send_json(
                    {"ok": False, "code": active_err[0], "error": active_err[1]},
                    HTTPStatus.CONFLICT,
                )
                return
            op_specs.append((entry, target, exp_kind, exp_rev, cur_lstat))
            if _stat.S_ISREG(cur_lstat.st_mode):
                preflight_stats.append((entry, cur_lstat))
        if not expected_dest_id:
            self.send_json(
                {"ok": False, "code": "precondition_required", "error": "expected_dest_id precondition is required"},
                HTTPStatus.PRECONDITION_REQUIRED,
            )
            return

        tracker = BatchInodeTracker(preflight_stats)
        tainted_inodes: set[tuple[int, int]] = set()
        moved: list[str] = []
        results: list[dict[str, object]] = []
        touched_parents: set[Path] = set()
        err_state: dict[str, object] = {}
        self._begin_transfer()
        try:
            for idx, (entry, target, exp_kind, exp_rev, orig_lstat) in enumerate(op_specs):
                src_disp = display_path_for(self.root, entry)
                dst_disp = display_path_for(self.root, target)
                src_parent = entry.parent
                lock_dirs = sorted({src_parent, dest_dir}, key=lambda p: os.path.normcase(os.path.abspath(str(p))))

                def _fail_move(
                    status: HTTPStatus,
                    code: str,
                    msg: str,
                    item_status: str = "conflict",
                    dest_disp: str = dst_disp,
                    extra: dict[str, object] | None = None,
                    item_extra: dict[str, object] | None = None,
                ) -> None:
                    err_state["status"] = status
                    err_state["code"] = code
                    err_state["error"] = msg
                    if extra:
                        err_state.update(extra)
                    row: dict[str, object] = {"source": src_disp, "destination": dest_disp, "status": item_status, "error": msg}
                    if item_extra:
                        row.update(item_extra)
                    results.append(row)
                    results.extend(
                        {"source": display_path_for(self.root, re), "destination": display_path_for(self.root, rt), "status": "unattempted"}
                        for re, rt, _rk, _rr, _rst in op_specs[idx + 1 :]
                    )

                try:
                    with contextlib.ExitStack() as stack:
                        for ldir in lock_dirs:
                            stack.enter_context(get_dir_lock(ldir))
                        if not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id):
                            _fail_move(HTTPStatus.CONFLICT, "dest_changed", "destination folder changed on disk; move stopped")
                            break
                        try:
                            cur_lstat = entry.lstat()
                        except FileNotFoundError:
                            _fail_move(HTTPStatus.CONFLICT, "conflict", f"'{entry.name}' no longer exists")
                            break
                        if not force and (
                            (_stat.S_ISREG(cur_lstat.st_mode) and (cur_lstat.st_dev, cur_lstat.st_ino) in tainted_inodes)
                            or (_stat.S_ISREG(orig_lstat.st_mode) and (orig_lstat.st_dev, orig_lstat.st_ino) in tainted_inodes)
                        ):
                            cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
                            _fail_move(
                                HTTPStatus.CONFLICT,
                                "conflict",
                                f"'{entry.name}' changed on disk; please refresh",
                                item_extra={"current_kind": cur_kind, "current_rev": make_entry_rev(entry, cur_lstat, allow_probe=False)},
                            )
                            break
                        pre_err = _http_verify_entry_precondition(
                            entry,
                            cur_lstat,
                            exp_kind,
                            exp_rev,
                            self.cfg.chunk_size,
                            tracker=tracker,
                            orig_st=orig_lstat,
                            force=force,
                        )
                        if pre_err is not None:
                            ec, em, ck, cr = pre_err
                            _fail_move(HTTPStatus.CONFLICT, ec, em, item_extra={"current_kind": ck, "current_rev": cr})
                            break
                        active_err = _http_active_staging_conflict(cur_lstat, "move", entry.name)
                        if active_err is not None:
                            _fail_move(HTTPStatus.CONFLICT, active_err[0], active_err[1])
                            break
                        with _fs_move_context(
                            self.root,
                            self.cfg.chunk_size,
                            ignore_secondary_data=ignore_secondary_data,
                            break_hard_links=break_hard_links,
                        ):
                            move_entry_no_clobber(entry, target)
                        if _stat.S_ISREG(cur_lstat.st_mode):
                            ino_key = (cur_lstat.st_dev, cur_lstat.st_ino)
                            rem_sibs = [
                                re
                                for re, _rt, _rk, _rr, rst in op_specs[idx + 1 :]
                                if _stat.S_ISREG(rst.st_mode) and (rst.st_dev, rst.st_ino) == ino_key
                            ]
                            if rem_sibs:
                                same_inode_moved = False
                                try:
                                    tgt_st = target.lstat()
                                    same_inode_moved = _stat.S_ISREG(tgt_st.st_mode) and (tgt_st.st_dev, tgt_st.st_ino) == ino_key
                                except OSError:
                                    pass
                                delta = 0 if same_inode_moved else -1
                                recorded = False
                                for rem_sib in rem_sibs:
                                    if tracker.record_self_mutation(ino_key, rem_sib, delta):
                                        recorded = True
                                        break
                                if not recorded:
                                    tainted_inodes.add(ino_key)
                except HardLinkCrossVolumeUnsupportedError as exc:
                    hl_hint = "Use Copy to create independent copies on storage without hard-link support."
                    hl_extra: dict[str, object] = {
                        "groups": exc.groups,
                        "hard_link_groups": exc.groups,
                        "hint": hl_hint,
                    }
                    _fail_move(
                        HTTPStatus.CONFLICT,
                        "hard_link_cross_volume_unsupported",
                        str(exc),
                        extra=hl_extra,
                        item_extra=hl_extra,
                    )
                    break
                except CrossDevicePartialMoveError as exc:
                    touched_parents.add(src_parent)
                    touched_parents.add(dest_dir)
                    ret_disp = [display_path_for(self.root, Path(p)) for p in exc.retained_sources]
                    ext: dict[str, object] = {
                        "hint": "Compare retained source items against the published destination before retrying or deleting.",
                    }
                    if ret_disp:
                        ext["retained_sources"] = ret_disp
                    _fail_move(HTTPStatus.CONFLICT, "partial_source_retained", str(exc), "partial_source_retained", display_path_for(self.root, exc.destination), ext, ext)
                    break
                except SecondaryDataUnsupportedError as exc:
                    sd_paths = [display_path_for(self.root, Path(p)) for p in exc.failed_paths]
                    sd_extra: dict[str, object] = {"failed_attrs": exc.failed_attrs, "failed_paths": sd_paths}
                    _fail_move(HTTPStatus.CONFLICT, "secondary_data_unsupported", str(exc), extra=sd_extra, item_extra=sd_extra)
                    break
                except NoClobberUnsupportedError as exc:
                    _fail_move(HTTPStatus.CONFLICT, "no_clobber_unsupported", str(exc))
                    break
                except CopyCoherenceError as exc:
                    _fail_move(HTTPStatus.CONFLICT, "file_changed", str(exc))
                    break
                except FileExistsError as exc:
                    _fail_move(HTTPStatus.CONFLICT, "conflict", str(exc) or "destination already exists", "failed")
                    break
                except ValueError as exc:
                    _fail_move(HTTPStatus.BAD_REQUEST, "", str(exc), "failed")
                    break
                except OSError as exc:
                    if exc.errno == errno.ESTALE:
                        _fail_move(HTTPStatus.CONFLICT, "dest_changed", "destination folder changed on disk; move stopped")
                    else:
                        _fail_move(HTTPStatus.FORBIDDEN, "", str(exc), "failed")
                    break
                touched_parents.add(src_parent)
                touched_parents.add(dest_dir)
                moved.append(dst_disp)
                results.append({"source": src_disp, "destination": dst_disp, "status": "completed"})
            if err_state:
                err_status = err_state.pop("status")
                err_code = err_state.pop("code", "")
                err_body: dict[str, object] = {"ok": False, "moved": moved, "count": len(moved), "results": results}
                err_body.update(err_state)
                if err_code:
                    err_body["code"] = err_code
                self.send_json(err_body, err_status)  # type: ignore[arg-type]
            else:
                self.send_json({"ok": True, "moved": moved, "count": len(moved), "results": results})
        finally:
            try:
                for parent in sorted(touched_parents, key=str):
                    self.broadcast_change("move", parent)
            finally:
                self._end_transfer()

    def api_copy(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        sources_raw = payload.get("sources")
        dest_raw = str(payload.get("destination", ""))
        expected_map = payload.get("expected")
        expected_dest_id = str(payload.get("expected_dest_id") or "").strip()
        ignore_secondary_data = bool(payload.get("ignore_secondary_data", False))
        if not isinstance(sources_raw, list) or not sources_raw:
            self.send_json({"ok": False, "error": "sources must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        dest_dir = resolve_browse_path(self.root, dest_raw, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
        if dest_dir is None:
            self.send_json({"ok": False, "error": "destination is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not dest_dir.exists() or not dest_dir.is_dir():
            self.send_json({"ok": False, "error": "destination must be an existing directory"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            cur_dest_id = make_dir_id(dest_dir)
        except (OSError, ValueError):
            self.send_json({"ok": False, "error": "destination must be an existing directory"}, HTTPStatus.BAD_REQUEST)
            return
        if expected_dest_id and expected_dest_id != cur_dest_id:
            self.send_json(
                {
                    "ok": False,
                    "code": "dest_changed",
                    "error": "destination folder changed on disk; please re-select destination",
                    "current_dest_id": cur_dest_id,
                },
                HTTPStatus.CONFLICT,
            )
            return
        pinned_dest_id = expected_dest_id or cur_dest_id

        raw_key_by_display: dict[str, str] = {}
        if expected_map is not None:
            for raw in sources_raw:
                raw_str = str(raw)
                ent = resolve_entry_path(self.root, raw_str, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
                if ent is None or (not ent.exists() and not ent.is_symlink()):
                    continue
                rel_key = display_path_for(self.root, ent)
                raw_key_by_display[rel_key] = raw_str
                exp_kind, exp_rev, _ = _http_lookup_expected(expected_map, rel_key, raw_str)
                try:
                    cur_lstat = ent.lstat()
                except FileNotFoundError:
                    self.send_json({"ok": False, "code": "conflict", "error": f"'{ent.name}' no longer exists"}, HTTPStatus.CONFLICT)
                    return
                if exp_kind or exp_rev:
                    pre_err = _http_verify_entry_precondition(
                        ent, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size, allow_probe=False
                    )
                    if pre_err is not None:
                        self._send_precondition_conflict(pre_err)
                        return

        entries, err = plan_copy_operations(self.root, dest_dir, sources_raw, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
        if err is not None:
            code, message = err
            self.send_json({"ok": False, "error": message}, HTTPStatus(code))
            return

        copy_specs: list[tuple[Path, str, str]] = []
        for entry in entries:
            try:
                cur_lstat = entry.lstat()
            except FileNotFoundError:
                self.send_json({"ok": False, "code": "conflict", "error": f"'{entry.name}' no longer exists"}, HTTPStatus.CONFLICT)
                return
            rel_key = display_path_for(self.root, entry)
            exp_kind, exp_rev, _ = _http_lookup_expected(expected_map, rel_key, raw_key_by_display.get(rel_key, ""))
            if exp_kind or exp_rev:
                pre_err = _http_verify_entry_precondition(
                    entry, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size, allow_probe=False
                )
                if pre_err is not None:
                    self._send_precondition_conflict(pre_err)
                    return
            if not exp_rev or not exp_kind:
                self.send_json(
                    {"ok": False, "code": "precondition_required", "error": f"expected kind and rev preconditions are required for '{entry.name}'"},
                    HTTPStatus.PRECONDITION_REQUIRED,
                )
                return
            copy_specs.append((entry, exp_kind, exp_rev))
        if not expected_dest_id:
            self.send_json(
                {"ok": False, "code": "precondition_required", "error": "expected_dest_id precondition is required"},
                HTTPStatus.PRECONDITION_REQUIRED,
            )
            return

        copied: list[str] = []
        results: list[dict[str, object]] = []
        err_state: dict[str, object] = {}
        self._begin_transfer()
        try:
            for idx, (entry, pin_kind, pin_rev) in enumerate(copy_specs):
                src_disp = display_path_for(self.root, entry)

                def _fail_copy(
                    status: HTTPStatus,
                    code: str,
                    msg: str,
                    item_status: str = "conflict",
                    extra: dict[str, object] | None = None,
                    item_extra: dict[str, object] | None = None,
                ) -> None:
                    err_state["status"] = status
                    err_state["code"] = code
                    err_state["error"] = msg
                    if extra:
                        err_state.update(extra)
                    row: dict[str, object] = {"source": src_disp, "status": item_status, "error": msg}
                    if item_extra:
                        row.update(item_extra)
                    results.append(row)
                    results.extend({"source": display_path_for(self.root, rem), "status": "unattempted"} for rem, _rk, _rr in copy_specs[idx + 1 :])

                if not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id):
                    _fail_copy(HTTPStatus.CONFLICT, "dest_changed", "destination folder changed on disk; copy stopped")
                    break
                try:
                    cur_lstat = entry.lstat()
                except FileNotFoundError:
                    _fail_copy(HTTPStatus.CONFLICT, "conflict", f"'{entry.name}' no longer exists")
                    break
                pre_err = _http_verify_entry_precondition(
                    entry, cur_lstat, pin_kind, pin_rev, self.cfg.chunk_size, allow_probe=False
                )
                if pre_err is not None:
                    ec, em, ck, cr = pre_err
                    _fail_copy(HTTPStatus.CONFLICT, ec, em, item_extra={"current_kind": ck, "current_rev": cr})
                    break
                try:
                    if pin_kind == "symlink" or _stat.S_ISLNK(cur_lstat.st_mode):
                        link_target = os.readlink(entry)
                        with get_dir_lock(dest_dir):
                            if not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id):
                                _fail_copy(HTTPStatus.CONFLICT, "dest_changed", "destination folder changed on disk; copy stopped")
                                break
                            base = dest_dir / entry.name
                            stem, suffix = base.stem, base.suffix
                            for cidx in range(0, 10000):
                                cand = base if cidx == 0 else base.with_name(f"{stem} ({cidx}){suffix}")
                                try:
                                    os.symlink(link_target, cand)
                                    target = cand
                                    break
                                except FileExistsError:
                                    continue
                            else:
                                raise OSError(f"cannot choose a unique name for {entry.name}")
                    elif pin_kind == "dir" and _stat.S_ISDIR(cur_lstat.st_mode):
                        if not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id):
                            _fail_copy(HTTPStatus.CONFLICT, "dest_changed", "destination folder changed on disk; copy stopped")
                            break
                        with _fs_move_context(self.root, self.cfg.chunk_size, ignore_secondary_data=ignore_secondary_data):
                            target = copy_tree_staged(
                                entry,
                                dest_dir,
                                entry.name,
                                allow_rename=True,
                                strict_no_clobber=True,
                                chunk_size=self.cfg.chunk_size,
                                root=self.root,
                            )
                    else:
                        with StagingScope(
                            dest_dir,
                            root=self.root,
                            prefix=".tfb-tmp-",
                            is_dir=False,
                            kind="operation",
                            mode=0o600,
                            defer_create=True,
                        ) as scope:
                            try:
                                with _fs_move_context(self.root, self.cfg.chunk_size, ignore_secondary_data=ignore_secondary_data):
                                    _st, _sha, _sec, _tmp_ino = copy_file_verified(
                                        entry,
                                        scope.path,
                                        chunk_size=self.cfg.chunk_size,
                                        expected_st=cur_lstat,
                                        max_retries=0,
                                        register_staging=True,
                                        parent_fd=scope.parent_fd,
                                        staged_name=scope.name,
                                        manage_staging=False,
                                    )
                                scope.bind_inode(scope.path.lstat())
                                if scope.parent_fd >= 0:
                                    try:
                                        os.fsync(scope.parent_fd)
                                    except OSError:
                                        pass
                                published: Path | None = None
                                with get_dir_lock(dest_dir):
                                    if (
                                        not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id)
                                        or not scope.verify_parent_unchanged()
                                    ):
                                        _fail_copy(HTTPStatus.CONFLICT, "dest_changed", "destination folder changed on disk; copy stopped")
                                        break
                                    with _fs_active_staging_scope(scope):
                                        published = publish_file_no_clobber(scope.path, dest_dir / entry.name, conflict="rename")
                                    if published is not None:
                                        scope.commit_published()
                                if published is None:
                                    raise OSError(f"cannot copy {entry.name}")
                                target = published
                            except OSError as exc:
                                if not scope.verify_parent_unchanged() and (
                                    isinstance(exc, SecondaryDataUnsupportedError)
                                    or exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ESTALE)
                                ):
                                    raise OSError(errno.ESTALE, "destination folder changed on disk") from exc
                                raise
                except CopyCoherenceError as exc:
                    _fail_copy(HTTPStatus.CONFLICT, "file_changed", str(exc))
                    break
                except SecondaryDataUnsupportedError as exc:
                    sd_paths = [display_path_for(self.root, Path(p)) for p in exc.failed_paths]
                    sd_extra_c: dict[str, object] = {"failed_attrs": exc.failed_attrs, "failed_paths": sd_paths}
                    _fail_copy(HTTPStatus.CONFLICT, "secondary_data_unsupported", str(exc), extra=sd_extra_c, item_extra=sd_extra_c)
                    break
                except NoClobberUnsupportedError as exc:
                    _fail_copy(HTTPStatus.CONFLICT, "no_clobber_unsupported", str(exc))
                    break
                except ValueError as exc:
                    _fail_copy(HTTPStatus.BAD_REQUEST, "", str(exc), "failed")
                    break
                except OSError as exc:
                    if exc.errno == errno.ESTALE:
                        _fail_copy(HTTPStatus.CONFLICT, "dest_changed", "destination folder changed on disk; copy stopped")
                    else:
                        _fail_copy(HTTPStatus.FORBIDDEN, "", str(exc), "failed")
                    break
                dst_disp = display_path_for(self.root, target)
                copied.append(dst_disp)
                results.append({"source": src_disp, "destination": dst_disp, "status": "completed"})
            if err_state:
                err_status = err_state.pop("status")
                err_code = err_state.pop("code", "")
                err_body_c: dict[str, object] = {"ok": False, "copied": copied, "count": len(copied), "results": results}
                err_body_c.update(err_state)
                if err_code:
                    err_body_c["code"] = err_code
                self.send_json(err_body_c, err_status)  # type: ignore[arg-type]
            else:
                self.send_json({"ok": True, "copied": copied, "count": len(copied), "results": results})
        finally:
            try:
                if copied:
                    self.broadcast_change("copy", dest_dir)
            finally:
                self._end_transfer()

    def api_delete(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        paths_raw = payload.get("paths")
        expected_map = payload.get("expected")
        force = bool(payload.get("force", False))
        if not isinstance(paths_raw, list) or not paths_raw:
            self.send_json({"ok": False, "error": "paths must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        entries: list[Path] = []
        expected_specs: list[tuple[str, str]] = []
        typed_str_flags: list[bool] = []
        for raw in paths_raw:
            raw_str = str(raw)
            entry = resolve_entry_path(self.root, raw_str, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
            if entry is None:
                self.send_json({"ok": False, "error": f"path is outside the browse root: {raw}"}, HTTPStatus.FORBIDDEN)
                return
            if not entry.exists() and not entry.is_symlink():
                self.send_json({"ok": False, "error": f"path does not exist: {raw}"}, HTTPStatus.NOT_FOUND)
                return
            entries.append(entry)
            exp_kind, exp_rev, matched_key = _http_lookup_expected(expected_map, display_path_for(self.root, entry), raw_str)
            expected_specs.append((exp_kind, exp_rev))
            typed_str_flags.append(_http_is_typed_rev_str(expected_map, matched_key, exp_rev))
        self._perform_delete(entries, expected_specs=expected_specs, typed_string_kinds=typed_str_flags, force=force)

    def _perform_delete(
        self,
        entries: list[Path],
        expected_specs: list[tuple[str, str]] | None = None,
        typed_string_kinds: list[bool] | None = None,
        force: bool = False,
    ) -> None:
        specs = expected_specs if (expected_specs is not None and len(expected_specs) == len(entries)) else [("", "")] * len(entries)
        typed_flags = typed_string_kinds if (typed_string_kinds is not None and len(typed_string_kinds) == len(entries)) else [False] * len(entries)
        for entry in entries:
            if entry == self.root:
                self.send_json({"ok": False, "error": "cannot delete the browse root"}, HTTPStatus.BAD_REQUEST)
                return
        overlap_err = _fs_check_batch_overlaps(entries, "delete")
        if overlap_err is not None:
            code, message = overlap_err
            self.send_json({"ok": False, "error": message}, HTTPStatus(code))
            return
        orig_stats: list[os.stat_result] = []
        preflight_stats: list[tuple[Path, os.stat_result]] = []
        for entry, (exp_kind, exp_rev), has_typed_str_kind in zip(entries, specs, typed_flags):
            try:
                cur_lstat = entry.lstat()
            except FileNotFoundError:
                self.send_json({"ok": False, "code": "conflict", "error": f"'{entry.name}' no longer exists"}, HTTPStatus.CONFLICT)
                return
            pre_err = _http_verify_entry_precondition(entry, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size, force=force)
            if pre_err is not None:
                self._send_precondition_conflict(pre_err)
                return
            if not exp_rev or (not exp_kind and not has_typed_str_kind):
                self.send_json(
                    {"ok": False, "code": "precondition_required", "error": f"expected kind and rev preconditions are required for '{entry.name}'"},
                    HTTPStatus.PRECONDITION_REQUIRED,
                )
                return
            active_err = _http_active_staging_conflict(cur_lstat, "delete", entry.name)
            if active_err is not None:
                self.send_json(
                    {"ok": False, "code": active_err[0], "error": active_err[1]},
                    HTTPStatus.CONFLICT,
                )
                return
            orig_stats.append(cur_lstat)
            if _stat.S_ISREG(cur_lstat.st_mode):
                preflight_stats.append((entry, cur_lstat))

        tracker = BatchInodeTracker(preflight_stats)
        tainted_inodes: set[tuple[int, int]] = set()
        touched_parents: set[Path] = set()
        results: list[dict[str, object]] = []
        deleted = 0
        err_state: dict[str, object] = {}
        self._begin_transfer()
        try:
            for idx, (entry, (exp_kind, exp_rev)) in enumerate(zip(entries, specs)):
                src_disp = display_path_for(self.root, entry)

                def _fail_del(status: HTTPStatus, msg: str, code: str = "", extra: dict[str, object] | None = None) -> None:
                    results.append({"source": src_disp, "status": "failed", "error": msg})
                    results.extend({"source": display_path_for(self.root, rem), "status": "unattempted"} for rem in entries[idx + 1 :])
                    body: dict[str, object] = {"ok": False, "error": msg, "deleted": deleted, "results": results}
                    if code:
                        body["code"] = code
                    if extra:
                        body.update(extra)
                    err_state["status"] = status
                    err_state["body"] = body

                try:
                    with get_dir_lock(entry.parent):
                        cur_lstat = entry.lstat()
                        orig_st = orig_stats[idx]
                        if not force and (
                            (_stat.S_ISREG(cur_lstat.st_mode) and (cur_lstat.st_dev, cur_lstat.st_ino) in tainted_inodes)
                            or (_stat.S_ISREG(orig_st.st_mode) and (orig_st.st_dev, orig_st.st_ino) in tainted_inodes)
                        ):
                            cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
                            _fail_del(
                                HTTPStatus.CONFLICT,
                                f"'{entry.name}' changed on disk; please refresh",
                                "conflict",
                                {"current_kind": cur_kind, "current_rev": make_entry_rev(entry, cur_lstat, allow_probe=False)},
                            )
                            break
                        pre_err = _http_verify_entry_precondition(
                            entry,
                            cur_lstat,
                            exp_kind,
                            exp_rev,
                            self.cfg.chunk_size,
                            tracker=tracker,
                            orig_st=orig_st,
                            force=force,
                        )
                        if pre_err is not None:
                            ec, em, ck, cr = pre_err
                            _fail_del(HTTPStatus.CONFLICT, em, ec, {"current_kind": ck, "current_rev": cr})
                            break
                        active_err = _http_active_staging_conflict(cur_lstat, "delete", entry.name)
                        if active_err is not None:
                            _fail_del(HTTPStatus.CONFLICT, active_err[1], active_err[0])
                            break
                        cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
                        parent = entry.parent
                        if (
                            exp_kind in ("file", "symlink")
                            or exp_rev.startswith(("v1:file:", "v1:symlink:"))
                            or cur_kind in ("symlink", "file")
                        ):
                            entry.unlink()
                            if _stat.S_ISREG(cur_lstat.st_mode):
                                ino_key = (cur_lstat.st_dev, cur_lstat.st_ino)
                                rem_sibs = [
                                    rem_entry
                                    for rem_entry, rem_st in zip(entries[idx + 1 :], orig_stats[idx + 1 :])
                                    if _stat.S_ISREG(rem_st.st_mode) and (rem_st.st_dev, rem_st.st_ino) == ino_key
                                ]
                                if rem_sibs:
                                    recorded = False
                                    for rem_entry in rem_sibs:
                                        if tracker.record_self_mutation(ino_key, rem_entry, -1):
                                            recorded = True
                                            break
                                    if not recorded:
                                        tainted_inodes.add(ino_key)
                        elif cur_kind == "dir":
                            try:
                                shutil.rmtree(entry)
                            except OSError as rm_exc:
                                if sys.platform == "darwin" and rm_exc.errno == errno.ENOTEMPTY:
                                    del_pfd = open_dir_fd(parent)
                                    try:
                                        if del_pfd < 0 or not rmtree_staging_by_dir_fd(
                                            del_pfd,
                                            entry.name,
                                            (cur_lstat.st_dev, cur_lstat.st_ino),
                                            chmod_readonly=False,
                                        ):
                                            raise rm_exc
                                    finally:
                                        close_fd_quiet(del_pfd)
                                else:
                                    raise
                        else:
                            _fail_del(HTTPStatus.BAD_REQUEST, "can only delete files, symlinks, or folders")
                            break
                        touched_parents.add(parent)
                        deleted += 1
                        results.append({"source": src_disp, "status": "completed"})
                except FileNotFoundError:
                    _fail_del(HTTPStatus.CONFLICT, f"'{entry.name}' no longer exists", "conflict")
                    break
                except OSError as exc:
                    _fail_del(HTTPStatus.FORBIDDEN, str(exc))
                    break
            if err_state:
                self.send_json(err_state["body"], err_state["status"])  # type: ignore[arg-type]
            else:
                self.send_json({"ok": True, "deleted": deleted, "results": results})
        finally:
            try:
                for parent in sorted(touched_parents, key=str):
                    self.broadcast_change("delete", parent)
            finally:
                self._end_transfer()
