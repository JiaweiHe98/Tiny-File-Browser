"""Backend file integrity kernel: volume capabilities, two-pass hashing, staging, secondary data, and hard-link tracking."""

from __future__ import annotations

from collections.abc import Callable, Iterable
import ctypes
from dataclasses import dataclass
import errno
import hashlib
import os
from pathlib import Path
import secrets
import stat as _stat
import struct
import sys
import threading
import time
import unicodedata


_FS_AT_FDCWD = -100
_FS_RENAME_NOREPLACE = 1
_FS_DARWIN_AT_FDCWD = -2
_FS_DARWIN_RENAME_EXCL = 4
_FS_DARWIN_XATTR_NOFOLLOW = 1
_FS_DARWIN_ENOATTR = 93
_INT_DARWIN_ATTR_BIT_MAP_COUNT = 5
_INT_DARWIN_ATTR_VOL_INFO = 0x80000000
_INT_DARWIN_ATTR_VOL_CAPABILITIES = 0x00020000
_INT_DARWIN_VOL_CAP_INT_EXTENDED_ATTR = 0x00004000
_FS_DARWIN_EXCLUDED_XATTRS = frozenset({
    "com.apple.quarantine",
    "com.apple.provenance",
    "com.apple.macl",
    "com.apple.decmpfs",
    "com.apple.rootless",
    "com.apple.lastuseddate#PS",
})
_FS_DARWIN_EXCLUDED_XATTR_PREFIXES = (
    "com.apple.security.",
    "com.apple.system.",
    "com.apple.acl.",
    "com.apple.genstore.",
)
_FS_COARSE_TS_PROBE_NS = 1_700_000_000_123_456_789
_FS_XATTR_UNSUPPORTED_ERRNOS = frozenset(
    e for e in (
        getattr(errno, "ENOTSUP", None),
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "ENOSYS", None),
        getattr(errno, "ENODATA", None),
        getattr(errno, "EPERM", None),
        _FS_DARWIN_ENOATTR,
    ) if e is not None
)

_FS_STAGING_LOCK = threading.Lock()
_FS_ACTIVE_STAGING: set[str] = set()
_FS_ACTIVE_STAGING_INODES: set[tuple[int, int]] = set()
_FS_STAGING_PATH_INODES: dict[str, tuple[int, int]] = {}
_FS_ACTIVE_UPLOAD_DIRS: dict[tuple[int, int], int] = {}
_FS_VOL_CAPS_GUARD = threading.Lock()
_FS_VOL_CAPS_CACHE: dict[int, dict[str, bool]] = {}
_FS_COARSE_TS_GUARD = threading.Lock()
_FS_COARSE_TS_CACHE: dict[int, bool] = {}
_FS_DARWIN_LIBC_CACHE: object | None = None

_INT_ORPHAN_STAGING_INODES: set[tuple[int, int]] = set()
_INT_ACTIVE_OP_DIRS: dict[tuple[int, int], int] = {}
_INT_APPLEDOUBLE_GUARD = threading.Lock()
_INT_APPLEDOUBLE_CACHE: dict[int, bool] = {}
_INT_APPLEDOUBLE_MAGIC = b"\x00\x05\x16\x07\x00\x02\x00\x00"
_INT_CHECKSUM_ALGORITHMS = ("md5", "sha1", "sha256", "sha384", "sha512", "blake2b", "blake2s")


class NoClobberUnsupportedError(OSError):
    """Raised when a destination filesystem lacks atomic no-clobber publication primitives."""

    def __init__(self, message: str) -> None:
        super().__init__(errno.ENOTSUP, message)


class SecondaryDataUnsupportedError(OSError):
    """Raised when resource fork or safe user xattrs cannot be preserved or verified."""

    def __init__(
        self,
        source: Path,
        failed_attrs: list[str],
        message: str = "",
        failed_paths: list[str] | None = None,
    ) -> None:
        self.source = source
        self.failed_attrs = list(failed_attrs)
        self.failed_paths = list(failed_paths) if failed_paths is not None else [str(source)]
        detail = message or (
            f"cannot preserve or verify secondary data ({', '.join(self.failed_attrs)}) for '{source.name}'"
        )
        super().__init__(errno.ENOTSUP, detail)


class HardLinkCrossVolumeUnsupportedError(OSError):
    """Raised when a cross-volume move contains intra-tree hard links targeting linkless storage."""

    def __init__(
        self,
        source: Path,
        groups: list[list[str]],
        message: str = "",
    ) -> None:
        self.source = source
        self.groups = [list(g) for g in groups]
        detail = message or (
            f"cannot move '{source.name}' across volumes: destination storage does not support hard links "
            f"({len(self.groups)} shared-inode group(s) detected); use Copy to create independent files"
        )
        super().__init__(errno.EXDEV, detail)


class CopyCoherenceError(OSError):
    """Raised when a source entry changed during read or copy and output was discarded."""

    def __init__(self, source: Path, message: str = "") -> None:
        self.source = source
        super().__init__(errno.EAGAIN, message or f"'{source.name}' changed during copy; output discarded")


class CrossDevicePartialMoveError(OSError):
    """Raised when a cross-device move published destination completely but retained source items."""

    def __init__(
        self,
        source: Path,
        destination: Path,
        cause: OSError | str,
        retained_sources: list[str] | None = None,
    ) -> None:
        code = (cause.errno or errno.EIO) if isinstance(cause, OSError) else errno.EIO
        super().__init__(code, f"copied '{source.name}' to destination, but retained source items: {cause}")
        self.source = source
        self.destination = destination
        self.retained_sources = list(retained_sources or [])


@dataclass(frozen=True)
class VolumeCapabilities:
    """Immutable snapshot of probed filesystem integrity capabilities for a single volume."""

    case_insensitive: bool
    unicode_normalizing: bool
    coarse_timestamps: bool
    supports_hardlink: bool
    supports_rename_noreplace: bool
    uses_appledouble_xattrs: bool


def _fs_stat_sig(st: os.stat_result) -> tuple[int, int, int, int, int]:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _fs_staging_key(path: Path) -> str:
    try:
        resolved = path.parent.resolve() / path.name
    except OSError:
        resolved = Path(os.path.abspath(str(path)))
    return os.path.normcase(os.path.abspath(str(resolved)))


def register_staging_path(path: Path) -> None:
    """Register an in-flight temporary staging path (and inode when present) owned by this process."""
    key = _fs_staging_key(path)
    ino_key: tuple[int, int] | None = None
    try:
        st = path.lstat()
        ino_key = (st.st_dev, st.st_ino)
    except OSError:
        pass
    with _FS_STAGING_LOCK:
        _FS_ACTIVE_STAGING.add(key)
        if ino_key is not None:
            prev_ino = _FS_STAGING_PATH_INODES.get(key)
            _FS_STAGING_PATH_INODES[key] = ino_key
            _FS_ACTIVE_STAGING_INODES.add(ino_key)
            if (
                prev_ino is not None
                and prev_ino != ino_key
                and prev_ino not in _FS_STAGING_PATH_INODES.values()
            ):
                _FS_ACTIVE_STAGING_INODES.discard(prev_ino)


def register_staging_inode(path: Path, st: os.stat_result) -> tuple[int, int]:
    """Bind an active staging path and its (st_dev, st_ino) identity."""
    key = _fs_staging_key(path)
    ino_key = (st.st_dev, st.st_ino)
    with _FS_STAGING_LOCK:
        prev_ino = _FS_STAGING_PATH_INODES.get(key)
        _FS_ACTIVE_STAGING.add(key)
        _FS_STAGING_PATH_INODES[key] = ino_key
        _FS_ACTIVE_STAGING_INODES.add(ino_key)
        if (
            prev_ino is not None
            and prev_ino != ino_key
            and prev_ino not in _FS_STAGING_PATH_INODES.values()
        ):
            _FS_ACTIVE_STAGING_INODES.discard(prev_ino)
    return ino_key


def unregister_staging_path(path: Path, ino_key: tuple[int, int] | None = None) -> None:
    """Remove an owned staging path and inode (including stale renamed keys) once finished."""
    key = _fs_staging_key(path)
    target_name = os.path.normcase(path.name)
    with _FS_STAGING_LOCK:
        _FS_ACTIVE_STAGING.discard(key)
        mapped = _FS_STAGING_PATH_INODES.pop(key, None)
        if mapped is None and ino_key is not None and target_name:
            stale_keys = [
                k for k, v in _FS_STAGING_PATH_INODES.items()
                if v == ino_key and os.path.basename(k) == target_name
            ]
            for sk in stale_keys:
                _FS_STAGING_PATH_INODES.pop(sk, None)
                _FS_ACTIVE_STAGING.discard(sk)
        if mapped is not None or ino_key is not None:
            remaining_inodes = set(_FS_STAGING_PATH_INODES.values())
            if mapped is not None and mapped not in remaining_inodes:
                _FS_ACTIVE_STAGING_INODES.discard(mapped)
            if ino_key is not None and ino_key not in remaining_inodes:
                _FS_ACTIVE_STAGING_INODES.discard(ino_key)


def _int_quarantine_staging_inode(path: Path, ino_key: tuple[int, int]) -> None:
    """Quarantine an uncleaned staging inode while releasing its active path mapping."""
    key = _fs_staging_key(path)
    target_name = os.path.normcase(path.name)
    with _FS_STAGING_LOCK:
        _INT_ORPHAN_STAGING_INODES.add(ino_key)
        _FS_ACTIVE_STAGING.discard(key)
        mapped = _FS_STAGING_PATH_INODES.pop(key, None)
        if mapped is None and target_name:
            stale_keys = [
                k for k, v in _FS_STAGING_PATH_INODES.items()
                if v == ino_key and os.path.basename(k) == target_name
            ]
            for sk in stale_keys:
                _FS_STAGING_PATH_INODES.pop(sk, None)
                _FS_ACTIVE_STAGING.discard(sk)
        remaining_inodes = set(_FS_STAGING_PATH_INODES.values())
        if mapped is not None and mapped not in remaining_inodes:
            _FS_ACTIVE_STAGING_INODES.discard(mapped)
        if ino_key not in remaining_inodes:
            _FS_ACTIVE_STAGING_INODES.discard(ino_key)


def is_active_staging_path(path: Path) -> bool:
    """Return True if path or its inode is active or quarantined as an orphaned staging entry."""
    key = _fs_staging_key(path)
    with _FS_STAGING_LOCK:
        if key in _FS_ACTIVE_STAGING:
            return True
        if not _FS_ACTIVE_STAGING_INODES and not _INT_ORPHAN_STAGING_INODES:
            return False
        inodes_snapshot = _FS_ACTIVE_STAGING_INODES | _INT_ORPHAN_STAGING_INODES
    try:
        st = path.lstat()
    except OSError:
        return False
    return (st.st_dev, st.st_ino) in inodes_snapshot


def open_dir_fd(directory: Path) -> int:
    """Open a POSIX directory descriptor for rename-safe staging cleanup, or -1 if unavailable."""
    if os.name != "posix":
        return -1
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        return os.open(str(directory), flags)
    except OSError:
        return -1


def close_fd_quiet(fd: int) -> None:
    """Close an open POSIX fd ignoring OSError."""
    if fd >= 0:
        try:
            os.close(fd)
        except OSError:
            pass


def unlink_staging_by_dir_fd(
    parent_fd: int,
    name: str,
    expected_ino: tuple[int, int] | None,
    fallback_path: Path | None = None,
) -> bool:
    """Unlink an owned staging file via dir_fd only if its inode matches expected_ino."""
    use_fd = parent_fd >= 0 and bool(name) and "/" not in name and name not in (".", "..")
    if not use_fd and fallback_path is None:
        return False
    try:
        st = os.lstat(name, dir_fd=parent_fd) if use_fd else fallback_path.lstat()  # type: ignore[union-attr]
        if expected_ino is not None and (st.st_dev, st.st_ino) != expected_ino:
            return False
        if use_fd:
            os.unlink(name, dir_fd=parent_fd)
        else:
            fallback_path.unlink(missing_ok=True)  # type: ignore[union-attr]
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _int_darwin_unicode_variants(name: str) -> tuple[str, ...]:
    """Return distinct NFC/NFD variants of name on Darwin (empty tuple elsewhere)."""
    if sys.platform != "darwin":
        return ()
    variants: list[str] = []
    for form in ("NFC", "NFD"):
        cand = unicodedata.normalize(form, name)
        if cand != name and cand not in variants:
            variants.append(cand)
    return tuple(variants)


def rmtree_staging_by_dir_fd(
    parent_fd: int,
    name: str,
    expected_ino: tuple[int, int] | None,
    *,
    chmod_readonly: bool = True,
) -> bool:
    """Recursively remove an owned staging directory strictly via dir_fd after verifying identity."""
    if parent_fd < 0 or not name or "/" in name or name in (".", ".."):
        return False
    if (
        os.stat not in os.supports_dir_fd
        or os.open not in os.supports_dir_fd
        or os.unlink not in os.supports_dir_fd
        or os.rmdir not in os.supports_dir_fd
        or os.listdir not in os.supports_fd
    ):
        return False
    eff_name = name
    st: os.stat_result | None = None
    try:
        st = os.lstat(eff_name, dir_fd=parent_fd)
    except FileNotFoundError:
        for alt in _int_darwin_unicode_variants(name):
            try:
                st = os.lstat(alt, dir_fd=parent_fd)
                eff_name = alt
                break
            except FileNotFoundError:
                continue
            except OSError:
                return False
        if st is None:
            return True
    except OSError:
        return False
    if not _stat.S_ISDIR(st.st_mode):
        return False
    actual_ino = (st.st_dev, st.st_ino)
    if expected_ino is not None and actual_ino != expected_ino:
        return False

    open_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    dir_fd = -1
    try:
        try:
            dir_fd = os.open(eff_name, open_flags, dir_fd=parent_fd)
        except FileNotFoundError:
            opened_alt = False
            for alt in _int_darwin_unicode_variants(eff_name):
                cand_fd = -1
                try:
                    cand_fd = os.open(alt, open_flags, dir_fd=parent_fd)
                    cand_st = os.fstat(cand_fd)
                    if not _stat.S_ISDIR(cand_st.st_mode) or (cand_st.st_dev, cand_st.st_ino) != actual_ino:
                        close_fd_quiet(cand_fd)
                        return False
                    dir_fd = cand_fd
                    eff_name = alt
                    opened_alt = True
                    break
                except FileNotFoundError:
                    close_fd_quiet(cand_fd)
                    continue
                except OSError:
                    close_fd_quiet(cand_fd)
                    return False
            if not opened_alt:
                return True
        fd_st = os.fstat(dir_fd)
        if not _stat.S_ISDIR(fd_st.st_mode) or (fd_st.st_dev, fd_st.st_ino) != actual_ino:
            return False
        if chmod_readonly and hasattr(os, "fchmod") and (fd_st.st_mode & 0o700) != 0o700:
            try:
                os.fchmod(dir_fd, (fd_st.st_mode & 0o777) | 0o700)
            except OSError:
                pass
        all_ok = True
        for child in os.listdir(dir_fd):
            child_name = child
            cst: os.stat_result | None = None
            try:
                cst = os.lstat(child_name, dir_fd=dir_fd)
            except FileNotFoundError:
                for alt in _int_darwin_unicode_variants(child):
                    try:
                        cst = os.lstat(alt, dir_fd=dir_fd)
                        child_name = alt
                        break
                    except FileNotFoundError:
                        continue
                    except OSError:
                        all_ok = False
                        cst = None
                        break
                if cst is None:
                    continue
            except OSError:
                all_ok = False
                continue
            if _stat.S_ISDIR(cst.st_mode):
                if not rmtree_staging_by_dir_fd(
                    dir_fd,
                    child_name,
                    (cst.st_dev, cst.st_ino),
                    chmod_readonly=chmod_readonly,
                ):
                    all_ok = False
            else:
                child_ino = (cst.st_dev, cst.st_ino)
                try:
                    os.unlink(child_name, dir_fd=dir_fd)
                except FileNotFoundError:
                    for alt in _int_darwin_unicode_variants(child_name):
                        try:
                            alt_st = os.lstat(alt, dir_fd=dir_fd)
                            if (
                                not _stat.S_ISDIR(alt_st.st_mode)
                                and (alt_st.st_dev, alt_st.st_ino) == child_ino
                            ):
                                os.unlink(alt, dir_fd=dir_fd)
                                break
                        except FileNotFoundError:
                            continue
                        except OSError:
                            all_ok = False
                            break
                except OSError:
                    all_ok = False
    except FileNotFoundError:
        return True
    except OSError:
        return False
    finally:
        close_fd_quiet(dir_fd)

    if not all_ok:
        return False
    try:
        st_post: os.stat_result | None = None
        try:
            st_post = os.lstat(eff_name, dir_fd=parent_fd)
        except FileNotFoundError:
            for alt in _int_darwin_unicode_variants(eff_name):
                try:
                    cand_post = os.lstat(alt, dir_fd=parent_fd)
                    if _stat.S_ISDIR(cand_post.st_mode) and (cand_post.st_dev, cand_post.st_ino) == actual_ino:
                        st_post = cand_post
                        eff_name = alt
                        break
                except FileNotFoundError:
                    continue
            if st_post is None:
                return True
        if not _stat.S_ISDIR(st_post.st_mode) or (st_post.st_dev, st_post.st_ino) != actual_ino:
            return False
        try:
            os.rmdir(eff_name, dir_fd=parent_fd)
        except FileNotFoundError:
            for alt in _int_darwin_unicode_variants(eff_name):
                try:
                    cand_post = os.lstat(alt, dir_fd=parent_fd)
                    if _stat.S_ISDIR(cand_post.st_mode) and (cand_post.st_dev, cand_post.st_ino) == actual_ino:
                        os.rmdir(alt, dir_fd=parent_fd)
                        return True
                except FileNotFoundError:
                    continue
            return True
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _int_collect_ancestor_keys(
    root: Path | None,
    directory: Path,
    parent_ino: tuple[int, int] | None = None,
) -> list[tuple[int, int]]:
    if root is None:
        if parent_ino is not None:
            return [parent_ino]
        try:
            st = directory.stat()
            return [(st.st_dev, st.st_ino)]
        except OSError:
            return []
    try:
        root_resolved = root.resolve()
        cur = directory.resolve()
    except OSError:
        return [parent_ino] if parent_ino is not None else []
    keys: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    while cur != root_resolved and cur != cur.parent:
        try:
            cur.relative_to(root_resolved)
            st = cur.stat()
        except (OSError, ValueError):
            break
        key = (st.st_dev, st.st_ino)
        if key not in seen:
            seen.add(key)
            keys.append(key)
        cur = cur.parent
    return keys


def _int_track_active_ancestors(
    root: Path | None,
    directory: Path,
    parent_ino: tuple[int, int] | None,
    kind: str,
) -> list[tuple[int, int]]:
    keys = _int_collect_ancestor_keys(root, directory, parent_ino)
    if keys:
        target = _FS_ACTIVE_UPLOAD_DIRS if kind == "upload" else _INT_ACTIVE_OP_DIRS
        with _FS_STAGING_LOCK:
            for key in keys:
                target[key] = target.get(key, 0) + 1
    return keys


def _int_release_active_ancestors(keys: list[tuple[int, int]], kind: str) -> None:
    if not keys:
        return
    target = _FS_ACTIVE_UPLOAD_DIRS if kind == "upload" else _INT_ACTIVE_OP_DIRS
    with _FS_STAGING_LOCK:
        for key in keys:
            rem = target.get(key, 0) - 1
            if rem <= 0:
                target.pop(key, None)
            else:
                target[key] = rem


def track_active_upload_ancestors(root: Path, directory: Path) -> list[tuple[int, int]]:
    """Increment active-upload refcounts for directory and ancestors strictly below root."""
    return _int_track_active_ancestors(root, directory, None, "upload")


def release_active_upload_ancestors(keys: list[tuple[int, int]]) -> None:
    """Decrement active-upload refcounts previously returned by track_active_upload_ancestors."""
    _int_release_active_ancestors(keys, "upload")


def has_active_upload_in_dir(st: os.stat_result) -> bool:
    """Return True if an active upload is running inside (or beneath) the directory stat."""
    with _FS_STAGING_LOCK:
        return _FS_ACTIVE_UPLOAD_DIRS.get((st.st_dev, st.st_ino), 0) > 0


def has_active_staging_in_dir(st: os.stat_result) -> str | None:
    """Return 'upload', 'operation', or None if an active staging scope guards this directory."""
    key = (st.st_dev, st.st_ino)
    with _FS_STAGING_LOCK:
        if _FS_ACTIVE_UPLOAD_DIRS.get(key, 0) > 0:
            return "upload"
        if _INT_ACTIVE_OP_DIRS.get(key, 0) > 0:
            return "operation"
        return None


def make_staging_path(parent: Path, prefix: str = ".tfb-tmp-") -> Path:
    """Allocate and register a unique sibling staging path."""
    path = parent / f"{prefix}{os.getpid()}-{secrets.token_hex(8)}"
    register_staging_path(path)
    return path


class StagingScope:
    """Transaction manager for temporary staging files and directories with dir_fd cleanup and orphan isolation."""

    def __init__(
        self,
        parent_dir: Path,
        *,
        root: Path | None = None,
        prefix: str = ".tfb-tmp-",
        is_dir: bool = False,
        kind: str = "operation",
        mode: int = 0o600,
        defer_create: bool = False,
    ) -> None:
        self.parent_dir = parent_dir
        self.root = root
        self.prefix = prefix
        self.is_dir = is_dir
        self.kind = kind
        self.mode = mode
        self.defer_create = defer_create
        self.path: Path = parent_dir
        self.name: str = ""
        self.parent_fd: int = -1
        self.parent_ino: tuple[int, int] | None = None
        self.ino_key: tuple[int, int] | None = None
        self.published: bool = False
        self.cleanup_failed: bool = False
        self._ancestor_keys: list[tuple[int, int]] = []
        self._registered: bool = False

    def __enter__(self) -> StagingScope:
        self.parent_fd = open_dir_fd(self.parent_dir)
        try:
            if self.parent_fd >= 0:
                pst = os.fstat(self.parent_fd)
            else:
                pst = self.parent_dir.stat()
            if not _stat.S_ISDIR(pst.st_mode):
                raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(self.parent_dir))
            self.parent_ino = (pst.st_dev, pst.st_ino)
            self._ancestor_keys = _int_track_active_ancestors(
                self.root,
                self.parent_dir,
                self.parent_ino,
                self.kind,
            )
            self.path = make_staging_path(self.parent_dir, self.prefix)
            self.name = self.path.name
            self._registered = True
            if self.is_dir and not self.defer_create:
                dir_mode = (self.mode & 0o777) | 0o700
                if self.parent_fd >= 0 and os.mkdir in os.supports_dir_fd and os.stat in os.supports_dir_fd:
                    os.mkdir(self.name, dir_mode, dir_fd=self.parent_fd)
                    st = os.lstat(self.name, dir_fd=self.parent_fd)
                else:
                    os.mkdir(self.path, dir_mode)
                    st = self.path.lstat()
                self.ino_key = register_staging_inode(self.path, st)
            return self
        except BaseException:
            if self._registered:
                if self.ino_key is not None and self.is_dir and self.parent_fd >= 0:
                    if rmtree_staging_by_dir_fd(self.parent_fd, self.name, self.ino_key):
                        unregister_staging_path(self.path, self.ino_key)
                    else:
                        self._quarantine_orphan()
                else:
                    unregister_staging_path(self.path, self.ino_key)
                self._registered = False
            _int_release_active_ancestors(self._ancestor_keys, self.kind)
            self._ancestor_keys = []
            close_fd_quiet(self.parent_fd)
            self.parent_fd = -1
            raise

    def open_file(self) -> int:
        """Create and open the staging file exclusively, binding its inode immediately."""
        if self.is_dir:
            raise ValueError("cannot call open_file() on a directory StagingScope")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        file_mode = self.mode & 0o777
        if self.parent_fd >= 0 and os.open in os.supports_dir_fd:
            fd = os.open(self.name, flags, file_mode, dir_fd=self.parent_fd)
        else:
            fd = os.open(str(self.path), flags, file_mode)
        try:
            self.bind_inode(os.fstat(fd))
        except BaseException:
            close_fd_quiet(fd)
            raise
        return fd

    def bind_inode(self, st: os.stat_result) -> tuple[int, int]:
        """Bind a created staging artifact's (st_dev, st_ino) to this scope."""
        prev_ino = self.ino_key
        new_ino = register_staging_inode(self.path, st)
        self.ino_key = new_ino
        if prev_ino is not None and prev_ino != new_ino:
            target_name = os.path.normcase(self.name)
            with _FS_STAGING_LOCK:
                if target_name:
                    stale_keys = [
                        k for k, v in _FS_STAGING_PATH_INODES.items()
                        if v == prev_ino and os.path.basename(k) == target_name
                    ]
                    for sk in stale_keys:
                        _FS_STAGING_PATH_INODES.pop(sk, None)
                        _FS_ACTIVE_STAGING.discard(sk)
                if prev_ino not in _FS_STAGING_PATH_INODES.values():
                    _FS_ACTIVE_STAGING_INODES.discard(prev_ino)
        return self.ino_key

    adopt_inode = bind_inode

    def verify_parent_unchanged(self) -> bool:
        """Return True iff parent_dir on disk still resolves to the exact directory captured at entry."""
        if self.parent_ino is None:
            return False
        try:
            cur = self.parent_dir.stat()
            if not _stat.S_ISDIR(cur.st_mode):
                return False
            if self.parent_fd >= 0:
                fd_st = os.fstat(self.parent_fd)
                if not _stat.S_ISDIR(fd_st.st_mode) or (fd_st.st_dev, fd_st.st_ino) != self.parent_ino:
                    return False
            return (cur.st_dev, cur.st_ino) == self.parent_ino
        except OSError:
            return False

    def commit_published(self) -> None:
        """Mark the staged artifact as published and release its active staging registration."""
        self.published = True
        if self._registered:
            unregister_staging_path(self.path, self.ino_key)
            self._registered = False

    def _quarantine_orphan(self) -> None:
        self.cleanup_failed = True
        if self.ino_key is not None:
            _int_quarantine_staging_inode(self.path, self.ino_key)
            self._registered = False

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if not self.published and self._registered:
                if self.ino_key is None and self.name:
                    with _FS_STAGING_LOCK:
                        self.ino_key = _FS_STAGING_PATH_INODES.get(_fs_staging_key(self.path))
                    if self.ino_key is None:
                        try:
                            if self.parent_fd >= 0 and os.stat in os.supports_dir_fd:
                                st = os.lstat(self.name, dir_fd=self.parent_fd)
                            else:
                                st = self.path.lstat()
                            self.ino_key = register_staging_inode(self.path, st)
                        except FileNotFoundError:
                            unregister_staging_path(self.path, None)
                            self._registered = False
                            return
                        except OSError:
                            pass

                if self.is_dir:
                    if self.parent_fd >= 0:
                        removed = rmtree_staging_by_dir_fd(self.parent_fd, self.name, self.ino_key)
                    else:
                        fallback_fd = open_dir_fd(self.parent_dir)
                        try:
                            removed = (
                                rmtree_staging_by_dir_fd(fallback_fd, self.name, self.ino_key)
                                if fallback_fd >= 0
                                else False
                            )
                        finally:
                            close_fd_quiet(fallback_fd)
                else:
                    removed = unlink_staging_by_dir_fd(
                        self.parent_fd,
                        self.name,
                        self.ino_key,
                        fallback_path=None if self.parent_fd >= 0 else self.path,
                    )

                if removed:
                    unregister_staging_path(self.path, self.ino_key)
                    self._registered = False
                else:
                    self._quarantine_orphan()
        finally:
            _int_release_active_ancestors(self._ancestor_keys, self.kind)
            self._ancestor_keys = []
            close_fd_quiet(self.parent_fd)
            self.parent_fd = -1


def _int_try_rename_noreplace(src: Path, dest: Path) -> bool:
    """Attempt atomic rename-without-replace; raise EEXIST/EXDEV directly, False only if unsupported."""
    if sys.platform.startswith("linux"):
        fn_name, at_fd, flag = "renameat2", _FS_AT_FDCWD, _FS_RENAME_NOREPLACE
    elif sys.platform == "darwin":
        fn_name, at_fd, flag = "renameatx_np", _FS_DARWIN_AT_FDCWD, _FS_DARWIN_RENAME_EXCL
    else:
        return False
    unsupported = (
        errno.ENOSYS,
        errno.EINVAL,
        getattr(errno, "ENOTSUP", errno.EINVAL),
        getattr(errno, "EOPNOTSUPP", errno.EINVAL),
    )
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        fn = getattr(libc, fn_name, None)
        if fn is None:
            return False
        fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        res = int(fn(at_fd, os.fsencode(str(src)), at_fd, os.fsencode(str(dest)), flag))
    except (OSError, AttributeError):
        return False
    if res == 0:
        return True
    err = ctypes.get_errno()
    if err == errno.EEXIST:
        raise FileExistsError(err, os.strerror(err), str(dest))
    if err in unsupported:
        return False
    raise OSError(err, os.strerror(err), str(src), None, str(dest))


def _fs_is_coarse_timestamp_dev(directory: Path, *, allow_probe: bool = True) -> bool:
    """Return True if directory's filesystem truncates timestamps to >= 1 ms resolution."""
    try:
        st = directory.stat()
    except OSError:
        return True
    dev = st.st_dev
    with _FS_COARSE_TS_GUARD:
        cached = _FS_COARSE_TS_CACHE.get(dev)
        if cached is not None:
            return cached
    if not allow_probe:
        return not ((st.st_mtime_ns % 1_000_000 != 0) and (st.st_ctime_ns % 1_000_000 != 0))
    probe = make_staging_path(directory, ".tfb-tmp-ts-")
    fd = -1
    created = False
    probe_ino: tuple[int, int] | None = None
    try:
        fd = os.open(str(probe), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        probe_ino = register_staging_inode(probe, os.fstat(fd))
        os.close(fd)
        fd = -1
        created = True
        os.utime(probe, ns=(_FS_COARSE_TS_PROBE_NS, _FS_COARSE_TS_PROBE_NS))
        st2 = probe.lstat()
        coarse = (st2.st_mtime_ns % 1_000_000 == 0) or (abs(st2.st_mtime_ns - _FS_COARSE_TS_PROBE_NS) >= 1_000_000)
    except OSError:
        return True
    finally:
        close_fd_quiet(fd)
        if created:
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass
        unregister_staging_path(probe, probe_ino)
    with _FS_COARSE_TS_GUARD:
        _FS_COARSE_TS_CACHE[dev] = coarse
    return coarse


def get_volume_capabilities(directory: Path) -> dict[str, bool]:
    """Dynamically probe independent filesystem capabilities for directory's device, cached per st_dev."""
    defaults = {
        "case_insensitive": False,
        "unicode_normalizing": False,
        "coarse_timestamps": False,
        "supports_hardlink": False,
        "supports_rename_noreplace": False,
    }
    try:
        dev = directory.stat().st_dev
    except OSError:
        return defaults
    with _FS_VOL_CAPS_GUARD:
        cached = _FS_VOL_CAPS_CACHE.get(dev)
        if cached is not None:
            return dict(cached)

    coarse_ts = _fs_is_coarse_timestamp_dev(directory)
    lower_probe = make_staging_path(directory, ".tfb-tmp-ci-a-")
    upper_probe = lower_probe.with_name(lower_probe.name.replace("-a-", "-A-"))
    hl_probe = make_staging_path(directory, ".tfb-tmp-hl-")
    rn_probe = make_staging_path(directory, ".tfb-tmp-rn-")

    folded = False
    uni_norm = False
    hardlink_ok = False
    noreplace_ok = False
    probe_created = False
    fd = -1
    try:
        fd = os.open(str(lower_probe), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        fd = -1
        probe_created = True
        try:
            folded = os.path.samefile(lower_probe, upper_probe)
        except OSError:
            folded = False
        try:
            os.link(lower_probe, hl_probe)
            hardlink_ok = True
        except OSError:
            hardlink_ok = False
        finally:
            try:
                hl_probe.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            noreplace_ok = _int_try_rename_noreplace(lower_probe, rn_probe)
        except OSError:
            noreplace_ok = False
        finally:
            if noreplace_ok:
                try:
                    rn_probe.unlink(missing_ok=True)
                except OSError:
                    pass
    except OSError:
        defaults["coarse_timestamps"] = coarse_ts
        return defaults
    finally:
        close_fd_quiet(fd)
        for p in (lower_probe, hl_probe, rn_probe):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
            unregister_staging_path(p)

    nfc_probe = make_staging_path(directory, ".tfb-tmp-uni-" + unicodedata.normalize("NFC", "caf\u00e9") + "-")
    nfd_probe = nfc_probe.with_name(
        nfc_probe.name.replace(unicodedata.normalize("NFC", "caf\u00e9"), unicodedata.normalize("NFD", "caf\u00e9"))
    )
    u_fd = -1
    try:
        u_fd = os.open(str(nfc_probe), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(u_fd)
        u_fd = -1
        try:
            uni_norm = os.path.samefile(nfc_probe, nfd_probe)
        except OSError:
            uni_norm = False
    except OSError:
        uni_norm = False
    finally:
        close_fd_quiet(u_fd)
        try:
            nfc_probe.unlink(missing_ok=True)
        except OSError:
            pass
        unregister_staging_path(nfc_probe)

    caps = {
        "case_insensitive": folded,
        "unicode_normalizing": uni_norm,
        "coarse_timestamps": coarse_ts,
        "supports_hardlink": hardlink_ok,
        "supports_rename_noreplace": noreplace_ok,
    }
    if probe_created:
        with _FS_VOL_CAPS_GUARD:
            _FS_VOL_CAPS_CACHE[dev] = dict(caps)
    return caps


def _int_darwin_native_xattrs_capable(directory: Path) -> bool | None:
    """Query Darwin getattrlist(ATTR_VOL_CAPABILITIES) without writing to disk; return True if native xattrs supported."""
    if sys.platform != "darwin":
        return None
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        fn = getattr(libc, "getattrlist", None)
        if fn is None:
            return None
        fn.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
        fn.restype = ctypes.c_int
        alist = struct.pack(
            "=HHIIIII",
            _INT_DARWIN_ATTR_BIT_MAP_COUNT,
            0,
            0,
            _INT_DARWIN_ATTR_VOL_INFO | _INT_DARWIN_ATTR_VOL_CAPABILITIES,
            0,
            0,
            0,
        )
        out = ctypes.create_string_buffer(64)
        rc = int(fn(os.fsencode(str(directory)), alist, out, len(out), 0))
        if rc != 0:
            return None
        length, _c0, cap_int, _c2, _c3, _v0, val_int, _v2, _v3 = struct.unpack("=I4I4I", out.raw[:36])
        if length < 36 or not (val_int & _INT_DARWIN_VOL_CAP_INT_EXTENDED_ATTR):
            return None
        return bool(cap_int & _INT_DARWIN_VOL_CAP_INT_EXTENDED_ATTR)
    except (OSError, AttributeError, struct.error):
        return None


def _int_dir_has_appledouble_sidecar(directory: Path) -> bool:
    """Read-only fallback: return True if directory already contains a verified AppleDouble companion for a sibling."""
    try:
        with os.scandir(directory) as scanner:
            dirents = list(scanner)
    except OSError:
        return False
    sibling_names = {d.name for d in dirents if not d.is_symlink()}
    for d in dirents:
        if d.name.startswith("._") and is_darwin_appledouble_sidecar(Path(d.path), directory, sibling_names, True):
            return True
    return False


def uses_appledouble_xattrs(directory: Path, *, allow_probe: bool = False) -> bool:
    """Return True on Darwin if xattrs on directory's volume are stored via AppleDouble ._ sidecars."""
    if sys.platform != "darwin":
        return False
    try:
        dev = directory.stat().st_dev
    except OSError:
        return False
    with _INT_APPLEDOUBLE_GUARD:
        cached = _INT_APPLEDOUBLE_CACHE.get(dev)
        if cached is not None:
            return cached

    native_xattrs = _int_darwin_native_xattrs_capable(directory)
    if native_xattrs is not None:
        uses_ad = not native_xattrs
        with _INT_APPLEDOUBLE_GUARD:
            _INT_APPLEDOUBLE_CACHE[dev] = uses_ad
        return uses_ad

    if not allow_probe:
        return _int_dir_has_appledouble_sidecar(directory)

    probe = make_staging_path(directory, ".tfb-tmp-ad-")
    sidecar = directory / f"._{probe.name}"
    fd = -1
    created = False
    probe_ino: tuple[int, int] | None = None
    uses_ad = False
    probed_ok = False
    try:
        fd = os.open(str(probe), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        probe_ino = register_staging_inode(probe, os.fstat(fd))
        os.close(fd)
        fd = -1
        created = True
        register_staging_path(sidecar)
        libc = _fs_darwin_libc()
        rc = int(
            libc.setxattr(
                os.fsencode(str(probe)),
                b"org.tfb.adprobe",
                b"1",
                1,
                0,
                _FS_DARWIN_XATTR_NOFOLLOW,
            )
        )
        if rc == 0:
            uses_ad = sidecar.exists() or sidecar.is_symlink()
            probed_ok = True
    except OSError:
        return _int_dir_has_appledouble_sidecar(directory)
    finally:
        close_fd_quiet(fd)
        if created:
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                sidecar.unlink(missing_ok=True)
            except OSError:
                pass
        unregister_staging_path(sidecar)
        unregister_staging_path(probe, probe_ino)

    if probed_ok:
        with _INT_APPLEDOUBLE_GUARD:
            _INT_APPLEDOUBLE_CACHE[dev] = uses_ad
    return uses_ad


def get_volume_capabilities_record(directory: Path) -> VolumeCapabilities:
    """Return the full 6-field VolumeCapabilities dataclass for directory's volume."""
    caps = get_volume_capabilities(directory)
    return VolumeCapabilities(
        case_insensitive=caps["case_insensitive"],
        unicode_normalizing=caps["unicode_normalizing"],
        coarse_timestamps=caps["coarse_timestamps"],
        supports_hardlink=caps["supports_hardlink"],
        supports_rename_noreplace=caps["supports_rename_noreplace"],
        uses_appledouble_xattrs=uses_appledouble_xattrs(directory, allow_probe=True),
    )


def should_double_pass_verify(
    st: os.stat_result,
    directory: Path,
    *,
    allow_probe: bool = False,
    recent_window_s: float = 5.0,
    eager_max_bytes: int = 64 * 1024 * 1024,
) -> bool:
    """Return True when two-pass open-fd verification is required for coherent reads or exports."""
    if _fs_is_coarse_timestamp_dev(directory, allow_probe=allow_probe):
        return True
    if st.st_size <= eager_max_bytes:
        return True
    window_ns = max(0, int(recent_window_s * 1_000_000_000))
    if window_ns > 0:
        now_ns = time.time_ns()
        if (now_ns - st.st_mtime_ns) < window_ns or (now_ns - st.st_ctime_ns) < window_ns:
            return True
    return False


def compute_open_file_sha256(file_obj: object, chunk_size: int = 512 * 1024) -> tuple[str, os.stat_result, bool]:
    """Hash an open binary file object from offset 0 and verify before/after fstat stability."""
    fd = file_obj.fileno()  # type: ignore[attr-defined]
    st_before = os.fstat(fd)
    file_obj.seek(0)  # type: ignore[attr-defined]
    digest = hashlib.sha256()
    bytes_read = 0
    while True:
        block = file_obj.read(chunk_size)  # type: ignore[attr-defined]
        if not block:
            break
        digest.update(block)
        bytes_read += len(block)
    st_after = os.fstat(fd)
    stable = (_fs_stat_sig(st_before) == _fs_stat_sig(st_after)) and (bytes_read == st_before.st_size)
    return digest.hexdigest(), st_after, stable


def verify_open_file_sha256(file_obj: object, chunk_size: int = 512 * 1024) -> tuple[str, os.stat_result, bool]:
    """Run unconditional two-pass open-fd SHA-256 verification via compute_open_file_sha256."""
    sha1, st1, ok1 = compute_open_file_sha256(file_obj, chunk_size=chunk_size)
    if not ok1:
        return sha1, st1, False
    sha2, st2, ok2 = compute_open_file_sha256(file_obj, chunk_size=chunk_size)
    stable = bool(ok1 and ok2 and sha1 == sha2 and _fs_stat_sig(st1) == _fs_stat_sig(st2))
    return sha2, st2, stable


def compute_open_file_digest(
    file_obj: object,
    algorithm: str = "sha256",
    chunk_size: int = 512 * 1024,
    *,
    also_sha256: bool = False,
) -> tuple[str, str | None, os.stat_result, bool]:
    """Hash an open binary file object from offset 0 with optional parallel SHA-256 and fstat stability."""
    fd = file_obj.fileno()  # type: ignore[attr-defined]
    st_before = os.fstat(fd)
    file_obj.seek(0)  # type: ignore[attr-defined]
    algo = algorithm.lower()
    digest = hashlib.sha256() if algo == "sha256" else hashlib.new(algo)
    sha256_hasher = hashlib.sha256() if (also_sha256 and algo != "sha256") else None
    bytes_read = 0
    while True:
        block = file_obj.read(chunk_size)  # type: ignore[attr-defined]
        if not block:
            break
        digest.update(block)
        if sha256_hasher is not None:
            sha256_hasher.update(block)
        bytes_read += len(block)
    st_after = os.fstat(fd)
    stable = (_fs_stat_sig(st_before) == _fs_stat_sig(st_after)) and (bytes_read == st_before.st_size)
    sha256_hex = digest.hexdigest() if algo == "sha256" else (sha256_hasher.hexdigest() if sha256_hasher is not None else None)
    return digest.hexdigest(), sha256_hex, st_after, stable


def verify_open_file_digest(
    file_obj: object,
    algorithm: str = "sha256",
    chunk_size: int = 512 * 1024,
    *,
    also_sha256: bool = False,
) -> tuple[str, str | None, os.stat_result, bool]:
    """Run unconditional two-pass open-fd digest verification via compute_open_file_digest."""
    d1, s1, st1, ok1 = compute_open_file_digest(
        file_obj, algorithm=algorithm, chunk_size=chunk_size, also_sha256=also_sha256
    )
    if not ok1:
        return d1, s1, st1, False
    d2, s2, st2, ok2 = compute_open_file_digest(
        file_obj, algorithm=algorithm, chunk_size=chunk_size, also_sha256=also_sha256
    )
    stable = bool(ok1 and ok2 and d1 == d2 and s1 == s2 and _fs_stat_sig(st1) == _fs_stat_sig(st2))
    return d2, s2, st2, stable


def verify_open_range_sha256(
    file_obj: object,
    start: int,
    length: int,
    expected_sha: str,
    expected_st: os.stat_result | None,
    chunk_size: int = 512 * 1024,
) -> bool:
    """Re-read exactly [start, start + length) in O(length) I/O and verify digest and fstat stability."""
    if start < 0 or length < 0 or chunk_size <= 0:
        return False
    try:
        fd = file_obj.fileno()  # type: ignore[attr-defined]
        st_before = os.fstat(fd)
        core_before = (st_before.st_dev, st_before.st_ino, st_before.st_size, st_before.st_mtime_ns)
        if expected_st is not None:
            core_expected = (
                expected_st.st_dev,
                expected_st.st_ino,
                expected_st.st_size,
                expected_st.st_mtime_ns,
            )
            if core_before != core_expected:
                return False
            if st_before.st_nlink > expected_st.st_nlink:
                return False
            if st_before.st_ctime_ns != expected_st.st_ctime_ns and st_before.st_nlink >= expected_st.st_nlink:
                return False
        if start + length > st_before.st_size:
            return False

        for attempt in range(2):
            file_obj.seek(start)  # type: ignore[attr-defined]
            digest = hashlib.sha256()
            remaining = length
            while remaining > 0:
                block = file_obj.read(min(chunk_size, remaining))  # type: ignore[attr-defined]
                if not block:
                    return False
                digest.update(block)
                remaining -= len(block)
            st_after = os.fstat(fd)
            core_after = (st_after.st_dev, st_after.st_ino, st_after.st_size, st_after.st_mtime_ns)
            if core_after != core_before or digest.hexdigest() != expected_sha:
                return False
            if _fs_stat_sig(st_after) == _fs_stat_sig(st_before) and st_after.st_nlink == st_before.st_nlink:
                return True
            if attempt == 0 and st_after.st_nlink < st_before.st_nlink:
                st_before = st_after
                continue
            return False
        return False
    except OSError:
        return False


def _fs_should_preserve_xattr(name: str) -> bool:
    if sys.platform == "darwin":
        return name == "com.apple.ResourceFork" or (
            name not in _FS_DARWIN_EXCLUDED_XATTRS and not name.startswith(_FS_DARWIN_EXCLUDED_XATTR_PREFIXES)
        )
    return sys.platform.startswith("linux") and name.startswith("user.")


def _fs_darwin_libc():
    global _FS_DARWIN_LIBC_CACHE
    if _FS_DARWIN_LIBC_CACHE is None:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.listxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
        libc.listxattr.restype = ctypes.c_ssize_t
        libc.getxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        libc.getxattr.restype = ctypes.c_ssize_t
        libc.setxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        libc.setxattr.restype = ctypes.c_int
        _FS_DARWIN_LIBC_CACHE = libc
    return _FS_DARWIN_LIBC_CACHE


def _fs_darwin_xattr_buf(path_b: bytes, fetch) -> bytes | None:
    for _ in range(4):
        sz = int(fetch(None, 0))
        if sz < 0:
            err = ctypes.get_errno()
            if err in _FS_XATTR_UNSUPPORTED_ERRNOS:
                return None
            raise OSError(err, os.strerror(err), os.fsdecode(path_b))
        if sz == 0:
            return b""
        buf = ctypes.create_string_buffer(sz)
        got = int(fetch(buf, sz))
        if got >= 0:
            return buf.raw[:got]
        err = ctypes.get_errno()
        if err == errno.ERANGE:
            continue
        if err in _FS_XATTR_UNSUPPORTED_ERRNOS:
            return None
        raise OSError(err, os.strerror(err), os.fsdecode(path_b))
    raise OSError(errno.ERANGE, "extended attribute kept changing size", os.fsdecode(path_b))


def _fs_darwin_getxattr(libc, path_b: bytes, name_b: bytes) -> bytes | None:
    return _fs_darwin_xattr_buf(path_b, lambda b, n: libc.getxattr(path_b, name_b, b, n, 0, _FS_DARWIN_XATTR_NOFOLLOW))


def _fs_read_rsrc_fork(path: Path) -> bytes | None:
    try:
        st = path.lstat()
    except OSError:
        return None
    if not _stat.S_ISREG(st.st_mode):
        return None
    rsrc = Path(str(path) + "/..namedfork/rsrc")
    try:
        return rsrc.read_bytes() if rsrc.stat().st_size > 0 else None
    except OSError:
        return None


def _fs_read_single_xattr(path: Path, name: str) -> bytes | None:
    try:
        if sys.platform.startswith("linux") and hasattr(os, "getxattr"):
            return os.getxattr(path, name, follow_symlinks=False)
        if sys.platform == "darwin":
            return _fs_darwin_getxattr(_fs_darwin_libc(), os.fsencode(str(path)), os.fsencode(name))
    except OSError as exc:
        if exc.errno not in _FS_XATTR_UNSUPPORTED_ERRNOS:
            raise
    return None


def read_secondary_data(path: Path) -> dict[str, bytes]:
    """Read safe user xattrs on files and directories, plus regular-file resource forks on Darwin."""
    out: dict[str, bytes] = {}
    try:
        st = path.lstat()
    except OSError as exc:
        if exc.errno in _FS_XATTR_UNSUPPORTED_ERRNOS:
            return out
        raise
    is_dir = _stat.S_ISDIR(st.st_mode)
    is_reg = _stat.S_ISREG(st.st_mode)
    if not is_dir and not is_reg:
        return out

    if sys.platform.startswith("linux") and hasattr(os, "listxattr"):
        try:
            names = os.listxattr(path, follow_symlinks=False)
        except OSError as exc:
            if exc.errno in _FS_XATTR_UNSUPPORTED_ERRNOS:
                return out
            raise
        for name in names:
            if _fs_should_preserve_xattr(name):
                val = _fs_read_single_xattr(path, name)
                if val is not None:
                    out[name] = val
    elif sys.platform == "darwin":
        try:
            libc = _fs_darwin_libc()
            path_b = os.fsencode(str(path))
            names_raw = (
                _fs_darwin_xattr_buf(path_b, lambda b, n: libc.listxattr(path_b, b, n, _FS_DARWIN_XATTR_NOFOLLOW))
                or b""
            )
            for raw_name in names_raw.split(b"\x00"):
                if not raw_name:
                    continue
                name = os.fsdecode(raw_name)
                if is_dir and name == "com.apple.ResourceFork":
                    continue
                if not _fs_should_preserve_xattr(name):
                    continue
                val = _fs_darwin_getxattr(libc, path_b, raw_name)
                if val is not None and not (name == "com.apple.ResourceFork" and not val):
                    out[name] = val
        except OSError as exc:
            if exc.errno not in _FS_XATTR_UNSUPPORTED_ERRNOS:
                raise
        if is_reg and "com.apple.ResourceFork" not in out:
            rsrc = _fs_read_rsrc_fork(path)
            if rsrc:
                out["com.apple.ResourceFork"] = rsrc
    return out


def write_and_verify_secondary_data(
    dst: Path,
    secondary: dict[str, bytes],
    source_path: Path | None = None,
) -> None:
    """Write preserved xattrs (and regular-file resource fork) onto dst and read back for byte parity."""
    if not secondary:
        return
    src_ref = source_path or dst
    try:
        dst_st = dst.lstat()
        is_dir = _stat.S_ISDIR(dst_st.st_mode)
        is_reg = _stat.S_ISREG(dst_st.st_mode)
    except OSError as exc:
        raise SecondaryDataUnsupportedError(
            src_ref,
            sorted(secondary),
            failed_paths=[str(src_ref)],
        ) from exc

    failed: list[str] = []
    if sys.platform.startswith("linux") and hasattr(os, "setxattr"):
        for name, payload in secondary.items():
            try:
                os.setxattr(dst, name, payload, follow_symlinks=False)
                if _fs_read_single_xattr(dst, name) != payload:
                    failed.append(name)
            except OSError:
                failed.append(name)
    elif sys.platform == "darwin":
        try:
            libc = _fs_darwin_libc()
        except OSError as exc:
            raise SecondaryDataUnsupportedError(
                src_ref,
                sorted(secondary),
                failed_paths=[str(src_ref)],
            ) from exc
        path_b = os.fsencode(str(dst))
        for name, payload in secondary.items():
            if (not is_reg or is_dir) and name == "com.apple.ResourceFork":
                failed.append(name)
                continue
            try:
                name_b = os.fsencode(name)
                if int(libc.setxattr(path_b, name_b, payload, len(payload), 0, _FS_DARWIN_XATTR_NOFOLLOW)) != 0:
                    if name != "com.apple.ResourceFork" or not is_reg:
                        failed.append(name)
                        continue
                    Path(str(dst) + "/..namedfork/rsrc").write_bytes(payload)
                if _fs_darwin_getxattr(libc, path_b, name_b) != payload or (
                    name == "com.apple.ResourceFork" and payload and is_reg and _fs_read_rsrc_fork(dst) != payload
                ):
                    failed.append(name)
            except OSError:
                failed.append(name)
    else:
        failed.extend(sorted(secondary))
    if failed:
        raise SecondaryDataUnsupportedError(src_ref, failed, failed_paths=[str(src_ref)])


def is_darwin_appledouble_sidecar(
    path: Path,
    parent_dir: Path,
    sibling_names: set[str],
    uses_ad: bool,
) -> bool:
    """Return True strictly when path is a genuine kernel-managed AppleDouble ._ companion."""
    if not uses_ad:
        return False
    name = path.name
    if not name.startswith("._") or len(name) <= 2:
        return False
    if name[2:] not in sibling_names:
        return False
    _ = parent_dir
    fd = -1
    try:
        st = path.lstat()
        if not _stat.S_ISREG(st.st_mode) or st.st_size < len(_INT_APPLEDOUBLE_MAGIC):
            return False
        fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        fd_st = os.fstat(fd)
        if not _stat.S_ISREG(fd_st.st_mode) or (fd_st.st_dev, fd_st.st_ino) != (st.st_dev, st.st_ino):
            return False
        chunks: list[bytes] = []
        need = len(_INT_APPLEDOUBLE_MAGIC)
        while need > 0:
            part = os.read(fd, need)
            if not part:
                return False
            chunks.append(part)
            need -= len(part)
        return b"".join(chunks) == _INT_APPLEDOUBLE_MAGIC
    except OSError:
        return False
    finally:
        close_fd_quiet(fd)


class BatchInodeTracker:
    """Track shared regular-file inodes across batch operations so self-mutations stay distinguished from external edits."""

    def __init__(
        self,
        snapshots: dict[Path, os.stat_result] | Iterable[tuple[Path, os.stat_result]] | None = None,
    ) -> None:
        self._paths_by_ino: dict[tuple[int, int], list[Path]] = {}
        self._seen_keys_by_ino: dict[tuple[int, int], set[str]] = {}
        self._orig_stat: dict[tuple[int, int], os.stat_result] = {}
        self._latest_stat: dict[tuple[int, int], os.stat_result] = {}
        self._mutated_inodes: set[tuple[int, int]] = set()
        if snapshots is None:
            return
        items = snapshots.items() if isinstance(snapshots, dict) else snapshots
        for path, st in items:
            if not _stat.S_ISREG(st.st_mode):
                continue
            ino_key = (st.st_dev, st.st_ino)
            pkey = _fs_staging_key(path)
            seen = self._seen_keys_by_ino.setdefault(ino_key, set())
            if pkey not in seen:
                seen.add(pkey)
                self._paths_by_ino.setdefault(ino_key, []).append(path)
            self._orig_stat.setdefault(ino_key, st)

    def has_shared_siblings(self, ino_key: tuple[int, int]) -> bool:
        """Return True when two or more distinct paths in this batch share ino_key."""
        return len(self._paths_by_ino.get(ino_key, ())) >= 2

    def is_tracked_shared(self, st: os.stat_result) -> bool:
        """Return True if st represents a regular file with shared siblings in this batch."""
        return _stat.S_ISREG(st.st_mode) and self.has_shared_siblings((st.st_dev, st.st_ino))

    def current_expected_stat(self, ino_key: tuple[int, int]) -> os.stat_result | None:
        """Return the latest verified post-self-mutation stat for ino_key, or None if unmodified."""
        if ino_key in self._mutated_inodes:
            return self._latest_stat.get(ino_key)
        return None

    def record_self_mutation(
        self,
        ino_key: tuple[int, int],
        remaining_probe_path: Path,
        expected_nlink_delta: int = -1,
    ) -> bool:
        """Record a verified self-inflicted nlink/ctime update immediately after unlinking or moving a sibling."""
        prev_st = self._latest_stat.get(ino_key) if ino_key in self._mutated_inodes else self._orig_stat.get(ino_key)
        if prev_st is None or not _stat.S_ISREG(prev_st.st_mode):
            return False
        try:
            probe_st = remaining_probe_path.lstat()
        except OSError:
            return False
        if not _stat.S_ISREG(probe_st.st_mode):
            return False
        if (probe_st.st_dev, probe_st.st_ino) != ino_key:
            return False
        if (
            probe_st.st_size != prev_st.st_size
            or probe_st.st_mtime_ns != prev_st.st_mtime_ns
            or probe_st.st_mode != prev_st.st_mode
        ):
            return False
        if probe_st.st_ctime_ns < prev_st.st_ctime_ns:
            return False
        expected_nlink = prev_st.st_nlink + expected_nlink_delta
        if expected_nlink < 1 or probe_st.st_nlink != expected_nlink:
            return False
        self._latest_stat[ino_key] = probe_st
        self._mutated_inodes.add(ino_key)
        return True

    def _validate_transition(
        self,
        st_before: os.stat_result,
        st_after: os.stat_result,
        expected_nlink_delta: int,
    ) -> bool:
        if not (_stat.S_ISREG(st_before.st_mode) and _stat.S_ISREG(st_after.st_mode)):
            return False
        ino_key = (st_before.st_dev, st_before.st_ino)
        if (st_after.st_dev, st_after.st_ino) != ino_key:
            return False
        if (
            st_after.st_size != st_before.st_size
            or st_after.st_mtime_ns != st_before.st_mtime_ns
            or st_after.st_mode != st_before.st_mode
        ):
            return False
        if st_after.st_ctime_ns < st_before.st_ctime_ns:
            return False
        if ino_key in self._mutated_inodes:
            latest = self._latest_stat[ino_key]
            orig = self._orig_stat.get(ino_key)
            delta_ok = st_after.st_nlink >= 1 and (
                (expected_nlink_delta < 0 and st_after.st_nlink < st_before.st_nlink)
                or (expected_nlink_delta == 0 and st_after.st_nlink == st_before.st_nlink)
                or (expected_nlink_delta > 0 and st_after.st_nlink > st_before.st_nlink)
            )
            if (
                delta_ok
                and (
                    orig is None
                    or (
                        st_before.st_nlink <= orig.st_nlink
                        and st_before.st_ctime_ns >= orig.st_ctime_ns
                    )
                )
                and st_after.st_size == latest.st_size
                and st_after.st_mtime_ns == latest.st_mtime_ns
                and st_after.st_mode == latest.st_mode
                and st_after.st_nlink == latest.st_nlink
                and st_after.st_ctime_ns == latest.st_ctime_ns
            ):
                return True
            if (
                st_before.st_size == latest.st_size
                and st_before.st_mtime_ns == latest.st_mtime_ns
                and st_before.st_mode == latest.st_mode
                and st_before.st_nlink == latest.st_nlink
                and st_before.st_ctime_ns == latest.st_ctime_ns
                and st_after.st_nlink == latest.st_nlink + expected_nlink_delta
                and st_after.st_nlink >= 1
                and st_after.st_ctime_ns >= latest.st_ctime_ns
            ):
                self._latest_stat[ino_key] = st_after
                return True
            return False
        orig = self._orig_stat.get(ino_key)
        if orig is not None and (
            _fs_stat_sig(st_before) != _fs_stat_sig(orig)
            or st_before.st_nlink != orig.st_nlink
            or st_before.st_mode != orig.st_mode
        ):
            return False
        expected_nlink = st_before.st_nlink + expected_nlink_delta
        if expected_nlink < 1 or st_after.st_nlink != expected_nlink:
            return False
        self._orig_stat.setdefault(ino_key, st_before)
        self._latest_stat[ino_key] = st_after
        self._mutated_inodes.add(ino_key)
        return True

    def expected_after_self_unlink(self, st_before: os.stat_result, st_after: os.stat_result) -> bool:
        """Validate a self-inflicted hard-link unlink (nlink - 1, ctime >= before, content metadata unchanged)."""
        return self._validate_transition(st_before, st_after, -1)

    def expected_after_self_move(self, st_before: os.stat_result, st_after: os.stat_result) -> bool:
        """Validate a self-inflicted same-volume rename of a hard link (nlink unchanged, ctime >= before)."""
        return self._validate_transition(st_before, st_after, 0)

    def matches_tracked_stat(self, orig_st: os.stat_result, cur_st: os.stat_result) -> bool:
        """Return True if cur_st matches orig_st (when unmutated) or matches the exact recorded post-self-mutation stat."""
        if _stat.S_ISREG(orig_st.st_mode):
            ino_key = (orig_st.st_dev, orig_st.st_ino)
            if ino_key in self._mutated_inodes:
                if not _stat.S_ISREG(cur_st.st_mode):
                    return False
                latest = self._latest_stat[ino_key]
                return (
                    (cur_st.st_dev, cur_st.st_ino) == ino_key
                    and cur_st.st_size == orig_st.st_size
                    and cur_st.st_size == latest.st_size
                    and cur_st.st_mtime_ns == orig_st.st_mtime_ns
                    and cur_st.st_mtime_ns == latest.st_mtime_ns
                    and cur_st.st_mode == orig_st.st_mode
                    and cur_st.st_mode == latest.st_mode
                    and orig_st.st_ctime_ns <= latest.st_ctime_ns
                    and cur_st.st_nlink == latest.st_nlink
                    and cur_st.st_ctime_ns == latest.st_ctime_ns
                )
        return (
            _fs_stat_sig(cur_st) == _fs_stat_sig(orig_st)
            and cur_st.st_mode == orig_st.st_mode
            and cur_st.st_nlink == orig_st.st_nlink
        )

    def adjusted_expected_rev(
        self,
        expected_rev: str,
        orig_st: os.stat_result,
        cur_st: os.stat_result,
    ) -> str | None:
        """Rewrite only the ctime_ns field of expected_rev when cur_st matches a verified self-mutation."""
        if not expected_rev or not expected_rev.startswith("v1:file:"):
            return None
        if not (_stat.S_ISREG(orig_st.st_mode) and _stat.S_ISREG(cur_st.st_mode)):
            return None
        if not self.matches_tracked_stat(orig_st, cur_st):
            return None
        parts = expected_rev.split(":")
        if len(parts) == 8:
            if len(parts[7]) != 64 or any(c not in "0123456789abcdef" for c in parts[7]):
                return None
        elif len(parts) == 9:
            if parts[7] != "h" or len(parts[8]) != 16 or any(c not in "0123456789abcdef" for c in parts[8]):
                return None
        elif len(parts) != 7:
            return None
        orig_meta = [
            f"{orig_st.st_dev:x}",
            f"{orig_st.st_ino:x}",
            f"{orig_st.st_size:x}",
            f"{orig_st.st_mtime_ns:x}",
            f"{orig_st.st_ctime_ns:x}",
        ]
        if parts[2:7] != orig_meta:
            return None
        parts[6] = f"{cur_st.st_ctime_ns:x}"
        return ":".join(parts)


def plan_tree_hard_links(
    src_root: Path,
    *,
    exclude_fn: Callable[[Path], bool] | None = None,
) -> dict[tuple[int, int], list[Path]]:
    """Scan src_root without following symlinks and return regular-file inode groups with >= 2 paths."""
    try:
        root_st = src_root.lstat()
    except OSError:
        return {}
    if not _stat.S_ISDIR(root_st.st_mode):
        return {}

    groups: dict[tuple[int, int], list[Path]] = {}
    stack: list[Path] = [src_root]
    while stack:
        cur_dir = stack.pop()
        with os.scandir(cur_dir) as it:
            entries = sorted(it, key=lambda d: d.name)
        subdirs: list[Path] = []
        for entry in entries:
            child = Path(entry.path)
            if is_active_staging_path(child):
                continue
            if exclude_fn is not None and exclude_fn(child):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if _stat.S_ISDIR(st.st_mode):
                subdirs.append(child)
            elif _stat.S_ISREG(st.st_mode):
                groups.setdefault((st.st_dev, st.st_ino), []).append(child)
        for sub in reversed(subdirs):
            stack.append(sub)
    return {k: v for k, v in groups.items() if len(v) >= 2}


def verify_published_dest_intact(
    dest_path: Path,
    expected_st: os.stat_result,
    expected_sha: str | None,
    expected_sec: dict[str, bytes],
    *,
    is_dir: bool = False,
    chunk_size: int = 512 * 1024,
) -> bool:
    """Verify a published destination file or directory matches expected identity, content, and secondary data."""
    try:
        cur = dest_path.lstat()
    except OSError:
        return False
    expected_ino = (expected_st.st_dev, expected_st.st_ino)
    if is_dir:
        if not _stat.S_ISDIR(cur.st_mode) or (cur.st_dev, cur.st_ino) != expected_ino:
            return False
        try:
            if read_secondary_data(dest_path) != expected_sec:
                return False
            cur2 = dest_path.lstat()
        except OSError:
            return False
        return _stat.S_ISDIR(cur2.st_mode) and (cur2.st_dev, cur2.st_ino) == expected_ino

    expected_file_key = (expected_st.st_dev, expected_st.st_ino, expected_st.st_size, expected_st.st_mtime_ns)
    if not _stat.S_ISREG(cur.st_mode):
        return False
    if (cur.st_dev, cur.st_ino, cur.st_size, cur.st_mtime_ns) != expected_file_key:
        return False

    fd = -1
    try:
        fd = os.open(str(dest_path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            fd = -1
            f_st = os.fstat(f.fileno())
            if not _stat.S_ISREG(f_st.st_mode):
                return False
            if (f_st.st_dev, f_st.st_ino, f_st.st_size, f_st.st_mtime_ns) != expected_file_key:
                return False
            if expected_sha is not None:
                sha_now, st_hash, stable = verify_open_file_sha256(f, chunk_size=chunk_size)
                if not stable or sha_now != expected_sha:
                    return False
                if (st_hash.st_dev, st_hash.st_ino, st_hash.st_size, st_hash.st_mtime_ns) != expected_file_key:
                    return False
        if read_secondary_data(dest_path) != expected_sec:
            return False
        cur2 = dest_path.lstat()
        if not _stat.S_ISREG(cur2.st_mode):
            return False
        return (cur2.st_dev, cur2.st_ino, cur2.st_size, cur2.st_mtime_ns) == expected_file_key
    except OSError:
        return False
    finally:
        close_fd_quiet(fd)
