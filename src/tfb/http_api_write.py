"""Mutating JSON API endpoints for FileBrowserHandler."""

from __future__ import annotations

import hashlib
from http import HTTPStatus
import os
from pathlib import Path
import shutil
import stat as _stat
import unicodedata

from .fs import (
    CrossDevicePartialMoveError,
    _fs_check_batch_overlaps,
    compute_open_file_sha256,
    copy_tree_staged,
    display_path_for,
    entry_kind_from_mode,
    fsync_file_and_parent,
    get_dir_lock,
    make_content_rev,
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
                try:
                    parent_st = entry.parent.stat()
                    read_fd = os.open(str(entry), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(read_fd, "rb") as cur_f:
                        read_fd = -1
                        cur_sha, st_cur, stable = compute_open_file_sha256(cur_f, chunk_size=self.cfg.chunk_size)
                    if not _stat.S_ISREG(st_cur.st_mode):
                        self.send_json({"ok": False, "error": "target must be an existing regular file"}, HTTPStatus.NOT_FOUND)
                        return
                    if not stable:
                        self.send_json({"ok": False, "code": "file_changed", "error": "file changed during validation; please retry"}, HTTPStatus.CONFLICT)
                        return
                    cur_rev = make_content_rev(st_cur, cur_sha)
                    if not rev_matches_entry(expected_rev, entry, st_cur, cur_sha):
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

                    parent_after = entry.parent.stat()
                    entry_after = entry.lstat()
                    if (
                        parent_after.st_dev != parent_st.st_dev
                        or parent_after.st_ino != parent_st.st_ino
                        or not _stat.S_ISREG(entry_after.st_mode)
                        or entry_after.st_dev != st_cur.st_dev
                        or entry_after.st_ino != st_cur.st_ino
                    ):
                        tmp_path.unlink(missing_ok=True)
                        self.send_json(
                            {"ok": False, "code": "conflict", "error": "file or folder changed during save; draft preserved"},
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
                    if read_fd >= 0:
                        try:
                            os.close(read_fd)
                        except OSError:
                            pass
                    if write_fd >= 0:
                        try:
                            os.close(write_fd)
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
            self.send_json({"ok": False, "error": "folder name must be a plain name without slashes"}, HTTPStatus.BAD_REQUEST)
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
            self.send_json({"ok": False, "error": "new name must be a plain file or folder name"}, HTTPStatus.BAD_REQUEST)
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
                cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
                cur_rev = make_entry_rev(entry, cur_lstat)
                if (expected_kind and expected_kind != cur_kind) or (expected_rev and expected_rev != cur_rev):
                    self.send_json(
                        {
                            "ok": False,
                            "code": "conflict",
                            "error": "item changed on disk before rename; please refresh",
                            "current_kind": cur_kind,
                            "current_rev": cur_rev,
                        },
                        HTTPStatus.CONFLICT,
                    )
                    return
                if not expected_rev:
                    self.send_json(
                        {"ok": False, "code": "precondition_required", "error": "expected_rev or If-Match precondition is required"},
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
                        fold_match = (
                            unicodedata.normalize("NFC", entry.name).casefold()
                            == unicodedata.normalize("NFC", destination.name).casefold()
                        )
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

        for entry, _target in operations:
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
            cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
            cur_rev = make_entry_rev(entry, cur_lstat)
            if (exp_kind and exp_kind != cur_kind) or (exp_rev and exp_rev != cur_rev):
                self.send_json(
                    {
                        "ok": False,
                        "code": "conflict",
                        "error": f"'{entry.name}' changed on disk before move; please refresh",
                        "current_kind": cur_kind,
                        "current_rev": cur_rev,
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            if not exp_rev:
                self.send_json(
                    {"ok": False, "code": "precondition_required", "error": f"expected rev precondition is required for '{entry.name}'"},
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
            for idx, (entry, target) in enumerate(operations):
                src_disp = display_path_for(self.root, entry)
                dst_disp = display_path_for(self.root, target)
                src_parent = entry.parent
                try:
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
                    for rem_entry, rem_target in operations[idx + 1 :]:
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
                    for rem_entry, rem_target in operations[idx + 1 :]:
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
                    for rem_entry, rem_target in operations[idx + 1 :]:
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
                    for rem_entry, rem_target in operations[idx + 1 :]:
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

        copied: list[str] = []
        results: list[dict[str, object]] = []
        error_status: HTTPStatus | None = None
        error_msg = ""
        self._begin_transfer()
        try:
            for idx, entry in enumerate(entries):
                src_disp = display_path_for(self.root, entry)
                try:
                    if entry.is_symlink():
                        link_target = os.readlink(entry)
                        with get_dir_lock(dest_dir):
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
                    elif entry.is_dir():
                        target = copy_tree_staged(entry, dest_dir, entry.name, allow_rename=True)
                    else:
                        src_st = entry.lstat()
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
                    for rem in entries[idx + 1 :]:
                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                    break
                except OSError as exc:
                    error_status = HTTPStatus.FORBIDDEN
                    error_msg = str(exc)
                    results.append({"source": src_disp, "status": "failed", "error": error_msg})
                    for rem in entries[idx + 1 :]:
                        results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                    break
                dst_disp = display_path_for(self.root, target)
                copied.append(dst_disp)
                results.append({"source": src_disp, "destination": dst_disp, "status": "completed"})
            if error_status is not None:
                self.send_json(
                    {"ok": False, "error": error_msg, "copied": copied, "count": len(copied), "results": results},
                    error_status,
                )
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
            exp_kind, exp_rev = _http_extract_expected_spec(expected_map, rel_key)
            if not exp_kind and not exp_rev:
                exp_kind, exp_rev = _http_extract_expected_spec(expected_map, raw_str)
            if not exp_kind and not exp_rev:
                exp_kind, exp_rev = _http_extract_expected_spec(expected_map, rel_key.lstrip("/"))
            expected_specs.append((exp_kind, exp_rev))
        self._perform_delete(entries, expected_specs=expected_specs)

    def _perform_delete(
        self,
        entries: list[Path],
        expected_specs: list[tuple[str, str]] | None = None,
    ) -> None:
        specs = expected_specs if (expected_specs is not None and len(expected_specs) == len(entries)) else [("", "")] * len(entries)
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
        for entry, (exp_kind, exp_rev) in zip(entries, specs):
            try:
                cur_lstat = entry.lstat()
            except FileNotFoundError:
                self.send_json({"ok": False, "code": "conflict", "error": f"'{entry.name}' no longer exists"}, HTTPStatus.CONFLICT)
                return
            cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
            cur_rev = make_entry_rev(entry, cur_lstat)
            if (exp_kind and exp_kind != cur_kind) or (exp_rev and exp_rev != cur_rev):
                self.send_json(
                    {
                        "ok": False,
                        "code": "conflict",
                        "error": f"'{entry.name}' changed on disk since confirmation was opened; please refresh",
                        "current_kind": cur_kind,
                        "current_rev": cur_rev,
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            if not exp_rev:
                self.send_json(
                    {"ok": False, "code": "precondition_required", "error": f"expected rev precondition is required for '{entry.name}'"},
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
                        cur_kind = entry_kind_from_mode(cur_lstat.st_mode)
                        cur_rev = make_entry_rev(entry, cur_lstat)
                        if (exp_kind and exp_kind != cur_kind) or (exp_rev and exp_rev != cur_rev):
                            msg = f"'{entry.name}' changed on disk; delete aborted"
                            results.append({"source": src_disp, "status": "failed", "error": msg})
                            for rem in entries[idx + 1 :]:
                                results.append({"source": display_path_for(self.root, rem), "status": "unattempted"})
                            error_status = HTTPStatus.CONFLICT
                            error_payload = {
                                "ok": False,
                                "code": "conflict",
                                "error": msg,
                                "deleted": deleted,
                                "current_kind": cur_kind,
                                "current_rev": cur_rev,
                                "results": results,
                            }
                            break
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
