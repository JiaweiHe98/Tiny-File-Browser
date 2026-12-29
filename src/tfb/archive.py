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
        self._aborted = False

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def tell(self) -> int:
        return self._bytes_written

    def abort(self) -> None:
        self._aborted = True

    def write(self, b: bytes | bytearray | memoryview) -> int:  # type: ignore[override]
        data = bytes(b)
        length = len(data)
        if length == 0 or self._aborted:
            return length
        frame = f"{length:x}\r\n".encode("ascii") + data + b"\r\n"
        self._wfile.write(frame)  # type: ignore[attr-defined]
        self._bytes_written += length
        return length

    def flush(self) -> None:
        if not self._aborted:
            self._wfile.flush()  # type: ignore[attr-defined]

    def finish(self) -> None:
        if not self._finished and not self._aborted:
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
                children = [e for e in sorted(scanner, key=lambda e: e.name.lower()) if not is_active_staging_path(Path(e.path))]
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


class _ArchiveExactReader:
    """Wrap a binary stream verifying exact byte count read matches fstat().st_size."""

    def __init__(self, src: object, expected_size: int, arcname: str) -> None:
        self._src = src
        self._expected = expected_size
        self._arcname = arcname
        self.bytes_read = 0

    def read(self, size: int = -1) -> bytes:
        block = self._src.read(size)  # type: ignore[attr-defined]
        if block:
            self.bytes_read += len(block)
            if self.bytes_read > self._expected:
                raise OSError(f"archive member grew during read: {self._arcname}")
        elif self.bytes_read != self._expected:
            raise OSError(f"archive member truncated during read: {self._arcname}")
        return block

    def verify_complete(self) -> None:
        extra = self._src.read(1)  # type: ignore[attr-defined]
        if extra or self.bytes_read != self._expected:
            raise OSError(f"archive member size changed during read: {self._arcname}")
        st_after = os.fstat(self._src.fileno())  # type: ignore[attr-defined]
        if st_after.st_size != self._expected:
            raise OSError(f"archive member size changed during read: {self._arcname}")


def preflight_archive_items(
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
) -> list[tuple[Path, str, bool]]:
    """Collect archive items and verify target/member readability before sending HTTP 200."""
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

    def probe_readable_file(path: Path) -> None:
        with path.open("rb"):
            pass

    def walk_dir(directory: Path, arc_prefix: str) -> None:
        st = directory.stat()
        key = (st.st_dev, st.st_ino)
        if key in visited_dirs:
            return
        visited_dirs.add(key)
        with os.scandir(directory) as scanner:
            children = [e for e in sorted(scanner, key=lambda e: e.name.lower()) if not is_active_staging_path(Path(e.path))]
        if not children:
            collected.append((directory, arc_prefix.rstrip("/") + "/", True))
            return
        for dirent in children:
            child_path = Path(dirent.path)
            if is_active_staging_path(child_path):
                continue
            if dirent.is_symlink():
                if not follow_symlinks:
                    continue
                resolved = child_path.resolve(strict=True)
                child_path = resolved
            else:
                resolved = child_path.resolve()
                if not follow_symlinks and not _is_within_root(root_resolved, resolved):
                    continue
            child_arc = f"{arc_prefix}/{dirent.name}" if arc_prefix else dirent.name
            child_stat = child_path.stat()
            if _stat.S_ISDIR(child_stat.st_mode):
                walk_dir(child_path, child_arc)
            elif _stat.S_ISREG(child_stat.st_mode):
                probe_readable_file(child_path)
                collected.append((child_path, child_arc, False))

    for target in targets:
        resolved = target.resolve(strict=True)
        if not follow_symlinks and not _is_within_root(root_resolved, resolved):
            raise PermissionError(f"path outside browse root: {target.name}")
        top_name = unique_top(target.name if target != root_resolved else (root_resolved.name or "archive"))
        if resolved.is_dir():
            walk_dir(resolved, top_name)
        elif resolved.is_file():
            probe_readable_file(resolved)
            collected.append((resolved, top_name, False))
        else:
            raise OSError(f"unsupported archive target: {target.name}")

    return collected


def stream_zip_archive(
    wfile: object,
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
    compress: bool = False,
    chunk_size: int = 512 * 1024,
    items: list[tuple[Path, str, bool]] | None = None,
) -> None:
    """Stream a ZIP archive directly to wfile; abort without CD or chunk 0 on any read error."""
    compression = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    chunked = ChunkedStreamWriter(wfile)
    archive_items = items if items is not None else _iter_archive_items(root, targets, follow_symlinks=follow_symlinks)
    zf = zipfile.ZipFile(chunked, mode="w", compression=compression, allowZip64=True)
    completed = False
    try:
        for fs_path, arcname, is_dir in archive_items:
            if is_dir:
                mtime = time.localtime(fs_path.stat().st_mtime)[:6]
                info = zipfile.ZipInfo(arcname, date_time=max(mtime, (1980, 1, 1, 0, 0, 0)))
                info.external_attr = 0o40755 << 16
                zf.writestr(info, b"")
            else:
                with fs_path.open("rb") as src:
                    st = os.fstat(src.fileno())
                    expected = st.st_size
                    mtime = time.localtime(st.st_mtime)[:6]
                    info = zipfile.ZipInfo(arcname, date_time=max(mtime, (1980, 1, 1, 0, 0, 0)))
                    info.compress_type = compression
                    info.external_attr = (st.st_mode & 0xFFFF) << 16
                    dst = zf.open(info, mode="w", force_zip64=expected >= 2**31)
                    bytes_read = 0
                    while True:
                        block = src.read(chunk_size)
                        if not block:
                            break
                        bytes_read += len(block)
                        if bytes_read > expected:
                            raise OSError(f"archive member grew during read: {arcname}")
                        dst.write(block)
                    st_after = os.fstat(src.fileno())
                    if bytes_read != expected or st_after.st_size != expected:
                        raise OSError(f"archive member size changed during read: {arcname}")
                    dst.close()
        zf.close()
        completed = True
        chunked.finish()
    except BaseException:
        chunked.abort()
        zf.fp = None
        raise
    finally:
        if not completed:
            chunked.abort()
            zf.fp = None


def stream_tar_archive(
    wfile: object,
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
    compress: bool = False,
    chunk_size: int = 512 * 1024,
    items: list[tuple[Path, str, bool]] | None = None,
) -> None:
    """Stream a TAR (or TAR.GZ) archive; abort without EOF blocks or chunk 0 on any read error."""
    mode = "w|gz" if compress else "w|"
    chunked = ChunkedStreamWriter(wfile)
    archive_items = items if items is not None else _iter_archive_items(root, targets, follow_symlinks=follow_symlinks)
    tf = tarfile.open(fileobj=chunked, mode=mode)
    completed = False
    try:
        for fs_path, arcname, is_dir in archive_items:
            if is_dir:
                st = fs_path.stat()
                tinfo = tarfile.TarInfo(name=arcname.rstrip("/"))
                tinfo.mtime = int(st.st_mtime)
                tinfo.mode = st.st_mode & 0o777
                tinfo.type = tarfile.DIRTYPE
                tinfo.size = 0
                tf.addfile(tinfo)
            else:
                with fs_path.open("rb") as src:
                    st = os.fstat(src.fileno())
                    expected = st.st_size
                    tinfo = tarfile.TarInfo(name=arcname.rstrip("/"))
                    tinfo.mtime = int(st.st_mtime)
                    tinfo.mode = st.st_mode & 0o777
                    tinfo.type = tarfile.REGTYPE
                    tinfo.size = expected
                    reader = _ArchiveExactReader(src, expected, arcname)
                    tf.addfile(tinfo, fileobj=reader)  # type: ignore[arg-type]
                    reader.verify_complete()
        tf.close()
        completed = True
        chunked.finish()
    except BaseException:
        chunked.abort()
        tf.closed = True
        stream_obj = getattr(tf, "fileobj", None)
        if stream_obj is not None:
            stream_obj.closed = True
            if hasattr(stream_obj, "fileobj"):
                stream_obj.fileobj = None
        raise
    finally:
        if not completed:
            chunked.abort()
            tf.closed = True
            stream_obj = getattr(tf, "fileobj", None)
            if stream_obj is not None:
                stream_obj.closed = True
                if hasattr(stream_obj, "fileobj"):
                    stream_obj.fileobj = None
