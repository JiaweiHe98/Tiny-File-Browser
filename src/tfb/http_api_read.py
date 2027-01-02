"""Read-only JSON API endpoints for FileBrowserHandler."""

from __future__ import annotations

import errno
import hashlib
from http import HTTPStatus
import os
from pathlib import Path
import socket
import stat as _stat

from .config import APP_NAME, __version__
from .diff import DiffFileChangedError, compute_file_diff, slice_diff_gap
from .exif import extract_image_exif, extract_jpeg_thumbnail
from .fs import (
    _FS_ETAG_HASH_MAX_BYTES,
    _make_base_entry_rev,
    breadcrumbs_for,
    compute_dir_stats,
    disk_usage_info,
    display_path_for,
    entry_kind_from_mode,
    inspect_text_bytes,
    is_active_staging_path,
    is_binary_bytes,
    list_directory,
    make_content_rev,
    make_dir_id,
    make_entry_rev,
    make_etag,
    resolve_browse_path,
    resolve_entry_path,
    rev_matches_entry,
    search_entries,
    stat_entry_details,
    web_path_for,
)
from .http_base import _etag_matches
from .integrity import (
    _INT_CHECKSUM_ALGORITHMS,
    _fs_stat_sig,
    close_fd_quiet,
    verify_open_file_digest,
    verify_open_file_sha256,
    verify_open_range_sha256,
)
from .watcher import _WATCH_MAX_ENTRIES


def _http_read_bounded(file_obj: object, limit: int) -> bytes:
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


class _HttpReadApiMixin:
    """Read-only JSON API endpoint handlers."""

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
            entries = list_directory(
                self.root,
                target,
                follow_symlinks=self.cfg.follow_symlinks,
                allow_probe=False,
            )
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return

        parent = target.parent if target != self.root else None
        crumbs = breadcrumbs_for(self.root, target)
        breadcrumb_dir_ids: dict[str, str] = {}
        for crumb in crumbs:
            c_path = str(crumb.get("path", "/"))
            c_fs = resolve_browse_path(self.root, c_path, follow_symlinks=self.cfg.follow_symlinks)
            if c_fs is not None:
                try:
                    breadcrumb_dir_ids[c_path] = make_dir_id(c_fs)
                except (OSError, ValueError):
                    pass
        try:
            cur_dir_id = make_dir_id(target)
        except (OSError, ValueError):
            cur_dir_id = ""
        parent_dir_id: str | None = None
        if parent is not None:
            try:
                parent_dir_id = make_dir_id(parent)
            except (OSError, ValueError):
                parent_dir_id = None
        disk = disk_usage_info(self.root)
        watcher = getattr(self.server, "fs_watcher", None)
        watch_backend = watcher.backend if watcher is not None else "none"
        watch_freshness = "uncertain" if (watch_backend == "polling" and len(entries) > _WATCH_MAX_ENTRIES) else "live"
        payload: dict[str, object] = {
            "ok": True,
            "path": display_path_for(self.root, target),
            "href": web_path_for(self.root, target),
            "dir_id": cur_dir_id,
            "parent": display_path_for(self.root, parent) if parent is not None else None,
            "parent_href": web_path_for(self.root, parent) if parent is not None else None,
            "parent_dir_id": parent_dir_id,
            "breadcrumbs": crumbs,
            "breadcrumb_dir_ids": breadcrumb_dir_ids,
            "entries": entries,
            "disk": disk,
            "watch_backend": watch_backend,
            "watch_freshness": watch_freshness,
        }
        include_info = query.get("include_info", ["0"])[0].lower() in ("1", "true", "yes")
        if include_info:
            payload["info"] = self._build_info_payload(disk=disk)
        self.send_json(payload, head_only=head_only)

    def api_search(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", ["/"])[0]
        needle = query.get("q", [""])[0]
        include_hidden = True
        if "include_hidden" in query:
            include_hidden = query["include_hidden"][0].strip().lower() not in ("0", "false", "no")
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if not target.exists() or not target.is_dir():
            self.send_json({"ok": False, "error": "search path must be an existing directory"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
            return
        result_limit = 200
        results, truncated, truncation_reason = search_entries(
            self.root,
            target,
            needle,
            limit=result_limit,
            follow_symlinks=self.cfg.follow_symlinks,
            include_hidden=include_hidden,
            allow_probe=False,
            return_reason=True,
        )
        self.send_json(
            {
                "ok": True,
                "query": needle,
                "path": display_path_for(self.root, target),
                "entries": results,
                "truncated": truncated,
                "truncation_reason": truncation_reason,
                "result_limit": result_limit,
                "include_hidden": include_hidden,
            },
            head_only=head_only,
        )

    def api_checksum(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", [""])[0]
        algo = query["algo"][0].strip().lower() if "algo" in query else "sha256"
        expected_rev = query.get("expected_rev", [""])[0].strip()
        expected_kind = query.get("expected_kind", [""])[0].strip()
        has_expected = bool(expected_rev or expected_kind)

        def _send_conflict(msg: str, entry_path: Path | None = None, entry_st: os.stat_result | None = None) -> None:
            body: dict[str, object] = {"ok": False, "code": "conflict", "error": msg}
            if entry_path is not None and entry_st is not None:
                body["current_kind"] = entry_kind_from_mode(entry_st.st_mode)
                body["current_rev"] = _make_base_entry_rev(entry_path, entry_st)
            self.send_json(body, HTTPStatus.CONFLICT, head_only=head_only)

        leaf_entry: Path | None = None
        lstat_before: os.stat_result | None = None
        target: Path | None = None

        if has_expected:
            leaf_entry = resolve_entry_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
            if leaf_entry is None:
                self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
                return
        else:
            target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
            if target is None:
                self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
                return

        if algo not in _INT_CHECKSUM_ALGORITHMS:
            self.send_json(
                {
                    "ok": False,
                    "code": "unsupported_algorithm",
                    "error": f"unsupported checksum algorithm: {algo or '(empty)'}",
                    "supported": list(_INT_CHECKSUM_ALGORITHMS),
                },
                HTTPStatus.BAD_REQUEST,
                head_only=head_only,
            )
            return
        if algo != "sha256":
            avail = {name.lower() for name in hashlib.algorithms_available}
            if algo not in avail:
                self.send_json(
                    {
                        "ok": False,
                        "code": "algorithm_unavailable",
                        "error": f"checksum algorithm '{algo}' is not available on this Python build",
                    },
                    HTTPStatus.NOT_IMPLEMENTED,
                    head_only=head_only,
                )
                return
            try:
                hashlib.new(algo)
            except ValueError:
                self.send_json(
                    {
                        "ok": False,
                        "code": "algorithm_unavailable",
                        "error": f"checksum algorithm '{algo}' is not available on this Python build",
                    },
                    HTTPStatus.NOT_IMPLEMENTED,
                    head_only=head_only,
                )
                return

        if has_expected:
            assert leaf_entry is not None
            try:
                lstat_before = leaf_entry.lstat()
            except FileNotFoundError:
                _send_conflict("file no longer exists")
                return
            except OSError as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
                return
            cur_kind = entry_kind_from_mode(lstat_before.st_mode)
            if cur_kind != "file" or (expected_kind and cur_kind != expected_kind):
                _send_conflict(f"'{leaf_entry.name}' changed type on disk; please refresh", leaf_entry, lstat_before)
                return
            if expected_rev:
                expected_base = ":".join(expected_rev.split(":")[:7]) if expected_rev.count(":") >= 6 else expected_rev
                if expected_base != _make_base_entry_rev(leaf_entry, lstat_before):
                    _send_conflict(f"'{leaf_entry.name}' changed on disk; please refresh", leaf_entry, lstat_before)
                    return
            resp_target = leaf_entry
        else:
            assert target is not None
            if not target.exists() or not target.is_file():
                self.send_json({"ok": False, "error": "checksum requires an existing regular file"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
                return
            resp_target = target

        need_sha256 = bool(has_expected and expected_rev and expected_rev.count(":") >= 7)
        sha256_digest: str | None = None
        self._begin_transfer()
        fd = -1
        try:
            if has_expected and leaf_entry is not None and lstat_before is not None:
                try:
                    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                    fd = os.open(str(leaf_entry), flags)
                except FileNotFoundError:
                    _send_conflict("file no longer exists")
                    return
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.EISDIR):
                        try:
                            cur_st = leaf_entry.lstat()
                        except OSError:
                            cur_st = None
                        _send_conflict(f"'{leaf_entry.name}' changed on disk; please refresh", leaf_entry, cur_st)
                        return
                    raise
                st_open = os.fstat(fd)
                if not _stat.S_ISREG(st_open.st_mode):
                    close_fd_quiet(fd)
                    fd = -1
                    try:
                        cur_st = leaf_entry.lstat()
                    except OSError:
                        cur_st = st_open
                    _send_conflict(f"'{leaf_entry.name}' changed on disk; please refresh", leaf_entry, cur_st)
                    return
                with os.fdopen(fd, "rb", buffering=0) as f:
                    fd = -1
                    try:
                        lstat_mid = leaf_entry.lstat()
                    except FileNotFoundError:
                        _send_conflict("file no longer exists")
                        return
                    if (
                        _fs_stat_sig(st_open) != _fs_stat_sig(lstat_before)
                        or _fs_stat_sig(lstat_mid) != _fs_stat_sig(lstat_before)
                    ):
                        _send_conflict(f"'{leaf_entry.name}' changed on disk; please refresh", leaf_entry, lstat_mid)
                        return
                    if algo == "sha256":
                        digest, st, stable = verify_open_file_sha256(f, chunk_size=self.cfg.chunk_size)
                        sha256_digest = digest
                    else:
                        digest, sha256_digest, st, stable = verify_open_file_digest(
                            f,
                            algorithm=algo,
                            chunk_size=self.cfg.chunk_size,
                            also_sha256=need_sha256,
                        )
                try:
                    lstat_after = leaf_entry.lstat()
                except FileNotFoundError:
                    _send_conflict("file no longer exists")
                    return
                if (
                    not _stat.S_ISREG(lstat_after.st_mode)
                    or (lstat_after.st_dev, lstat_after.st_ino) != (lstat_before.st_dev, lstat_before.st_ino)
                ):
                    _send_conflict(f"'{leaf_entry.name}' changed on disk; please refresh", leaf_entry, lstat_after)
                    return
                if not stable or _fs_stat_sig(st) != _fs_stat_sig(lstat_before):
                    self.send_json(
                        {"ok": False, "code": "file_changed", "error": "file changed while computing checksum; please retry"},
                        HTTPStatus.CONFLICT,
                        head_only=head_only,
                    )
                    return
                if _fs_stat_sig(lstat_after) != _fs_stat_sig(lstat_before):
                    _send_conflict(f"'{leaf_entry.name}' changed on disk; please refresh", leaf_entry, lstat_after)
                    return
                if expected_rev and not rev_matches_entry(expected_rev, leaf_entry, st, sha256_digest):
                    _send_conflict(f"'{leaf_entry.name}' changed on disk; please refresh", leaf_entry, lstat_after)
                    return
            else:
                assert target is not None
                with target.open("rb", buffering=0) as f:
                    st_open = os.fstat(f.fileno())
                    if not _stat.S_ISREG(st_open.st_mode):
                        self.send_json({"ok": False, "error": "checksum requires an existing regular file"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
                        return
                    if algo == "sha256":
                        digest, st, stable = verify_open_file_sha256(f, chunk_size=self.cfg.chunk_size)
                        sha256_digest = digest
                    else:
                        digest, sha256_digest, st, stable = verify_open_file_digest(
                            f,
                            algorithm=algo,
                            chunk_size=self.cfg.chunk_size,
                            also_sha256=False,
                        )
                try:
                    st_after: os.stat_result | None = target.stat()
                except OSError:
                    st_after = None
                if (
                    not stable
                    or st_after is None
                    or _fs_stat_sig(st_open) != _fs_stat_sig(st)
                    or _fs_stat_sig(st_after) != _fs_stat_sig(st)
                ):
                    self.send_json(
                        {"ok": False, "code": "file_changed", "error": "file changed while computing checksum; please retry"},
                        HTTPStatus.CONFLICT,
                        head_only=head_only,
                    )
                    return
        except OSError as exc:
            close_fd_quiet(fd)
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        finally:
            self._end_transfer()
        rev_out = make_content_rev(st, digest) if algo == "sha256" else _make_base_entry_rev(resp_target, st)
        self.send_json(
            {
                "ok": True,
                "path": display_path_for(self.root, resp_target),
                "algorithm": algo,
                "digest": digest,
                "size": st.st_size,
                "rev": rev_out,
            },
            head_only=head_only,
        )

    def api_text(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", [""])[0]
        mode = query.get("mode", ["preview"])[0].lower()
        tail_mode = query.get("tail", ["0"])[0] in ("1", "true", "yes")
        snippet_mode = query.get("snippet", ["0"])[0].lower() in ("1", "true", "yes")
        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if not target.exists() or not target.is_file():
            self.send_json({"ok": False, "error": "file not found"}, HTTPStatus.NOT_FOUND, head_only=head_only)
            return

        leaf_entry = resolve_entry_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        is_leaf_symlink = False
        symlink_target: str | None = None
        leaf_lstat: os.stat_result | None = None
        if leaf_entry is not None:
            try:
                leaf_lstat = leaf_entry.lstat()
                if _stat.S_ISLNK(leaf_lstat.st_mode):
                    is_leaf_symlink = True
                    try:
                        symlink_target = os.readlink(leaf_entry)
                    except OSError:
                        symlink_target = "?"
            except OSError:
                leaf_lstat = None

        if mode == "edit":
            if self.cfg.read_only:
                self.send_json({"ok": False, "error": "server is running in read-only mode"}, HTTPStatus.FORBIDDEN, head_only=head_only)
                return
            if is_leaf_symlink or leaf_entry is None:
                self.send_json(
                    {
                        "ok": False,
                        "code": "symlink_edit_blocked",
                        "error": "cannot edit through a symlink; open the target file directly",
                        "symlink_target": symlink_target,
                    },
                    HTTPStatus.FORBIDDEN,
                    head_only=head_only,
                )
                return
            fd = -1
            try:
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(str(leaf_entry), flags)
                st_before = os.fstat(fd)
                if not _stat.S_ISREG(st_before.st_mode):
                    close_fd_quiet(fd)
                    fd = -1
                    self.send_json({"ok": False, "error": "target must be a regular file"}, HTTPStatus.BAD_REQUEST, head_only=head_only)
                    return
                if st_before.st_size > self.cfg.max_edit_bytes:
                    close_fd_quiet(fd)
                    fd = -1
                    self.send_json({"ok": False, "error": "file exceeds inline edit size limit"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, head_only=head_only)
                    return
                with os.fdopen(fd, "rb", buffering=0) as f:
                    fd = -1
                    raw = _http_read_bounded(f, self.cfg.max_edit_bytes + 1)
                    st_after = os.fstat(f.fileno())
                    sha = hashlib.sha256(raw).hexdigest()
                    if len(raw) != st_before.st_size or _fs_stat_sig(st_after) != _fs_stat_sig(st_before):
                        ok_pass2 = False
                    else:
                        ok_pass2 = verify_open_range_sha256(
                            f,
                            0,
                            st_before.st_size,
                            sha,
                            st_before,
                            chunk_size=self.cfg.chunk_size,
                        )
            except OSError as exc:
                close_fd_quiet(fd)
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
                return
            try:
                leaf_after = leaf_entry.lstat()
            except OSError:
                leaf_after = None
            if (
                not ok_pass2
                or leaf_after is None
                or not _stat.S_ISREG(leaf_after.st_mode)
                or _fs_stat_sig(leaf_after) != _fs_stat_sig(st_before)
            ):
                self.send_json(
                    {"ok": False, "code": "file_changed", "error": "file changed while loading for edit; please retry"},
                    HTTPStatus.CONFLICT,
                    head_only=head_only,
                )
                return
            info = inspect_text_bytes(raw)
            if info["raw_binary"] or info["lossy"]:
                self.send_json(
                    {"ok": False, "code": "not_utf8_editable", "error": "file is binary or contains invalid UTF-8 bytes and cannot be edited safely"},
                    HTTPStatus.BAD_REQUEST,
                    head_only=head_only,
                )
                return
            if info["eol"] == "Mixed":
                self.send_json(
                    {"ok": False, "code": "mixed_eol", "error": "file has mixed line endings and is read-only to preserve exact terminators"},
                    HTTPStatus.CONFLICT,
                    head_only=head_only,
                )
                return
            self.send_json(
                {
                    "ok": True,
                    "path": display_path_for(self.root, leaf_entry),
                    "name": leaf_entry.name,
                    "size": st_after.st_size,
                    "truncated": False,
                    "tail": False,
                    "snippet": False,
                    "binary": False,
                    "lossy": False,
                    "editable": True,
                    "can_load_full_edit": False,
                    "bom": bool(info["bom"]),
                    "eol": str(info["eol"]),
                    "trailing_nl": bool(info["trailing_nl"]),
                    "hard_link_count": st_after.st_nlink,
                    "edit_blocked_reason": None,
                    "symlink_target": None,
                    "content": str(info["text"]),
                    "rev": make_content_rev(st_after, sha),
                    "etag": make_etag(st_after, content_sha256=sha),
                },
                head_only=head_only,
            )
            return

        limit = 1024 if snippet_mode else self.cfg.max_preview_bytes
        try:
            with target.open("rb", buffering=0) as f:
                st_before = os.fstat(f.fileno())
                total_size = st_before.st_size
                truncated = total_size > limit
                if truncated and tail_mode and not snippet_mode:
                    read_start = max(0, total_size - limit)
                    f.seek(read_start)
                    raw = _http_read_bounded(f, limit)
                else:
                    raw = _http_read_bounded(f, limit + 1)
                    if len(raw) > limit:
                        raw = raw[:limit]
                        truncated = True
                st = os.fstat(f.fileno())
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
        lossy = False
        bom = False
        eol = "None"
        trailing_nl = False
        editable = False
        can_load_full_edit = False
        edit_blocked_reason: str | None = None
        allow_probe = False
        rev = (
            make_entry_rev(leaf_entry, leaf_lstat, allow_probe=allow_probe)
            if (leaf_entry is not None and leaf_lstat is not None)
            else make_entry_rev(target, st, allow_probe=allow_probe)
        )
        etag = make_etag(st, weak=True)
        hard_link_count: int | None = None if is_leaf_symlink else st.st_nlink

        if is_binary:
            content = ""
            edit_blocked_reason = "binary"
        elif snippet_mode:
            content = raw.decode("utf-8", errors="replace")
            lines = content.splitlines()
            if len(lines) > 10:
                lines = lines[:10]
                truncated = True
            content = "\n".join(lines)
        elif not truncated:
            info = inspect_text_bytes(raw)
            sha = hashlib.sha256(raw).hexdigest()
            if not is_leaf_symlink:
                etag = make_etag(st, content_sha256=sha) if total_size <= _FS_ETAG_HASH_MAX_BYTES else make_etag(st, weak=True)
            if info["raw_binary"]:
                is_binary = True
                content = ""
                edit_blocked_reason = "binary"
            else:
                lossy = bool(info["lossy"])
                bom = bool(info["bom"])
                eol = str(info["eol"])
                trailing_nl = bool(info["trailing_nl"])
                content = raw.decode("utf-8", errors="replace") if lossy else str(info["text"])
                if self.cfg.read_only:
                    edit_blocked_reason = "read_only"
                elif is_leaf_symlink:
                    edit_blocked_reason = "symlink"
                elif total_size > self.cfg.max_edit_bytes:
                    edit_blocked_reason = "too_large"
                elif lossy:
                    edit_blocked_reason = "lossy_utf8"
                elif eol == "Mixed":
                    edit_blocked_reason = "mixed_eol"
                else:
                    editable = True
                    rev = make_content_rev(st, sha)
        else:
            content = raw.decode("utf-8", errors="replace")
            if self.cfg.read_only:
                edit_blocked_reason = "read_only"
            elif is_leaf_symlink:
                edit_blocked_reason = "symlink"
            elif total_size > self.cfg.max_edit_bytes:
                edit_blocked_reason = "too_large"
            else:
                can_load_full_edit = True

        resp_path_target = leaf_entry if (leaf_entry is not None and is_leaf_symlink) else target
        self.send_json(
            {
                "ok": True,
                "path": display_path_for(self.root, resp_path_target),
                "name": resp_path_target.name,
                "size": total_size,
                "truncated": truncated,
                "tail": False if snippet_mode else tail_mode,
                "snippet": snippet_mode,
                "binary": is_binary,
                "lossy": lossy,
                "editable": editable,
                "can_load_full_edit": can_load_full_edit,
                "bom": bom,
                "eol": eol,
                "trailing_nl": trailing_nl,
                "hard_link_count": hard_link_count,
                "edit_blocked_reason": edit_blocked_reason,
                "symlink_target": symlink_target,
                "content": content,
                "rev": rev,
                "etag": etag,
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
            rev_a = query.get("rev_a", [""])[0].strip()
            rev_b = query.get("rev_b", [""])[0].strip()
            try:
                res, err = slice_diff_gap(
                    path_a,
                    path_b,
                    (sa1, sa2),
                    (sb1, sb2),
                    tail=tail_mode,
                    expected_rev_a=rev_a,
                    expected_rev_b=rev_b,
                )
            except DiffFileChangedError as exc:
                self.send_json({"ok": False, "code": "file_changed", "error": str(exc)}, HTTPStatus.CONFLICT, head_only=head_only)
                return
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
        except DiffFileChangedError as exc:
            self.send_json({"ok": False, "code": "file_changed", "error": str(exc)}, HTTPStatus.CONFLICT, head_only=head_only)
            return
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        finally:
            self._end_transfer()
        self.send_json(result, head_only=head_only)

    def api_stat(self, query: dict[str, list[str]], head_only: bool = False) -> None:
        raw_path = query.get("path", ["/"])[0]
        entry = resolve_entry_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if entry is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        if is_active_staging_path(entry):
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND, head_only=head_only)
            return
        try:
            entry.lstat()
        except FileNotFoundError:
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND, head_only=head_only)
            return
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return

        details = stat_entry_details(self.root, entry, follow_symlinks=self.cfg.follow_symlinks)
        if details is None:
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND, head_only=head_only)
            return

        image_dimensions: dict[str, int] | None = None
        if (
            details.get("preview") == "image"
            and details.get("size") is not None
            and not details.get("broken")
            and not details.get("escaped")
            and not details.get("is_dir")
        ):
            try:
                img_target = entry if details.get("kind") == "file" else entry.resolve(strict=True)
                st_img = img_target.stat()
                if _stat.S_ISREG(st_img.st_mode):
                    meta = extract_image_exif(img_target)
                    w = meta.get("width")
                    h = meta.get("height")
                    if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
                        image_dimensions = {"width": w, "height": h}
            except OSError:
                image_dimensions = None
        details["image_dimensions"] = image_dimensions

        payload: dict[str, object] = {"ok": True}
        payload.update(details)
        self.send_json(payload, head_only=head_only)

    def api_dir_stats(self, query: dict[str, list[str]], head_only: bool = False) -> None:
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

        self._begin_transfer()
        try:
            stats = compute_dir_stats(
                self.root,
                target,
                max_seconds=5.0,
                max_entries=50000,
                follow_symlinks=self.cfg.follow_symlinks,
            )
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN, head_only=head_only)
            return
        finally:
            self._end_transfer()

        payload: dict[str, object] = {
            "ok": True,
            "path": display_path_for(self.root, target),
        }
        payload.update(stats)
        self.send_json(payload, head_only=head_only)
