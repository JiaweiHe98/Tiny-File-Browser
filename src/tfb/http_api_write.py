"""Mutating JSON API endpoints for FileBrowserHandler."""

from __future__ import annotations

import contextlib
import hashlib
from http import HTTPStatus
import os
from pathlib import Path
import shutil
import stat as _stat
import unicodedata

from .fs import (
    _FS_ETAG_HASH_MAX_BYTES,
    CrossDevicePartialMoveError,
    _fs_check_batch_overlaps,
    _fs_is_coarse_timestamp_dev,
    advisory_lock_fd,
    compute_open_file_sha256,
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
    make_staging_path,
    move_entry_no_clobber,
    plan_copy_operations,
    plan_move_operations,
    publish_file_no_clobber,
    reconstruct_text_bytes,
    resolve_browse_path,
    resolve_entry_path,
    rev_matches_entry,
    safe_child,
    unregister_staging_path,
    web_path_for,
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


def _http_verify_entry_precondition(
    entry: Path,
    cur_lstat: os.stat_result,
    exp_kind: str,
    exp_rev: str,
    chunk_size: int,
) -> tuple[str, str, str, str] | None:
    """Verify (exp_kind, exp_rev) against cur_lstat and content on coarse-timestamp volumes.

    Returns None when valid, or (code, message, current_kind, current_rev) on conflict/refusal.
    """
    cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
    if exp_rev and _http_is_quoted_etag(exp_rev):
        return (
            "etag_not_revision",
            "download ETag cannot be used as a write revision token; supply a TFB revision token",
            cur_kind,
            make_entry_rev(entry, cur_lstat),
        )
    if exp_kind and exp_kind != cur_kind:
        return (
            "conflict",
            f"'{entry.name}' changed on disk; please refresh",
            cur_kind,
            make_entry_rev(entry, cur_lstat),
        )
    if cur_kind == "dir" and exp_rev.startswith(("v1:file:", "v1:symlink:")):
        return (
            "conflict",
            f"'{entry.name}' changed on disk; please refresh",
            cur_kind,
            make_entry_rev(entry, cur_lstat),
        )
    if cur_kind == "file" and exp_rev:
        coarse = _fs_is_coarse_timestamp_dev(entry.parent)
        exp_is_content = exp_rev.startswith("v1:file:") and exp_rev.count(":") == 7
        exp_is_coarse = exp_rev.startswith("v1:file:") and exp_rev.count(":") == 8 and ":h:" in exp_rev
        if coarse or exp_is_content or exp_is_coarse:
            if cur_lstat.st_size > _FS_ETAG_HASH_MAX_BYTES:
                if exp_is_content:
                    fd = -1
                    try:
                        fd = os.open(str(entry), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                        with os.fdopen(fd, "rb") as f:
                            fd = -1
                            sha, st_after, stable = compute_open_file_sha256(f, chunk_size=chunk_size)
                    except OSError as exc:
                        if fd >= 0:
                            try:
                                os.close(fd)
                            except OSError:
                                pass
                        return ("conflict", f"cannot verify '{entry.name}': {exc}", cur_kind, make_entry_rev(entry, cur_lstat))
                    if not stable or _http_stat_sig(st_after) != _http_stat_sig(cur_lstat) or exp_rev != make_content_rev(st_after, sha):
                        return (
                            "conflict",
                            f"'{entry.name}' changed on disk; please refresh",
                            cur_kind,
                            make_content_rev(st_after, sha) if stable else make_entry_rev(entry, st_after),
                        )
                    return None
                if coarse:
                    return (
                        "coarse_timestamp_unverifiable",
                        f"cannot verify unchanged content for '{entry.name}' (> 2 MiB) on coarse-timestamp storage using metadata alone; supply a content revision from /_tfb/api/checksum",
                        cur_kind,
                        make_entry_rev(entry, cur_lstat),
                    )
            else:
                fd = -1
                try:
                    fd = os.open(str(entry), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as f:
                        fd = -1
                        sha, st_after, stable = compute_open_file_sha256(f, chunk_size=chunk_size)
                except OSError as exc:
                    if fd >= 0:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                    return ("conflict", f"cannot verify '{entry.name}': {exc}", cur_kind, make_entry_rev(entry, cur_lstat))
                cur_rev = make_coarse_entry_rev(st_after, sha) if (coarse and stable) else make_entry_rev(entry, st_after)
                if not stable or _http_stat_sig(st_after) != _http_stat_sig(cur_lstat):
                    return ("conflict", f"'{entry.name}' changed during validation; please refresh", cur_kind, cur_rev)
                if exp_is_content:
                    matched = exp_rev == make_content_rev(st_after, sha)
                elif exp_is_coarse:
                    matched = exp_rev == make_coarse_entry_rev(st_after, sha)
                elif coarse:
                    matched = False
                else:
                    matched = rev_matches_entry(exp_rev, entry, st_after, sha)
                if not matched:
                    return ("conflict", f"'{entry.name}' changed on disk; please refresh", cur_kind, cur_rev)
                return None

    cur_rev = make_entry_rev(entry, cur_lstat)
    if exp_rev and exp_rev != cur_rev:
        return ("conflict", f"'{entry.name}' changed on disk; please refresh", cur_kind, cur_rev)
    return None


class _HttpWriteApiMixin:
    """Mutating JSON API endpoint handlers."""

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
        tmp_path: Path | None = None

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

                    tmp_path = make_staging_path(entry.parent)
                    write_fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(write_fd, "wb") as out:
                        write_fd = -1
                        out.write(encoded)
                        out.flush()
                        if os.name == "posix":
                            os.fchmod(out.fileno(), st_cur.st_mode & 0o777)
                        fsync_file_and_parent(out.fileno(), entry.parent)

                    try:
                        verify_fd = os.open(str(entry), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    except FileNotFoundError:
                        tmp_path.unlink(missing_ok=True)
                        self.send_json(
                            {"ok": False, "code": "conflict", "error": "file or folder changed during save; draft preserved"},
                            HTTPStatus.CONFLICT,
                        )
                        return
                    with os.fdopen(verify_fd, "rb") as verify_f:
                        verify_fd = -1
                        with advisory_lock_fd(verify_f.fileno()):
                            parent_after = entry.parent.stat()
                            entry_after = entry.lstat()
                            verify_sha, verify_st, verify_stable = compute_open_file_sha256(verify_f, chunk_size=self.cfg.chunk_size)
                            entry_after2 = entry.lstat()
                            if (
                                (parent_after.st_dev, parent_after.st_ino) != (parent_st.st_dev, parent_st.st_ino)
                                or not _stat.S_ISREG(entry_after.st_mode)
                                or not _stat.S_ISREG(entry_after2.st_mode)
                                or _http_stat_sig(entry_after) != _http_stat_sig(st_cur)
                                or _http_stat_sig(verify_st) != _http_stat_sig(st_cur)
                                or _http_stat_sig(entry_after2) != _http_stat_sig(st_cur)
                                or not verify_stable
                                or verify_sha != cur_sha
                                or (verify_st.st_nlink > 1 and not break_hard_links)
                            ):
                                tmp_path.unlink(missing_ok=True)
                                self.send_json(
                                    {
                                        "ok": False,
                                        "code": "conflict",
                                        "error": "file or folder changed during save; draft preserved",
                                        "current_rev": make_content_rev(verify_st, verify_sha) if verify_stable else make_entry_rev(entry, verify_st),
                                        "current_size": verify_st.st_size,
                                    },
                                    HTTPStatus.CONFLICT,
                                )
                                return
                            os.replace(tmp_path, entry)
                            saved_ok = True
                    new_st = entry.lstat()
                    new_sha = hashlib.sha256(encoded).hexdigest()
                except FileNotFoundError:
                    if tmp_path is not None:
                        tmp_path.unlink(missing_ok=True)
                    self.send_json({"ok": False, "error": "target must be an existing regular file"}, HTTPStatus.NOT_FOUND)
                    return
                except OSError as exc:
                    for open_fd in (read_fd, write_fd, verify_fd):
                        if open_fd >= 0:
                            try:
                                os.close(open_fd)
                            except OSError:
                                pass
                    if tmp_path is not None:
                        try:
                            tmp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                    self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
                    return
                finally:
                    if tmp_path is not None:
                        unregister_staging_path(tmp_path)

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
        entry = resolve_entry_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks, encoded=False)
        if entry is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not entry.exists() and not entry.is_symlink():
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
            return
        self._perform_rename(entry, new_name, expected_rev=exp_rev, expected_kind=exp_kind)

    def _perform_rename(
        self,
        entry: Path,
        new_name: str,
        expected_rev: str = "",
        expected_kind: str = "",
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
                    entry, cur_lstat, expected_kind, expected_rev, self.cfg.chunk_size
                )
                if pre_err is not None:
                    err_code, err_msg, cur_kind, cur_rev = pre_err
                    self.send_json(
                        {
                            "ok": False,
                            "code": err_code,
                            "error": err_msg,
                            "current_kind": cur_kind,
                            "current_rev": cur_rev,
                        },
                        HTTPStatus.CONFLICT,
                    )
                    return
                if not expected_rev or not expected_kind:
                    missing = "expected_rev or If-Match" if not expected_rev else "expected_kind"
                    self.send_json(
                        {"ok": False, "code": "precondition_required", "error": f"{missing} precondition is required"},
                        HTTPStatus.PRECONDITION_REQUIRED,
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
                        mid = make_staging_path(entry.parent, ".tfb-tmp-ren-")
                        try:
                            entry.rename(mid)
                            try:
                                move_entry_no_clobber(mid, destination)
                            except OSError:
                                mid.rename(entry)
                                raise
                        finally:
                            unregister_staging_path(mid)
                    else:
                        move_entry_no_clobber(entry, destination)
                    renamed = True
                    new_rev = make_entry_rev(destination)
                except FileExistsError:
                    self.send_json(
                        {"ok": False, "code": "conflict", "error": "a file or folder with that name already exists"},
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

        op_specs: list[tuple[Path, Path, str, str]] = []
        for entry, target in operations:
            rel_key = display_path_for(self.root, entry)
            exp_kind, exp_rev = _http_extract_expected_spec(expected_map, rel_key)
            if not exp_kind and not exp_rev:
                raw_key = raw_key_by_display.get(rel_key, "")
                if raw_key:
                    exp_kind, exp_rev = _http_extract_expected_spec(expected_map, raw_key)
            if not exp_kind and not exp_rev:
                exp_kind, exp_rev = _http_extract_expected_spec(expected_map, rel_key.lstrip("/"))
            try:
                cur_lstat = entry.lstat()
            except FileNotFoundError:
                self.send_json({"ok": False, "code": "conflict", "error": f"'{entry.name}' no longer exists"}, HTTPStatus.CONFLICT)
                return
            pre_err = _http_verify_entry_precondition(
                entry, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size
            )
            if pre_err is not None:
                err_code, err_msg, cur_kind, cur_rev = pre_err
                self.send_json(
                    {
                        "ok": False,
                        "code": err_code,
                        "error": err_msg,
                        "current_kind": cur_kind,
                        "current_rev": cur_rev,
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            if not exp_rev or not exp_kind:
                self.send_json(
                    {"ok": False, "code": "precondition_required", "error": f"expected kind and rev preconditions are required for '{entry.name}'"},
                    HTTPStatus.PRECONDITION_REQUIRED,
                )
                return
            op_specs.append((entry, target, exp_kind, exp_rev))
        if not expected_dest_id:
            self.send_json(
                {"ok": False, "code": "precondition_required", "error": "expected_dest_id precondition is required"},
                HTTPStatus.PRECONDITION_REQUIRED,
            )
            return

        moved: list[str] = []
        results: list[dict[str, object]] = []
        touched_parents: set[Path] = set()
        error_status: HTTPStatus | None = None
        error_code = ""
        error_msg = ""
        self._begin_transfer()
        try:
            for idx, (entry, target, exp_kind, exp_rev) in enumerate(op_specs):
                src_disp = display_path_for(self.root, entry)
                dst_disp = display_path_for(self.root, target)
                src_parent = entry.parent
                lock_dirs = sorted(
                    {src_parent, dest_dir},
                    key=lambda p: os.path.normcase(os.path.abspath(str(p))),
                )
                try:
                    with contextlib.ExitStack() as stack:
                        for ldir in lock_dirs:
                            stack.enter_context(get_dir_lock(ldir))
                        if not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id):
                            error_status = HTTPStatus.CONFLICT
                            error_code = "dest_changed"
                            error_msg = "destination folder changed on disk; move stopped"
                            results.append({"source": src_disp, "destination": dst_disp, "status": "conflict", "error": error_msg})
                            for rem_entry, rem_target, _rk, _rr in op_specs[idx + 1 :]:
                                results.append({
                                    "source": display_path_for(self.root, rem_entry),
                                    "destination": display_path_for(self.root, rem_target),
                                    "status": "unattempted",
                                })
                            break
                        try:
                            cur_lstat = entry.lstat()
                        except FileNotFoundError:
                            error_status = HTTPStatus.CONFLICT
                            error_code = "conflict"
                            error_msg = f"'{entry.name}' no longer exists"
                            results.append({"source": src_disp, "destination": dst_disp, "status": "conflict", "error": error_msg})
                            for rem_entry, rem_target, _rk, _rr in op_specs[idx + 1 :]:
                                results.append({
                                    "source": display_path_for(self.root, rem_entry),
                                    "destination": display_path_for(self.root, rem_target),
                                    "status": "unattempted",
                                })
                            break
                        pre_err = _http_verify_entry_precondition(
                            entry, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size
                        )
                        if pre_err is not None:
                            err_code, err_msg, cur_kind, cur_rev = pre_err
                            error_status = HTTPStatus.CONFLICT
                            error_code = err_code
                            error_msg = err_msg
                            results.append({
                                "source": src_disp,
                                "destination": dst_disp,
                                "status": "conflict",
                                "error": err_msg,
                                "current_kind": cur_kind,
                                "current_rev": cur_rev,
                            })
                            for rem_entry, rem_target, _rk, _rr in op_specs[idx + 1 :]:
                                results.append({
                                    "source": display_path_for(self.root, rem_entry),
                                    "destination": display_path_for(self.root, rem_target),
                                    "status": "unattempted",
                                })
                            break
                        move_entry_no_clobber(entry, target)
                except CrossDevicePartialMoveError as exc:
                    touched_parents.add(dest_dir)
                    error_status = HTTPStatus.CONFLICT
                    error_code = "partial_source_retained"
                    error_msg = str(exc)
                    results.append({
                        "source": src_disp,
                        "destination": display_path_for(self.root, exc.destination),
                        "status": "partial_source_retained",
                        "error": error_msg,
                    })
                    for rem_entry, rem_target, _rk, _rr in op_specs[idx + 1 :]:
                        results.append({
                            "source": display_path_for(self.root, rem_entry),
                            "destination": display_path_for(self.root, rem_target),
                            "status": "unattempted",
                        })
                    break
                except FileExistsError as exc:
                    error_status = HTTPStatus.CONFLICT
                    error_code = "conflict"
                    error_msg = str(exc) or "destination already exists"
                    results.append({"source": src_disp, "destination": dst_disp, "status": "failed", "error": error_msg})
                    for rem_entry, rem_target, _rk, _rr in op_specs[idx + 1 :]:
                        results.append({
                            "source": display_path_for(self.root, rem_entry),
                            "destination": display_path_for(self.root, rem_target),
                            "status": "unattempted",
                        })
                    break
                except ValueError as exc:
                    error_status = HTTPStatus.BAD_REQUEST
                    error_msg = str(exc)
                    results.append({"source": src_disp, "destination": dst_disp, "status": "failed", "error": error_msg})
                    for rem_entry, rem_target, _rk, _rr in op_specs[idx + 1 :]:
                        results.append({
                            "source": display_path_for(self.root, rem_entry),
                            "destination": display_path_for(self.root, rem_target),
                            "status": "unattempted",
                        })
                    break
                except OSError as exc:
                    error_status = HTTPStatus.FORBIDDEN
                    error_msg = str(exc)
                    results.append({"source": src_disp, "destination": dst_disp, "status": "failed", "error": error_msg})
                    for rem_entry, rem_target, _rk, _rr in op_specs[idx + 1 :]:
                        results.append({
                            "source": display_path_for(self.root, rem_entry),
                            "destination": display_path_for(self.root, rem_target),
                            "status": "unattempted",
                        })
                    break
                touched_parents.add(src_parent)
                touched_parents.add(dest_dir)
                moved.append(dst_disp)
                results.append({"source": src_disp, "destination": dst_disp, "status": "completed"})
            if error_status is not None:
                err_body: dict[str, object] = {
                    "ok": False,
                    "error": error_msg,
                    "moved": moved,
                    "count": len(moved),
                    "results": results,
                }
                if error_code:
                    err_body["code"] = error_code
                self.send_json(err_body, error_status)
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
                exp_kind, exp_rev = _http_extract_expected_spec(expected_map, rel_key)
                if not exp_kind and not exp_rev:
                    exp_kind, exp_rev = _http_extract_expected_spec(expected_map, raw_str)
                if not exp_kind and not exp_rev:
                    exp_kind, exp_rev = _http_extract_expected_spec(expected_map, rel_key.lstrip("/"))
                try:
                    cur_lstat = ent.lstat()
                except FileNotFoundError:
                    self.send_json({"ok": False, "code": "conflict", "error": f"'{ent.name}' no longer exists"}, HTTPStatus.CONFLICT)
                    return
                # Verify supplied source kind/rev BEFORE plan_copy_operations so replacement trees are never scanned (C05).
                if exp_kind or exp_rev:
                    pre_err = _http_verify_entry_precondition(
                        ent, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size
                    )
                    if pre_err is not None:
                        err_code, err_msg, cur_kind, cur_rev = pre_err
                        self.send_json(
                            {
                                "ok": False,
                                "code": err_code,
                                "error": err_msg,
                                "current_kind": cur_kind,
                                "current_rev": cur_rev,
                            },
                            HTTPStatus.CONFLICT,
                        )
                        return

        entries, err = plan_copy_operations(
            self.root,
            dest_dir,
            sources_raw,
            follow_symlinks=self.cfg.follow_symlinks,
            encoded=False,
        )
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
            exp_kind, exp_rev = _http_extract_expected_spec(expected_map, rel_key)
            if not exp_kind and not exp_rev and rel_key in raw_key_by_display:
                exp_kind, exp_rev = _http_extract_expected_spec(expected_map, raw_key_by_display[rel_key])
            if not exp_kind and not exp_rev:
                exp_kind, exp_rev = _http_extract_expected_spec(expected_map, rel_key.lstrip("/"))
            if exp_kind or exp_rev:
                pre_err = _http_verify_entry_precondition(
                    entry, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size
                )
                if pre_err is not None:
                    err_code, err_msg, cur_kind, cur_rev = pre_err
                    self.send_json(
                        {
                            "ok": False,
                            "code": err_code,
                            "error": err_msg,
                            "current_kind": cur_kind,
                            "current_rev": cur_rev,
                        },
                        HTTPStatus.CONFLICT,
                    )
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
        error_status: HTTPStatus | None = None
        error_code = ""
        error_msg = ""
        self._begin_transfer()
        try:
            for idx, (entry, pin_kind, pin_rev) in enumerate(copy_specs):
                src_disp = display_path_for(self.root, entry)
                if not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id):
                    error_status = HTTPStatus.CONFLICT
                    error_code = "dest_changed"
                    error_msg = "destination folder changed on disk; copy stopped"
                    results.append({"source": src_disp, "status": "conflict", "error": error_msg})
                    for rem, _rk, _rr in copy_specs[idx + 1 :]:
                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                    break
                try:
                    cur_lstat = entry.lstat()
                except FileNotFoundError:
                    error_status = HTTPStatus.CONFLICT
                    error_code = "conflict"
                    error_msg = f"'{entry.name}' no longer exists"
                    results.append({"source": src_disp, "status": "conflict", "error": error_msg})
                    for rem, _rk, _rr in copy_specs[idx + 1 :]:
                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                    break
                pre_err = _http_verify_entry_precondition(
                    entry, cur_lstat, pin_kind, pin_rev, self.cfg.chunk_size
                )
                if pre_err is not None:
                    err_code, err_msg, cur_kind, cur_rev = pre_err
                    error_status = HTTPStatus.CONFLICT
                    error_code = err_code
                    error_msg = err_msg
                    results.append({
                        "source": src_disp,
                        "status": "conflict",
                        "error": err_msg,
                        "current_kind": cur_kind,
                        "current_rev": cur_rev,
                    })
                    for rem, _rk, _rr in copy_specs[idx + 1 :]:
                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                    break
                try:
                    if pin_kind == "symlink" or _stat.S_ISLNK(cur_lstat.st_mode):
                        link_target = os.readlink(entry)
                        with get_dir_lock(dest_dir):
                            if not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id):
                                error_status = HTTPStatus.CONFLICT
                                error_code = "dest_changed"
                                error_msg = "destination folder changed on disk; copy stopped"
                                results.append({"source": src_disp, "status": "conflict", "error": error_msg})
                                for rem, _rk, _rr in copy_specs[idx + 1 :]:
                                    results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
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
                        with get_dir_lock(dest_dir):
                            if not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id):
                                error_status = HTTPStatus.CONFLICT
                                error_code = "dest_changed"
                                error_msg = "destination folder changed on disk; copy stopped"
                                results.append({"source": src_disp, "status": "conflict", "error": error_msg})
                                for rem, _rk, _rr in copy_specs[idx + 1 :]:
                                    results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                                break
                            target = copy_tree_staged(entry, dest_dir, entry.name, allow_rename=True)
                    else:
                        src_st = cur_lstat
                        tmp_path = make_staging_path(dest_dir)
                        fd = -1
                        try:
                            fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                            with os.fdopen(fd, "wb") as out, entry.open("rb") as inp:
                                fd = -1
                                shutil.copyfileobj(inp, out, length=self.cfg.chunk_size)
                                out.flush()
                                if os.name == "posix":
                                    os.fchmod(out.fileno(), src_st.st_mode & 0o777)
                                fsync_file_and_parent(out.fileno(), dest_dir)
                            with get_dir_lock(dest_dir):
                                if not _http_dest_matches_id(self.root, dest_raw, self.cfg.follow_symlinks, pinned_dest_id):
                                    tmp_path.unlink(missing_ok=True)
                                    unregister_staging_path(tmp_path)
                                    error_status = HTTPStatus.CONFLICT
                                    error_code = "dest_changed"
                                    error_msg = "destination folder changed on disk; copy stopped"
                                    results.append({"source": src_disp, "status": "conflict", "error": error_msg})
                                    for rem, _rk, _rr in copy_specs[idx + 1 :]:
                                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                                    break
                                published = publish_file_no_clobber(tmp_path, dest_dir / entry.name, conflict="rename")
                            if published is None:
                                raise OSError(f"cannot copy {entry.name}")
                            target = published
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
                except ValueError as exc:
                    error_status = HTTPStatus.BAD_REQUEST
                    error_msg = str(exc)
                    results.append({"source": src_disp, "status": "failed", "error": error_msg})
                    for rem, _rk, _rr in copy_specs[idx + 1 :]:
                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                    break
                except OSError as exc:
                    error_status = HTTPStatus.FORBIDDEN
                    error_msg = str(exc)
                    results.append({"source": src_disp, "status": "failed", "error": error_msg})
                    for rem, _rk, _rr in copy_specs[idx + 1 :]:
                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                    break
                dst_disp = display_path_for(self.root, target)
                copied.append(dst_disp)
                results.append({"source": src_disp, "destination": dst_disp, "status": "completed"})
            if error_status is not None:
                err_body_c: dict[str, object] = {
                    "ok": False,
                    "error": error_msg,
                    "copied": copied,
                    "count": len(copied),
                    "results": results,
                }
                if error_code:
                    err_body_c["code"] = error_code
                self.send_json(err_body_c, error_status)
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
            rel_key = display_path_for(self.root, entry)
            matched_key = rel_key
            exp_kind, exp_rev = _http_extract_expected_spec(expected_map, rel_key)
            if not exp_kind and not exp_rev:
                matched_key = raw_str
                exp_kind, exp_rev = _http_extract_expected_spec(expected_map, raw_str)
            if not exp_kind and not exp_rev:
                matched_key = rel_key.lstrip("/")
                exp_kind, exp_rev = _http_extract_expected_spec(expected_map, matched_key)
            expected_specs.append((exp_kind, exp_rev))
            typed_str_flags.append(_http_is_typed_rev_str(expected_map, matched_key, exp_rev))
        self._perform_delete(entries, expected_specs=expected_specs, typed_string_kinds=typed_str_flags)

    def _perform_delete(
        self,
        entries: list[Path],
        expected_specs: list[tuple[str, str]] | None = None,
        typed_string_kinds: list[bool] | None = None,
    ) -> None:
        specs = expected_specs if (expected_specs is not None and len(expected_specs) == len(entries)) else [("", "")] * len(entries)
        typed_flags = typed_string_kinds if (typed_string_kinds is not None and len(typed_string_kinds) == len(entries)) else [False] * len(entries)
        # Pass-1: validate root protection, overlaps/duplicates/types, and mandatory preconditions.
        for entry in entries:
            if entry == self.root:
                self.send_json({"ok": False, "error": "cannot delete the browse root"}, HTTPStatus.BAD_REQUEST)
                return
        overlap_err = _fs_check_batch_overlaps(entries, "delete")
        if overlap_err is not None:
            code, message = overlap_err
            self.send_json({"ok": False, "error": message}, HTTPStatus(code))
            return
        for entry, (exp_kind, exp_rev), has_typed_str_kind in zip(entries, specs, typed_flags):
            try:
                cur_lstat = entry.lstat()
            except FileNotFoundError:
                self.send_json({"ok": False, "code": "conflict", "error": f"'{entry.name}' no longer exists"}, HTTPStatus.CONFLICT)
                return
            pre_err = _http_verify_entry_precondition(
                entry, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size
            )
            if pre_err is not None:
                err_code, err_msg, cur_kind, cur_rev = pre_err
                self.send_json(
                    {
                        "ok": False,
                        "code": err_code,
                        "error": err_msg,
                        "current_kind": cur_kind,
                        "current_rev": cur_rev,
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            if not exp_rev or (not exp_kind and not has_typed_str_kind):
                self.send_json(
                    {"ok": False, "code": "precondition_required", "error": f"expected kind and rev preconditions are required for '{entry.name}'"},
                    HTTPStatus.PRECONDITION_REQUIRED,
                )
                return

        touched_parents: set[Path] = set()
        results: list[dict[str, object]] = []
        deleted = 0
        error_payload: dict[str, object] | None = None
        error_status: HTTPStatus = HTTPStatus.OK
        self._begin_transfer()
        try:
            for idx, (entry, (exp_kind, exp_rev)) in enumerate(zip(entries, specs)):
                src_disp = display_path_for(self.root, entry)
                try:
                    with get_dir_lock(entry.parent):
                        cur_lstat = entry.lstat()
                        pre_err = _http_verify_entry_precondition(
                            entry, cur_lstat, exp_kind, exp_rev, self.cfg.chunk_size
                        )
                        if pre_err is not None:
                            err_code, err_msg, cur_kind, cur_rev = pre_err
                            results.append({"source": src_disp, "status": "failed", "error": err_msg})
                            for rem in entries[idx + 1 :]:
                                results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                            error_status = HTTPStatus.CONFLICT
                            error_payload = {
                                "ok": False,
                                "code": err_code,
                                "error": err_msg,
                                "deleted": deleted,
                                "current_kind": cur_kind,
                                "current_rev": cur_rev,
                                "results": results,
                            }
                            break
                        cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
                        parent = entry.parent
                        # Never escalate a file/symlink confirmation into recursive directory deletion.
                        if (
                            exp_kind in ("file", "symlink")
                            or exp_rev.startswith(("v1:file:", "v1:symlink:"))
                            or cur_kind in ("symlink", "file")
                        ):
                            entry.unlink()
                        elif cur_kind == "dir":
                            shutil.rmtree(entry)
                        else:
                            msg = "can only delete files, symlinks, or folders"
                            results.append({"source": src_disp, "status": "failed", "error": msg})
                            for rem in entries[idx + 1 :]:
                                results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                            error_status = HTTPStatus.BAD_REQUEST
                            error_payload = {"ok": False, "error": msg, "deleted": deleted, "results": results}
                            break
                        touched_parents.add(parent)
                        deleted += 1
                        results.append({"source": src_disp, "status": "completed"})
                except FileNotFoundError:
                    msg = f"'{entry.name}' no longer exists"
                    results.append({"source": src_disp, "status": "failed", "error": msg})
                    for rem in entries[idx + 1 :]:
                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                    error_status = HTTPStatus.CONFLICT
                    error_payload = {"ok": False, "code": "conflict", "error": msg, "deleted": deleted, "results": results}
                    break
                except OSError as exc:
                    msg = str(exc)
                    results.append({"source": src_disp, "status": "failed", "error": msg})
                    for rem in entries[idx + 1 :]:
                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                    error_status = HTTPStatus.FORBIDDEN
                    error_payload = {"ok": False, "error": msg, "deleted": deleted, "results": results}
                    break
            if error_payload is not None:
                self.send_json(error_payload, error_status)
            else:
                self.send_json({"ok": True, "deleted": deleted, "results": results})
        finally:
            try:
                for parent in sorted(touched_parents, key=str):
                    self.broadcast_change("delete", parent)
            finally:
                self._end_transfer()
