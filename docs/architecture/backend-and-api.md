# Backend Modules & HTTP/WS API Specification

> **Baseline:** `v2.2.4`  
> **Scope:** Exact 19-module backend inventory under `src/tfb/`, flat bundled namespace rules, HTTP/1.1 transport/caching, complete `/_tfb/*` endpoint contract, and WebSocket / filesystem watcher lifecycle.

---

## 1. Backend Module Inventory (`19` Python Files)

### 1.1 Bundled Modules (`scripts/build.py:MODULE_ORDER`, 16 Files)

Modules are concatenated in topological order into `file_browser.py`:

| Order | Module | Private Prefix(es) | Responsibility |
| :---: | :--- | :--- | :--- |
| 1 | `src/tfb/config.py` | — | `APP_NAME`, `__version__`, `INTERNAL_PREFIX`, `ServerConfig` dataclass |
| 2 | `src/tfb/fs.py` | `_FS_*` | Two-tier path confinement, `lstat()` inspection, 2-pass move/copy planners, search, Range parsing, binary detection, SHA-256 |
| 3 | `src/tfb/exif.py` | `_EXIF_*` | Bounded pure-stdlib EXIF/IFD1 JPEG thumbnail & image-dimension parser (JPEG/PNG/WebP/TIFF/GIF/BMP/SVG) |
| 4 | `src/tfb/diff.py` | `_DIFF_*` | Pure-stdlib text/binary/image diff engine (`O(N)` trim, expandable gap slices, word marks, bounded head/tail diff) |
| 5 | `src/tfb/multipart.py` | — | Streaming `multipart/form-data` parser and RFC 5987 `Content-Disposition` decoder |
| 6 | `src/tfb/archive.py` | `_ARCHIVE_*` | Chunked zero-temp-disk streaming ZIP/TAR/TAR.GZ generator and `build_archive_basename()` |
| 7 | `src/tfb/ws.py` | — | Thread-safe RFC 6455 `WebSocketHub` (per-client write lock, async queue, Ping/Pong heartbeat) |
| 8 | `src/tfb/watcher.py` | `_WATCH_*`, `_IN_*` | On-demand ref-counted `DirectoryWatcher` (Linux `inotify` via `ctypes` + `1.5s` `scandir` polling fallback) |
| 9 | `src/tfb/http_base.py` | `_HTTP_*` | `_client_accepts_gzip`, `_etag_matches`, `_HttpBaseMixin` (transport helpers, auth/CSRF/writable guards, JSON/shell/HTML/error writers) |
| 10 | `src/tfb/http_api_read.py` | `_HTTP_*` | `_HttpReadApiMixin` (`_build_info_payload`, `/info`, `/list`, `/search`, `/checksum`, `/text`, `/exif`, `/thumb`, `/diff`) |
| 11 | `src/tfb/http_api_write.py` | `_HTTP_*` | `_HttpWriteApiMixin` (`/save`, `/mkdir`, `/rename`, `/move`, `/copy`, `/delete`) |
| 12 | `src/tfb/http_transfer.py` | `_HTTP_*` | `_HttpTransferMixin` (file serving, Range/`sendfile`, GET/POST streaming archives) |
| 13 | `src/tfb/http_upload.py` | `_HTTP_*` | `_HttpUploadMixin` (atomic raw single-file and multipart uploads) |
| 14 | `src/tfb/http_handler.py` | `_HTTP_*` | `FileBrowserHandler` composition (`_HttpReadApiMixin`, `_HttpWriteApiMixin`, `_HttpTransferMixin`, `_HttpUploadMixin`, `_HttpBaseMixin`, `BaseHTTPRequestHandler`), `do_HEAD`/`do_GET`/`do_POST`, `_route_get`/`_route_post`, `broadcast_change`, `handle_websocket` |
| 15 | `src/tfb/server.py` | — | Dual-stack IPv4/IPv6 `ReusableTCPServer`, NIC IP resolution, `fs_watcher` wiring, idle timeout watchdog |
| 16 | `src/tfb/cli.py` | — | CLI argument parser, auto-port fallback (`8000`–`8020` -> ephemeral `0`), startup banner |

### 1.2 Package & Dev-Only Modules (3 Files, Outside `MODULE_ORDER`)

| Module | Private Prefix(es) | Responsibility |
| :--- | :--- | :--- |
| `src/tfb/__init__.py` | — | Package entrypoint re-exporting public metadata/CLI helpers |
| `src/tfb/__main__.py` | — | Enables `PYTHONPATH=src python3 -m tfb` execution |
| `src/tfb/assets.py` | `_DEV_*`, `_STATIC_DIR` | Dev-mode unminified static asset loader driven strictly by `src/tfb/static/manifest.json` with multi-file `(rel_path, mtime_ns, size)` cache (replaced in `file_browser.py` by embedded base85-gzip after `ws.py`) |

### 1.3 Flat Bundled Namespace & Internal Coupling Rules
- Because `scripts/build.py` strips relative imports and merges all 16 `MODULE_ORDER` modules into a single flat module namespace, every module-private helper and constant must use a unique prefix (`_ARCHIVE_*`, `_EXIF_*`, `_DIFF_*`, `_WATCH_*`, `_IN_*`, `_FS_*`, `_HTTP_*`, `_DEV_*`, `_STATIC_DIR`).
- Keep stdlib import aliases consistent across all modules (for example, `import datetime as _dt`, `import stat as _stat`).
- `src/tfb/http_handler.py` composes the 5 flat sibling `http_*.py` mixin modules (`http_base.py`, `http_api_read.py`, `http_api_write.py`, `http_transfer.py`, `http_upload.py`). `watcher.py` is accessed dynamically via `getattr(self.server, "fs_watcher", None)`.
- **AST-check invariant:** `class FileBrowserHandler` and its `_route_get` and `_route_post` methods MUST remain directly inside `src/tfb/http_handler.py` (never moved into a mixin), because `EndpointSecurityMatrixTests` AST-parses `src/tfb/http_handler.py` directly to enforce `/_tfb/*` route security-matrix completeness.

---

## 2. HTTP/1.1 Transport, Caching & 2-RTT Boot

- **`TCP_NODELAY`:** `FileBrowserHandler.disable_nagle_algorithm = True` eliminates Nagle / Delayed ACK pauses on HTTP/1.1 keep-alive sockets.
- **SPA shell negotiation (`send_shell_response()`):** Serves pre-gzipped `ShellAsset.gzip` bytes when `Accept-Encoding` permits `gzip` (respecting RFC 9110 `q=0`), emits representation-specific ETags (`"<sha256[:16]>-gz"` vs `"<sha256[:16]>"`), `Cache-Control: no-cache, private`, and `Vary: Accept-Encoding`, and returns `304 Not Modified` (`0 B`) on matching `If-None-Match` (exact, weak `W/`, comma list, or `*`). See [build-and-budget.md](build-and-budget.md) for current sizes and ceilings.
- **Dynamic JSON gzip (`send_json()`):** Compresses JSON responses `>= 1,024 B` (`compresslevel=6, mtime=0`) when accepted and strictly smaller, setting `Content-Encoding: gzip` and `Vary: Accept-Encoding`.
- **2-RTT cold boot:** Initial SPA load issues a single `GET /_tfb/api/list?path=/...&include_info=1` request (reusing one `disk_usage_info()` call) instead of serializing `/_tfb/api/info` before `/_tfb/api/list`. All auxiliary endpoints (`/checksum`, `/exif`, `/thumb`, `/diff`, `?snippet=1`) are strictly lazy on-demand.

---

## 3. Internal Endpoint Contract (`/_tfb/*`)

All read endpoints enforce `_check_auth()` and `resolve_browse_path()` confinement (unless noted). All mutating endpoints enforce `_check_auth()`, `_check_csrf()`, `_check_writable()`, and `resolve_entry_path()` (symlink-safe). See [security-model.md](security-model.md) for details.

| Method | Endpoint | Guards | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/_tfb/api/info` | Auth | Server metadata (`version`, `hostname`, `read_only`, `follow_symlinks`, limits, disk usage) |
| `GET` | `/_tfb/api/list?path=/...&include_info=0\|1` | Auth, Browse | `lstat`-safe directory entries (with `dir_id` on dirs and `coarse_timestamp` on files), `dir_id`/`parent_dir_id`/`breadcrumb_dir_ids`, breadcrumbs, parent, disk usage, `watch_backend`/`watch_freshness`, optional coalesced `info` |
| `GET` | `/_tfb/api/search?path=/...&q=...&include_hidden=0\|1` | Auth, Browse | Incremental `scandir` recursive case-insensitive search (defaults `include_hidden=1`; cooperative soft syscall deadline) |
| `GET` | `/_tfb/api/checksum?path=/...` | Auth, Browse | On-demand SHA-256 hex digest and 7-colon content-bound `rev` |
| `GET` | `/_tfb/api/exif?path=/...` | Auth, Browse | Lazy pure-stdlib EXIF metadata & image dimensions |
| `GET` | `/_tfb/api/thumb?path=/...` | Auth, Browse | Lazy IFD1 JPEG thumbnail (`200 image/jpeg` + `ETag`/`304`, `nosniff`, `CSP: default-src 'none'`; `204` if absent) |
| `GET` | `/_tfb/api/diff?a=/...&b=/...` | Auth, Browse (both sides) | Pure-stdlib diff (`text`/`binary`/`image`, single-fd stability checks, strict CRLF/LF/CR line splitting preserving `U+2028`/`U+2029`/`NEL`/`FF`, `verdict`, `patch_exportable`, `trailing_nl_hunk`, `rev_a`/`rev_b` gap-slice `409 file_changed`) |
| `GET` | `/_tfb/api/text?path=/...&tail=0\|1&snippet=0\|1&mode=edit` | Auth, Browse | Safe UTF-8 preview (`snippet=1` caps `<= 1,024 B`, `<= 10` lines; `can_load_full_edit` signals eligibility to attempt `mode=edit`, not guaranteed UTF-8 validity; 7-colon content `rev` emitted only when `editable=true`) or full-file strict UTF-8 `mode=edit` (`<= 2 MiB`, content-hashed `rev`, blocks leaf symlinks) |
| `POST` | `/_tfb/api/save` | Auth, CSRF, Writable, Entry | Atomic UTF-8 text save requiring a 7-colon content-bound `expected_rev` (or `If-Match`) on all volumes and sizes (`428` when missing/blank, `409 etag_not_revision` on quoted ETags, `409 edit_baseline_required` on 6-colon metadata or 8-colon coarse entry tokens), `O_NOFOLLOW`, ancestor `(st_dev, st_ino)` checks, best-effort `fcntl.flock`, inode/`dir_fd`-tracked staging, secondary-data preservation & read-back verification (`409 secondary_data_unsupported` if unsupported/mismatched), and final pre-`os.replace()` full `stat` + SHA-256 + secondary-data re-verification |
| `POST` | `/_tfb/api/mkdir` | Auth, CSRF, Writable, Entry | Create folder (`{"path", "name"}`); rejects leading/trailing whitespace with `400` |
| `POST` | `/_tfb/api/rename` | Auth, CSRF, Writable, Entry | Symlink-safe rename requiring both `expected_kind` and `expected_rev` (or `If-Match`) (`428` when missing/blank, `409` on mismatch, content-bound on coarse-timestamp volumes `<= 2 MiB`, `409 coarse_timestamp_unverifiable` above cutoff without content `rev`), rejects leading/trailing whitespace (`400`), quoted ETags (`409 etag_not_revision`), pure NFC/NFD aliases on normalizing volumes (`409 conflict`), active upload ancestors (`409 active_upload_in_parent`), and unsupported atomic no-clobber (`409 no_clobber_unsupported`) |
| `POST` | `/_tfb/api/move` | Auth, CSRF, Writable, Entry | Atomic 2-pass validated move with independent case-folding & Unicode-normalization checks, mandatory `expected` (`kind` + `rev`) and `expected_dest_id` (`428` when missing, `409 dest_changed` on mismatch), active-upload ancestor guard (`409 active_upload_in_parent`), locked per-item Pass-2 source/dest revalidation (`completed` / `conflict` / `partial_source_retained` / `unattempted`), strict atomic no-clobber (`409 no_clobber_unsupported` for files, symlinks, and dirs including same-device Move; zero `os.rename()` fallback), unconditional verified cross-device `EXDEV` moves (`rmdir`-only cleanup, secondary-data verification, `retained_sources` on drift, zero `shutil.rmtree(src)`) |
| `POST` | `/_tfb/api/copy` | Auth, CSRF, Writable, Entry | Atomic 2-pass validated copy (Pass-1 nested-FIFO scan, staging auto-rename), verifying supplied `expected` preconditions before tree scan (`C05`), enforcing mandatory `expected` (`kind` + `rev`) and `expected_dest_id` (`428` when missing, `409 dest_changed` on mismatch), verified coherent file copies (`fstat` + size + coarse-volume SHA-256 + secondary-data read-back, `409 file_changed` / `409 secondary_data_unsupported`), and strict no-clobber directory/file publication (`409 no_clobber_unsupported`) |
| `POST` | `/_tfb/api/delete` | Auth, CSRF, Writable, Entry | Batch symlink-safe delete requiring `expected_kind` and `expected_rev` (`428` when missing/blank; dict specs must include `kind`, while bare typed `v1:<kind>:...` string shorthand remains accepted on JSON `/_tfb/api/delete`; legacy `?action=delete` always requires explicit `expected_kind`; coarse-timestamp aware; blocks directories with active uploads via `409 active_upload_in_parent`). Folder deletion verifies root identity and removes all descendants present at execution time (including items added after listing; disclosed in UI) |
| `POST` | `/_tfb/api/upload?path=/...&conflict=rename\|overwrite\|skip` | Auth, CSRF, Writable, Entry | Atomic raw single-file (`X-TFB-Filename`) or multipart upload (incl. `empty_dirs`) with mandatory `X-TFB-Dest-Id` directory identity header (`428 precondition_required` when missing, `409 dest_changed` on mismatch; `Connection: close`); multipart responses include per-part `results`, `failed`, and `submitted_count` (rejecting invalid/symlink targets with `400 invalid_upload_target` and bounded-draining subsequent parts as `unattempted` while keeping zero-drain fast-fail on `428`/backslash/whitespace); inode-keyed staging with `dir_fd` cleanup & ancestor refcounting, atomic no-clobber publication for `skip`/`rename` (`409 no_clobber_unsupported` on linkless volumes lacking `renameat2`/`renameatx_np`); strict POSIX `/` separator rejecting literal `\` and leading/trailing segment whitespace with `400` |
| `POST` | `/_tfb/api/archive` | **Auth, CSRF** *(read-only-safe exception)* | Zero-temp-disk streaming archive for multi-selected `paths` using `build_archive_basename()` and dual `Content-Disposition` headers; preflight refuses POSIX special files (`403 unsupported_archive_member`, `unsupported_entries`), preserves empty dirs after filtering, and verifies per-member `fstat`/`stat`/coarse-SHA-256 coherence |
| `GET`/`HEAD` | `/_tfb/download/<path>` | Auth, Browse | Attachment download with `Accept-Ranges`, `206`/`416`, strong content-hashed `ETag` (`<= 2 MiB`; in-memory snapshot for pinned `If-Match`/`If-Range` requests) / weak `W/` `ETag` (`> 2 MiB`, blocking `304`/`If-Match` `412`/`If-Range` `206` metadata-only reuse), and final-byte-held `fstat`-verified POSIX `os.sendfile()` streaming (atomic pathname replacement serves open fd intact) |
| `GET`/`HEAD` | `/_tfb/raw/<path>` | Auth, Browse | Inline preview with `Range`, strong `If-Match` (`412`), snapshot-pinned `<= 2 MiB` reads, final-byte-held `fstat`-verified streaming, weak `W/` `ETag` (`> 2 MiB`), and strict CSP sandbox |
| `GET`/`HEAD` | `/_tfb/archive/<path>?format=zip\|tar&compress=0\|1` | Auth, Browse | Chunked streaming archive with dual `Content-Disposition` (`filename` + RFC 5987 `filename*`), preflight special-file refusal (`403`), preserved empty dirs after filtering, and per-member fail-loud stability checks |
| `GET` | `/_tfb/ws` | Auth | Scoped RFC 6455 live-sync WebSocket (`hello` with `watch_backend`/`watch_entry_limit`, `watch` / `watch_status`, `changed`, Ping/Pong) |

> **Intentional Read-Only Exception (`POST /_tfb/api/archive`):** In `src/tfb/http_handler.py:161-166`, `_route_post()` dispatches `POST /_tfb/api/archive` after `_check_auth()` and `_check_csrf()` **before** `_check_writable()`, because creating a streaming archive does not mutate disk and multi-file downloads must stay usable under `--read-only`.

> **`Copy curl command` Safety Contract (`C03`):** The UI emits a non-clobbering POSIX shell command (`curl -fL -o` to a `mktemp` file + no-clobber commit via `ln`+`rm` or guarded `mv`) instead of blind `-C -`, preventing unrelated local prefix splicing and `416` exit-`0` false success.

> **Strict Precondition Lock (`Wave 1c`):** Temporary `Wave 1a` compatibility fallbacks are removed. `POST /_tfb/api/save` strictly requires a 7-colon content `rev` on all volumes and sizes (`409 edit_baseline_required` otherwise). Missing `expected_kind` (`rename`, `move`, `delete`, legacy `?action=rename|delete`), missing Copy `expected`, missing `expected_dest_id` (`move`, `copy`), and missing `X-TFB-Dest-Id` (`upload`, legacy `?action=upload`) all fail closed with `428 precondition_required` (after auth, CSRF, read-only, structural `400`/`403`/`404`, and supplied-mismatch `409` checks).

> **Staging, No-Clobber, Copy & Metadata Policy (`Wave 2a` / `Wave 2c` / `Wave 3a`):**
> - **Active staging ownership (`C04`):** `_FS_ACTIVE_STAGING` is paired with `(st_dev, st_ino)` tracking, `dir_fd` (`O_RDONLY | O_DIRECTORY`) cleanup verifying inode match, and active-upload ancestor refcounts blocking TFB Rename/Move/Delete of an active upload's ancestor (`409 active_upload_in_parent`). Listings, search, Copy, and archives (preserving empty-dir entries when only active staging exists) stay isolated even after an external parent rename.
> - **No-clobber publication (`A05`):** Atomic publication chains Linux `renameat2(RENAME_NOREPLACE)` -> macOS `renameatx_np(RENAME_EXCL)` -> POSIX `os.link` + `os.unlink`. `_fs_try_rename_noreplace()` raises `OSError(errno.EXDEV)` directly on cross-device rename rather than returning `False`. When no atomic primitive is supported (e.g., FAT32), `skip`/`rename` uploads, non-overwrite regular-file moves, `copy_tree_staged()` (default `strict_no_clobber=True`, zero `os.rename()` fallback), directory Rename (`rename_dir_no_clobber`), and same-device directory/symlink Move (`move_entry_no_clobber`, zero `os.rename()` fallback as of `Wave 3a`) all fail closed with `409 no_clobber_unsupported` (zero `os.replace()` fallback).
> - **Secondary-data & metadata policy (`C08`):** Pure-stdlib helpers preserve and independently read-back-verify macOS `com.apple.ResourceFork` and safe non-managed xattrs (Linux `user.*`, macOS non-excluded attrs; excluding security/ACL/quarantine/macl/decmpfs/rootless/lastuseddate/genstore keys). Save (including identical-text Save), Copy, and cross-device `EXDEV` Move refuse (`409 secondary_data_unsupported`, `failed_attrs`) before replacement or source deletion if preservation or read-back fails. Explicit `conflict=overwrite` uploads intentionally replace the target file's data stream and secondary data (retaining POSIX `mode & 0o777` and prompting on `nlink > 1`). Copy and `EXDEV` Move align `os.utime` timestamps across standalone files and directory trees; Copy produces independent files (hard-linked siblings are not re-linked); ACLs and ownership are not preserved.
> - **Verified Copy & `rmdir`-only `EXDEV` Move (`C02`, `A03`):** File Copy verifies pre/post `fstat`, exact byte count, second-pass SHA-256 on coarse-timestamp volumes, and secondary-data stability (tree Copy retries at most once; single-file API Copy fails immediately with `409 file_changed`). All cross-device `EXDEV` moves via `_fs_move_exdev_no_clobber()` unconditionally invoke `move_entry_exdev_verified()` (zero `shutil.rmtree(src)` on any `EXDEV` path): each leaf file/symlink is verified against copied `stat`, SHA-256/readlink, and secondary streams before individual `unlink()`, directories are removed via `os.rmdir()` only, and changed/unaccounted source entries remain intact with `409 partial_source_retained` and `retained_sources`.

---

## 4. Direct, Legacy & Error-Handling Routes

- `GET /<dir>` serves the SPA shell hydrated for that directory; `GET /<file>` streams the file directly for `curl`/`wget`.
- Legacy v1 routes `GET /__ws` and `POST /<path>?action=upload|rename|delete` remain routed through the hardened v2 handlers.
- Early-rejected `POST` responses emit `Connection: close` so unread request bodies never corrupt HTTP/1.1 keep-alive framing.
- `FileBrowserHandler` tracks active transfers (`_begin_transfer()` / `_end_transfer()`) to pause the server idle-timeout watchdog during uploads, downloads, mutations, and `conflict=skip` request-body drains.
- **Archive preflight & coherence bounds (`GET /_tfb/archive/*`, `POST /_tfb/api/archive`, `A07`/`A14`):** Before sending HTTP `200`, `preflight_archive_items()` walks selected trees via non-blocking `dirent.stat(follow_symlinks=False)`, probes regular-file readability and `(st_dev, st_ino, st_size, st_mtime_ns, st_ctime_ns)` signatures, refuses standalone or nested POSIX special files (FIFO/socket/device) with `403 unsupported_archive_member` (`unsupported_entries`), and emits empty-directory records whenever staging/symlink filtering leaves a directory with zero eligible entries. Guarantees are **per-member** (not whole-tree point-in-time snapshots): during streaming, member open verifies preflight signature match, every chunk checks `os.fstat(fd)`, and before emitting the final chunk both `os.fstat(fd)`, `fs_path.stat()`, and (on coarse-timestamp volumes `<= 2 MiB`, `allow_probe=False`) second-pass SHA-256 are verified; any drift aborts without a ZIP Central Directory, TAR EOF blocks, gzip trailer, or HTTP chunked `0\r\n\r\n` terminator (`close_connection = True`).

---

## 5. WebSocket & On-Demand `DirectoryWatcher`

- `WebSocketHub` isolates per-client socket writes with a dedicated lock and write timeout, uses `recv_exact()`, caps incoming client frames (`max_ws_frame_bytes = 64 KiB`), and sends periodic server Pings (`ws_ping_interval = 25s`).
- `DirectoryWatcher` is ref-counted and holds **0 OS watches and consumes 0 CPU** when no WebSocket client is connected.
- On Linux it prefers `inotify` via stdlib `ctypes` with automatic `1.5s` `scandir` polling fallback elsewhere; suppresses only registered in-process staging paths, debounces/throttles bursts, suppresses echo events via `mark_internal_change()`, and reports `freshness: "uncertain"` (via `api_list` and WS `watch_status`) when polling hits the `2,000`-entry snapshot limit while `inotify` continues forwarding in-place edits past coarse snapshots.
