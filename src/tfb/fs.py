"""Filesystem confinement, symlink-safe path helpers, metadata, and search."""

from __future__ import annotations

import datetime as _dt
import hashlib
import mimetypes
import os
from pathlib import Path
import posixpath
import shutil
import stat as _stat
import time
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

IMAGE_MIME_PREFIXES = ("image/",)
MEDIA_MIME_PREFIXES = ("video/", "audio/")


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


def _normalize_url_parts(raw_path: str) -> list[str] | None:
    """Decode and normalize a URL path into relative POSIX segments."""
    if "\x00" in raw_path:
        return None
    decoded = unquote(raw_path or "/")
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


def resolve_browse_path(root: Path, raw_path: str, follow_symlinks: bool = False) -> Path | None:
    """Resolve a URL path for reading/browsing, rejecting symlink escapes unless allowed."""
    parts = _normalize_url_parts(raw_path)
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


def safe_join(root: Path, raw_path: str, follow_symlinks: bool = False) -> Path | None:
    """Backward-compatible alias for resolve_browse_path."""
    return resolve_browse_path(root, raw_path, follow_symlinks=follow_symlinks)


def resolve_entry_path(root: Path, raw_path: str, follow_symlinks: bool = False) -> Path | None:
    """Resolve a path for mutations (delete/rename/move) WITHOUT dereferencing the final symlink.

    The parent directory is resolved and verified inside root so mutations cannot escape
    through an intermediate directory symlink, while the leaf entry itself stays un-resolved
    so deleting or renaming a symlink affects the symlink rather than its target.
    """
    parts = _normalize_url_parts(raw_path)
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
    name = raw_name.strip()
    if not name or "/" in name or "\\" in name or "\x00" in name or name in (".", ".."):
        return None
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
) -> Path | None:
    """Resolve an uploaded filename (allowing nested folders) strictly within root."""
    if "\x00" in raw_name:
        return None
    name = raw_name.replace("\\", "/").strip("/")
    parts = [part for part in name.split("/") if part and part not in (".", "..")]
    if not parts:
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


def inspect_entry(root: Path, entry: Path, follow_symlinks: bool = False) -> dict[str, object] | None:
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
    size: int | None = lstat_res.st_size
    mtime = lstat_res.st_mtime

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
                size = None if is_dir else target_stat.st_size
                mtime = target_stat.st_mtime
        except OSError:
            broken = True
            size = None
    elif _stat.S_ISDIR(mode):
        kind = "dir"
        is_dir = True
        size = None
    elif _stat.S_ISREG(mode):
        kind = "file"
        is_dir = False
        size = lstat_res.st_size
    else:
        kind = "other"
        size = None

    mime = "" if (is_dir or broken or escaped) else guess_mime(entry)
    preview = None if (is_dir or broken or escaped or kind == "other") else preview_kind_for(entry, mime)
    return {
        "name": entry.name,
        "path": display_path_for(root_resolved, entry),
        "href": web_path_for(root_resolved, entry),
        "kind": kind,
        "is_dir": is_dir,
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
    }


def list_directory(root: Path, directory: Path, follow_symlinks: bool = False) -> list[dict[str, object]]:
    """Return inspected entries for directory, sorted directories-first then name."""
    items: list[dict[str, object]] = []
    with os.scandir(directory) as scanner:
        for dirent in scanner:
            if dirent.name.startswith(".tfb-tmp-"):
                continue
            info = inspect_entry(root, Path(dirent.path), follow_symlinks=follow_symlinks)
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
) -> tuple[list[dict[str, object]], bool]:
    """Recursively search for entries matching query under start_dir within time/count bounds."""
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
                children = list(scanner)
        except OSError:
            continue

        for dirent in children:
            if dirent.name.startswith(".tfb-tmp-"):
                continue
            child_path = Path(dirent.path)
            if needle in dirent.name.lower():
                info = inspect_entry(root_resolved, child_path, follow_symlinks=follow_symlinks)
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
                    else:
                        if _is_within_root(root_resolved, child_path.resolve()):
                            stack.append(child_path)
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


def make_etag(stat_result: os.stat_result) -> str:
    """Build a strong ETag from mtime_ns and size."""
    return f'"{stat_result.st_mtime_ns:x}-{stat_result.st_size:x}"'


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
) -> tuple[list[tuple[Path, Path]], tuple[int, str] | None]:
    """Validate all move sources before mutating disk (atomic Pass-1 planner)."""
    root_resolved = root.resolve()
    dest_resolved = dest_dir.resolve()
    operations: list[tuple[Path, Path]] = []
    planned_targets: set[Path] = set()

    for raw in sources_raw:
        entry = resolve_entry_path(root, str(raw), follow_symlinks=follow_symlinks)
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
        target = dest_dir / entry.name
        if target == entry:
            continue
        if target.exists() or target.is_symlink():
            return [], (409, f"'{entry.name}' already exists in destination")
        if target in planned_targets:
            return [], (409, f"duplicate item name '{entry.name}' in selection")
        planned_targets.add(target)
        operations.append((entry, target))

    return operations, None


def plan_copy_operations(
    root: Path,
    dest_dir: Path,
    sources_raw: list[object],
    follow_symlinks: bool = False,
) -> tuple[list[Path], tuple[int, str] | None]:
    """Validate all copy sources before mutating disk (atomic Pass-1 planner)."""
    root_resolved = root.resolve()
    dest_resolved = dest_dir.resolve()
    entries: list[Path] = []

    for raw in sources_raw:
        entry = resolve_entry_path(root, str(raw), follow_symlinks=follow_symlinks)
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

    return entries, None

