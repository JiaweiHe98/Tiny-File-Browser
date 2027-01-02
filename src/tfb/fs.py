"""Filesystem confinement, symlink-safe path helpers, metadata, and search."""

from __future__ import annotations

import contextlib
import datetime as _dt
import errno
try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None  # type: ignore[assignment]
try:
    import grp as _grp
except ImportError:
    _grp = None  # type: ignore[assignment]
import hashlib
import mimetypes
import os
from pathlib import Path
import posixpath
try:
    import pwd as _pwd
except ImportError:
    _pwd = None  # type: ignore[assignment]
import shutil
import stat as _stat
import threading
import time
import unicodedata
from urllib.parse import quote, unquote

from .integrity import (
    _FS_ACTIVE_STAGING,
    _FS_ACTIVE_STAGING_INODES,
    _FS_ACTIVE_UPLOAD_DIRS,
    _FS_AT_FDCWD,
    _FS_COARSE_TS_CACHE,
    _FS_COARSE_TS_GUARD,
    _FS_COARSE_TS_PROBE_NS,
    _FS_DARWIN_AT_FDCWD,
    _FS_DARWIN_ENOATTR,
    _FS_DARWIN_EXCLUDED_XATTRS,
    _FS_DARWIN_EXCLUDED_XATTR_PREFIXES,
    _FS_DARWIN_LIBC_CACHE,
    _FS_DARWIN_RENAME_EXCL,
    _FS_DARWIN_XATTR_NOFOLLOW,
    _FS_RENAME_NOREPLACE,
    _FS_STAGING_LOCK,
    _FS_STAGING_PATH_INODES,
    _FS_VOL_CAPS_CACHE,
    _FS_VOL_CAPS_GUARD,
    _FS_XATTR_UNSUPPORTED_ERRNOS,
    _INT_APPLEDOUBLE_MAGIC,
    _INT_ORPHAN_STAGING_INODES,
    _int_quarantine_staging_inode,
    BatchInodeTracker,
    CopyCoherenceError,
    CrossDevicePartialMoveError,
    HardLinkCrossVolumeUnsupportedError,
    NoClobberUnsupportedError,
    SecondaryDataUnsupportedError,
    StagingScope,
    VolumeCapabilities,
    _fs_darwin_getxattr,
    _fs_darwin_libc,
    _fs_darwin_xattr_buf,
    _fs_is_coarse_timestamp_dev,
    _fs_read_rsrc_fork,
    _fs_read_single_xattr,
    _fs_should_preserve_xattr,
    _fs_staging_key,
    _fs_stat_sig,
    _int_try_rename_noreplace,
    close_fd_quiet,
    compute_open_file_sha256,
    get_volume_capabilities,
    has_active_staging_in_dir,
    has_active_upload_in_dir,
    is_active_staging_path,
    is_darwin_appledouble_sidecar,
    make_staging_path,
    open_dir_fd,
    plan_tree_hard_links,
    read_secondary_data,
    register_staging_inode,
    register_staging_path,
    release_active_upload_ancestors,
    rmtree_staging_by_dir_fd,
    should_double_pass_verify,
    track_active_upload_ancestors,
    unlink_staging_by_dir_fd,
    unregister_staging_path,
    uses_appledouble_xattrs,
    verify_open_file_sha256,
    verify_open_range_sha256,
    verify_published_dest_intact,
    write_and_verify_secondary_data,
)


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
_FS_NO_LINK_ERRNOS = frozenset(
    e for e in (
        getattr(errno, "EPERM", None),
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "ENOTSUP", None),
        getattr(errno, "EXDEV", None),
        getattr(errno, "EMLINK", None),
    ) if e is not None
)

_FS_DIR_LOCKS_GUARD = threading.Lock()
_FS_DIR_LOCKS: dict[str, threading.RLock] = {}
_FS_OP_CONTEXT_TLS = threading.local()

IMAGE_MIME_PREFIXES = ("image/",)
MEDIA_MIME_PREFIXES = ("video/", "audio/")


@contextlib.contextmanager
def _fs_active_staging_scope(scope: StagingScope):
    """Bind an active StagingScope on the current thread so publish_file_no_clobber delegates cleanup to it."""
    stack: list[StagingScope] = getattr(_FS_OP_CONTEXT_TLS, "scopes", None)
    if stack is None:
        stack = []
        _FS_OP_CONTEXT_TLS.scopes = stack
    stack.append(scope)
    try:
        yield scope
    finally:
        stack.pop()


def _fs_scope_owns_path(path: Path) -> bool:
    stack: list[StagingScope] | None = getattr(_FS_OP_CONTEXT_TLS, "scopes", None)
    if not stack:
        return False
    target_key = _fs_staging_key(path)
    return any(_fs_staging_key(s.path) == target_key for s in stack)


@contextlib.contextmanager
def _fs_move_context(
    root: Path | None,
    chunk_size: int = 512 * 1024,
    *,
    ignore_secondary_data: bool = False,
    break_hard_links: bool = False,
):
    """Bind root, chunk_size, and opt-in cross-storage escape hatches without breaking 2-arg mocks."""
    stack: list[tuple[Path | None, int, bool, bool]] = getattr(_FS_OP_CONTEXT_TLS, "move_ctx", None)
    if stack is None:
        stack = []
        _FS_OP_CONTEXT_TLS.move_ctx = stack
    stack.append((root, chunk_size, bool(ignore_secondary_data), bool(break_hard_links)))
    try:
        yield
    finally:
        stack.pop()


def _fs_current_move_context() -> tuple[Path | None, int]:
    stack: list[tuple[Path | None, int, bool, bool]] | None = getattr(_FS_OP_CONTEXT_TLS, "move_ctx", None)
    if stack:
        r, cs, _ig, _bh = stack[-1]
        return r, cs
    return None, 512 * 1024


def _fs_ctx_ignore_secondary_data() -> bool:
    stack: list[tuple[Path | None, int, bool, bool]] | None = getattr(_FS_OP_CONTEXT_TLS, "move_ctx", None)
    return bool(stack and stack[-1][2])


def _fs_ctx_break_hard_links() -> bool:
    stack: list[tuple[Path | None, int, bool, bool]] | None = getattr(_FS_OP_CONTEXT_TLS, "move_ctx", None)
    return bool(stack and stack[-1][3])


def _fs_write_secondary_data(dst: Path, secondary: dict[str, bytes], source_path: Path | None = None) -> None:
    try:
        write_and_verify_secondary_data(dst, secondary, source_path)
    except SecondaryDataUnsupportedError:
        if not _fs_ctx_ignore_secondary_data():
            raise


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
    """Attempt atomic rename-without-replace; raise EEXIST/EXDEV directly, False only if unsupported."""
    return _int_try_rename_noreplace(src, dest)


def _fs_publish_file_once_no_clobber(tmp_path: Path, target: Path) -> None:
    """Publish tmp_path to target via atomic no-clobber primitives, with dir-locked fallback on FUSE/SMB/NFS."""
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
        with get_dir_lock(target.parent):
            if target.exists() or target.is_symlink():
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
            os.replace(tmp_path, target)


def publish_file_no_clobber(
    tmp_path: Path,
    destination: Path,
    conflict: str = "rename",
    *,
    manage_staging: bool = True,
    parent_fd: int = -1,
    staged_name: str = "",
) -> Path | None:
    """Atomically publish staging file without clobbering existing targets for skip/rename policies."""
    stem, suffix = destination.stem, destination.suffix
    do_manage = manage_staging and not _fs_scope_owns_path(tmp_path)
    tmp_ino: tuple[int, int] | None = None
    if do_manage:
        try:
            st = tmp_path.lstat()
            tmp_ino = (st.st_dev, st.st_ino)
        except OSError:
            pass
    sname = staged_name or tmp_path.name
    published = False
    cleaned = False

    def _cleanup_managed() -> bool:
        if not do_manage:
            return False
        ok = unlink_staging_by_dir_fd(
            parent_fd,
            sname if parent_fd >= 0 else "",
            tmp_ino,
            None if parent_fd >= 0 else tmp_path,
        )
        if not ok and tmp_ino is not None:
            _int_quarantine_staging_inode(tmp_path, tmp_ino)
        return ok

    try:
        with get_dir_lock(destination.parent):
            if conflict == "skip":
                try:
                    _fs_publish_file_once_no_clobber(tmp_path, destination)
                    published = True
                    return destination
                except FileExistsError:
                    cleaned = _cleanup_managed()
                    return None
                except BaseException:
                    cleaned = _cleanup_managed()
                    raise
            for index in range(0, 10000):
                candidate = destination if index == 0 else destination.with_name(f"{stem} ({index}){suffix}")
                try:
                    _fs_publish_file_once_no_clobber(tmp_path, candidate)
                    published = True
                    return candidate
                except FileExistsError:
                    continue
                except BaseException:
                    cleaned = _cleanup_managed()
                    raise
            cleaned = _cleanup_managed()
            raise OSError(f"cannot choose a unique name for {destination.name}")
    finally:
        if do_manage and (published or cleaned):
            unregister_staging_path(tmp_path, tmp_ino)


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
    parent_fd: int = -1,
    staged_name: str = "",
    manage_staging: bool = True,
) -> tuple[os.stat_result, str, dict[str, bytes], tuple[int, int] | None]:
    """Copy a regular file verifying fstat/size/two-pass-digest/secondary-stream stability."""
    sname = staged_name or dst.name
    use_dir_fd = parent_fd >= 0 and bool(sname) and os.open in os.supports_dir_fd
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
                out_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                if use_dir_fd:
                    out_fd = os.open(sname, out_flags | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=parent_fd)
                else:
                    out_fd = os.open(str(dst), out_flags, 0o600)
                dst_created = True
                st_init = os.fstat(out_fd)
                dst_ino = register_staging_inode(dst, st_init) if register_staging else (st_init.st_dev, st_init.st_ino)
                reader = _FsHashingReader(inp)
                with os.fdopen(out_fd, "wb") as out:
                    out_fd = -1
                    try:
                        shutil.copyfileobj(reader, out, length=chunk_size)
                        out.flush()
                        st_out = os.fstat(out.fileno())
                        dst_ino = register_staging_inode(dst, st_out) if register_staging else (st_out.st_dev, st_out.st_ino)
                        st_after = os.fstat(inp.fileno())
                        stable = reader.bytes_read == st_before.st_size and _fs_stat_sig(st_after) == _fs_stat_sig(st_before)
                        src_sha = reader.hexdigest()
                        if stable and should_double_pass_verify(st_before, src.parent, allow_probe=False):
                            sha2, st_re, ok2 = compute_open_file_sha256(inp, chunk_size=chunk_size)
                            stable = ok2 and sha2 == src_sha and _fs_stat_sig(st_re) == _fs_stat_sig(st_before)
                        if stable and read_secondary_data(src) != sec_before:
                            stable = False
                        if stable:
                            _fs_write_secondary_data(dst, sec_before, src)
                            try:
                                os.utime(dst, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))
                            except OSError:
                                pass
                            if os.name == "posix":
                                os.fchmod(out.fileno(), st_before.st_mode & 0o777)
                            os.fsync(out.fileno())
                    finally:
                        try:
                            out.flush()
                        except OSError:
                            pass
                        try:
                            st_out = os.fstat(out.fileno())
                            dst_ino = register_staging_inode(dst, st_out) if register_staging else (st_out.st_dev, st_out.st_ino)
                        except OSError:
                            pass
            if not stable:
                will_retry = attempt < max_retries and expected_st is None
                if will_retry:
                    cleaned = unlink_staging_by_dir_fd(
                        parent_fd,
                        sname if parent_fd >= 0 else "",
                        dst_ino,
                        None if parent_fd >= 0 else dst,
                    )
                    dst_created = False
                    if register_staging and manage_staging and dst_ino is not None:
                        if cleaned:
                            unregister_staging_path(dst, dst_ino)
                        else:
                            _int_quarantine_staging_inode(dst, dst_ino)
                    if cleaned:
                        continue
                raise CopyCoherenceError(src)
            return st_before, src_sha, sec_before, dst_ino
        except BaseException:
            close_fd_quiet(src_fd)
            close_fd_quiet(out_fd)
            if dst_created and manage_staging:
                cleaned = unlink_staging_by_dir_fd(
                    parent_fd,
                    sname if parent_fd >= 0 else "",
                    dst_ino,
                    None if parent_fd >= 0 else dst,
                )
                if register_staging and dst_ino is not None:
                    if cleaned:
                        unregister_staging_path(dst, dst_ino)
                    else:
                        _int_quarantine_staging_inode(dst, dst_ino)
            raise
    raise CopyCoherenceError(src)


def _fs_verify_source_file_unchanged(
    src: Path,
    expected_st: os.stat_result,
    expected_sha: str,
    expected_sec: dict[str, bytes],
    chunk_size: int = 512 * 1024,
    *,
    tracker: BatchInodeTracker | None = None,
) -> bool:
    """Confirm src matches expected stat (or tracked self-mutation), two-pass SHA-256, and secondary streams."""

    def _matches(st: os.stat_result) -> bool:
        if tracker is not None:
            return tracker.matches_tracked_stat(expected_st, st)
        return _fs_stat_sig(st) == _fs_stat_sig(expected_st)

    fd = -1
    try:
        cur_lstat = src.lstat()
        if not _stat.S_ISREG(cur_lstat.st_mode) or not _matches(cur_lstat):
            return False
        fd = os.open(str(src), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            fd = -1
            with advisory_lock_fd(f.fileno()):
                st_open = os.fstat(f.fileno())
                if not _stat.S_ISREG(st_open.st_mode) or not _matches(st_open):
                    return False
                sha_now, st_after, stable = verify_open_file_sha256(f, chunk_size=chunk_size)
                if not stable or sha_now != expected_sha or not _matches(st_after):
                    return False
                if read_secondary_data(src) != expected_sec:
                    return False
                final_lstat = src.lstat()
                return _stat.S_ISREG(final_lstat.st_mode) and _matches(final_lstat)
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


class _FsDirPostorder(list):
    """Post-order list of source directories carrying directory secondary data, dest stats, and reconciled sidecars."""

    def __init__(self) -> None:
        super().__init__()
        self.dir_meta: dict[Path, tuple[os.stat_result, dict[str, bytes]]] = {}
        self.dest_stats: dict[str, os.stat_result] = {}
        self.reconciled_sidecars: list[tuple[Path, os.stat_result]] = []


def _fs_copy_tree_contents(
    src_dir: Path,
    dst_dir: Path,
    *,
    chunk_size: int = 512 * 1024,
    manifest: list[tuple[Path, str, os.stat_result, str, dict[str, bytes]]] | None = None,
    dir_postorder: list[Path] | None = None,
    preserve_hard_links: bool = False,
    copied_inodes: dict[tuple[int, int], tuple[Path, os.stat_result, str, dict[str, bytes]]] | None = None,
    rel_prefix: str = "",
) -> None:
    """Recursively copy files, symlinks, and dirs with uniform dir xattrs, AppleDouble reconciliation, and hard links."""
    with os.scandir(src_dir) as scanner:
        dirents = [d for d in scanner if not is_active_staging_path(Path(d.path))]
    sibling_names = {d.name for d in dirents if not d.is_symlink()}
    src_uses_ad = uses_appledouble_xattrs(src_dir)
    dirents.sort(key=lambda d: (d.name.startswith("._"), d.name.lower(), d.name))
    has_rich_postorder = isinstance(dir_postorder, _FsDirPostorder)

    for dirent in dirents:
        src_child = Path(dirent.path)
        dst_child = dst_dir / dirent.name
        rel_p = f"{rel_prefix}/{dirent.name}" if rel_prefix else dirent.name
        if dirent.is_symlink():
            st_lnk = dirent.stat(follow_symlinks=False)
            link_target = os.readlink(src_child)
            os.symlink(link_target, dst_child)
            if manifest is not None:
                manifest.append((src_child, "symlink", st_lnk, link_target, {}))
            if has_rich_postorder:
                dir_postorder.dest_stats[rel_p] = dst_child.lstat()
            continue
        st = dirent.stat(follow_symlinks=False)
        if _stat.S_ISDIR(st.st_mode):
            dir_sec = read_secondary_data(src_child)
            dst_child.mkdir(mode=((st.st_mode & 0o777) | 0o700), exist_ok=False)
            _fs_copy_tree_contents(
                src_child,
                dst_child,
                chunk_size=chunk_size,
                manifest=manifest,
                dir_postorder=dir_postorder,
                preserve_hard_links=preserve_hard_links,
                copied_inodes=copied_inodes,
                rel_prefix=rel_p,
            )
            if read_secondary_data(src_child) != dir_sec:
                raise CopyCoherenceError(src_child, f"'{src_child.name}' attributes changed during copy; output discarded")
            _fs_write_secondary_data(dst_child, dir_sec, src_child)
            try:
                os.utime(dst_child, ns=(st.st_atime_ns, st.st_mtime_ns))
            except OSError:
                pass
            if os.name == "posix":
                os.chmod(dst_child, st.st_mode & 0o777)
            if has_rich_postorder:
                dir_postorder.dir_meta[src_child] = (st, dir_sec)
                dir_postorder.dest_stats[rel_p] = dst_child.lstat()
            if dir_postorder is not None:
                dir_postorder.append(src_child)
        elif _stat.S_ISREG(st.st_mode):
            if dirent.name.startswith("._") and is_darwin_appledouble_sidecar(src_child, src_dir, sibling_names, src_uses_ad):
                if has_rich_postorder:
                    dir_postorder.reconciled_sidecars.append((src_child, st))
                continue
            ino_key = (st.st_dev, st.st_ino)
            if preserve_hard_links and st.st_nlink > 1 and copied_inodes is not None and ino_key in copied_inodes:
                first_dst, first_st, first_sha, first_sec = copied_inodes[ino_key]
                if not _fs_verify_source_file_unchanged(src_child, first_st, first_sha, first_sec, chunk_size):
                    raise CopyCoherenceError(src_child)
                os.link(first_dst, dst_child)
                if manifest is not None:
                    manifest.append((src_child, "file", first_st, first_sha, first_sec))
                if has_rich_postorder:
                    dir_postorder.dest_stats[rel_p] = dst_child.lstat()
                continue
            st_copied, sha_copied, sec_copied, _ = copy_file_verified(
                src_child,
                dst_child,
                chunk_size=chunk_size,
                max_retries=1,
                register_staging=False,
            )
            if manifest is not None:
                manifest.append((src_child, "file", st_copied, sha_copied, sec_copied))
            if has_rich_postorder:
                dir_postorder.dest_stats[rel_p] = dst_child.lstat()
            if preserve_hard_links and st_copied.st_nlink > 1 and copied_inodes is not None:
                copied_inodes[(st_copied.st_dev, st_copied.st_ino)] = (dst_child, st_copied, sha_copied, sec_copied)
        else:
            raise ValueError(f"unsupported special file in folder: {dirent.name}")


def _fs_copy_tree_staged_with_manifest(
    src_dir: Path,
    dest_parent: Path,
    base_name: str,
    *,
    allow_rename: bool = True,
    strict_no_clobber: bool = True,
    chunk_size: int = 512 * 1024,
    root: Path | None = None,
    preserve_hard_links: bool = False,
) -> tuple[Path, list[tuple[Path, str, os.stat_result, str, dict[str, bytes]]], list[Path]]:
    """Copy a directory tree into StagingScope and publish no-clobber, returning an exact 3-tuple."""
    _ = strict_no_clobber
    _fs_scan_tree_for_copy(src_dir)
    src_st = src_dir.lstat()
    root_sec = read_secondary_data(src_dir)
    base = dest_parent / base_name
    stem, suffix = base.stem, base.suffix
    manifest: list[tuple[Path, str, os.stat_result, str, dict[str, bytes]]] = []
    dir_postorder = _FsDirPostorder()
    copied_inodes: dict[tuple[int, int], tuple[Path, os.stat_result, str, dict[str, bytes]]] | None = (
        {} if preserve_hard_links else None
    )
    with StagingScope(
        dest_parent,
        root=root,
        prefix=".tfb-tmp-dir-",
        is_dir=True,
        kind="operation",
        mode=((src_st.st_mode & 0o777) | 0o700),
    ) as scope:
        try:
            _fs_copy_tree_contents(
                src_dir,
                scope.path,
                chunk_size=chunk_size,
                manifest=manifest,
                dir_postorder=dir_postorder,
                preserve_hard_links=preserve_hard_links,
                copied_inodes=copied_inodes,
                rel_prefix="",
            )
            if read_secondary_data(src_dir) != root_sec:
                raise CopyCoherenceError(src_dir, f"'{src_dir.name}' attributes changed during copy; output discarded")
            _fs_write_secondary_data(scope.path, root_sec, src_dir)
            try:
                os.utime(scope.path, ns=(src_st.st_atime_ns, src_st.st_mtime_ns))
            except OSError:
                pass
            if os.name == "posix":
                os.chmod(scope.path, src_st.st_mode & 0o777)
            dir_postorder.dir_meta[src_dir] = (src_st, root_sec)
            dir_postorder.dest_stats[""] = scope.path.lstat()
            dir_postorder.append(src_dir)
            with get_dir_lock(dest_parent):
                if not scope.verify_parent_unchanged():
                    raise OSError(errno.ESTALE, "destination folder changed on disk")
                if allow_rename:
                    for idx in range(0, 10000):
                        cand = base if idx == 0 else base.with_name(f"{stem} ({idx}){suffix}")
                        try:
                            if _fs_try_rename_noreplace(scope.path, cand):
                                scope.commit_published()
                                return cand, manifest, dir_postorder
                        except FileExistsError:
                            continue
                        if cand.exists() or cand.is_symlink():
                            continue
                        os.rename(scope.path, cand)
                        scope.commit_published()
                        return cand, manifest, dir_postorder
                    raise OSError(f"cannot choose a unique name for {base_name}")
                if _fs_try_rename_noreplace(scope.path, base):
                    scope.commit_published()
                    return base, manifest, dir_postorder
                if base.exists() or base.is_symlink():
                    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(base))
                os.rename(scope.path, base)
                scope.commit_published()
                return base, manifest, dir_postorder
        except OSError as exc:
            if not scope.verify_parent_unchanged() and (
                isinstance(exc, SecondaryDataUnsupportedError)
                or exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ESTALE)
            ):
                raise OSError(errno.ESTALE, "destination folder changed on disk") from exc
            raise


def copy_tree_staged(
    src_dir: Path,
    dest_parent: Path,
    base_name: str,
    *,
    allow_rename: bool = True,
    strict_no_clobber: bool = True,
    chunk_size: int = 512 * 1024,
    root: Path | None = None,
) -> Path:
    """Copy a directory tree into an owned sibling staging directory and publish via no-clobber rename."""
    published, _manifest, _dirs = _fs_copy_tree_staged_with_manifest(
        src_dir,
        dest_parent,
        base_name,
        allow_rename=allow_rename,
        strict_no_clobber=strict_no_clobber,
        chunk_size=chunk_size,
        root=root,
    )
    return published


def _fs_cleanup_reconciled_sidecar(sidecar_path: Path, expected_st: os.stat_result) -> None:
    """Remove a reconciled Darwin AppleDouble companion only if identity and magic still match."""
    fd = -1
    try:
        cur = sidecar_path.lstat()
        if not _stat.S_ISREG(cur.st_mode) or (cur.st_dev, cur.st_ino) != (expected_st.st_dev, expected_st.st_ino):
            return
        fd = os.open(str(sidecar_path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        fst = os.fstat(fd)
        if not _stat.S_ISREG(fst.st_mode) or (fst.st_dev, fst.st_ino) != (expected_st.st_dev, expected_st.st_ino):
            return
        head = os.read(fd, len(_INT_APPLEDOUBLE_MAGIC))
        close_fd_quiet(fd)
        fd = -1
        if head != _INT_APPLEDOUBLE_MAGIC:
            return
        sidecar_path.unlink(missing_ok=True)
    except OSError:
        pass
    finally:
        close_fd_quiet(fd)


def _fs_move_file_exdev_verified(
    src: Path,
    dest: Path,
    chunk_size: int = 512 * 1024,
    *,
    root: Path | None = None,
) -> None:
    with StagingScope(
        dest.parent,
        root=root,
        prefix=".tfb-tmp-",
        is_dir=False,
        kind="operation",
        mode=0o600,
        defer_create=True,
    ) as scope:
        try:
            src_st, src_sha, src_sec, _tmp_ino = copy_file_verified(
                src,
                scope.path,
                chunk_size=chunk_size,
                max_retries=0,
                register_staging=True,
                parent_fd=scope.parent_fd,
                staged_name=scope.name,
                manage_staging=False,
            )
            staged_st = scope.path.lstat()
            scope.bind_inode(staged_st)
            if scope.parent_fd >= 0:
                try:
                    os.fsync(scope.parent_fd)
                except OSError:
                    pass
            with get_dir_lock(dest.parent):
                if not scope.verify_parent_unchanged():
                    raise OSError(errno.ESTALE, "destination folder changed on disk")
                _fs_publish_file_once_no_clobber(scope.path, dest)
                scope.commit_published()
        except OSError as exc:
            if not scope.verify_parent_unchanged() and (
                isinstance(exc, SecondaryDataUnsupportedError)
                or exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ESTALE)
            ):
                raise OSError(errno.ESTALE, "destination folder changed on disk") from exc
            raise

    if not _fs_verify_source_file_unchanged(src, src_st, src_sha, src_sec, chunk_size):
        raise CrossDevicePartialMoveError(
            src,
            dest,
            "source file changed during cross-device move; destination published and modified source retained; compare source and destination before retrying",
            retained_sources=[str(src)],
        )
    exp_pub_sec = {} if _fs_ctx_ignore_secondary_data() else src_sec
    if not verify_published_dest_intact(dest, staged_st, src_sha, exp_pub_sec, is_dir=False, chunk_size=chunk_size):
        raise CrossDevicePartialMoveError(
            src,
            dest,
            "published destination changed or could not be verified before source retirement; source retained; compare source and destination before retrying",
            retained_sources=[str(src)],
        )
    try:
        src.unlink()
    except OSError as exc:
        raise CrossDevicePartialMoveError(src, dest, exc, retained_sources=[str(src)]) from exc


def _fs_move_dir_exdev_verified(
    src: Path,
    dest: Path,
    chunk_size: int = 512 * 1024,
    *,
    root: Path | None = None,
) -> None:
    hl_groups = plan_tree_hard_links(src, exclude_fn=is_active_staging_path)
    dest_supports_hl = bool(get_volume_capabilities(dest.parent)["supports_hardlink"])
    if hl_groups and not dest_supports_hl and not _fs_ctx_break_hard_links():
        rel_groups = [
            [p.relative_to(src).as_posix() for p in group]
            for group in hl_groups.values()
        ]
        raise HardLinkCrossVolumeUnsupportedError(src, rel_groups)

    published_dest, manifest, dir_postorder = _fs_copy_tree_staged_with_manifest(
        src,
        dest.parent,
        dest.name,
        allow_rename=False,
        strict_no_clobber=True,
        chunk_size=chunk_size,
        root=root,
        preserve_hard_links=bool(hl_groups) and dest_supports_hl,
    )
    dir_meta: dict[Path, tuple[os.stat_result, dict[str, bytes]]] = getattr(dir_postorder, "dir_meta", {})
    dest_stats: dict[str, os.stat_result] = getattr(dir_postorder, "dest_stats", {})
    reconciled_sidecars: list[tuple[Path, os.stat_result]] = getattr(dir_postorder, "reconciled_sidecars", [])
    sidecars_by_base: dict[Path, list[tuple[Path, os.stat_result]]] = {}
    for sc_path, sc_st in reconciled_sidecars:
        base_p = sc_path.parent / sc_path.name[2:]
        sidecars_by_base.setdefault(base_p, []).append((sc_path, sc_st))

    file_snapshots = [(p, st) for p, k, st, _, _ in manifest if k == "file"]
    tracker = BatchInodeTracker(file_snapshots)
    remaining_by_ino: dict[tuple[int, int], list[Path]] = {}
    for p, st in file_snapshots:
        remaining_by_ino.setdefault((st.st_dev, st.st_ino), []).append(p)
    tainted_inodes: set[tuple[int, int]] = set()

    retained: list[str] = []
    retained_set: set[Path] = set()
    first_err: OSError | None = None
    for leaf_path, kind, st_copied, sha_or_target, sec_copied in manifest:
        rel_p = leaf_path.relative_to(src).as_posix()
        pub_leaf = published_dest / rel_p
        if kind == "symlink":
            try:
                cur_st = leaf_path.lstat()
                if (
                    not _stat.S_ISLNK(cur_st.st_mode)
                    or (cur_st.st_dev, cur_st.st_ino) != (st_copied.st_dev, st_copied.st_ino)
                    or os.readlink(leaf_path) != sha_or_target
                ):
                    retained.append(str(leaf_path))
                    retained_set.add(leaf_path)
                    continue
                pub_st = pub_leaf.lstat()
                exp_pub_st = dest_stats.get(rel_p)
                if (
                    not _stat.S_ISLNK(pub_st.st_mode)
                    or os.readlink(pub_leaf) != sha_or_target
                    or (exp_pub_st is not None and (pub_st.st_dev, pub_st.st_ino) != (exp_pub_st.st_dev, exp_pub_st.st_ino))
                ):
                    retained.append(str(leaf_path))
                    retained_set.add(leaf_path)
                    continue
                leaf_path.unlink()
            except OSError as exc:
                first_err = first_err or exc
                retained.append(str(leaf_path))
                retained_set.add(leaf_path)
        else:
            ino_key = (st_copied.st_dev, st_copied.st_ino)
            sib_list = remaining_by_ino.get(ino_key)
            if sib_list and leaf_path in sib_list:
                sib_list.remove(leaf_path)
            if ino_key in tainted_inodes:
                retained.append(str(leaf_path))
                retained_set.add(leaf_path)
                continue
            src_ok = _fs_verify_source_file_unchanged(
                leaf_path,
                st_copied,
                sha_or_target,
                sec_copied,
                chunk_size,
                tracker=tracker,
            )
            exp_pub_st = dest_stats.get(rel_p)
            if exp_pub_st is not None:
                dest_ok = verify_published_dest_intact(
                    pub_leaf,
                    exp_pub_st,
                    sha_or_target,
                    {} if _fs_ctx_ignore_secondary_data() else sec_copied,
                    is_dir=False,
                    chunk_size=chunk_size,
                )
            else:
                dest_ok = pub_leaf.exists() and not pub_leaf.is_symlink()
            if not src_ok or not dest_ok:
                retained.append(str(leaf_path))
                retained_set.add(leaf_path)
                continue
            try:
                leaf_path.unlink()
            except OSError as exc:
                first_err = first_err or exc
                retained.append(str(leaf_path))
                retained_set.add(leaf_path)
                continue
            if sib_list:
                recorded = False
                for next_sib in sib_list:
                    if tracker.record_self_mutation(ino_key, next_sib, -1):
                        recorded = True
                        break
                if not recorded:
                    tainted_inodes.add(ino_key)
            for sc_path, sc_st in sidecars_by_base.pop(leaf_path, ()):
                if not leaf_path.exists() and not leaf_path.is_symlink():
                    _fs_cleanup_reconciled_sidecar(sc_path, sc_st)

    for d in dir_postorder:
        rel_d = "" if d == src else d.relative_to(src).as_posix()
        pub_d = published_dest if not rel_d else published_dest / rel_d
        meta = dir_meta.get(d)
        exp_dest_dir_st = dest_stats.get(rel_d)
        if meta is not None and exp_dest_dir_st is not None:
            _src_dir_st, expected_dir_sec = meta
            try:
                src_dir_ok = read_secondary_data(d) == expected_dir_sec
            except OSError:
                src_dir_ok = False
            dest_dir_ok = verify_published_dest_intact(
                pub_d,
                exp_dest_dir_st,
                None,
                {} if _fs_ctx_ignore_secondary_data() else expected_dir_sec,
                is_dir=True,
                chunk_size=chunk_size,
            )
            if not src_dir_ok or not dest_dir_ok:
                retained.append(str(d))
                retained_set.add(d)
                continue
        try:
            os.rmdir(d)
        except OSError as exc:
            first_err = first_err or exc
            retained_set.add(d)
            try:
                with os.scandir(d) as scanner:
                    entries = [e.path for e in scanner]
                if entries:
                    retained.extend(entries)
                else:
                    retained.append(str(d))
            except OSError:
                retained.append(str(d))
            continue
        for sc_path, sc_st in sidecars_by_base.pop(d, ()):
            if not d.exists() and not d.is_symlink():
                _fs_cleanup_reconciled_sidecar(sc_path, sc_st)

    if retained or src.exists() or first_err is not None:
        dedup_retained = list(dict.fromkeys(retained))
        cause: OSError | str = (
            first_err
            or "source or published destination changed during cross-device move; destination published and unaccounted source entries retained"
        )
        raise CrossDevicePartialMoveError(src, published_dest, cause, retained_sources=dedup_retained)


def move_entry_exdev_verified(
    src: Path,
    dest: Path,
    *,
    chunk_size: int = 512 * 1024,
    root: Path | None = None,
) -> None:
    """Safely move src across filesystems: verify copy + xattrs + published dest and remove source leaves + rmdir only."""
    lstat_res = src.lstat()
    if _stat.S_ISLNK(lstat_res.st_mode):
        link_target = os.readlink(src)
        with get_dir_lock(dest.parent):
            if dest.exists() or dest.is_symlink():
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dest))
            os.symlink(link_target, dest)
            dest_st = dest.lstat()
        try:
            cur_st = src.lstat()
            pub_st = dest.lstat()
            if (
                not _stat.S_ISLNK(cur_st.st_mode)
                or (cur_st.st_dev, cur_st.st_ino) != (lstat_res.st_dev, lstat_res.st_ino)
                or os.readlink(src) != link_target
                or not _stat.S_ISLNK(pub_st.st_mode)
                or (pub_st.st_dev, pub_st.st_ino) != (dest_st.st_dev, dest_st.st_ino)
                or os.readlink(dest) != link_target
            ):
                raise CrossDevicePartialMoveError(
                    src,
                    dest,
                    "source or published destination symlink changed during cross-device move; retained source",
                    retained_sources=[str(src)],
                )
            src.unlink()
        except CrossDevicePartialMoveError:
            raise
        except OSError as exc:
            raise CrossDevicePartialMoveError(src, dest, exc, retained_sources=[str(src)]) from exc
        return
    if _stat.S_ISDIR(lstat_res.st_mode):
        _fs_move_dir_exdev_verified(src, dest, chunk_size=chunk_size, root=root)
        return
    if _stat.S_ISREG(lstat_res.st_mode):
        _fs_move_file_exdev_verified(src, dest, chunk_size=chunk_size, root=root)
        return
    raise ValueError(f"unsupported entry type: {src.name}")


def _fs_move_exdev_no_clobber(
    src: Path,
    dest: Path,
    *,
    root: Path | None = None,
    chunk_size: int | None = None,
) -> None:
    """Execute verified rmdir-only cross-device move without blind rmtree."""
    ctx_root, ctx_chunk = _fs_current_move_context()
    eff_root = root if root is not None else ctx_root
    eff_chunk = chunk_size if chunk_size is not None else ctx_chunk
    move_entry_exdev_verified(src, dest, chunk_size=eff_chunk, root=eff_root)


def rename_dir_no_clobber(src: Path, dest: Path) -> None:
    """Rename directory src to dest without clobbering, with dir-locked fallback on FUSE/SMB/NFS."""
    with get_dir_lock(dest.parent):
        if _fs_try_rename_noreplace(src, dest):
            return
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dest))
        os.rename(src, dest)


def move_entry_no_clobber(
    src: Path,
    dest: Path,
    *,
    root: Path | None = None,
    chunk_size: int = 512 * 1024,
) -> None:
    """Move src to dest without overwriting an existing destination entry."""

    def _run_exdev() -> None:
        if root is None and chunk_size == 512 * 1024:
            _fs_move_exdev_no_clobber(src, dest)
        else:
            _fs_move_exdev_no_clobber(src, dest, root=root, chunk_size=chunk_size)

    with get_dir_lock(dest.parent):
        try:
            if _fs_try_rename_noreplace(src, dest):
                return
        except OSError as exc:
            if exc.errno == errno.EXDEV:
                _run_exdev()
                return
            raise
        if not src.is_symlink() and src.is_file():
            try:
                os.link(src, dest)
                os.unlink(src)
                return
            except FileExistsError:
                raise
            except OSError as exc:
                if exc.errno == errno.EXDEV:
                    _run_exdev()
                    return
                if exc.errno not in _FS_NO_LINK_ERRNOS:
                    raise
                if dest.exists() or dest.is_symlink():
                    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dest))
                try:
                    os.replace(src, dest)
                except OSError as rep_exc:
                    if rep_exc.errno == errno.EXDEV:
                        _run_exdev()
                        return
                    raise
                return
        try:
            is_cross_dev = src.lstat().st_dev != dest.parent.stat().st_dev
        except OSError:
            is_cross_dev = False
        if is_cross_dev:
            _run_exdev()
            return
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dest))
        try:
            os.rename(src, dest)
        except OSError as ren_exc:
            if ren_exc.errno == errno.EXDEV:
                _run_exdev()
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
    is_regular = False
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
                is_regular = _stat.S_ISREG(target_stat.st_mode)
                if is_dir:
                    dir_id = make_dir_id(resolved, target_stat)
                size = target_stat.st_size if is_regular else None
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
        is_regular = True
        size = lstat_res.st_size
    else:
        kind = "other"
        size = None

    coarse_ts = _fs_is_coarse_timestamp_dev(entry.parent, allow_probe=allow_probe) if kind == "file" else False
    mime = "" if (is_dir or broken or escaped or not is_regular) else guess_mime(entry)
    preview = None if (is_dir or broken or escaped or not is_regular) else preview_kind_for(entry, mime)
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
    return_reason: bool = False,
) -> tuple[list[dict[str, object]], bool] | tuple[list[dict[str, object]], bool, str | None]:
    """Recursively search for entries matching query under start_dir within cooperative time/count bounds.

    Note: Individual blocking OS syscalls (os.scandir/stat) may exceed the soft deadline.
    """
    needle = query.strip().lower()
    if not needle:
        return ([], False, None) if return_reason else ([], False)
    root_resolved = root.resolve()
    deadline = time.monotonic() + max_seconds
    results: list[dict[str, object]] = []
    truncated = False
    truncation_reason: str | None = None
    visited_dirs: set[tuple[int, int]] = set()
    stack: list[Path] = [start_dir]

    while stack:
        if time.monotonic() >= deadline:
            truncated = True
            truncation_reason = "timeout"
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
                        truncation_reason = "timeout"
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
                                truncation_reason = "limit"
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
    if return_reason:
        return results, truncated, truncation_reason
    return results, truncated


def stat_entry_details(
    root: Path,
    entry: Path,
    *,
    follow_symlinks: bool = False,
) -> dict[str, object] | None:
    """Return detailed lstat metadata for Get Info without exposing outside-root symlink targets."""
    try:
        lstat_res = entry.lstat()
    except OSError:
        return None

    root_resolved = root.resolve()
    mode = lstat_res.st_mode
    kind = entry_kind_from_mode(mode)
    is_symlink = kind == "symlink"
    is_dir = kind == "dir"
    symlink_target: str | None = None
    broken = False
    escaped = False
    target_stat: os.stat_result | None = None

    if is_symlink:
        try:
            resolved = entry.resolve(strict=True)
            if not _is_within_root(root_resolved, resolved):
                escaped = True
                symlink_target = None
            else:
                symlink_target = display_path_for(root_resolved, resolved)
                target_stat = resolved.stat()
                is_dir = _stat.S_ISDIR(target_stat.st_mode)
        except OSError:
            broken = True
            symlink_target = None

    is_regular = (kind == "file") or (is_symlink and target_stat is not None and _stat.S_ISREG(target_stat.st_mode))
    size: int | None
    if kind == "file":
        size = lstat_res.st_size
    elif is_regular and target_stat is not None:
        size = target_stat.st_size
    else:
        size = None

    extension = "" if is_dir else entry.suffix.lower()
    mime = guess_mime(entry) if (is_regular and not broken and not escaped) else ""
    preview = preview_kind_for(entry, mime) if (is_regular and not broken and not escaped) else None

    owner: str | None = None
    if _pwd is not None:
        try:
            owner = _pwd.getpwuid(lstat_res.st_uid).pw_name
        except (AttributeError, KeyError, OSError):
            owner = None

    group: str | None = None
    if _grp is not None:
        try:
            group = _grp.getgrgid(lstat_res.st_gid).gr_name
        except (AttributeError, KeyError, OSError):
            group = None

    bt = getattr(lstat_res, "st_birthtime", None)
    birthtime = float(bt) if isinstance(bt, (int, float)) else None
    mtime = lstat_res.st_mtime
    return {
        "name": entry.name or (root_resolved.name or "/"),
        "path": display_path_for(root_resolved, entry),
        "href": web_path_for(root_resolved, entry),
        "kind": kind,
        "is_dir": is_dir,
        "extension": extension,
        "mime": mime,
        "preview": preview,
        "size": size,
        "size_human": "" if size is None else human_size(size),
        "mtime": mtime,
        "mtime_str": format_time(mtime),
        "ctime": lstat_res.st_ctime,
        "atime": lstat_res.st_atime,
        "birthtime": birthtime,
        "mode_octal": f"{_stat.S_IMODE(mode):04o}",
        "mode_str": _stat.filemode(mode),
        "nlink": int(lstat_res.st_nlink),
        "owner": owner,
        "group": group,
        "symlink_target": symlink_target,
        "broken": broken,
        "escaped": escaped,
        "rev": make_entry_rev(entry, lstat_res, allow_probe=False),
    }


def compute_dir_stats(
    root: Path,
    start_dir: Path,
    *,
    max_seconds: float = 5.0,
    max_entries: int = 50000,
    follow_symlinks: bool = False,
) -> dict[str, object]:
    """Compute bounded recursive folder statistics with inode cycle guard and staging exclusion."""
    root_resolved = root.resolve()
    deadline = time.monotonic() + max_seconds
    visited_dirs: set[tuple[int, int]] = set()
    stack: list[Path] = [start_dir]
    total_bytes = 0
    file_count = 0
    dir_count = 0
    symlink_count = 0
    scanned = 0
    partial = False
    reason: str | None = None

    while stack:
        if time.monotonic() >= deadline:
            partial = True
            reason = "timeout"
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
                        partial = True
                        reason = "timeout"
                        break
                    child_path = Path(dirent.path)
                    if is_active_staging_path(child_path):
                        continue
                    if scanned >= max_entries:
                        partial = True
                        reason = "max_entries"
                        break
                    scanned += 1
                    try:
                        cst = dirent.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    mode = cst.st_mode
                    if _stat.S_ISLNK(mode):
                        symlink_count += 1
                        if follow_symlinks:
                            try:
                                if dirent.is_dir(follow_symlinks=True):
                                    stack.append(child_path)
                            except OSError:
                                pass
                    elif _stat.S_ISDIR(mode):
                        dir_count += 1
                        try:
                            if follow_symlinks or _is_within_root(root_resolved, child_path.resolve()):
                                stack.append(child_path)
                        except OSError:
                            pass
                    elif _stat.S_ISREG(mode):
                        file_count += 1
                        total_bytes += cst.st_size
        except OSError:
            continue
        if partial:
            break

    return {
        "total_bytes": total_bytes,
        "total_human": human_size(total_bytes),
        "file_count": file_count,
        "dir_count": dir_count,
        "symlink_count": symlink_count,
        "partial": partial,
        "reason": reason,
    }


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

