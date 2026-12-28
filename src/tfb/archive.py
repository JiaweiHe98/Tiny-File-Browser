"""Zero-temp-disk streaming ZIP and TAR archive generation over HTTP chunked encoding."""

from __future__ import annotations

import datetime as _dt
import io
import os
from pathlib import Path
import re
import stat as _stat
import tarfile
import time
import zipfile

from .fs import _is_within_root, is_active_staging_path


_ARCHIVE_CTRL_ILLEGAL_RE = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]+')
_ARCHIVE_SEP_RE = re.compile(r"[\s\-_]+")
_ARCHIVE_MAX_BASENAME = 80
_ARCHIVE_MORE_RE = re.compile(r"^(.*?)(\+\d+more)$")


def _sanitize_archive_token(raw: str, max_len: int) -> str:
    """Sanitize a filename/folder segment for safe cross-platform archive names."""
    if max_len <= 0:
        return ""
    cleaned = _ARCHIVE_CTRL_ILLEGAL_RE.sub("-", raw)
    cleaned = _ARCHIVE_SEP_RE.sub("-", cleaned)
    cleaned = cleaned.strip(".-_")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].strip(".-_")
    return cleaned


def _archive_item_token(path: Path, max_len: int) -> str:
    """Extract a readable token for one selected entry (dirs keep full name, files use stem)."""
    name = path.name
    if path.is_dir():
        raw = name
    else:
        stem = path.stem
        raw = stem if stem and stem not in (".", "..") else name.lstrip(".")
        if name.startswith(".") and name.count(".") == 1:
            raw = name.lstrip(".")
    return _sanitize_archive_token(raw, max_len)


def build_archive_basename(
    root: Path,
    targets: list[Path],
    now: _dt.datetime | None = None,
) -> str:
    """Build a descriptive, filesystem-safe archive basename (without extension)."""
    root_resolved = root.resolve()
    if not targets:
        return _sanitize_archive_token(root_resolved.name or "files", _ARCHIVE_MAX_BASENAME) or "files"

    if len(targets) == 1:
        single = targets[0]
        try:
            if single.resolve() == root_resolved:
                return root_resolved.name or "root"
        except OSError:
            pass
        return single.name

    ordered = sorted(targets, key=lambda p: (not p.is_dir(), p.name.lower(), str(p).lower()))

    parent_dirs: list[str] = []
    for item in ordered:
        try:
            parent_dirs.append(str(item.parent.resolve()))
        except OSError:
            parent_dirs.append(str(root_resolved))
    try:
        common_dir = Path(os.path.commonpath(parent_dirs)).resolve()
    except (ValueError, OSError):
        common_dir = root_resolved
    if not _is_within_root(root_resolved, common_dir) or common_dir == root_resolved:
        context_raw = root_resolved.name or "files"
    else:
        context_raw = common_dir.name or root_resolved.name or "files"
    context = _sanitize_archive_token(context_raw, 24)

    count = len(ordered)
    if count == 2:
        t1 = _archive_item_token(ordered[0], 18)
        t2 = _archive_item_token(ordered[1], 18)
        if t1 and t2 and t1.lower() != t2.lower() and len(t1) + len(t2) + 1 <= 28:
            items_part = f"{t1}_{t2}"
        elif t1:
            items_part = f"{t1}+1more"
        else:
            items_part = "2-items"
    else:
        t1 = _archive_item_token(ordered[0], 22)
        items_part = f"{t1}+{count - 1}more" if t1 else f"{count}-items"

    stamp = (now or _dt.datetime.now()).strftime("%Y%m%d-%H%M")
    parts = [p for p in (context, items_part, stamp) if p]
    basename = "_".join(parts)
    if len(basename) <= _ARCHIVE_MAX_BASENAME:
        return basename

    # Trim context first (down to empty), then leading token before +Nmore.
    excess = len(basename) - _ARCHIVE_MAX_BASENAME
    if context:
        if len(context) + 1 <= excess:
            context = ""
        else:
            context = context[: len(context) - excess].strip(".-_")
        parts = [p for p in (context, items_part, stamp) if p]
        basename = "_".join(parts)

    if len(basename) > _ARCHIVE_MAX_BASENAME:
        overflow = len(basename) - _ARCHIVE_MAX_BASENAME
        match = _ARCHIVE_MORE_RE.match(items_part)
        if match:
            lead, suffix = match.group(1), match.group(2)
            new_lead_len = max(0, len(lead) - overflow)
            lead = lead[:new_lead_len].strip(".-_")
            items_part = f"{lead}{suffix}" if lead else suffix.lstrip("+")
        else:
            keep = max(1, len(items_part) - overflow)
            items_part = items_part[:keep].strip(".-_") or f"{count}-items"
        parts = [p for p in (context, items_part, stamp) if p]
        basename = "_".join(parts)

    return basename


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
            if is_active_staging_path(Path(dirent.path)):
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
