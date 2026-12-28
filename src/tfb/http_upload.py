"""Atomic streaming raw single-file and multipart uploads for FileBrowserHandler."""

from __future__ import annotations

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


class _HttpUploadMixin:
    """Atomic raw single-file and streaming multipart upload handlers."""

    def _commit_atomic_upload(
        self,
        tmp_path: Path,
        destination: Path,
        conflict: str,
        break_hard_links: bool = False,
    ) -> Path | None:
        """Move temp upload file into final destination respecting conflict policy and no-clobber guarantees."""
        if conflict == "overwrite":
            try:
                with get_dir_lock(destination.parent):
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
        return publish_file_no_clobber(tmp_path, destination, conflict=conflict)

    def upload_files(self, target: Path, conflict: str = "rename") -> None:
        """Receive raw octet-stream or multipart uploads with atomic temp-file commits."""
        if not target.is_dir():
            self.send_json({"ok": False, "error": "uploads must target a folder"}, HTTPStatus.BAD_REQUEST)
            return
        if conflict not in ("rename", "overwrite", "skip"):
            conflict = "rename"
        break_hard_links = self.headers.get("X-TFB-Break-Hard-Links", "").strip().lower() in ("1", "true", "yes")

        content_type = self.headers.get("Content-Type", "")
        raw_filename_header = self.headers.get("X-TFB-Filename")
        if raw_filename_header is not None and "multipart/form-data" not in content_type.lower():
            self._upload_raw_single_file(target, unquote(raw_filename_header), conflict, break_hard_links=break_hard_links)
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

        self._begin_transfer()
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
                            validated_dirs: list[Path] = []
                            for rel_dir in dir_list:
                                rel_dir_str = str(rel_dir)
                                if "\\" in rel_dir_str:
                                    raise ValueError("backslashes are not allowed in upload paths")
                                dir_target = safe_upload_target(
                                    self.root, target, rel_dir_str, follow_symlinks=self.cfg.follow_symlinks
                                )
                                if dir_target is not None:
                                    validated_dirs.append(dir_target)
                            for dir_target in validated_dirs:
                                try:
                                    dir_target.mkdir(parents=True, exist_ok=True)
                                    created_dirs.append(display_path_for(self.root, dir_target))
                                except OSError:
                                    pass
                    else:
                        done = reader.stream_part_to(NullWriter())
                    continue

                if "\\" in filename:
                    raise ValueError("backslashes are not allowed in upload paths")
                destination = safe_upload_target(self.root, target, filename, follow_symlinks=self.cfg.follow_symlinks)
                if destination is None:
                    done = reader.stream_part_to(NullWriter())
                    continue

                if conflict == "skip" and (destination.exists() or destination.is_symlink()):
                    done = reader.stream_part_to(NullWriter())
                    skipped.append(display_path_for(self.root, destination))
                    continue

                destination.parent.mkdir(parents=True, exist_ok=True)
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
                    )
                    if final_dest is not None:
                        saved.append(display_path_for(self.root, final_dest))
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
                },
                HTTPStatus.CONFLICT,
            )
            return
        except ValueError as exc:
            self.close_connection = True
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except OSError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        finally:
            self._end_transfer()

        self.send_json({
            "ok": True,
            "saved": saved,
            "skipped": skipped,
            "created_dirs": created_dirs,
            "count": len(saved),
        })
        if saved or created_dirs:
            self.broadcast_change("upload", target)

    def _upload_raw_single_file(
        self,
        target: Path,
        raw_filename: str,
        conflict: str,
        break_hard_links: bool = False,
    ) -> None:
        """Fast atomic raw-body single-file upload (no multipart framing overhead)."""
        length = self._parse_content_length()
        if length is None:
            return
        if "\\" in raw_filename:
            self.close_connection = True
            self.send_json({"ok": False, "error": "backslashes are not allowed in upload paths"}, HTTPStatus.BAD_REQUEST)
            return
        destination = safe_upload_target(self.root, target, raw_filename, follow_symlinks=self.cfg.follow_symlinks)
        if destination is None:
            self.close_connection = True
            self.send_json({"ok": False, "error": "invalid upload filename"}, HTTPStatus.BAD_REQUEST)
            return

        if conflict == "skip" and (destination.exists() or destination.is_symlink()):
            # Drain body cleanly so HTTP/1.1 keep-alive stays synchronized.
            remaining = length
            while remaining > 0:
                chunk = self.rfile.read(min(self.cfg.chunk_size, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            self.send_json({"ok": True, "saved": [], "skipped": [display_path_for(self.root, destination)], "count": 0})
            return

        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = make_staging_path(destination.parent)
        fd = -1
        self._begin_transfer()
        try:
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
            )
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
            tmp_path.unlink(missing_ok=True)
            self.close_connection = True
            return
        except OSError as exc:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            tmp_path.unlink(missing_ok=True)
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        finally:
            unregister_staging_path(tmp_path)
            self._end_transfer()

        saved = [display_path_for(self.root, final_dest)] if final_dest is not None else []
        skipped = [] if final_dest is not None else [display_path_for(self.root, destination)]
        self.send_json({"ok": True, "saved": saved, "skipped": skipped, "count": len(saved)})
        if saved:
            self.broadcast_change("upload", target)
