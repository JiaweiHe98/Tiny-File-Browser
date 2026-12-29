"""Filesystem confinement, symlink-safe path helpers, metadata, and search."""

from __future__ import annotations

import contextlib
import ctypes
import datetime as _dt
import errno
try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None  # type: ignore[assignment]
import hashlib
import mimetypes
import os
from pathlib import Path
import posixpath
import secrets
import shutil
import stat as _stat
import sys
import threading
import time
import unicodedata
from urllib.parse import quote, unquote


TEXT_EXTENSIONS = frozenset({
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv",
    ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env",
    ".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".html", ".htm", ".css", ".scss", ".less", ".xml", ".svg",
    ".sh", ".bash", ".zsh", ".fish", ".ps1", ".bat", ".cmd",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".rs", ".go", ".java", ".kt", ".swift",
    ".rb", ".php", ".pl", ".lua", ".r", ".sql", ".graphql", ".proto",
    ".dockerfile", ".gitignore", ".gitattributes", ".editorconfig",
    ".pem", ".crt", ".cer", ".csr", ".key", ".pub", ".asc", ".ovpn",
    ".service", ".timer", ".socket", ".target", ".mount", ".rules",
    ".tf", ".tfvars", ".hcl", ".nix", ".cmake", ".mk", ".properties",
    ".gradle", ".groovy", ".scala", ".dart", ".zig", ".nim",
    ".vue", ".svelte", ".astro", ".diff", ".patch", ".lock",
    ".tex", ".bib", ".org", ".adoc", ".srt", ".vtt", ".m3u", ".m3u8",
    ".nginx", ".htaccess", ".htpasswd", ".npmrc", ".yarnrc", ".nvmrc",
    ".dockerignore", ".eslintignore", ".prettierignore", ".mailmap",
    ".clang-format", ".flake8", ".pylintrc", ".mod", ".sum",
})

TEXT_FILENAMES = frozenset({
    "Makefile", "Dockerfile", "Jenkinsfile", "Vagrantfile", "Procfile",
    "README", "LICENSE", "COPYING", "CHANGELOG", "AUTHORS", "VERSION",
    ".bashrc", ".zshrc", ".profile", ".gitconfig", ".vimrc",
    "authorized_keys", "known_hosts", "hosts", "fstab", "crontab",
    "Caddyfile", "Brewfile", "Gemfile", "Rakefile", "Justfile", "Taskfile",
})

_FS_BIN_SAMPLE_BYTES = 8192
_FS_TEXT_CTRL_ALLOWED = frozenset({0x09, 0x0A, 0x0C, 0x0D, 0x1B})
_FS_ETAG_HASH_MAX_BYTES = 2 * 1024 * 1024
_FS_AT_FDCWD = -100
_FS_RENAME_NOREPLACE = 1
_FS_DARWIN_AT_FDCWD = -2
_FS_DARWIN_RENAME_EXCL = 4
_FS_DARWIN_XATTR_NOFOLLOW = 1
_FS_DARWIN_ENOATTR = 93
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
_FS_NO_LINK_ERRNOS = frozenset(
    e for e in (
        getattr(errno, "EPERM", None),
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "ENOTSUP", None),
        getattr(errno, "EXDEV", None),
        getattr(errno, "EMLINK", None),
    ) if e is not None
)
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
_FS_DIR_LOCKS_GUARD = threading.Lock()
_FS_DIR_LOCKS: dict[str, threading.RLock] = {}
_FS_VOL_CAPS_GUARD = threading.Lock()
_FS_VOL_CAPS_CACHE: dict[int, dict[str, bool]] = {}
_FS_COARSE_TS_GUARD = threading.Lock()
_FS_COARSE_TS_CACHE: dict[int, bool] = {}
_FS_DARWIN_LIBC_CACHE: object | None = None

IMAGE_MIME_PREFIXES = ("image/",)
MEDIA_MIME_PREFIXES = ("video/", "audio/")


class NoClobberUnsupportedError(OSError):
    """Raised when a destination filesystem lacks atomic no-clobber publication primitives."""

    def __init__(self, message: str) -> None:
        super().__init__(errno.ENOTSUP, message)


class SecondaryDataUnsupportedError(OSError):
    """Raised when resource fork or safe user xattrs cannot be preserved or verified."""

    def __init__(self, source: Path, failed_attrs: list[str], message: str = "") -> None:
        self.source = source
        self.failed_attrs = list(failed_attrs)
        detail = message or (
            f"cannot preserve or verify secondary data ({', '.join(self.failed_attrs)}) for '{source.name}'"
        )
        super().__init__(errno.ENOTSUP, detail)


class CopyCoherenceError(OSError):
    """Raised when a source file changed during copy and output was discarded."""

    def __init__(self, source: Path, message: str = "") -> None:
        self.source = source
        super().__init__(errno.EAGAIN, message or f"'{source.name}' changed during copy; output discarded")


@contextlib.contextmanager
def advisory_lock_fd(fd: int):
    """Best-effort POSIX exclusive advisory lock around an open file descriptor."""
    locked = False
    if _fcntl is not None:
        try:
            _fcntl.flock(fd, _fcntl.LOCK_EX)
            locked = True
        except OSError:
            locked = False
    try:
        yield
    finally:
        if locked and _fcntl is not None:
            try:
                _fcntl.flock(fd, _fcntl.LOCK_UN)
            except OSError:
                pass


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
            _FS_ACTIVE_STAGING_INODES.add(ino_key)
            _FS_STAGING_PATH_INODES[key] = ino_key


def register_staging_inode(path: Path, st: os.stat_result) -> tuple[int, int]:
    """Bind an active staging path and its (st_dev, st_ino) identity."""
    key = _fs_staging_key(path)
    ino_key = (st.st_dev, st.st_ino)
    with _FS_STAGING_LOCK:
        _FS_ACTIVE_STAGING.add(key)
        _FS_ACTIVE_STAGING_INODES.add(ino_key)
        _FS_STAGING_PATH_INODES[key] = ino_key
    return ino_key


def unregister_staging_path(path: Path, ino_key: tuple[int, int] | None = None) -> None:
    """Remove an owned staging path and inode (including stale renamed keys) once finished."""
    key = _fs_staging_key(path)
    with _FS_STAGING_LOCK:
        _FS_ACTIVE_STAGING.discard(key)
        mapped = _FS_STAGING_PATH_INODES.pop(key, None)
        if mapped is not None:
            _FS_ACTIVE_STAGING_INODES.discard(mapped)
        if ino_key is not None:
            _FS_ACTIVE_STAGING_INODES.discard(ino_key)
            stale_keys = [k for k, v in _FS_STAGING_PATH_INODES.items() if v == ino_key]
            for sk in stale_keys:
                _FS_STAGING_PATH_INODES.pop(sk, None)
                _FS_ACTIVE_STAGING.discard(sk)


def is_active_staging_path(path: Path) -> bool:
    """Return True if path or its inode is currently owned by an active in-process operation."""
    key = _fs_staging_key(path)
    with _FS_STAGING_LOCK:
        if key in _FS_ACTIVE_STAGING:
            return True
        if not _FS_ACTIVE_STAGING_INODES:
            return False
        inodes_snapshot = set(_FS_ACTIVE_STAGING_INODES)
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
    use_fd = parent_fd >= 0 and bool(name)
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


def track_active_upload_ancestors(root: Path, directory: Path) -> list[tuple[int, int]]:
    """Increment active-upload refcounts for directory and ancestors strictly below root."""
    try:
        root_resolved = root.resolve()
        cur = directory.resolve()
    except OSError:
        return []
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
    if keys:
        with _FS_STAGING_LOCK:
            for key in keys:
                _FS_ACTIVE_UPLOAD_DIRS[key] = _FS_ACTIVE_UPLOAD_DIRS.get(key, 0) + 1
    return keys


def release_active_upload_ancestors(keys: list[tuple[int, int]]) -> None:
    """Decrement active-upload refcounts previously returned by track_active_upload_ancestors."""
    if not keys:
        return
    with _FS_STAGING_LOCK:
        for key in keys:
            rem = _FS_ACTIVE_UPLOAD_DIRS.get(key, 0) - 1
            if rem <= 0:
                _FS_ACTIVE_UPLOAD_DIRS.pop(key, None)
            else:
                _FS_ACTIVE_UPLOAD_DIRS[key] = rem


def has_active_upload_in_dir(st: os.stat_result) -> bool:
    """Return True if an active upload is running inside (or beneath) the directory stat."""
    with _FS_STAGING_LOCK:
        return _FS_ACTIVE_UPLOAD_DIRS.get((st.st_dev, st.st_ino), 0) > 0


def make_staging_path(parent: Path, prefix: str = ".tfb-tmp-") -> Path:
    """Allocate and register a unique sibling staging path."""
    path = parent / f"{prefix}{os.getpid()}-{secrets.token_hex(8)}"
    register_staging_path(path)
    return path


def get_dir_lock(directory: Path) -> threading.RLock:
    """Return a reentrant per-directory lock for serializing metadata mutations."""
    key = os.path.normcase(os.path.abspath(str(directory)))
    with _FS_DIR_LOCKS_GUARD:
        lock = _FS_DIR_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _FS_DIR_LOCKS[key] = lock
        return lock


def fsync_file_and_parent(fd: int, parent: Path) -> None:
    """Flush a staging file descriptor and best-effort fsync its parent directory on POSIX."""
    os.fsync(fd)
    if os.name == "posix":
        dir_fd = -1
        try:
            dir_fd = os.open(str(parent), os.O_RDONLY)
            os.fsync(dir_fd)
        except OSError:
            pass
        finally:
            close_fd_quiet(dir_fd)


def human_size(size: int) -> str:
    """Return a compact human-readable file size."""
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    value = float(max(0, size))
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def format_time(timestamp: float) -> str:
    """Format a filesystem timestamp for display."""
    dt = _dt.datetime.fromtimestamp(timestamp)
    return dt.strftime("%Y-%m-%d %H:%M")


def _normalize_url_parts(raw_path: str, encoded: bool = False) -> list[str] | None:
    """Normalize a path into relative POSIX segments, decoding percent escapes only when encoded=True."""
    if "\x00" in raw_path:
        return None
    decoded = unquote(raw_path or "/") if encoded else (raw_path or "/")
    if "\x00" in decoded:
        return None
    if not decoded.startswith("/"):
        decoded = "/" + decoded
    normalized = posixpath.normpath(decoded)
    stripped = normalized.lstrip("/")
    if not stripped:
        return []
    parts = [p for p in stripped.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        return None
    return parts


def _is_within_root(root: Path, candidate: Path) -> bool:
    """Return True if candidate is inside (or equal to) resolved root."""
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def resolve_browse_path(
    root: Path,
    raw_path: str,
    follow_symlinks: bool = False,
    encoded: bool = False,
) -> Path | None:
    """Resolve a path for reading/browsing, rejecting symlink escapes unless allowed."""
    parts = _normalize_url_parts(raw_path, encoded=encoded)
    if parts is None:
        return None
    root_resolved = root.resolve()
    candidate = root_resolved.joinpath(*parts) if parts else root_resolved
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if not follow_symlinks and not _is_within_root(root_resolved, resolved):
        return None
    return resolved


def safe_join(
    root: Path,
    raw_path: str,
    follow_symlinks: bool = False,
    encoded: bool = False,
) -> Path | None:
    """Backward-compatible alias for resolve_browse_path."""
    return resolve_browse_path(root, raw_path, follow_symlinks=follow_symlinks, encoded=encoded)


def resolve_entry_path(
    root: Path,
    raw_path: str,
    follow_symlinks: bool = False,
    encoded: bool = False,
) -> Path | None:
    """Resolve a path for mutations (delete/rename/move) WITHOUT dereferencing the final symlink.

    The parent directory is resolved and verified inside root so mutations cannot escape
    through an intermediate directory symlink, while the leaf entry itself stays un-resolved
    so deleting or renaming a symlink affects the symlink rather than its target.
    """
    parts = _normalize_url_parts(raw_path, encoded=encoded)
    if parts is None:
        return None
    root_resolved = root.resolve()
    if not parts:
        return root_resolved
    parent_parts = parts[:-1]
    leaf = parts[-1]
    if leaf in ("", ".", "..") or "/" in leaf or "\\" in leaf or "\x00" in leaf:
        return None
    parent_candidate = root_resolved.joinpath(*parent_parts) if parent_parts else root_resolved
    try:
        parent_resolved = parent_candidate.resolve()
    except OSError:
        return None
    if not follow_symlinks and not _is_within_root(root_resolved, parent_resolved):
        return None
    return parent_resolved / leaf


def safe_child(parent: Path, raw_name: str) -> Path | None:
    """Resolve a single plain child filename inside parent without following leaf symlinks."""
    if not raw_name or raw_name != raw_name.strip() or "/" in raw_name or "\\" in raw_name or "\x00" in raw_name or raw_name in (".", ".."):
        return None
    name = raw_name
    try:
        parent_resolved = parent.resolve()
    except OSError:
        return None
    return parent_resolved / name


def safe_upload_target(
    root: Path,
    directory: Path,
    raw_name: str,
    follow_symlinks: bool = False,
    reject_backslash: bool = True,
) -> Path | None:
    """Resolve an uploaded filename (allowing nested folders) strictly within root."""
    if "\x00" in raw_name:
        return None
    if reject_backslash and "\\" in raw_name:
        return None
    name = raw_name.replace("\\", "/").strip("/")
    parts = [part for part in name.split("/") if part and part not in (".", "..")]
    if not parts or any(part != part.strip() for part in parts):
        return None
    root_resolved = root.resolve()
    try:
        dir_resolved = directory.resolve()
    except OSError:
        return None
    if not follow_symlinks and not _is_within_root(root_resolved, dir_resolved):
        return None
    # Walk existing prefix directories to ensure no intermediate symlink escapes root.
    current = dir_resolved
    for segment in parts[:-1]:
        nxt = current / segment
        if nxt.exists() or nxt.is_symlink():
            try:
                nxt_resolved = nxt.resolve()
            except OSError:
                return None
            if not follow_symlinks and not _is_within_root(root_resolved, nxt_resolved):
                return None
            current = nxt_resolved
        else:
            current = nxt
    candidate = current / parts[-1]
    if not follow_symlinks:
        # Verify lexical parent stays under root and leaf isn't an escaping symlink.
        if candidate.is_symlink():
            return None
        try:
            candidate.parent.resolve().relative_to(root_resolved)
        except (OSError, ValueError):
            # Parent may not exist yet; verify resolved deepest existing ancestor.
            probe = candidate.parent
            while not probe.exists() and probe != probe.parent:
                probe = probe.parent
            if not _is_within_root(root_resolved, probe.resolve()):
                return None
    return candidate


def unique_path(path: Path) -> Path:
    """Return path, or add ' (n)' before the suffix until unused (including symlinks)."""
    if not path.exists() and not path.is_symlink():
        return path
    stem = path.stem
    suffix = path.suffix
    for index in range(1, 10000):
        candidate = path.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise OSError(f"cannot choose a unique name for {path.name}")


def _relative_posix(root: Path, path: Path) -> str:
    """Compute POSIX path relative to root, handling un-resolved symlink paths cleanly."""
    root_resolved = root.resolve()
    for candidate in (path, path.parent.resolve() / path.name if path != root_resolved else root_resolved):
        try:
            rel = candidate.relative_to(root_resolved)
            return "" if str(rel) == "." else rel.as_posix()
        except ValueError:
            continue
    try:
        rel = path.resolve().relative_to(root_resolved)
        return "" if str(rel) == "." else rel.as_posix()
    except (OSError, ValueError):
        return ""


def web_path_for(root: Path, path: Path) -> str:
    """Return a URL-encoded path relative to the browse root."""
    rel = _relative_posix(root, path)
    if not rel:
        return "/"
    return "/" + quote(rel)


def display_path_for(root: Path, path: Path) -> str:
    """Return a readable, non-URL-encoded path relative to root."""
    rel = _relative_posix(root, path)
    if not rel:
        return "/"
    return "/" + rel


def breadcrumbs_for(root: Path, path: Path) -> list[dict[str, str]]:
    """Return structured breadcrumb items [{name, path, href}]."""
    rel = _relative_posix(root, path)
    crumbs = [{"name": "/", "path": "/", "href": "/"}]
    if not rel:
        return crumbs
    acc: list[str] = []
    for part in rel.split("/"):
        acc.append(part)
        joined = "/".join(acc)
        crumbs.append({
            "name": part,
            "path": "/" + joined,
            "href": "/" + quote(joined),
        })
    return crumbs


def guess_mime(path: Path) -> str:
    """Guess a MIME type with practical fallbacks for common developer files."""
    guessed, _ = mimetypes.guess_type(str(path))
    if guessed:
        return guessed
    if path.suffix.lower() in TEXT_EXTENSIONS or path.name in TEXT_FILENAMES:
        return "text/plain"
    return "application/octet-stream"


def preview_kind_for(path: Path, mime: str) -> str | None:
    """Return a UI preview category ('text', 'image', 'video', 'audio', 'pdf') or None."""
    suffix = path.suffix.lower()
    if mime == "application/pdf" or suffix == ".pdf":
        return "pdf"
    if mime.startswith(IMAGE_MIME_PREFIXES):
        return "image"
    if suffix in TEXT_EXTENSIONS or path.name in TEXT_FILENAMES:
        return "text"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    if (
        mime.startswith("text/")
        or mime in ("application/json", "application/xml", "application/javascript", "application/x-sh")
    ):
        return "text"
    return None


def is_binary_bytes(sample: bytes) -> bool:
    """Heuristically detect binary content from up to 8 KB of leading bytes."""
    if not sample:
        return False
    buf = sample[:_FS_BIN_SAMPLE_BYTES]
    if b"\x00" in buf:
        return True
    ctrl = sum(1 for b in buf if b < 0x20 and b not in _FS_TEXT_CTRL_ALLOWED)
    if ctrl * 100 > len(buf) * 2:
        return True
    decode_buf = buf
    if len(sample) >= _FS_BIN_SAMPLE_BYTES:
        max_back = min(3, len(buf))
        for back in range(1, max_back + 1):
            b = buf[-back]
            if b < 0x80:
                break
            if 0xC2 <= b <= 0xF4:
                expected = 2 if b < 0xE0 else (3 if b < 0xF0 else 4)
                if back < expected:
                    decode_buf = buf[: len(buf) - back]
                break
            if b < 0x80 or b >= 0xC0:
                break
    try:
        decode_buf.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return True
    return False


def entry_kind_from_mode(mode: int) -> str:
    """Return canonical entry kind string from an lstat st_mode."""
    if _stat.S_ISLNK(mode):
        return "symlink"
    if _stat.S_ISDIR(mode):
        return "dir"
    if _stat.S_ISREG(mode):
        return "file"
    return "other"


def make_dir_id(directory: Path, stat_res: os.stat_result | None = None) -> str:
    """Build a directory identity token omitting mtime so sequential batch writes stay valid."""
    st = stat_res if stat_res is not None else directory.stat()
    if not _stat.S_ISDIR(st.st_mode):
        raise ValueError(f"path is not a directory: {directory.name}")
    return f"d1:{st.st_dev:x}:{st.st_ino:x}"


def _make_base_entry_rev(entry: Path, st: os.stat_result) -> str:
    """Build a metadata-only entry revision token (6 colons, or 7 with symlink target digest)."""
    kind = entry_kind_from_mode(st.st_mode)
    base = f"v1:{kind}:{st.st_dev:x}:{st.st_ino:x}:{st.st_size:x}:{st.st_mtime_ns:x}:{st.st_ctime_ns:x}"
    if kind == "symlink":
        try:
            link_bytes = os.fsencode(os.readlink(entry))
        except OSError:
            link_bytes = b"?"
        base += ":" + hashlib.sha256(link_bytes).hexdigest()[:16]
    return base


def make_coarse_entry_rev(st: os.stat_result, sha256_hex: str) -> str:
    """Build an 8-colon entry revision token bound to a digest prefix for coarse-timestamp storage."""
    return f"v1:file:{st.st_dev:x}:{st.st_ino:x}:{st.st_size:x}:{st.st_mtime_ns:x}:{st.st_ctime_ns:x}:h:{sha256_hex[:16]}"


def make_entry_rev(entry: Path, lstat_res: os.stat_result | None = None, *, allow_probe: bool = True) -> str:
    """Build an opaque entry revision token capturing kind, inode, size, timestamps, and digest on coarse volumes."""
    st = lstat_res if lstat_res is not None else entry.lstat()
    if (
        _stat.S_ISREG(st.st_mode)
        and st.st_size <= _FS_ETAG_HASH_MAX_BYTES
        and _fs_is_coarse_timestamp_dev(entry.parent, allow_probe=allow_probe)
    ):
        fd = -1
        try:
            fd = os.open(str(entry), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as f:
                fd = -1
                sha, st_after, stable = compute_open_file_sha256(f)
            if stable and st_after.st_dev == st.st_dev and st_after.st_ino == st.st_ino:
                return make_coarse_entry_rev(st_after, sha)
        except OSError:
            close_fd_quiet(fd)
    return _make_base_entry_rev(entry, st)


def make_content_rev(st: os.stat_result, sha256_hex: str) -> str:
    """Build a content-bound revision token for regular-file editing and checksums."""
    return f"v1:file:{st.st_dev:x}:{st.st_ino:x}:{st.st_size:x}:{st.st_mtime_ns:x}:{st.st_ctime_ns:x}:{sha256_hex}"


def rev_matches_entry(
    expected_rev: str,
    entry: Path,
    st: os.stat_result,
    content_sha: str | None = None,
    *,
    require_content: bool = False,
) -> bool:
    """Return True if expected_rev matches either the content-bound or entry-level revision."""
    if not expected_rev:
        return False
    if expected_rev.startswith("v1:file:") and expected_rev.count(":") == 7:
        return content_sha is not None and expected_rev == make_content_rev(st, content_sha)
    if require_content:
        return False
    if expected_rev.startswith("v1:file:") and expected_rev.count(":") == 8 and ":h:" in expected_rev:
        return content_sha is not None and expected_rev == make_coarse_entry_rev(st, content_sha)
    return expected_rev == _make_base_entry_rev(entry, st)


def inspect_text_bytes(raw: bytes) -> dict[str, object]:
    """Strictly inspect a full file byte buffer for BOM, binary control bytes, UTF-8 validity, and EOL style."""
    bom = raw.startswith(b"\xef\xbb\xbf")
    payload = raw[3:] if bom else raw
    has_nul = b"\x00" in payload
    ctrl = sum(1 for b in payload if b < 0x20 and b not in _FS_TEXT_CTRL_ALLOWED)
    raw_binary = has_nul or (bool(payload) and ctrl * 100 > len(payload) * 2)
    try:
        text = payload.decode("utf-8", errors="strict")
        lossy = False
    except UnicodeDecodeError:
        text = payload.decode("utf-8", errors="replace")
        lossy = True

    crlf = text.count("\r\n")
    bare_lf = text.count("\n") - crlf
    bare_cr = text.count("\r") - crlf
    styles = int(crlf > 0) + int(bare_lf > 0) + int(bare_cr > 0)
    if styles == 0:
        eol = "None"
    elif styles > 1:
        eol = "Mixed"
    elif crlf > 0:
        eol = "CRLF"
    elif bare_lf > 0:
        eol = "LF"
    else:
        eol = "CR"
    trailing_nl = text.endswith("\n") or text.endswith("\r")
    return {
        "bom": bom,
        "eol": eol,
        "trailing_nl": trailing_nl,
        "lossy": lossy,
        "raw_binary": raw_binary,
        "strict_editable": (not raw_binary) and (not lossy),
        "text": text,
    }


def reconstruct_text_bytes(content: str, eol: str | None = None, bom: bool = False) -> bytes:
    """Re-encode editor text while restoring original BOM and uniform newline style."""
    if eol is None:
        out = content.encode("utf-8")
    else:
        norm = content.replace("\r\n", "\n").replace("\r", "\n")
        if eol == "CRLF":
            norm = norm.replace("\n", "\r\n")
        elif eol == "CR":
            norm = norm.replace("\n", "\r")
        out = norm.encode("utf-8")
    if bom:
        return b"\xef\xbb\xbf" + out
    return out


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
    sig_before = (st_before.st_dev, st_before.st_ino, st_before.st_size, st_before.st_mtime_ns, st_before.st_ctime_ns)
    sig_after = (st_after.st_dev, st_after.st_ino, st_after.st_size, st_after.st_mtime_ns, st_after.st_ctime_ns)
    stable = (sig_before == sig_after) and (bytes_read == st_before.st_size)
    return digest.hexdigest(), st_after, stable


def _fs_is_coarse_timestamp_dev(directory: Path, *, allow_probe: bool = True) -> bool:
    """Return True if directory's filesystem truncates timestamps to >= 1 ms resolution."""
    try:
        st = directory.stat()
    except OSError:
        return False
    dev = st.st_dev
    with _FS_COARSE_TS_GUARD:
        cached = _FS_COARSE_TS_CACHE.get(dev)
        if cached is not None:
            return cached
    if (st.st_mtime_ns % 1_000_000 != 0) or (st.st_ctime_ns % 1_000_000 != 0):
        with _FS_COARSE_TS_GUARD:
            _FS_COARSE_TS_CACHE[dev] = False
        return False
    if not allow_probe:
        return True
    probe = make_staging_path(directory, ".tfb-tmp-ts-")
    fd = -1
    created = False
    try:
        fd = os.open(str(probe), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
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
        unregister_staging_path(probe)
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
            noreplace_ok = _fs_try_rename_noreplace(lower_probe, rn_probe)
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
    nfd_probe = nfc_probe.with_name(nfc_probe.name.replace(unicodedata.normalize("NFC", "caf\u00e9"), unicodedata.normalize("NFD", "caf\u00e9")))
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


def _fs_dir_is_case_insensitive(dest_dir: Path) -> bool:
    """Dynamically probe whether dest_dir's filesystem folds case, cached per st_dev."""
    return bool(get_volume_capabilities(dest_dir)["case_insensitive"])


def _fs_dir_is_unicode_normalizing(dest_dir: Path) -> bool:
    """Dynamically probe whether dest_dir's filesystem normalizes Unicode aliases, cached per st_dev."""
    return bool(get_volume_capabilities(dest_dir)["unicode_normalizing"])


def _fs_alias_key(name: str, case_insensitive: bool, unicode_normalizing: bool = False) -> str:
    out = unicodedata.normalize("NFD", name) if (unicode_normalizing or case_insensitive) else name
    return out.casefold() if case_insensitive else out


def _fs_try_rename_noreplace(src: Path, dest: Path) -> bool:
    """Attempt atomic rename-without-replace (Linux renameat2 / macOS renameatx_np); False if unsupported."""
    if sys.platform.startswith("linux"):
        fn_name, at_fd, flag = "renameat2", _FS_AT_FDCWD, _FS_RENAME_NOREPLACE
    elif sys.platform == "darwin":
        fn_name, at_fd, flag = "renameatx_np", _FS_DARWIN_AT_FDCWD, _FS_DARWIN_RENAME_EXCL
    else:
        return False
    unsupported = (errno.ENOSYS, errno.EINVAL, errno.EXDEV, getattr(errno, "ENOTSUP", errno.EINVAL), getattr(errno, "EOPNOTSUPP", errno.EINVAL))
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


def _fs_publish_file_once_no_clobber(tmp_path: Path, target: Path) -> None:
    """Publish tmp_path to target via atomic no-clobber primitives; refuse if unsupported."""
    if _fs_try_rename_noreplace(tmp_path, target):
        return
    try:
        os.link(tmp_path, target)
        os.unlink(tmp_path)
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno not in _FS_NO_LINK_ERRNOS:
            raise
        if target.exists() or target.is_symlink():
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
        raise NoClobberUnsupportedError(
            f"destination filesystem does not support atomic no-clobber publication for '{target.name}'"
        ) from exc


def publish_file_no_clobber(tmp_path: Path, destination: Path, conflict: str = "rename") -> Path | None:
    """Atomically publish staging file without clobbering existing targets for skip/rename policies."""
    stem, suffix = destination.stem, destination.suffix
    tmp_ino: tuple[int, int] | None = None
    try:
        st = tmp_path.lstat()
        tmp_ino = (st.st_dev, st.st_ino)
    except OSError:
        pass
    try:
        with get_dir_lock(destination.parent):
            if conflict == "skip":
                try:
                    _fs_publish_file_once_no_clobber(tmp_path, destination)
                    return destination
                except FileExistsError:
                    unlink_staging_by_dir_fd(-1, "", tmp_ino, tmp_path)
                    return None
                except NoClobberUnsupportedError:
                    unlink_staging_by_dir_fd(-1, "", tmp_ino, tmp_path)
                    raise
            for index in range(0, 10000):
                candidate = destination if index == 0 else destination.with_name(f"{stem} ({index}){suffix}")
                try:
                    _fs_publish_file_once_no_clobber(tmp_path, candidate)
                    return candidate
                except FileExistsError:
                    continue
                except NoClobberUnsupportedError:
                    unlink_staging_by_dir_fd(-1, "", tmp_ino, tmp_path)
                    raise
            raise OSError(f"cannot choose a unique name for {destination.name}")
    finally:
        unregister_staging_path(tmp_path, tmp_ino)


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
        libc.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
        libc.getxattr.restype = ctypes.c_ssize_t
        libc.setxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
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
    if path.is_symlink():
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
    """Read safe user xattrs and (on macOS) non-empty resource fork without following symlinks."""
    out: dict[str, bytes] = {}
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
            names_raw = _fs_darwin_xattr_buf(path_b, lambda b, n: libc.listxattr(path_b, b, n, _FS_DARWIN_XATTR_NOFOLLOW)) or b""
            for raw_name in names_raw.split(b"\x00"):
                if not raw_name:
                    continue
                name = os.fsdecode(raw_name)
                if not _fs_should_preserve_xattr(name):
                    continue
                val = _fs_darwin_getxattr(libc, path_b, raw_name)
                if val is not None and not (name == "com.apple.ResourceFork" and not val):
                    out[name] = val
        except OSError as exc:
            if exc.errno not in _FS_XATTR_UNSUPPORTED_ERRNOS:
                raise
        if "com.apple.ResourceFork" not in out:
            rsrc = _fs_read_rsrc_fork(path)
            if rsrc:
                out["com.apple.ResourceFork"] = rsrc
    return out


def write_and_verify_secondary_data(
    dst: Path,
    secondary: dict[str, bytes],
    source_path: Path | None = None,
) -> None:
    """Write preserved xattrs/resource fork onto dst and independently read back for byte parity."""
    if not secondary:
        return
    src_ref = source_path or dst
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
        except OSError:
            raise SecondaryDataUnsupportedError(src_ref, sorted(secondary))
        path_b = os.fsencode(str(dst))
        for name, payload in secondary.items():
            try:
                name_b = os.fsencode(name)
                if int(libc.setxattr(path_b, name_b, payload, len(payload), 0, _FS_DARWIN_XATTR_NOFOLLOW)) != 0:
                    if name != "com.apple.ResourceFork":
                        failed.append(name)
                        continue
                    Path(str(dst) + "/..namedfork/rsrc").write_bytes(payload)
                if _fs_darwin_getxattr(libc, path_b, name_b) != payload or (
                    name == "com.apple.ResourceFork" and payload and _fs_read_rsrc_fork(dst) != payload
                ):
                    failed.append(name)
            except OSError:
                failed.append(name)
    else:
        failed.extend(sorted(secondary))
    if failed:
        raise SecondaryDataUnsupportedError(src_ref, failed)


class _FsHashingReader:
    """Wrap a binary stream while tracking SHA-256 and exact byte count read."""

    def __init__(self, src: object) -> None:
        self._src = src
        self._digest = hashlib.sha256()
        self.bytes_read = 0

    def read(self, size: int = -1) -> bytes:
        block = self._src.read(size)  # type: ignore[attr-defined]
        if block:
            self._digest.update(block)
            self.bytes_read += len(block)
        return block

    def hexdigest(self) -> str:
        return self._digest.hexdigest()


def copy_file_verified(
    src: Path,
    dst: Path,
    *,
    chunk_size: int = 512 * 1024,
    expected_st: os.stat_result | None = None,
    max_retries: int = 0,
    register_staging: bool = False,
) -> tuple[os.stat_result, str, dict[str, bytes], tuple[int, int] | None]:
    """Copy a regular file verifying fstat/size/coarse-digest/secondary-stream stability."""
    for attempt in range(max_retries + 1):
        src_fd = out_fd = -1
        dst_ino: tuple[int, int] | None = None
        dst_created = False
        try:
            src_fd = os.open(str(src), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(src_fd, "rb") as inp:
                src_fd = -1
                st_before = os.fstat(inp.fileno())
                if not _stat.S_ISREG(st_before.st_mode):
                    raise CopyCoherenceError(src, f"'{src.name}' is no longer a regular file")
                if expected_st is not None and _fs_stat_sig(st_before) != _fs_stat_sig(expected_st):
                    raise CopyCoherenceError(src, f"'{src.name}' changed before copy started")
                sec_before = read_secondary_data(src)
                out_fd = os.open(str(dst), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                dst_created = True
                if register_staging:
                    dst_ino = register_staging_inode(dst, os.fstat(out_fd))
                reader = _FsHashingReader(inp)
                with os.fdopen(out_fd, "wb") as out:
                    out_fd = -1
                    shutil.copyfileobj(reader, out, length=chunk_size)
                    out.flush()
                    st_after = os.fstat(inp.fileno())
                    stable = reader.bytes_read == st_before.st_size and _fs_stat_sig(st_after) == _fs_stat_sig(st_before)
                    src_sha = reader.hexdigest()
                    if stable and _fs_is_coarse_timestamp_dev(src.parent):
                        sha2, st_re, ok2 = compute_open_file_sha256(inp, chunk_size=chunk_size)
                        stable = ok2 and sha2 == src_sha and _fs_stat_sig(st_re) == _fs_stat_sig(st_before)
                    if stable and read_secondary_data(src) != sec_before:
                        stable = False
                    if stable:
                        write_and_verify_secondary_data(dst, sec_before, src)
                        try:
                            os.utime(dst, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))
                        except OSError:
                            pass
                        if os.name == "posix":
                            os.fchmod(out.fileno(), st_before.st_mode & 0o777)
                        os.fsync(out.fileno())
            if not stable:
                unlink_staging_by_dir_fd(-1, "", dst_ino, dst)
                if register_staging and dst_ino is not None:
                    unregister_staging_path(dst, dst_ino)
                    dst_ino = None
                if attempt < max_retries and expected_st is None:
                    continue
                raise CopyCoherenceError(src)
            return st_before, src_sha, sec_before, dst_ino
        except BaseException:
            close_fd_quiet(src_fd)
            close_fd_quiet(out_fd)
            if dst_created:
                unlink_staging_by_dir_fd(-1, "", dst_ino, dst)
                if register_staging and dst_ino is not None:
                    unregister_staging_path(dst, dst_ino)
            raise
    raise CopyCoherenceError(src)


def _fs_verify_source_file_unchanged(
    src: Path,
    expected_st: os.stat_result,
    expected_sha: str,
    expected_sec: dict[str, bytes],
    chunk_size: int = 512 * 1024,
) -> bool:
    """Confirm src matches expected stat, content SHA-256, and secondary streams before unlink."""
    fd = -1
    try:
        cur_lstat = src.lstat()
        if not _stat.S_ISREG(cur_lstat.st_mode) or _fs_stat_sig(cur_lstat) != _fs_stat_sig(expected_st):
            return False
        fd = os.open(str(src), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            fd = -1
            with advisory_lock_fd(f.fileno()):
                st_open = os.fstat(f.fileno())
                if not _stat.S_ISREG(st_open.st_mode) or _fs_stat_sig(st_open) != _fs_stat_sig(expected_st):
                    return False
                sha_now, st_after, stable = compute_open_file_sha256(f, chunk_size=chunk_size)
                if not stable or sha_now != expected_sha or _fs_stat_sig(st_after) != _fs_stat_sig(expected_st):
                    return False
                if read_secondary_data(src) != expected_sec:
                    return False
                final_lstat = src.lstat()
                return _stat.S_ISREG(final_lstat.st_mode) and _fs_stat_sig(final_lstat) == _fs_stat_sig(expected_st)
    except OSError:
        close_fd_quiet(fd)
        return False


def _fs_check_batch_overlaps(entries: list[Path], op_name: str) -> tuple[int, str] | None:
    """Reject unsupported entry types, exact duplicates, and ancestor/descendant overlaps order-independently."""
    canonical_keys: list[Path] = []
    seen_keys: dict[Path, Path] = {}
    dir_resolved_list: list[tuple[int, Path, Path]] = []

    for idx, entry in enumerate(entries):
        try:
            st = entry.lstat()
        except FileNotFoundError:
            return (404, f"path does not exist: {entry.name}")
        except OSError as exc:
            return (403, str(exc))
        mode = st.st_mode
        if not (_stat.S_ISLNK(mode) or _stat.S_ISREG(mode) or _stat.S_ISDIR(mode)):
            return (400, f"unsupported entry type: {entry.name}")
        try:
            key = entry.parent.resolve() / entry.name
        except OSError:
            key = entry
        if key in seen_keys:
            return (400, f"duplicate item '{entry.name}' in {op_name} selection")
        seen_keys[key] = entry
        canonical_keys.append(key)
        if _stat.S_ISDIR(mode):
            try:
                dir_resolved_list.append((idx, entry, entry.resolve()))
            except OSError as exc:
                return (403, str(exc))

    for dir_idx, dir_entry, dir_resolved in dir_resolved_list:
        for other_idx, other_key in enumerate(canonical_keys):
            if other_idx == dir_idx:
                continue
            try:
                other_key.relative_to(dir_resolved)
                return (400, f"overlapping paths in {op_name} selection: '{entries[other_idx].name}' is inside '{dir_entry.name}'")
            except ValueError:
                continue
    return None


def _fs_scan_tree_for_copy(src_dir: Path) -> None:
    """Pre-scan directory tree rejecting non-regular/non-dir/non-symlink special files."""
    with os.scandir(src_dir) as scanner:
        for dirent in scanner:
            child = Path(dirent.path)
            if is_active_staging_path(child):
                continue
            if dirent.is_symlink():
                continue
            st = dirent.stat(follow_symlinks=False)
            if _stat.S_ISDIR(st.st_mode):
                _fs_scan_tree_for_copy(child)
            elif not _stat.S_ISREG(st.st_mode):
                raise ValueError(f"unsupported special file in folder: {dirent.name}")


def _fs_copy_tree_contents(
    src_dir: Path,
    dst_dir: Path,
    *,
    chunk_size: int = 512 * 1024,
    manifest: list[tuple[Path, str, os.stat_result, str, dict[str, bytes]]] | None = None,
    dir_postorder: list[Path] | None = None,
) -> None:
    """Recursively copy regular files, symlinks, and subdirectories while verifying coherence and xattrs."""
    with os.scandir(src_dir) as scanner:
        for dirent in scanner:
            src_child = Path(dirent.path)
            if is_active_staging_path(src_child):
                continue
            dst_child = dst_dir / dirent.name
            if dirent.is_symlink():
                st_lnk = dirent.stat(follow_symlinks=False)
                link_target = os.readlink(src_child)
                os.symlink(link_target, dst_child)
                if manifest is not None:
                    manifest.append((src_child, "symlink", st_lnk, link_target, {}))
                continue
            st = dirent.stat(follow_symlinks=False)
            if _stat.S_ISDIR(st.st_mode):
                dst_child.mkdir(mode=(st.st_mode & 0o777) or 0o755, exist_ok=False)
                _fs_copy_tree_contents(
                    src_child,
                    dst_child,
                    chunk_size=chunk_size,
                    manifest=manifest,
                    dir_postorder=dir_postorder,
                )
                try:
                    os.utime(dst_child, ns=(st.st_atime_ns, st.st_mtime_ns))
                except OSError:
                    pass
                if dir_postorder is not None:
                    dir_postorder.append(src_child)
            elif _stat.S_ISREG(st.st_mode):
                st_copied, sha_copied, sec_copied, _ = copy_file_verified(
                    src_child,
                    dst_child,
                    chunk_size=chunk_size,
                    max_retries=1,
                    register_staging=False,
                )
                if manifest is not None:
                    manifest.append((src_child, "file", st_copied, sha_copied, sec_copied))
            else:
                raise ValueError(f"unsupported special file in folder: {dirent.name}")


def _fs_copy_tree_staged_with_manifest(
    src_dir: Path,
    dest_parent: Path,
    base_name: str,
    *,
    allow_rename: bool = True,
    strict_no_clobber: bool = False,
    chunk_size: int = 512 * 1024,
) -> tuple[Path, list[tuple[Path, str, os.stat_result, str, dict[str, bytes]]], list[Path]]:
    """Copy a directory tree into sibling staging and publish no-clobber, returning source manifest."""
    _fs_scan_tree_for_copy(src_dir)
    staging = make_staging_path(dest_parent, ".tfb-tmp-dir-")
    staging_ino: tuple[int, int] | None = None
    base = dest_parent / base_name
    stem, suffix = base.stem, base.suffix
    manifest: list[tuple[Path, str, os.stat_result, str, dict[str, bytes]]] = []
    dir_postorder: list[Path] = []
    try:
        src_st = src_dir.lstat()
        staging.mkdir(mode=(src_st.st_mode & 0o777) or 0o755, exist_ok=False)
        staging_ino = register_staging_inode(staging, staging.lstat())
        _fs_copy_tree_contents(
            src_dir,
            staging,
            chunk_size=chunk_size,
            manifest=manifest,
            dir_postorder=dir_postorder,
        )
        try:
            os.utime(staging, ns=(src_st.st_atime_ns, src_st.st_mtime_ns))
        except OSError:
            pass
        dir_postorder.append(src_dir)
        with get_dir_lock(dest_parent):
            if allow_rename:
                for idx in range(0, 10000):
                    cand = base if idx == 0 else base.with_name(f"{stem} ({idx}){suffix}")
                    try:
                        if _fs_try_rename_noreplace(staging, cand):
                            return cand, manifest, dir_postorder
                    except FileExistsError:
                        continue
                    if cand.exists() or cand.is_symlink():
                        continue
                    if strict_no_clobber:
                        raise NoClobberUnsupportedError(
                            f"destination filesystem does not support atomic no-clobber directory publication for '{cand.name}'"
                        )
                    try:
                        os.rename(staging, cand)
                        return cand, manifest, dir_postorder
                    except FileExistsError:
                        continue
                    except OSError as exc:
                        if exc.errno in (errno.EEXIST, errno.ENOTEMPTY):
                            continue
                        raise
                raise OSError(f"cannot choose a unique name for {base_name}")
            if _fs_try_rename_noreplace(staging, base):
                return base, manifest, dir_postorder
            if base.exists() or base.is_symlink():
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(base))
            if strict_no_clobber:
                raise NoClobberUnsupportedError(
                    f"destination filesystem does not support atomic no-clobber directory publication for '{base.name}'"
                )
            os.rename(staging, base)
            return base, manifest, dir_postorder
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        unregister_staging_path(staging, staging_ino)


def copy_tree_staged(
    src_dir: Path,
    dest_parent: Path,
    base_name: str,
    *,
    allow_rename: bool = True,
    strict_no_clobber: bool = False,
    chunk_size: int = 512 * 1024,
) -> Path:
    """Copy a directory tree into an owned sibling staging directory and publish via no-clobber rename."""
    published, _manifest, _dirs = _fs_copy_tree_staged_with_manifest(
        src_dir,
        dest_parent,
        base_name,
        allow_rename=allow_rename,
        strict_no_clobber=strict_no_clobber,
        chunk_size=chunk_size,
    )
    return published


def _fs_move_file_exdev_verified(src: Path, dest: Path, chunk_size: int = 512 * 1024) -> None:
    tmp_path = make_staging_path(dest.parent)
    dest_parent_fd = open_dir_fd(dest.parent)
    tmp_ino: tuple[int, int] | None = None
    published = False
    try:
        src_st, src_sha, src_sec, tmp_ino = copy_file_verified(
            src,
            tmp_path,
            chunk_size=chunk_size,
            max_retries=0,
            register_staging=True,
        )
        if dest_parent_fd >= 0:
            try:
                os.fsync(dest_parent_fd)
            except OSError:
                pass
        with get_dir_lock(dest.parent):
            _fs_publish_file_once_no_clobber(tmp_path, dest)
            published = True
    except BaseException:
        if not published:
            unlink_staging_by_dir_fd(dest_parent_fd, tmp_path.name, tmp_ino, tmp_path)
        raise
    finally:
        unregister_staging_path(tmp_path, tmp_ino)
        close_fd_quiet(dest_parent_fd)
    if not _fs_verify_source_file_unchanged(src, src_st, src_sha, src_sec, chunk_size):
        raise CrossDevicePartialMoveError(
            src,
            dest,
            "source file changed during cross-device move; destination published and modified source retained",
            retained_sources=[str(src)],
        )
    try:
        src.unlink()
    except OSError as exc:
        raise CrossDevicePartialMoveError(src, dest, exc, retained_sources=[str(src)]) from exc


def _fs_move_dir_exdev_verified(src: Path, dest: Path, chunk_size: int = 512 * 1024) -> None:
    published_dest, manifest, dir_postorder = _fs_copy_tree_staged_with_manifest(
        src,
        dest.parent,
        dest.name,
        allow_rename=False,
        strict_no_clobber=True,
        chunk_size=chunk_size,
    )
    retained: list[str] = []
    first_err: OSError | None = None
    for leaf_path, kind, st_copied, sha_or_target, sec_copied in manifest:
        if kind == "symlink":
            try:
                cur_st = leaf_path.lstat()
                if (
                    not _stat.S_ISLNK(cur_st.st_mode)
                    or (cur_st.st_dev, cur_st.st_ino) != (st_copied.st_dev, st_copied.st_ino)
                    or os.readlink(leaf_path) != sha_or_target
                ):
                    retained.append(str(leaf_path))
                    continue
                leaf_path.unlink()
            except OSError as exc:
                first_err = first_err or exc
                retained.append(str(leaf_path))
        else:
            if not _fs_verify_source_file_unchanged(leaf_path, st_copied, sha_or_target, sec_copied, chunk_size):
                retained.append(str(leaf_path))
                continue
            try:
                leaf_path.unlink()
            except OSError as exc:
                first_err = first_err or exc
                retained.append(str(leaf_path))
    for d in dir_postorder:
        try:
            os.rmdir(d)
        except OSError as exc:
            first_err = first_err or exc
            try:
                with os.scandir(d) as scanner:
                    entries = [e.path for e in scanner]
                if entries:
                    retained.extend(entries)
                else:
                    retained.append(str(d))
            except OSError:
                retained.append(str(d))
    if retained or src.exists() or first_err is not None:
        dedup_retained = list(dict.fromkeys(retained))
        cause: OSError | str = (
            first_err
            or "source directory changed during cross-device move; destination published and unaccounted source entries retained"
        )
        raise CrossDevicePartialMoveError(src, published_dest, cause, retained_sources=dedup_retained)


def move_entry_exdev_verified(src: Path, dest: Path, *, chunk_size: int = 512 * 1024) -> None:
    """Safely move src across filesystems: verify copy + xattrs and remove source leaves + rmdir only."""
    lstat_res = src.lstat()
    if _stat.S_ISLNK(lstat_res.st_mode):
        link_target = os.readlink(src)
        with get_dir_lock(dest.parent):
            if dest.exists() or dest.is_symlink():
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dest))
            os.symlink(link_target, dest)
        try:
            cur_st = src.lstat()
            if (
                not _stat.S_ISLNK(cur_st.st_mode)
                or (cur_st.st_dev, cur_st.st_ino) != (lstat_res.st_dev, lstat_res.st_ino)
                or os.readlink(src) != link_target
            ):
                raise CrossDevicePartialMoveError(
                    src,
                    dest,
                    "source symlink changed during cross-device move; retained source",
                    retained_sources=[str(src)],
                )
            src.unlink()
        except CrossDevicePartialMoveError:
            raise
        except OSError as exc:
            raise CrossDevicePartialMoveError(src, dest, exc, retained_sources=[str(src)]) from exc
        return
    if _stat.S_ISDIR(lstat_res.st_mode):
        _fs_move_dir_exdev_verified(src, dest, chunk_size=chunk_size)
        return
    if _stat.S_ISREG(lstat_res.st_mode):
        _fs_move_file_exdev_verified(src, dest, chunk_size=chunk_size)
        return
    raise ValueError(f"unsupported entry type: {src.name}")


def _fs_move_exdev_no_clobber(src: Path, dest: Path) -> None:
    """Compatibility wrapper for cross-device moves (Plan A bridge on same-st_dev mocked-EXDEV dirs)."""
    lstat_res = src.lstat()
    if _stat.S_ISDIR(lstat_res.st_mode):
        try:
            same_dev = lstat_res.st_dev == dest.parent.stat().st_dev
        except OSError:
            same_dev = False
        if same_dev:
            copy_tree_staged(src, dest.parent, dest.name, allow_rename=False, strict_no_clobber=False)
            try:
                shutil.rmtree(src)
            except OSError as exc:
                raise CrossDevicePartialMoveError(src, dest, exc, retained_sources=[str(src)]) from exc
            return
    move_entry_exdev_verified(src, dest)


def rename_dir_no_clobber(src: Path, dest: Path) -> None:
    """Atomically rename directory src to dest without clobbering; refuse if unsupported."""
    with get_dir_lock(dest.parent):
        if _fs_try_rename_noreplace(src, dest):
            return
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dest))
        raise NoClobberUnsupportedError(
            f"destination filesystem does not support atomic no-clobber directory rename for '{dest.name}'"
        )


def move_entry_no_clobber(src: Path, dest: Path) -> None:
    """Move src to dest without overwriting an existing destination entry."""
    with get_dir_lock(dest.parent):
        if _fs_try_rename_noreplace(src, dest):
            return
        if not src.is_symlink() and src.is_file():
            try:
                os.link(src, dest)
                os.unlink(src)
                return
            except FileExistsError:
                raise
            except OSError as exc:
                if exc.errno == errno.EXDEV:
                    _fs_move_exdev_no_clobber(src, dest)
                    return
                if exc.errno not in _FS_NO_LINK_ERRNOS:
                    raise
                if dest.exists() or dest.is_symlink():
                    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dest))
                raise NoClobberUnsupportedError(
                    f"destination filesystem does not support atomic no-clobber move for '{dest.name}'"
                ) from exc
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dest))
        try:
            os.rename(src, dest)
            return
        except OSError as exc:
            if exc.errno == errno.EXDEV:
                _fs_move_exdev_no_clobber(src, dest)
                return
            raise


def inspect_entry(
    root: Path,
    entry: Path,
    follow_symlinks: bool = False,
    *,
    allow_probe: bool = True,
) -> dict[str, object] | None:
    """Inspect a filesystem entry using lstat() so symlinks & broken links are handled safely."""
    try:
        lstat_res = entry.lstat()
    except OSError:
        return None

    root_resolved = root.resolve()
    mode = lstat_res.st_mode
    is_symlink = _stat.S_ISLNK(mode)
    symlink_target: str | None = None
    broken = False
    escaped = False
    is_dir = False
    kind = "file"
    dir_id: str | None = None
    size: int | None = lstat_res.st_size
    mtime = lstat_res.st_mtime
    nlink: int | None = lstat_res.st_nlink if _stat.S_ISREG(mode) else None

    if is_symlink:
        kind = "symlink"
        try:
            symlink_target = os.readlink(entry)
        except OSError:
            symlink_target = "?"
        try:
            resolved = entry.resolve(strict=True)
            if not follow_symlinks and not _is_within_root(root_resolved, resolved):
                escaped = True
                size = None
            else:
                target_stat = resolved.stat()
                is_dir = _stat.S_ISDIR(target_stat.st_mode)
                if is_dir:
                    dir_id = make_dir_id(resolved, target_stat)
                size = None if is_dir else target_stat.st_size
                mtime = target_stat.st_mtime
        except OSError:
            broken = True
            size = None
    elif _stat.S_ISDIR(mode):
        kind = "dir"
        is_dir = True
        dir_id = make_dir_id(entry, lstat_res)
        size = None
    elif _stat.S_ISREG(mode):
        kind = "file"
        is_dir = False
        size = lstat_res.st_size
    else:
        kind = "other"
        size = None

    coarse_ts = _fs_is_coarse_timestamp_dev(entry.parent, allow_probe=allow_probe) if kind == "file" else False
    mime = "" if (is_dir or broken or escaped) else guess_mime(entry)
    preview = None if (is_dir or broken or escaped or kind == "other") else preview_kind_for(entry, mime)
    return {
        "name": entry.name,
        "path": display_path_for(root_resolved, entry),
        "href": web_path_for(root_resolved, entry),
        "kind": kind,
        "is_dir": is_dir,
        "dir_id": dir_id,
        "coarse_timestamp": coarse_ts,
        "size": size,
        "size_human": "" if size is None else human_size(size),
        "mtime": mtime,
        "mtime_str": format_time(mtime),
        "mime": mime,
        "preview": preview,
        "symlink_target": symlink_target,
        "broken": broken,
        "escaped": escaped,
        "hidden": entry.name.startswith("."),
        "rev": make_entry_rev(entry, lstat_res, allow_probe=allow_probe),
        "nlink": nlink,
    }


def list_directory(
    root: Path,
    directory: Path,
    follow_symlinks: bool = False,
    *,
    allow_probe: bool = True,
) -> list[dict[str, object]]:
    """Return inspected entries for directory, sorted directories-first then name."""
    items: list[dict[str, object]] = []
    with os.scandir(directory) as scanner:
        for dirent in scanner:
            if is_active_staging_path(Path(dirent.path)):
                continue
            info = inspect_entry(
                root,
                Path(dirent.path),
                follow_symlinks=follow_symlinks,
                allow_probe=allow_probe,
            )
            if info is not None:
                items.append(info)
    items.sort(key=lambda item: (not bool(item["is_dir"]), str(item["name"]).lower()))
    return items


def search_entries(
    root: Path,
    start_dir: Path,
    query: str,
    limit: int = 200,
    max_seconds: float = 2.0,
    follow_symlinks: bool = False,
    include_hidden: bool = True,
    *,
    allow_probe: bool = True,
) -> tuple[list[dict[str, object]], bool]:
    """Recursively search for entries matching query under start_dir within cooperative time/count bounds.

    Note: Individual blocking OS syscalls (os.scandir/stat) may exceed the soft deadline.
    """
    needle = query.strip().lower()
    if not needle:
        return [], False
    root_resolved = root.resolve()
    deadline = time.monotonic() + max_seconds
    results: list[dict[str, object]] = []
    truncated = False
    visited_dirs: set[tuple[int, int]] = set()
    stack: list[Path] = [start_dir]

    while stack:
        if time.monotonic() >= deadline:
            truncated = True
            break
        current = stack.pop()
        try:
            st = current.stat()
        except OSError:
            continue
        dir_key = (st.st_dev, st.st_ino)
        if dir_key in visited_dirs:
            continue
        visited_dirs.add(dir_key)

        try:
            with os.scandir(current) as scanner:
                for dirent in scanner:
                    if time.monotonic() >= deadline:
                        truncated = True
                        break
                    if not include_hidden and dirent.name.startswith("."):
                        continue
                    child_path = Path(dirent.path)
                    if is_active_staging_path(child_path):
                        continue
                    if needle in dirent.name.lower():
                        info = inspect_entry(
                            root_resolved,
                            child_path,
                            follow_symlinks=follow_symlinks,
                            allow_probe=allow_probe,
                        )
                        if info is not None:
                            results.append(info)
                            if len(results) >= limit:
                                truncated = True
                                break
                    try:
                        is_symlink = dirent.is_symlink()
                        if is_symlink and not follow_symlinks:
                            continue
                        if dirent.is_dir(follow_symlinks=follow_symlinks):
                            if follow_symlinks:
                                stack.append(child_path)
                            elif _is_within_root(root_resolved, child_path.resolve()):
                                stack.append(child_path)
                    except OSError:
                        continue
        except OSError:
            continue
        if truncated:
            break

    results.sort(key=lambda item: (not bool(item["is_dir"]), str(item["path"]).lower()))
    return results, truncated


def compute_sha256(path: Path, chunk_size: int = 512 * 1024) -> str:
    """Compute hex SHA-256 digest of a regular file."""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            block = f.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def make_etag(
    stat_result: os.stat_result,
    content_sha256: str | None = None,
    weak: bool = False,
) -> str:
    """Build an ETag from inode, ctime_ns, mtime_ns, size, and optional content digest prefix."""
    tag = f'"{stat_result.st_ino:x}-{stat_result.st_ctime_ns:x}-{stat_result.st_mtime_ns:x}-{stat_result.st_size:x}'
    if content_sha256:
        tag += f"-{content_sha256[:16]}"
    tag += '"'
    return f"W/{tag}" if weak else tag


def parse_range_header(range_header: str, file_size: int) -> tuple[int, int] | None | str:
    """Parse an RFC 9110 single-range byte header.

    Returns:
        (start, end) inclusive byte offsets on valid range,
        None if header is missing/non-bytes/multi-range (caller serves full 200),
        "unsatisfiable" if range is syntactically valid bytes= but outside file_size (caller sends 416).
    """
    if not range_header:
        return None
    header = range_header.strip()
    if not header.lower().startswith("bytes="):
        return None
    spec = header[6:].strip()
    if "," in spec or "-" not in spec:
        return None
    start_str, end_str = spec.split("-", 1)
    start_str = start_str.strip()
    end_str = end_str.strip()

    if file_size <= 0:
        return "unsatisfiable"

    try:
        if not start_str:
            # Suffix range: bytes=-N
            suffix = int(end_str)
            if suffix <= 0:
                return "unsatisfiable"
            start = max(0, file_size - suffix)
            end = file_size - 1
            return (start, end)
        start = int(start_str)
        if start < 0 or start >= file_size:
            return "unsatisfiable"
        if not end_str:
            return (start, file_size - 1)
        end = int(end_str)
        if end < start:
            return "unsatisfiable"
        return (start, min(end, file_size - 1))
    except ValueError:
        return None


def disk_usage_info(root: Path) -> dict[str, object]:
    """Return free/total disk space statistics for the root filesystem."""
    try:
        usage = shutil.disk_usage(root)
        return {
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "free_human": human_size(usage.free),
            "total_human": human_size(usage.total),
        }
    except OSError:
        return {"total": 0, "used": 0, "free": 0, "free_human": "", "total_human": ""}


def plan_move_operations(
    root: Path,
    dest_dir: Path,
    sources_raw: list[object],
    follow_symlinks: bool = False,
    encoded: bool = False,
) -> tuple[list[tuple[Path, Path]], tuple[int, str] | None]:
    """Validate all move sources before mutating disk (atomic Pass-1 planner)."""
    root_resolved = root.resolve()
    dest_resolved = dest_dir.resolve()
    case_insensitive = _fs_dir_is_case_insensitive(dest_resolved)
    unicode_normalizing = _fs_dir_is_unicode_normalizing(dest_resolved)
    existing_keys: dict[str, str] = {}
    try:
        with os.scandir(dest_resolved) as scanner:
            for dirent in scanner:
                if is_active_staging_path(Path(dirent.path)):
                    continue
                existing_keys[_fs_alias_key(dirent.name, case_insensitive, unicode_normalizing)] = dirent.name
    except OSError:
        pass

    resolved_entries: list[Path] = []
    for raw in sources_raw:
        entry = resolve_entry_path(root, str(raw), follow_symlinks=follow_symlinks, encoded=encoded)
        if entry is None:
            return [], (403, f"path outside root: {raw}")
        if entry == root_resolved:
            return [], (400, "cannot move the browse root")
        if not entry.exists() and not entry.is_symlink():
            return [], (404, f"path does not exist: {raw}")
        if not entry.is_symlink() and entry.is_dir():
            try:
                dest_resolved.relative_to(entry.resolve())
                return [], (400, f"cannot move folder '{entry.name}' into itself")
            except ValueError:
                pass
        resolved_entries.append(entry)

    overlap_err = _fs_check_batch_overlaps(resolved_entries, "move")
    if overlap_err is not None:
        return [], overlap_err

    operations: list[tuple[Path, Path]] = []
    planned_keys: set[str] = set()
    for entry in resolved_entries:
        target = dest_dir / entry.name
        if target == entry:
            continue
        alias_key = _fs_alias_key(entry.name, case_insensitive, unicode_normalizing)
        if target.exists() or target.is_symlink() or alias_key in existing_keys:
            return [], (409, f"'{entry.name}' already exists in destination")
        if alias_key in planned_keys:
            return [], (409, f"duplicate item name '{entry.name}' in selection")
        planned_keys.add(alias_key)
        operations.append((entry, target))

    return operations, None


def plan_copy_operations(
    root: Path,
    dest_dir: Path,
    sources_raw: list[object],
    follow_symlinks: bool = False,
    encoded: bool = False,
) -> tuple[list[Path], tuple[int, str] | None]:
    """Validate all copy sources before mutating disk (atomic Pass-1 planner)."""
    root_resolved = root.resolve()
    dest_resolved = dest_dir.resolve()
    entries: list[Path] = []

    for raw in sources_raw:
        entry = resolve_entry_path(root, str(raw), follow_symlinks=follow_symlinks, encoded=encoded)
        if entry is None:
            return [], (403, f"path outside root: {raw}")
        if entry == root_resolved:
            return [], (400, "cannot copy the browse root")
        if not entry.exists() and not entry.is_symlink():
            return [], (404, f"path does not exist: {raw}")
        if not entry.is_symlink() and entry.is_dir():
            try:
                dest_resolved.relative_to(entry.resolve())
                return [], (400, f"cannot copy folder '{entry.name}' into itself")
            except ValueError:
                pass
        if not entry.is_symlink() and not entry.is_dir() and not entry.is_file():
            return [], (400, f"unsupported entry type: {entry.name}")
        entries.append(entry)

    overlap_err = _fs_check_batch_overlaps(entries, "copy")
    if overlap_err is not None:
        return [], overlap_err

    for entry in entries:
        if not entry.is_symlink() and entry.is_dir():
            try:
                _fs_scan_tree_for_copy(entry)
            except ValueError as exc:
                return [], (400, str(exc))
            except OSError as exc:
                return [], (403, str(exc))

    return entries, None

