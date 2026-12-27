# Backend Python Guidelines (`src/tfb/`)

> **Scope:** Applies to all runtime Python code under `src/tfb/`.  
> **Canonical Docs:** [Root AGENTS.md](../../AGENTS.md) · [Backend & API Spec](../../docs/architecture/backend-and-api.md) · [Security Model](../../docs/architecture/security-model.md)  
> **Governance:** This file (`src/tfb/AGENTS.md`) is Governance-Protected. Dev edits runtime modules on `dev` only and regenerates `file_browser.py` via `python3 -BP scripts/build.py`.

---

## Module Catalog (14 `.py` Files)

### Bundled (`scripts/build.py:MODULE_ORDER`, 11 Files)
1. `config.py` — `APP_NAME`, `__version__`, `INTERNAL_PREFIX`, `ServerConfig`
2. `fs.py` (`_FS_*`) — two-tier path confinement, `lstat()`, 2-pass move/copy planners, search, Range, binary sniffing, SHA-256
3. `exif.py` (`_EXIF_*`) — bounded pure-stdlib EXIF/IFD1 JPEG thumbnail & dimension parser
4. `diff.py` (`_DIFF_*`) — pure-stdlib text/binary/image diff engine (`O(N)` trim, gap slices, word marks, head/tail cap)
5. `multipart.py` — streaming multipart parser and RFC 5987 `Content-Disposition` decoder
6. `archive.py` (`_ARCHIVE_*`) — chunked zero-temp-disk ZIP/TAR/TAR.GZ streamer and `build_archive_basename()`
7. `ws.py` — thread-safe RFC 6455 `WebSocketHub` (per-client write lock, async queue, Ping/Pong)
8. `watcher.py` (`_WATCH_*`, `_IN_*`) — ref-counted `DirectoryWatcher` (Linux `inotify` via `ctypes` + `1.5s` `scandir` fallback; 0 idle watches/CPU)
9. `http_handler.py` — `FileBrowserHandler` (HTTP/1.1 `TCP_NODELAY`, guards, routing, APIs, Range/`sendfile`, archive, upload, WS). Directly imports 8 internal modules (`archive`, `assets`, `config`, `diff`, `exif`, `fs`, `multipart`, `ws`) and accesses `watcher.py` dynamically via `getattr(self.server, "fs_watcher", None)`
10. `server.py` — dual-stack IPv4/IPv6 `ReusableTCPServer`, NIC IP resolution, `fs_watcher` wiring, idle watchdog
11. `cli.py` — CLI parser, auto-port fallback, startup banner

### Package & Dev-Only (3 Files, Outside `MODULE_ORDER`)
- `__init__.py` — package metadata export
- `__main__.py` — enables `PYTHONPATH=src python3 -m tfb`
- `assets.py` (`_DEV_*`, `_STATIC_DIR`) — dev-mode unminified static loader (replaced by embedded base85-gzip after `ws.py` in `file_browser.py`)

---

## Backend Invariants

- **100% Python stdlib at runtime:** Zero third-party imports anywhere under `src/tfb/`. Do not add any non-`tfb` file or directory directly under `src/` (prevents `sys.path` shadowing).
- **Flat bundled Python namespace:** `scripts/build.py` strips relative imports and concatenates all `MODULE_ORDER` files into one flat module.
  - Prefix module-private constants and helpers uniquely (`_ARCHIVE_*`, `_EXIF_*`, `_DIFF_*`, `_WATCH_*`, `_IN_*`, `_FS_*`, `_DEV_*`, `_STATIC_DIR`).
  - Keep stdlib import aliases consistent across modules (e.g., `import datetime as _dt`, `import stat as _stat`).
  - Never introduce duplicate top-level `def`, `class`, or assignment names across `MODULE_ORDER`.
- **Security guard ordering:**
  - Read endpoints (`GET`/`HEAD`): enforce `_check_auth()` (always before `ETag`/`304` and before `/exif`, `/thumb`, `/diff`, `?snippet=1`) and `resolve_browse_path()`.
  - Mutating endpoints (`POST`): enforce `_check_auth()`, `_check_csrf()`, `_check_writable()`, and `resolve_entry_path()` (operates on symlinks themselves without dereferencing targets).
  - **Intentional read-only-safe exception:** `POST /_tfb/api/archive` (`http_handler.py:357-360`) runs `_check_auth()` and `_check_csrf()` and streams a read-only archive **before** `_check_writable()` so multi-item downloads work under `--read-only`.
- **Atomic writes & clean disconnects:** Write uploads/saves to sibling `.tfb-tmp-<rand>` and commit with `os.replace()`. Open/`fstat()` before sending download headers; emit `Connection: close` on early-rejected `POST`s.
- **No test-harness sniffing:** Never branch runtime logic on `unittest`, `pytest`, `TESTBOUNDARY`, `TFB_TEST`, or `sys.modules` test checks.
- **Bundle sync:** Never edit `file_browser.py` directly; run `python3 -BP scripts/build.py` and verify with `python3 -BP scripts/build.py --check --stats`.
