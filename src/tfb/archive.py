"""Zero-temp-disk streaming ZIP and TAR archive generation over HTTP chunked encoding."""

from __future__ import annotations

import io
import os
from pathlib import Path
import stat as _stat
import tarfile
import time
import zipfile

from .fs import _is_within_root


class ChunkedStreamWriter(io.RawIOBase):
    """Non-seekable writable stream that emits HTTP/1.1 Transfer-Encoding: chunked frames."""

    def __init__(self, target_wfile: object) -> None:
        super().__init__()
        self._wfile = target_wfile
        self._bytes_written = 0
        self._finished = False

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def tell(self) -> int:
        return self._bytes_written

    def write(self, b: bytes | bytearray | memoryview) -> int:  # type: ignore[override]
        data = bytes(b)
        length = len(data)
        if length == 0:
            return 0
        frame = f"{length:x}\r\n".encode("ascii") + data + b"\r\n"
        self._wfile.write(frame)  # type: ignore[attr-defined]
        self._bytes_written += length
        return length

    def flush(self) -> None:
        self._wfile.flush()  # type: ignore[attr-defined]

    def finish(self) -> None:
        if not self._finished:
            self._finished = True
            self._wfile.write(b"0\r\n\r\n")  # type: ignore[attr-defined]
            self._wfile.flush()  # type: ignore[attr-defined]


def _iter_archive_items(
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
) -> list[tuple[Path, str, bool]]:
    """Collect (filesystem_path, arcname, is_dir) tuples safely avoiding symlink escapes/loops."""
    root_resolved = root.resolve()
    collected: list[tuple[Path, str, bool]] = []
    visited_dirs: set[tuple[int, int]] = set()
    used_top_names: set[str] = set()

    def unique_top(name: str) -> str:
        candidate = name
        idx = 1
        while candidate in used_top_names:
            candidate = f"{name}_{idx}"
            idx += 1
        used_top_names.add(candidate)
        return candidate

    def walk_dir(directory: Path, arc_prefix: str) -> None:
        try:
            st = directory.stat()
        except OSError:
            return
        key = (st.st_dev, st.st_ino)
        if key in visited_dirs:
            return
        visited_dirs.add(key)

        try:
            with os.scandir(directory) as scanner:
                children = sorted(scanner, key=lambda e: e.name.lower())
        except OSError:
            return

        if not children:
            collected.append((directory, arc_prefix.rstrip("/") + "/", True))
            return

        for dirent in children:
            if dirent.name.startswith(".tfb-tmp-"):
                continue
            child_path = Path(dirent.path)
            if dirent.is_symlink():
                if not follow_symlinks:
                    continue
                try:
                    resolved = child_path.resolve(strict=True)
                except OSError:
                    continue
                child_path = resolved
            else:
                try:
                    resolved = child_path.resolve()
                except OSError:
                    continue
                if not follow_symlinks and not _is_within_root(root_resolved, resolved):
                    continue

            child_arc = f"{arc_prefix}/{dirent.name}" if arc_prefix else dirent.name
            try:
                child_stat = child_path.stat()
            except OSError:
                continue
            if _stat.S_ISDIR(child_stat.st_mode):
                walk_dir(child_path, child_arc)
            elif _stat.S_ISREG(child_stat.st_mode):
                collected.append((child_path, child_arc, False))

    for target in targets:
        try:
            resolved = target.resolve(strict=True)
        except OSError:
            continue
        if not follow_symlinks and not _is_within_root(root_resolved, resolved):
            continue
        top_name = unique_top(target.name if target != root_resolved else (root_resolved.name or "archive"))
        if resolved.is_dir():
            walk_dir(resolved, top_name)
        elif resolved.is_file():
            collected.append((resolved, top_name, False))

    return collected


def stream_zip_archive(
    wfile: object,
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
    compress: bool = False,
    chunk_size: int = 512 * 1024,
) -> None:
    """Stream a ZIP archive directly to wfile using HTTP chunked encoding (zero temp disk)."""
    compression = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    chunked = ChunkedStreamWriter(wfile)
    items = _iter_archive_items(root, targets, follow_symlinks=follow_symlinks)
    try:
        with zipfile.ZipFile(chunked, mode="w", compression=compression, allowZip64=True) as zf:
            for fs_path, arcname, is_dir in items:
                if is_dir:
                    try:
                        mtime = time.localtime(fs_path.stat().st_mtime)[:6]
                    except OSError:
                        mtime = (1980, 1, 1, 0, 0, 0)
                    info = zipfile.ZipInfo(arcname, date_time=max(mtime, (1980, 1, 1, 0, 0, 0)))
                    info.external_attr = 0o40755 << 16
                    zf.writestr(info, b"")
                else:
                    try:
                        st = fs_path.stat()
                        mtime = time.localtime(st.st_mtime)[:6]
                        info = zipfile.ZipInfo(arcname, date_time=max(mtime, (1980, 1, 1, 0, 0, 0)))
                        info.compress_type = compression
                        info.external_attr = (st.st_mode & 0xFFFF) << 16
                        with fs_path.open("rb") as src, zf.open(info, mode="w", force_zip64=st.st_size >= 2**31) as dst:
                            while True:
                                block = src.read(chunk_size)
                                if not block:
                                    break
                                dst.write(block)
                    except OSError:
                        continue
    finally:
        chunked.finish()


def stream_tar_archive(
    wfile: object,
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
    compress: bool = False,
    chunk_size: int = 512 * 1024,
) -> None:
    """Stream a TAR (or TAR.GZ) archive directly to wfile using HTTP chunked encoding."""
    mode = "w|gz" if compress else "w|"
    chunked = ChunkedStreamWriter(wfile)
    items = _iter_archive_items(root, targets, follow_symlinks=follow_symlinks)
    try:
        with tarfile.open(fileobj=chunked, mode=mode) as tf:
            for fs_path, arcname, is_dir in items:
                try:
                    st = fs_path.stat()
                    tinfo = tarfile.TarInfo(name=arcname.rstrip("/"))
                    tinfo.mtime = int(st.st_mtime)
                    tinfo.mode = st.st_mode & 0o777
                    if is_dir:
                        tinfo.type = tarfile.DIRTYPE
                        tinfo.size = 0
                        tf.addfile(tinfo)
                    else:
                        tinfo.type = tarfile.REGTYPE
                        tinfo.size = st.st_size
                        with fs_path.open("rb") as src:
                            tf.addfile(tinfo, fileobj=src)
                except OSError:
                    continue
    finally:
        chunked.finish()
