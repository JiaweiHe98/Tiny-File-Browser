"""On-demand ref-counted directory watcher (Linux inotify via ctypes + polling fallback)."""

from __future__ import annotations

import ctypes
import errno
import os
from pathlib import Path
import select
import struct
import sys
import threading
import time
from typing import Callable

from .fs import display_path_for, is_active_staging_path, resolve_browse_path


_WATCH_MAX_ENTRIES = 2000
_WATCH_READ_BUF = 64 * 1024

# Standardized Linux inotify bitmasks (architecture-independent).
_IN_ATTRIB = 0x00000004
_IN_CLOSE_WRITE = 0x00000008
_IN_MODIFY = 0x00000002
_IN_MOVED_FROM = 0x00000040
_IN_MOVED_TO = 0x00000080
_IN_CREATE = 0x00000100
_IN_DELETE = 0x00000200
_IN_DELETE_SELF = 0x00000400
_IN_MOVE_SELF = 0x00000800
_IN_IGNORED = 0x00008000
_IN_ONLYDIR = 0x01000000

_IN_WATCH_MASK = (
    _IN_CREATE
    | _IN_DELETE
    | _IN_MOVED_FROM
    | _IN_MOVED_TO
    | _IN_CLOSE_WRITE
    | _IN_ATTRIB
    | _IN_MODIFY
    | _IN_DELETE_SELF
    | _IN_MOVE_SELF
    | _IN_ONLYDIR
)
_IN_STRUCT_MASK = _IN_CREATE | _IN_DELETE | _IN_MOVED_FROM | _IN_MOVED_TO | _IN_CLOSE_WRITE | _IN_ATTRIB
_IN_SELF_GONE_MASK = _IN_DELETE_SELF | _IN_MOVE_SELF
_IN_HEADER_SIZE = struct.calcsize("=iIII")


def _watch_snapshot_dir(directory: Path) -> tuple[object, ...] | None:
    """Return a lightweight directory fingerprint ignoring active staging files, or None if missing."""
    try:
        dir_st = directory.stat()
    except OSError:
        return None
    items: list[tuple[str, int, int, int]] = []
    count = 0
    try:
        with os.scandir(directory) as scanner:
            for dirent in scanner:
                if is_active_staging_path(Path(dirent.path)):
                    continue
                count += 1
                if len(items) < _WATCH_MAX_ENTRIES:
                    try:
                        st = dirent.stat(follow_symlinks=False)
                        items.append((dirent.name, st.st_mode, st.st_size, st.st_mtime_ns))
                    except OSError:
                        continue
    except OSError:
        return None
    if count > _WATCH_MAX_ENTRIES:
        return ("large", dir_st.st_mtime_ns, dir_st.st_ctime_ns, count)
    items.sort()
    return tuple(items)


def _watch_is_large_snapshot(snap: tuple[object, ...] | None) -> bool:
    return isinstance(snap, tuple) and len(snap) >= 1 and snap[0] == "large"


def _watch_dir_exceeds_limit(directory: Path) -> bool:
    """Return True if directory currently holds more than _WATCH_MAX_ENTRIES non-staging entries."""
    count = 0
    try:
        with os.scandir(directory) as scanner:
            for dirent in scanner:
                if is_active_staging_path(Path(dirent.path)):
                    continue
                count += 1
                if count > _WATCH_MAX_ENTRIES:
                    return True
    except OSError:
        return False
    return False


def _watch_ancestor_chain(root_resolved: Path, target: Path) -> set[Path]:
    """Return target and every ancestor directory up to and including root_resolved."""
    chain: set[Path] = set()
    current = target
    while True:
        chain.add(current)
        if current == root_resolved:
            break
        parent = current.parent
        if parent == current:
            break
        try:
            parent.relative_to(root_resolved)
        except ValueError:
            break
        current = parent
    return chain


def _watch_load_inotify() -> tuple[object, int] | None:
    """Open a non-inheritable non-blocking Linux inotify fd via stdlib ctypes."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.inotify_init.argtypes = []
        libc.inotify_init.restype = ctypes.c_int
        libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        libc.inotify_add_watch.restype = ctypes.c_int
        libc.inotify_rm_watch.argtypes = [ctypes.c_int, ctypes.c_int]
        libc.inotify_rm_watch.restype = ctypes.c_int
        fd = int(libc.inotify_init())
        if fd < 0:
            return None
        os.set_inheritable(fd, False)
        os.set_blocking(fd, False)
        return libc, fd
    except (OSError, AttributeError):
        return None


class DirectoryWatcher:
    """Ref-counted active-directory + ancestor-chain watcher with 0 watches when idle."""

    def __init__(
        self,
        root: Path,
        on_change: Callable[[str, str], None],
        *,
        poll_interval: float = 1.5,
        debounce_s: float = 0.2,
        modify_throttle_s: float = 1.0,
        force_polling: bool = False,
        follow_symlinks: bool = False,
    ) -> None:
        self._root = root.resolve()
        self._on_change = on_change
        self._poll_interval = max(0.05, poll_interval)
        self._debounce_s = max(0.02, debounce_s)
        self._modify_throttle_s = max(0.05, modify_throttle_s)
        self._follow_symlinks = follow_symlinks

        self._lock = threading.Lock()
        self._stopped = False
        self._thread: threading.Thread | None = None

        self._client_dirs: dict[object, set[Path]] = {}
        self._refcounts: dict[Path, int] = {}
        self._known_snapshots: dict[Path, tuple[object, ...] | None] = {}

        self._pending_structural: dict[Path, float] = {}
        self._pending_modify: dict[Path, float] = {}
        self._last_modify_emit: dict[Path, float] = {}
        self._internal_suppress_until: dict[Path, float] = {}
        self._pending_removed: set[Path] = set()

        self._libc: object | None = None
        self._inotify_fd = -1
        self._path_to_wd: dict[Path, int] = {}
        self._wd_to_path: dict[int, Path] = {}
        self._use_inotify = False
        self._force_polling = force_polling

        self._pipe_r = -1
        self._pipe_w = -1
        self._wake_event = threading.Event()
        self._next_poll = 0.0

    @property
    def active_watch_count(self) -> int:
        with self._lock:
            return len(self._refcounts)

    @property
    def backend(self) -> str:
        with self._lock:
            return "inotify" if self._use_inotify else "polling"

    def _init_wake_pipe(self) -> None:
        if os.name != "posix":
            return
        try:
            r_fd, w_fd = os.pipe()
            os.set_inheritable(r_fd, False)
            os.set_inheritable(w_fd, False)
            os.set_blocking(r_fd, False)
            os.set_blocking(w_fd, False)
            self._pipe_r = r_fd
            self._pipe_w = w_fd
        except OSError:
            self._pipe_r = -1
            self._pipe_w = -1

    def _wake(self) -> None:
        self._wake_event.set()
        w_fd = self._pipe_w
        if w_fd >= 0:
            try:
                os.write(w_fd, b"w")
            except OSError:
                pass

    def _drain_pipe(self) -> None:
        self._wake_event.clear()
        r_fd = self._pipe_r
        if r_fd >= 0:
            while True:
                try:
                    data = os.read(r_fd, 256)
                    if not data:
                        break
                except OSError:
                    break

    def start(self) -> None:
        """Start the background watcher thread (idempotent, 0 watches until clients subscribe)."""
        with self._lock:
            if self._thread is not None:
                return
            self._stopped = False
            self._init_wake_pipe()
            if not self._force_polling:
                loaded = _watch_load_inotify()
                if loaded is not None:
                    self._libc, self._inotify_fd = loaded
                    self._use_inotify = True
            self._thread = threading.Thread(target=self._run_loop, name="tfb-fs-watcher", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Stop the watcher thread and close all OS fds cleanly (idempotent)."""
        with self._lock:
            if self._stopped and self._thread is None:
                return
            self._stopped = True
            thread = self._thread
            self._wake()

        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

        with self._lock:
            self._thread = None
            self._path_to_wd.clear()
            self._wd_to_path.clear()
            self._client_dirs.clear()
            self._refcounts.clear()
            self._known_snapshots.clear()
            self._pending_structural.clear()
            self._pending_modify.clear()
            self._internal_suppress_until.clear()
            self._pending_removed.clear()
            self._use_inotify = False
            self._libc = None
            for attr in ("_inotify_fd", "_pipe_r", "_pipe_w"):
                fd = getattr(self, attr)
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    setattr(self, attr, -1)

    def _add_kernel_watch_locked(self, path: Path) -> bool:
        if not self._use_inotify or self._libc is None or self._inotify_fd < 0:
            return False
        if path in self._path_to_wd:
            return True
        if not path.is_dir():
            return False
        encoded = os.fsencode(str(path))
        wd = int(self._libc.inotify_add_watch(self._inotify_fd, encoded, _IN_WATCH_MASK))  # type: ignore[attr-defined]
        if wd < 0:
            err = ctypes.get_errno()
            if err in (errno.ENOSPC, errno.EMFILE, errno.ENFILE):
                self._degrade_to_polling_locked()
            return False
        old = self._wd_to_path.get(wd)
        if old is not None and old != path:
            self._path_to_wd.pop(old, None)
        self._path_to_wd[path] = wd
        self._wd_to_path[wd] = path
        return True

    def _remove_kernel_watch_locked(self, path: Path) -> None:
        wd = self._path_to_wd.pop(path, None)
        if wd is None:
            return
        self._wd_to_path.pop(wd, None)
        if self._use_inotify and self._libc is not None and self._inotify_fd >= 0:
            try:
                self._libc.inotify_rm_watch(self._inotify_fd, wd)  # type: ignore[attr-defined]
            except OSError:
                pass

    def _degrade_to_polling_locked(self) -> None:
        self._use_inotify = False
        self._path_to_wd.clear()
        self._wd_to_path.clear()
        self._libc = None
        if self._inotify_fd >= 0:
            try:
                os.close(self._inotify_fd)
            except OSError:
                pass
            self._inotify_fd = -1
        self._next_poll = time.monotonic() + self._poll_interval

    def _build_watch_status_locked(self, target: Path, large_dir: bool | None = None) -> dict[str, object]:
        if large_dir is None:
            snap = self._known_snapshots.get(target)
            large_dir = _watch_is_large_snapshot(snap)
        backend = "inotify" if self._use_inotify else "polling"
        freshness = "uncertain" if (not self._use_inotify and large_dir) else "live"
        return {
            "type": "watch_status",
            "path": display_path_for(self._root, target),
            "backend": backend,
            "freshness": freshness,
            "large_dir": large_dir,
            "entry_limit": _WATCH_MAX_ENTRIES,
        }

    def set_client_watch(self, client_key: object, raw_path: str) -> dict[str, object] | None:
        """Update the directory (and ancestor chain) watched for a connected WebSocket client."""
        target = resolve_browse_path(self._root, raw_path, follow_symlinks=self._follow_symlinks, encoded=False)
        if target is None or not target.exists() or not target.is_dir():
            return None
        new_chain = _watch_ancestor_chain(self._root, target)
        live_large = _watch_dir_exceeds_limit(target)
        now = time.monotonic()
        with self._lock:
            if self._stopped:
                return None
            old_chain = self._client_dirs.get(client_key, set())
            if old_chain == new_chain:
                return self._build_watch_status_locked(target, large_dir=live_large)
            self._client_dirs[client_key] = new_chain

            added = new_chain - old_chain
            removed = old_chain - new_chain
            target_just_snapshotted = False

            for d in added:
                prev_refs = self._refcounts.get(d, 0)
                self._refcounts[d] = prev_refs + 1
                if prev_refs == 0:
                    self._known_snapshots[d] = _watch_snapshot_dir(d)
                    if d == target:
                        target_just_snapshotted = True
                    if self._use_inotify:
                        self._add_kernel_watch_locked(d)

            for d in removed:
                rem = self._refcounts.get(d, 0) - 1
                if rem <= 0:
                    self._refcounts.pop(d, None)
                    self._known_snapshots.pop(d, None)
                    self._pending_structural.pop(d, None)
                    self._pending_modify.pop(d, None)
                    self._last_modify_emit.pop(d, None)
                    self._internal_suppress_until.pop(d, None)
                    self._pending_removed.discard(d)
                    self._remove_kernel_watch_locked(d)
                else:
                    self._refcounts[d] = rem

            if not self._use_inotify and self._refcounts:
                self._next_poll = now + self._poll_interval
            self._wake()
            return self._build_watch_status_locked(target, large_dir=None if target_just_snapshotted else live_large)

    def remove_client(self, client_key: object) -> None:
        """Drop all watches held by client_key, releasing idle kernel descriptors."""
        with self._lock:
            old_chain = self._client_dirs.pop(client_key, None)
            if not old_chain:
                return
            for d in old_chain:
                rem = self._refcounts.get(d, 0) - 1
                if rem <= 0:
                    self._refcounts.pop(d, None)
                    self._known_snapshots.pop(d, None)
                    self._pending_structural.pop(d, None)
                    self._pending_modify.pop(d, None)
                    self._last_modify_emit.pop(d, None)
                    self._internal_suppress_until.pop(d, None)
                    self._pending_removed.discard(d)
                    self._remove_kernel_watch_locked(d)
                else:
                    self._refcounts[d] = rem
            self._wake()

    def mark_internal_change(self, path: Path) -> None:
        """Suppress duplicate external notifications for a server-initiated mutation."""
        try:
            resolved = path.resolve()
        except OSError:
            return
        fresh = _watch_snapshot_dir(resolved)
        suppress_until = time.monotonic() + max(0.25, self._debounce_s + 0.15)
        with self._lock:
            if resolved in self._refcounts:
                self._known_snapshots[resolved] = fresh
                self._internal_suppress_until[resolved] = suppress_until
            self._pending_structural.pop(resolved, None)
            self._pending_modify.pop(resolved, None)
            self._pending_removed.discard(resolved)

    def _compute_timeout_locked(self, now: float) -> float | None:
        if not self._refcounts and not self._pending_removed and not self._pending_structural and not self._pending_modify:
            return None
        deadlines: list[float] = []
        if self._pending_removed:
            return 0.0
        for t in self._pending_structural.values():
            deadlines.append(t)
        for t in self._pending_modify.values():
            deadlines.append(t)
        if not self._use_inotify and self._refcounts:
            deadlines.append(self._next_poll)
        if not deadlines:
            return None
        return max(0.0, min(deadlines) - now)

    def _read_inotify_events_locked(self, now: float) -> None:
        fd = self._inotify_fd
        if fd < 0:
            return
        while True:
            try:
                buf = os.read(fd, _WATCH_READ_BUF)
            except BlockingIOError:
                break
            except OSError:
                break
            if not buf:
                break
            offset = 0
            buf_len = len(buf)
            while offset + _IN_HEADER_SIZE <= buf_len:
                wd, mask, _cookie, name_len = struct.unpack_from("=iIII", buf, offset)
                offset += _IN_HEADER_SIZE
                raw_name = buf[offset : offset + name_len]
                offset += name_len

                target = self._wd_to_path.get(wd)
                if target is None:
                    # Stale IN_IGNORED from our own inotify_rm_watch(): safely ignore.
                    continue

                if mask & _IN_SELF_GONE_MASK:
                    self._wd_to_path.pop(wd, None)
                    self._path_to_wd.pop(target, None)
                    self._pending_structural.pop(target, None)
                    self._pending_modify.pop(target, None)
                    self._pending_removed.add(target)
                    continue

                if mask & _IN_IGNORED:
                    self._wd_to_path.pop(wd, None)
                    self._path_to_wd.pop(target, None)
                    if target in self._refcounts and not target.exists():
                        self._pending_structural.pop(target, None)
                        self._pending_modify.pop(target, None)
                        self._pending_removed.add(target)
                    continue

                if name_len > 0:
                    name_bytes = raw_name.split(b"\x00", 1)[0]
                    if name_bytes and is_active_staging_path(target / os.fsdecode(name_bytes)):
                        continue

                if mask & _IN_STRUCT_MASK:
                    if mask & _IN_CLOSE_WRITE:
                        self._pending_modify.pop(target, None)
                    self._pending_structural[target] = now + self._debounce_s
                elif mask & _IN_MODIFY:
                    if target not in self._pending_structural and target not in self._pending_modify:
                        last_emit = self._last_modify_emit.get(target, 0.0)
                        due = max(now + self._debounce_s, last_emit + self._modify_throttle_s)
                        self._pending_modify[target] = due

    def _collect_due_events(self, now: float) -> list[tuple[str, str]]:
        events: list[tuple[str, str]] = []
        if not self._root.exists():
            with self._lock:
                self._pending_removed.clear()
                self._pending_structural.clear()
                self._pending_modify.clear()
            return events
        with self._lock:
            for d in list(self._pending_removed):
                self._pending_removed.discard(d)
                self._known_snapshots.pop(d, None)
                rel = display_path_for(self._root, d)
                events.append(("external_removed", rel))

            due_dirs: list[tuple[Path, bool, bool]] = []
            for d, due in list(self._pending_structural.items()):
                if now >= due:
                    self._pending_structural.pop(d, None)
                    due_dirs.append((d, False, True))
            for d, due in list(self._pending_modify.items()):
                if now >= due:
                    self._pending_modify.pop(d, None)
                    due_dirs.append((d, True, True))

            if not self._use_inotify and self._refcounts and now >= self._next_poll:
                self._next_poll = now + self._poll_interval
                for d in list(self._refcounts.keys()):
                    due_dirs.append((d, False, False))

            seen: set[Path] = set()
            for d, is_modify, from_inotify in due_dirs:
                if d in seen or d not in self._refcounts:
                    continue
                seen.add(d)
                fresh = _watch_snapshot_dir(d)
                if fresh is None:
                    if self._known_snapshots.get(d) is not None:
                        self._known_snapshots[d] = None
                        self._remove_kernel_watch_locked(d)
                        events.append(("external_removed", display_path_for(self._root, d)))
                    continue
                prev = self._known_snapshots.get(d)
                if prev == fresh:
                    if (
                        not from_inotify
                        or not (_watch_is_large_snapshot(fresh) or _watch_is_large_snapshot(prev))
                        or now < self._internal_suppress_until.get(d, 0.0)
                    ):
                        continue
                self._known_snapshots[d] = fresh
                if is_modify:
                    self._last_modify_emit[d] = now
                events.append(("external", display_path_for(self._root, d)))
        return events

    def _run_loop(self) -> None:
        while True:
            with self._lock:
                if self._stopped:
                    return
                now = time.monotonic()
                timeout = self._compute_timeout_locked(now)
                watch_fds: list[int] = []
                if self._pipe_r >= 0:
                    watch_fds.append(self._pipe_r)
                if self._use_inotify and self._inotify_fd >= 0:
                    watch_fds.append(self._inotify_fd)

            if watch_fds:
                try:
                    readable, _, _ = select.select(watch_fds, [], [], timeout)
                except (OSError, ValueError):
                    readable = []
                if self._pipe_r in readable:
                    self._drain_pipe()
                with self._lock:
                    if self._stopped:
                        return
                    if self._use_inotify and self._inotify_fd in readable:
                        self._read_inotify_events_locked(time.monotonic())
            else:
                self._wake_event.wait(timeout=timeout)
                self._wake_event.clear()
                with self._lock:
                    if self._stopped:
                        return

            events = self._collect_due_events(time.monotonic())
            for action, rel_path in events:
                try:
                    self._on_change(action, rel_path)
                except Exception:
                    pass
