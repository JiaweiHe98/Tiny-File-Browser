# Backend Python Guidelines (`src/tfb/`)

> **Scope:** Applies to all runtime Python code under `src/tfb/`.  
> **Canonical Docs:** [Root AGENTS.md](../../AGENTS.md) · [Backend & API Spec](../../docs/architecture/backend-and-api.md) · [Security Model](../../docs/architecture/security-model.md)  
> **Governance:** This file (`src/tfb/AGENTS.md`) is Governance-Protected. Dev edits runtime modules on `dev` only and regenerates `file_browser.py` via `python3 -BP scripts/build.py`.

---

## Module Catalog (20 `.py` Files)

### Bundled (`scripts/build.py:MODULE_ORDER`, 17 Files)
1. `config.py` — `APP_NAME`, `__version__`, `INTERNAL_PREFIX`, `ServerConfig`
2. `integrity.py` (`_INT_*`) — backend integrity kernel: volume capabilities, 2-pass open-fd coherence verification, `StagingScope` + `dir_fd` cleanup & orphan isolation, uniform file/dir secondary data & AppleDouble reconciliation, `BatchInodeTracker` & cross-volume hard-link planning
3. `fs.py` (`_FS_*`) — two-tier path confinement, `lstat()`, 2-pass move/copy planners, search, Range, binary sniffing, SHA-256
4. `exif.py` (`_EXIF_*`) — bounded pure-stdlib EXIF/IFD1 JPEG thumbnail & dimension parser
5. `diff.py` (`_DIFF_*`) — pure-stdlib text/binary/image diff engine (`O(N)` trim, gap slices, word marks, head/tail cap)
6. `multipart.py` — streaming multipart parser and RFC 5987 `Content-Disposition` decoder
7. `archive.py` (`_ARCHIVE_*`) — chunked zero-temp-disk ZIP/TAR/TAR.GZ streamer and `build_archive_basename()`
8. `ws.py` — thread-safe RFC 6455 `WebSocketHub` (per-client write lock, async queue, Ping/Pong)
9. `watcher.py` (`_WATCH_*`, `_IN_*`) — ref-counted `DirectoryWatcher` (Linux `inotify` via `ctypes` + `1.5s` `scandir` fallback; 0 idle watches/CPU)
10. `http_base.py` (`_HTTP_*`) — transport helpers, auth/CSRF/writable guards, JSON/shell/HTML/error writers (`_HttpBaseMixin`)
11. `http_api_read.py` (`_HTTP_*`) — read-only JSON API endpoints (`_HttpReadApiMixin`)
12. `http_api_write.py` (`_HTTP_*`) — mutating JSON API endpoints (`_HttpWriteApiMixin`)
13. `http_transfer.py` (`_HTTP_*`) — file serving, Range/`sendfile`, and streaming archives (`_HttpTransferMixin`)
14. `http_upload.py` (`_HTTP_*`) — atomic raw single-file and multipart uploads (`_HttpUploadMixin`)
15. `http_handler.py` — `FileBrowserHandler` (routing, WS upgrade, final mixin composition). **Hard AST invariant:** keep `class FileBrowserHandler`, `_route_get`, and `_route_post` directly in `http_handler.py` (`test_ws_security_cli.py` parses them for the `/_tfb/*` security matrix). Access `watcher.py` via `getattr(self.server, "fs_watcher", None)`.
16. `server.py` — dual-stack IPv4/IPv6 `ReusableTCPServer`, NIC IP resolution, `fs_watcher` wiring, idle watchdog
17. `cli.py` — CLI parser, auto-port fallback, startup banner

### Package & Dev-Only (3 Files, Outside `MODULE_ORDER`)
- `__init__.py` — package metadata export
- `__main__.py` — enables `PYTHONPATH=src python3 -m tfb`
- `assets.py` (`_DEV_*`, `_STATIC_DIR`) — dev-mode unminified static loader driven by `static/manifest.json` (replaced by embedded base85-gzip after `ws.py` in `file_browser.py`)

---

## Backend Invariants

- **100% Python stdlib at runtime:** Zero third-party imports anywhere under `src/tfb/`. Do not add any non-`tfb` file or directory directly under `src/` (prevents `sys.path` shadowing).
- **Flat bundled Python namespace:** `scripts/build.py` strips relative imports and concatenates all `MODULE_ORDER` files into one flat module.
  - Prefix module-private constants and helpers uniquely (`_INT_*`, `_ARCHIVE_*`, `_EXIF_*`, `_DIFF_*`, `_WATCH_*`, `_IN_*`, `_FS_*`, `_HTTP_*`, `_DEV_*`, `_STATIC_DIR`).
  - Keep stdlib import aliases consistent across modules (e.g., `import datetime as _dt`, `import stat as _stat`).
  - Never introduce duplicate top-level `def`, `class`, or assignment names across `MODULE_ORDER`.
- **Security guard ordering:**
  - Read endpoints (`GET`/`HEAD`): enforce `_check_auth()` (always before `ETag`/`304` and before `/exif`, `/thumb`, `/diff`, `?snippet=1`) and `resolve_browse_path()`.
  - Mutating endpoints (`POST`): enforce `_check_auth()`, `_check_csrf()`, `_check_writable()`, and `resolve_entry_path()` (operates on symlinks themselves without dereferencing targets).
  - **Intentional read-only-safe exception:** `POST /_tfb/api/archive` runs `_check_auth()` and `_check_csrf()` and streams a read-only archive **before** `_check_writable()` so multi-item downloads work under `--read-only`.
- **Atomic writes & clean disconnects:** Write uploads/saves to sibling `.tfb-tmp-<rand>` and commit with `os.replace()`. Open/`fstat()` before sending download headers; emit `Connection: close` on early-rejected `POST`s.
- **No test-harness sniffing:** Never branch runtime logic on `unittest`, `pytest`, `TESTBOUNDARY`, `TFB_TEST`, or `sys.modules` test checks.
- **Bundle sync:** Never edit `file_browser.py` directly; run `python3 -BP scripts/build.py` and verify with `python3 -BP scripts/build.py --check --stats`.
