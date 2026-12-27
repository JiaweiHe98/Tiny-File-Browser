"""Mutating JSON API endpoints for FileBrowserHandler."""

from __future__ import annotations

from http import HTTPStatus
import os
from pathlib import Path
import secrets
import shutil

from .fs import (
    display_path_for,
    plan_copy_operations,
    plan_move_operations,
    resolve_browse_path,
    resolve_entry_path,
    safe_child,
    unique_path,
    web_path_for,
)


class _HttpWriteApiMixin:
    """Mutating JSON API endpoint handlers."""

    def api_save_text(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        raw_path = str(payload.get("path", ""))
        content = payload.get("content")
        if not isinstance(content, str):
            self.send_json({"ok": False, "error": "content must be a string"}, HTTPStatus.BAD_REQUEST)
            return
        encoded = content.encode("utf-8")
        if len(encoded) > self.cfg.max_edit_bytes:
            self.send_json({"ok": False, "error": "file exceeds inline edit size limit"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return

        target = resolve_browse_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if target is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not target.exists() or not target.is_file():
            self.send_json({"ok": False, "error": "target must be an existing regular file"}, HTTPStatus.NOT_FOUND)
            return

        tmp_path = target.parent / f".tfb-tmp-{secrets.token_hex(8)}"
        try:
            with tmp_path.open("wb") as out:
                out.write(encoded)
            os.replace(tmp_path, target)
        except OSError as exc:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return

        self.send_json({"ok": True, "path": display_path_for(self.root, target), "size": len(encoded)})
        self.broadcast_change("save", target.parent)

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
        try:
            destination.mkdir(parents=False, exist_ok=False)
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        self.send_json({"ok": True, "path": display_path_for(self.root, destination), "href": web_path_for(self.root, destination)})
        self.broadcast_change("mkdir", parent)

    def api_rename(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        raw_path = str(payload.get("path", ""))
        new_name = str(payload.get("new_name", payload.get("name", "")))
        entry = resolve_entry_path(self.root, raw_path, follow_symlinks=self.cfg.follow_symlinks)
        if entry is None:
            self.send_json({"ok": False, "error": "path is outside the browse root"}, HTTPStatus.FORBIDDEN)
            return
        if not entry.exists() and not entry.is_symlink():
            self.send_json({"ok": False, "error": "path does not exist"}, HTTPStatus.NOT_FOUND)
            return
        self._perform_rename(entry, new_name)

    def _perform_rename(self, entry: Path, new_name: str) -> None:
        if entry == self.root:
            self.send_json({"ok": False, "error": "cannot rename the browse root"}, HTTPStatus.BAD_REQUEST)
            return
        destination = safe_child(entry.parent, new_name)
        if destination is None:
            self.send_json({"ok": False, "error": "new name must be a plain file or folder name"}, HTTPStatus.BAD_REQUEST)
            return
        if destination.exists() or destination.is_symlink():
            self.send_json({"ok": False, "error": "a file or folder with that name already exists"}, HTTPStatus.CONFLICT)
            return
        try:
            entry.rename(destination)
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        self.send_json({"ok": True, "path": web_path_for(self.root, destination), "display_path": display_path_for(self.root, destination)})
        self.broadcast_change("rename", entry.parent)

    def api_move(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        sources_raw = payload.get("sources")
        dest_raw = str(payload.get("destination", ""))
        if not isinstance(sources_raw, list) or not sources_raw:
            self.send_json({"ok": False, "error": "sources must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        dest_dir = resolve_browse_path(self.root, dest_raw, follow_symlinks=self.cfg.follow_symlinks)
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
        )
        if err is not None:
            code, message = err
            self.send_json({"ok": False, "error": message}, HTTPStatus(code))
            return

        moved: list[str] = []
        touched_parents: set[Path] = set()
        error_exc: OSError | None = None
        try:
            for entry, target in operations:
                src_parent = entry.parent
                shutil.move(str(entry), str(target))
                touched_parents.add(src_parent)
                touched_parents.add(dest_dir)
                moved.append(display_path_for(self.root, target))
        except OSError as exc:
            error_exc = exc
        finally:
            if error_exc is not None:
                self.send_json({"ok": False, "error": str(error_exc)}, HTTPStatus.FORBIDDEN)
            else:
                self.send_json({"ok": True, "moved": moved, "count": len(moved)})
            if moved:
                for parent in touched_parents:
                    self.broadcast_change("move", parent)

    def api_copy(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        sources_raw = payload.get("sources")
        dest_raw = str(payload.get("destination", ""))
        if not isinstance(sources_raw, list) or not sources_raw:
            self.send_json({"ok": False, "error": "sources must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        dest_dir = resolve_browse_path(self.root, dest_raw, follow_symlinks=self.cfg.follow_symlinks)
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
        )
        if err is not None:
            code, message = err
            self.send_json({"ok": False, "error": message}, HTTPStatus(code))
            return

        copied: list[str] = []
        error_exc: OSError | None = None
        try:
            for entry in entries:
                target = unique_path(dest_dir / entry.name)
                if entry.is_symlink():
                    os.symlink(os.readlink(entry), target)
                elif entry.is_dir():
                    shutil.copytree(entry, target, symlinks=True)
                else:
                    shutil.copy2(entry, target)
                copied.append(display_path_for(self.root, target))
        except OSError as exc:
            error_exc = exc
        finally:
            if error_exc is not None:
                self.send_json({"ok": False, "error": str(error_exc)}, HTTPStatus.FORBIDDEN)
            else:
                self.send_json({"ok": True, "copied": copied, "count": len(copied)})
            if copied:
                self.broadcast_change("copy", dest_dir)

    def api_delete(self) -> None:
        payload = self.read_json_body()
        if payload is None:
            return
        paths_raw = payload.get("paths")
        if not isinstance(paths_raw, list) or not paths_raw:
            self.send_json({"ok": False, "error": "paths must be a non-empty list"}, HTTPStatus.BAD_REQUEST)
            return
        entries: list[Path] = []
        for raw in paths_raw:
            entry = resolve_entry_path(self.root, str(raw), follow_symlinks=self.cfg.follow_symlinks)
            if entry is None:
                self.send_json({"ok": False, "error": f"path is outside the browse root: {raw}"}, HTTPStatus.FORBIDDEN)
                return
            if not entry.exists() and not entry.is_symlink():
                self.send_json({"ok": False, "error": f"path does not exist: {raw}"}, HTTPStatus.NOT_FOUND)
                return
            entries.append(entry)
        self._perform_delete(entries)

    def _perform_delete(self, entries: list[Path]) -> None:
        touched_parents: set[Path] = set()
        deleted = 0
        for entry in entries:
            if entry == self.root:
                self.send_json({"ok": False, "error": "cannot delete the browse root"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                parent = entry.parent
                if entry.is_symlink():
                    entry.unlink()
                elif entry.is_dir():
                    shutil.rmtree(entry)
                elif entry.is_file():
                    entry.unlink()
                else:
                    self.send_json({"ok": False, "error": "can only delete files, symlinks, or folders"}, HTTPStatus.BAD_REQUEST)
                    return
                touched_parents.add(parent)
                deleted += 1
            except OSError as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
                return
        self.send_json({"ok": True, "deleted": deleted})
        for parent in touched_parents:
            self.broadcast_change("delete", parent)
