"""Zero-temp-disk streaming ZIP and TAR archive generation over HTTP chunked encoding."""

from __future__ import annotations

import datetime as _dt
import hashlib
import io
import os
from pathlib import Path
import re
import stat as _stat
import tarfile
import time
import zipfile

from .fs import _is_within_root
from .integrity import (
    _fs_stat_sig,
    compute_open_file_sha256,
    is_active_staging_path,
    should_double_pass_verify,
)


_ARCHIVE_CTRL_ILLEGAL_RE = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]+')
_ARCHIVE_SEP_RE = re.compile(r"[\s\-_]+")
_ARCHIVE_MAX_BASENAME = 80
_ARCHIVE_MORE_RE = re.compile(r"^(.*?)(\+\d+more)$")


class ArchiveUnsupportedMemberError(OSError):
    """Raised when an archive selection includes unsupported POSIX special files."""

    def __init__(self, entries: list[str]) -> None:
        self.unsupported_entries = list(entries)
        preview = ", ".join(self.unsupported_entries[:5])
        extra = len(self.unsupported_entries) - 5
        if extra > 0:
            preview = f"{preview} (+{extra} more)"
        super().__init__(f"archive contains unsupported special files: {preview}")


class _ArchivePlan(list):
    def __init__(self, items: list[tuple[Path, str, bool]], stat_sigs: dict[str, tuple[int, int, int, int, int]]) -> None:
        super().__init__(items)
        self.stat_sigs = stat_sigs


def _archive_stat_sig(st: os.stat_result) -> tuple[int, int, int, int, int]:
    return _fs_stat_sig(st)


def _archive_verify_member(
    src: object,
    fs_path: Path,
    open_sig: tuple[int, int, int, int, int],
    arcname: str,
    hasher: object = None,
    coarse: bool = False,
) -> None:
    if _archive_stat_sig(os.fstat(src.fileno())) != open_sig or _archive_stat_sig(fs_path.stat()) != open_sig:  # type: ignore[attr-defined]
        raise OSError(f"archive member modified during read: {arcname}")
    if coarse and hasher is not None and hasattr(src, "seek"):
        src.seek(0)  # type: ignore[attr-defined]
        sha2, st2, stable2 = compute_open_file_sha256(src)
        if (
            not stable2
            or sha2 != hasher.hexdigest()  # type: ignore[attr-defined]
            or _archive_stat_sig(st2) != open_sig
            or _archive_stat_sig(fs_path.stat()) != open_sig
        ):
            raise OSError(f"archive member modified during read: {arcname}")
        src.seek(open_sig[2])  # type: ignore[attr-defined]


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


def _archive_collect(
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
    preflight: bool = False,
) -> list[tuple[Path, str, bool]]:
    rr = root.resolve()
    out: list[tuple[Path, str, bool]] = []
    unsup: list[str] = []
    sigs: dict[str, tuple[int, int, int, int, int]] = {}
    seen: set[tuple[int, int]] = set()
    used: set[str] = set()

    def utop(name: str) -> str:
        c, i = name, 1
        while c in used:
            c, i = f"{name}_{i}", i + 1
        used.add(c)
        return c

    def probe(path: Path) -> tuple[int, int, int, int, int]:
        with path.open("rb") as f:
            st = os.fstat(f.fileno())
            if not _stat.S_ISREG(st.st_mode):
                raise OSError(f"unsupported archive target: {path.name}")
            return _archive_stat_sig(st)

    def walk(directory: Path, pfx: str) -> None:
        try:
            st = directory.stat()
        except OSError:
            if preflight:
                raise
            return
        k = (st.st_dev, st.st_ino)
        if k in seen:
            return
        seen.add(k)
        try:
            with os.scandir(directory) as sc:
                kids = [e for e in sorted(sc, key=lambda e: e.name.lower()) if not is_active_staging_path(Path(e.path))]
        except OSError:
            if preflight:
                raise
            return
        n0, u0 = len(out), len(unsup)
        for e in kids:
            cp = Path(e.path)
            if is_active_staging_path(cp):
                continue
            try:
                if e.is_symlink():
                    if not follow_symlinks:
                        continue
                    cp = cp.resolve(strict=True)
                    cst = cp.stat()
                else:
                    cst = e.stat(follow_symlinks=False)
                    if not follow_symlinks and not _is_within_root(rr, cp.resolve()):
                        continue
            except OSError:
                if preflight:
                    raise
                continue
            arc = f"{pfx}/{e.name}" if pfx else e.name
            if _stat.S_ISDIR(cst.st_mode):
                walk(cp, arc)
            elif _stat.S_ISREG(cst.st_mode):
                if preflight:
                    sigs[arc] = probe(cp)
                out.append((cp, arc, False))
            elif preflight:
                unsup.append(arc)
        if len(out) == n0 and len(unsup) == u0:
            out.append((directory, pfx.rstrip("/") + "/", True))

    for t in targets:
        try:
            res = t.resolve(strict=True)
        except OSError:
            if preflight:
                raise
            continue
        if not follow_symlinks and not _is_within_root(rr, res):
            if preflight:
                raise PermissionError(f"path outside browse root: {t.name}")
            continue
        top = utop(t.name if t != rr else (rr.name or "archive"))
        st_t = res.stat()
        if _stat.S_ISDIR(st_t.st_mode):
            walk(res, top)
        elif _stat.S_ISREG(st_t.st_mode):
            if preflight:
                sigs[top] = probe(res)
            out.append((res, top, False))
        elif preflight:
            unsup.append(top)
    if unsup:
        raise ArchiveUnsupportedMemberError(unsup)
    return _ArchivePlan(out, sigs) if preflight else out


def _iter_archive_items(
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
) -> list[tuple[Path, str, bool]]:
    """Collect (filesystem_path, arcname, is_dir) tuples safely avoiding symlink escapes/loops."""
    return _archive_collect(root, targets, follow_symlinks=follow_symlinks, preflight=False)


class _ArchiveExactReader:
    """Wrap a binary stream verifying exact byte count and metadata/content stability."""

    def __init__(
        self,
        src: object,
        expected_size: int,
        arcname: str,
        fs_path: Path | None = None,
        open_sig: tuple[int, int, int, int, int] | None = None,
        coarse: bool = False,
    ) -> None:
        self._src, self._exp, self._arc = src, expected_size, arcname
        self._fp, self._sig, self._coarse = fs_path, open_sig, coarse
        self._h = hashlib.sha256() if coarse else None
        self._fin = False
        self.bytes_read = 0

    def read(self, size: int = -1) -> bytes:
        if size is not None and size > 0:
            chunks: list[bytes] = []
            rem = size
            while rem > 0:
                part = self._src.read(rem)  # type: ignore[attr-defined]
                if not part:
                    break
                chunks.append(part)
                rem -= len(part)
            blk = b"" if not chunks else (chunks[0] if len(chunks) == 1 else b"".join(chunks))
        else:
            blk = self._src.read(size)  # type: ignore[attr-defined]
        if blk:
            self.bytes_read += len(blk)
            if self.bytes_read > self._exp:
                raise OSError(f"archive member grew: {self._arc}")
            if self._sig is not None and _archive_stat_sig(os.fstat(self._src.fileno())) != self._sig:  # type: ignore[attr-defined]
                raise OSError(f"archive member modified: {self._arc}")
            if self._h is not None:
                self._h.update(blk)
            if self.bytes_read == self._exp and not self._fin and self._sig is not None and self._fp is not None:
                _archive_verify_member(self._src, self._fp, self._sig, self._arc, self._h, self._coarse)
                self._fin = True
        elif self.bytes_read != self._exp:
            raise OSError(f"archive member truncated: {self._arc}")
        return blk

    def verify_complete(self) -> None:
        if self._src.read(1) or self.bytes_read != self._exp:  # type: ignore[attr-defined]
            raise OSError(f"archive member size changed: {self._arc}")
        if self._sig is not None and self._fp is not None:
            _archive_verify_member(self._src, self._fp, self._sig, self._arc, None if self._fin else self._h, False if self._fin else self._coarse)
        elif os.fstat(self._src.fileno()).st_size != self._exp:  # type: ignore[attr-defined]
            raise OSError(f"archive member size changed: {self._arc}")


def preflight_archive_items(
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
) -> list[tuple[Path, str, bool]]:
    """Collect archive items, refuse special files, and record stat signatures before HTTP 200."""
    return _archive_collect(root, targets, follow_symlinks=follow_symlinks, preflight=True)


def _archive_open_check(src: object, fp: Path, arc: str, sigs: dict[str, tuple[int, int, int, int, int]]) -> tuple[os.stat_result, tuple[int, int, int, int, int], bool]:
    st = os.fstat(src.fileno())  # type: ignore[attr-defined]
    if not _stat.S_ISREG(st.st_mode):
        raise OSError(f"not a regular file: {arc}")
    sig = _archive_stat_sig(st)
    if (arc in sigs and sig != sigs[arc]) or _archive_stat_sig(fp.stat()) != sig:
        raise OSError(f"archive member modified: {arc}")
    return st, sig, should_double_pass_verify(st, fp.parent, allow_probe=False)


class _ArchiveBestEffortReader:
    """Single-pass bounded reader for TAR members: caps at opened size and zero-pads on early EOF."""

    def __init__(self, src: object, expected_size: int) -> None:
        self._src = src
        self._rem = max(0, int(expected_size))

    def read(self, size: int = -1) -> bytes:
        if self._rem <= 0:
            return b""
        want = self._rem if size is None or size < 0 else min(size, self._rem)
        out = bytearray()
        while len(out) < want:
            blk = self._src.read(want - len(out))  # type: ignore[attr-defined]
            if not blk:
                out.extend(b"\x00" * (want - len(out)))
                break
            out.extend(blk)
        self._rem -= want
        return bytes(out)


def stream_zip_archive(
    wfile: object,
    root: Path,
    targets: list[Path],
    follow_symlinks: bool = False,
    compress: bool = False,
    chunk_size: int = 512 * 1024,
    items: list[tuple[Path, str, bool]] | None = None,
) -> None:
    """Stream a ZIP archive directly to wfile in a single best-effort pass per member."""
    comp = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    chunked = ChunkedStreamWriter(wfile)
    ai = items if items is not None else _iter_archive_items(root, targets, follow_symlinks=follow_symlinks)
    zf = zipfile.ZipFile(chunked, mode="w", compression=comp, allowZip64=True)
    ok = False
    try:
        for fp, arc, is_dir in ai:
            if is_dir:
                info = zipfile.ZipInfo(arc, date_time=max(time.localtime(fp.stat().st_mtime)[:6], (1980, 1, 1, 0, 0, 0)))
                info.external_attr = 0o40755 << 16
                zf.writestr(info, b"")
            else:
                with fp.open("rb", buffering=0) as src:
                    st = os.fstat(src.fileno())
                    if not _stat.S_ISREG(st.st_mode):
                        raise OSError(f"not a regular file: {arc}")
                    rem = max(0, st.st_size)
                    info = zipfile.ZipInfo(arc, date_time=max(time.localtime(st.st_mtime)[:6], (1980, 1, 1, 0, 0, 0)))
                    info.compress_type = comp
                    info.external_attr = (st.st_mode & 0xFFFF) << 16
                    dst = zf.open(info, mode="w", force_zip64=rem >= 2**31)
                    while rem > 0:
                        blk = src.read(min(chunk_size, rem))
                        if not blk:
                            break
                        dst.write(blk)
                        rem -= len(blk)
                    dst.close()
        zf.close()
        ok = True
        chunked.finish()
    finally:
        if not ok:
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
    """Stream a TAR (or TAR.GZ) archive in a single best-effort pass per member."""
    chunked = ChunkedStreamWriter(wfile)
    ai = items if items is not None else _iter_archive_items(root, targets, follow_symlinks=follow_symlinks)
    tf = tarfile.open(fileobj=chunked, mode="w|gz" if compress else "w|")
    ok = False
    try:
        for fp, arc, is_dir in ai:
            if is_dir:
                st = fp.stat()
                ti = tarfile.TarInfo(name=arc.rstrip("/"))
                ti.mtime, ti.mode, ti.type, ti.size = int(st.st_mtime), st.st_mode & 0o777, tarfile.DIRTYPE, 0
                tf.addfile(ti)
            else:
                with fp.open("rb", buffering=0) as src:
                    st = os.fstat(src.fileno())
                    if not _stat.S_ISREG(st.st_mode):
                        raise OSError(f"not a regular file: {arc}")
                    ti = tarfile.TarInfo(name=arc.rstrip("/"))
                    ti.mtime, ti.mode, ti.type, ti.size = int(st.st_mtime), st.st_mode & 0o777, tarfile.REGTYPE, st.st_size
                    rdr = _ArchiveBestEffortReader(src, st.st_size)
                    tf.addfile(ti, fileobj=rdr)  # type: ignore[arg-type]
        tf.close()
        ok = True
        chunked.finish()
    finally:
        if not ok:
            chunked.abort()
            tf.closed = True
            so = getattr(tf, "fileobj", None)
            if so is not None:
                so.closed = True
                if hasattr(so, "fileobj"):
                    so.fileobj = None
