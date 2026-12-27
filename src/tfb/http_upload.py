"""Atomic streaming raw single-file and multipart uploads for FileBrowserHandler."""

from __future__ import annotations

from http import HTTPStatus
import json
import os
from pathlib import Path
import secrets
from urllib.parse import unquote

from .fs import display_path_for, safe_upload_target, unique_path
from .multipart import (
    MultipartStreamReader,
    NullWriter,
    parse_content_disposition,
    parse_content_type_boundary,
)


class _HttpUploadMixin:
    """Atomic raw single-file and streaming multipart upload handlers."""

    def _commit_atomic_upload(self, tmp_path: Path, destination: Path, conflict: str) -> Path | None:
        """Move temp upload file into final destination respecting conflict policy."""
        if conflict == "skip":
            if destination.exists() or destination.is_symlink():
                tmp_path.unlink(missing_ok=True)
                return None
            os.replace(tmp_path, destination)
            return destination
        if conflict == "overwrite":
            if destination.is_dir() and not destination.is_symlink():
                tmp_path.unlink(missing_ok=True)
                raise OSError(f"cannot overwrite directory '{destination.name}' with a file")
            os.replace(tmp_path, destination)
            return destination
        # Default: 'rename'
        final_dest = unique_path(destination)
        os.replace(tmp_path, final_dest)
        return final_dest

    def upload_files(self, target: Path, conflict: str = "rename") -> None:
        """Receive raw octet-stream or multipart uploads with atomic temp-file commits."""
        if not target.is_dir():
            self.send_json({"ok": False, "error": "uploads must target a folder"}, HTTPStatus.BAD_REQUEST)
            return
        if conflict not in ("rename", "overwrite", "skip"):
            conflict = "rename"

        content_type = self.headers.get("Content-Type", "")
        raw_filename_header = self.headers.get("X-TFB-Filename")
        if raw_filename_header is not None and "multipart/form-data" not in content_type.lower():
            self._upload_raw_single_file(target, unquote(raw_filename_header), conflict)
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
                            if isinstance(dir_list, list):
                                for rel_dir in dir_list:
                                    dir_target = safe_upload_target(
                                        self.root, target, str(rel_dir), follow_symlinks=self.cfg.follow_symlinks
                                    )
                                    if dir_target is not None:
                                        dir_target.mkdir(parents=True, exist_ok=True)
                                        created_dirs.append(display_path_for(self.root, dir_target))
                        except (ValueError, OSError):
                            pass
                    else:
                        done = reader.stream_part_to(NullWriter())
                    continue

                destination = safe_upload_target(self.root, target, filename, follow_symlinks=self.cfg.follow_symlinks)
                if destination is None:
                    done = reader.stream_part_to(NullWriter())
                    continue

                if conflict == "skip" and (destination.exists() or destination.is_symlink()):
                    done = reader.stream_part_to(NullWriter())
                    skipped.append(display_path_for(self.root, destination))
                    continue

                destination.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = destination.parent / f".tfb-tmp-{secrets.token_hex(8)}"
                try:
                    with tmp_path.open("wb") as output:
                        done = reader.stream_part_to(output)
                    final_dest = self._commit_atomic_upload(tmp_path, destination, conflict)
                    if final_dest is not None:
                        saved.append(display_path_for(self.root, final_dest))
                    else:
                        skipped.append(display_path_for(self.root, destination))
                except BaseException:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise
        except ValueError as exc:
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

    def _upload_raw_single_file(self, target: Path, raw_filename: str, conflict: str) -> None:
        """Fast atomic raw-body single-file upload (no multipart framing overhead)."""
        length = self._parse_content_length()
        if length is None:
            return
        destination = safe_upload_target(self.root, target, raw_filename, follow_symlinks=self.cfg.follow_symlinks)
        if destination is None:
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
        tmp_path = destination.parent / f".tfb-tmp-{secrets.token_hex(8)}"
        self._begin_transfer()
        try:
            remaining = length
            with tmp_path.open("wb") as output:
                while remaining > 0:
                    chunk = self.rfile.read(min(self.cfg.chunk_size, remaining))
                    if not chunk:
                        raise ValueError("unexpected EOF during upload")
                    output.write(chunk)
                    remaining -= len(chunk)
            final_dest = self._commit_atomic_upload(tmp_path, destination, conflict)
        except ValueError as exc:
            tmp_path.unlink(missing_ok=True)
            self.close_connection = True
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except (BrokenPipeError, ConnectionResetError):
            tmp_path.unlink(missing_ok=True)
            self.close_connection = True
            return
        except OSError as exc:
            tmp_path.unlink(missing_ok=True)
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        finally:
            self._end_transfer()

        saved = [display_path_for(self.root, final_dest)] if final_dest is not None else []
        skipped = [] if final_dest is not None else [display_path_for(self.root, destination)]
        self.send_json({"ok": True, "saved": saved, "skipped": skipped, "count": len(saved)})
        if saved:
            self.broadcast_change("upload", target)
