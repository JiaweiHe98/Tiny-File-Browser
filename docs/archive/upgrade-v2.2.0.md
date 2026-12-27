# Tiny File Browser — v2.2.0 Upgrade Plan & Design Note

> **Status:** Implemented on `dev` — Verified & Awaiting Release Confirmation (Baseline `v2.1.3` @ `aba14ee` -> `v2.2.0`)  
> **Branching:** Unified permanent `dev` branch -> PR/merge to `main` -> annotated tag `v2.2.0`  
> **Scope:** Smart descriptive multi-item archive naming, Google Drive-style interactive Move/Copy folder picker with atomic 2-pass backend validation, top-layer modal toast host sync + unified button copy feedback + dismissible full 64-char SHA-256 preview bar, toggleable row action menu (`···`), smart right-click context menu (bulk & single-row), on-demand kernel filesystem live watching (Linux `inotify` via stdlib `ctypes` + cross-platform polling fallback), custom styled hover popover for truncated filenames/symlinks/preview titles, viewport-filling fullscreen preview modal with gentle animations across all preview types, and Image Viewer Pro (cursor-anchored zoom, pointer drag-pan, Fit/1:1, toggleable alpha checkerboard, and on-demand pure-stdlib EXIF drawer).  
> **Runtime Policy:** 100% Python standard library at runtime (zero third-party runtime dependencies; adds one lightweight read-only endpoint `GET /_tfb/api/exif` and backwards-compatible `/_tfb/ws` `watch` messages); frontend assets compiled via pinned `esbuild@0.28.2` (`devDependencies` only).

---

## 1. Problem Statement & Empirical Baseline (`v2.1.3`)

### 1.1 Verified Functional, UX & Reliability Issues

Inspection of `v2.1.3` (`aba14ee`) identified nine concrete areas for improvement along with several latent bugs:

1. **Generic `selection.zip` bulk archive naming & frontend/backend mismatch**
   - Locations: [src/tfb/static/app.js](../src/tfb/static/app.js#L1238-L1268), [src/tfb/http_handler.py](../src/tfb/http_handler.py#L983-L1005), [src/tfb/http_handler.py](../src/tfb/http_handler.py#L1006-L1058).
   - [`downloadBulkZip()`](../src/tfb/static/app.js#L1238-L1268) hardcodes `a.download = ... : "selection.zip"` at [L1260](../src/tfb/static/app.js#L1260), ignoring the server's `Content-Disposition` header completely. Repeated multi-item downloads collide on `selection.zip`, `selection (1).zip`, etc., giving no hint of contents or origin folder.
   - [`api_archive_post()`](../src/tfb/http_handler.py#L983-L1005) falls back to `f"{self.root.name or 'files'}-selection"` at [L1003](../src/tfb/http_handler.py#L1003), omitting subfolder context, item summaries, and timestamps.
   - [`_send_archive()`](../src/tfb/http_handler.py#L1028) emits only `filename*=UTF-8''...` without a quoted ASCII `filename="..."` fallback for older HTTP clients and tools such as `curl -OJ`.

2. **Dated text-prompt Copy/Move UX & backend move/copy reliability bugs**
   - Locations: [src/tfb/static/app.js](../src/tfb/static/app.js#L1161-L1179), [src/tfb/http_handler.py](../src/tfb/http_handler.py#L674-L729), [src/tfb/http_handler.py](../src/tfb/http_handler.py#L730-L784).
   - [`moveOrCopyEntries()`](../src/tfb/static/app.js#L1161-L1179) forces raw path typing in `#prompt-dialog` instead of browsing folders visually, and contains a grammar bug at [L1174](../src/tfb/static/app.js#L1174): `` `${verb}d ...` `` renders **`"Copyd 1 item"`** on Copy.
   - **Silent same-folder Move no-op:** [`api_move()`](../src/tfb/http_handler.py#L704-L706) silently skips entries where `target == entry`, returning `count: 0` so the UI displays `"Moved 0 items"` without explanation.
   - **Partial-mutation bug on batch Move/Copy:** Both [`api_move()`](../src/tfb/http_handler.py#L693-L724) and [`api_copy()`](../src/tfb/http_handler.py#L748-L780) validate and mutate entries inside a single loop. On a batch Move where item #1 succeeds and item #2 hits a `409 Conflict` or `400` self-nesting error (or two items from different recursive-search folders share a basename), item #1 is **already moved on disk** while the response reports an error and skips `broadcast_change()`, leaving open tabs out of sync.

3. **Top-layer `dialog::backdrop` obscuring toasts + lacking local copy feedback & SHA-256 inspection**
   - Locations: [src/tfb/static/index.html](../src/tfb/static/index.html#L157-L177), [src/tfb/static/index.html](../src/tfb/static/index.html#L242-L264), [src/tfb/static/app.js](../src/tfb/static/app.js#L1067-L1123), [src/tfb/static/app.js](../src/tfb/static/app.js#L1385-L1400), [src/tfb/static/app.js](../src/tfb/static/app.js#L2156-L2162).
   - Because `<dialog>` opened via `showModal()` lives in the browser's native **Top Layer**, `#floating-dock` / `#toast-container` (`z-index: 35` in normal document flow) always paints **behind** `dialog::backdrop`, dimming and obstructing toasts triggered from `#preview-sha-btn`, `#preview-copy-btn`, `#preview-save-btn`, and any modal error handler.
   - [`showChecksum()`](../src/tfb/static/app.js#L1115-L1123) lacks double-click disabling / loading state while hashing large files, has no stale-response guard if the user closes or switches preview mid-request, never displays the full 64-character digest for manual comparison/copying, and never invalidates cached digests after [`saveTextPreview()`](../src/tfb/static/app.js#L1385-L1400).
   - [`copyText()`](../src/tfb/static/app.js#L1067-L1107) returns `Promise<void>`, so callers cannot distinguish automatic clipboard success (Clipboard API or Tier 1 `execCommand`) from Tier 2 manual read-only modal fallback — risking misleading button confirmation states.

4. **Row action button (`···`) cannot toggle `#row-menu` closed**
   - Locations: [src/tfb/static/app.js](../src/tfb/static/app.js#L1000-L1065), [src/tfb/static/app.js](../src/tfb/static/app.js#L826-L835).
   - Unlike [`openCrumbMenu()`](../src/tfb/static/app.js#L492-L510) (which tracks `activeCrumbAnchor` and `aria-expanded` to toggle closed on re-click), [`openRowMenu()`](../src/tfb/static/app.js#L1005-L1065) never records `activeRowMenuAnchor` or `aria-expanded`. Clicking the same `···` button again merely rebuilds and re-shows the menu instead of dismissing it.

5. **No right-click (`contextmenu`) support on file/folder rows**
   - Location: [src/tfb/static/app.js](../src/tfb/static/app.js#L690-L845).
   - `renderTable()` attaches no `contextmenu` handler to table rows, forcing desktop users to traverse the full row width to the trailing `···` button for single-item or multi-selection actions.

6. **No live detection of external filesystem changes (e.g., SFTP / SSH / scripts)**
   - Locations: [src/tfb/ws.py](../src/tfb/ws.py), [src/tfb/http_handler.py](../src/tfb/http_handler.py#L1274-L1320), [src/tfb/static/app.js](../src/tfb/static/app.js#L1838-L1870), [src/tfb/static/app.js](../src/tfb/static/app.js#L377-L422).
   - `WebSocketHub` currently broadcasts mutations **only** when triggered via Tiny File Browser's own HTTP endpoints; changes made by external SFTP sessions, SSH commands, or background jobs remain invisible until a manual refresh (`r`).
   - **Root-prefix bug ([app.js](../src/tfb/static/app.js#L1854)):** `state.currentPath.startsWith(msg.path + "/")` evaluates `"/dir".startsWith("//")` (`false`) when `msg.path === "/"`, dropping ancestor notifications emitted for the browse root.
   - **External deletion trap ([loadDirectory()](../src/tfb/static/app.js#L377-L422)):** If the currently viewed folder is deleted or renamed externally, `loadDirectory()` displays a 404 error toast and leaves the user stuck displaying stale entries instead of recovering to the nearest surviving ancestor directory.

7. **Unreadable native OS `title` tooltips on long truncated filenames, symlinks & preview titles**
   - Locations: [src/tfb/static/app.js](../src/tfb/static/app.js#L754), [src/tfb/static/app.js](../src/tfb/static/app.js#L1285).
   - Long filenames truncated by CSS ellipsis and symlink targets rely solely on browser-native `title` attributes, which render in tiny OS font sizes, ignore Light/Dark themes, have sluggish hover delays, and handle wrapping poorly.

8. **Fixed-size `#preview-dialog` & hardcoded media height caps (`no fullscreen mode`)**
   - Locations: [src/tfb/static/app.css](../src/tfb/static/app.css#L1098-L1105), [src/tfb/static/app.css](../src/tfb/static/app.css#L1208-L1221).
   - `#preview-dialog` is capped at `max-width: 94vw; height: min(82vh, 820px)` and media/iframes hardcode `max-height: 68vh` / `min-height: 65vh`, with no viewport-filling fullscreen toggle or smooth expansion animation when reading large logs, editing code, viewing PDFs, playing videos, or inspecting high-resolution images.

9. **Basic static `<img>` preview (no zoom, pan, transparency grid, or EXIF metadata)**
   - Location: [src/tfb/static/app.js](../src/tfb/static/app.js#L1302-L1305).
   - Images render as a plain unzoomable `<img src="...">` with no zoom in/out, no cursor-anchored wheel zoom, no drag-to-pan, no Fit / 1:1 toggle, no toggleable transparency checkerboard for white/alpha PNG, SVG, or WebP assets, and no EXIF metadata viewer (dimensions, camera, lens, exposure, capture time, GPS).

### 1.2 `v2.1.3` Artifact & Regression Guard Baseline

Per [CHANGELOG.md](../CHANGELOG.md#L40-L41) and [tests/test_frontend_build_and_http.py](../tests/test_frontend_build_and_http.py#L101-L104):

| Metric | `v2.1.3` Measured | Current Test Ceiling | Remaining Headroom |
| :--- | :---: | :---: | :---: |
| `file_browser.py` disk size | `138,260 B` (`135.0 KB`) | `< 140 KB` (`143,360 B`) | `5,100 B` |
| `file_browser.py` `gzip -9` wire | `47,257 B` (`46.1 KB`) | `< 48 KB` (`49,152 B`) | `1,895 B` |
| Cold SPA shell (`ShellAsset.gzip`) | `22,898 B` (`22.4 KB`) | `< 24 KB` (`24,576 B`) | `1,678 B` |

*(Throughout this document, `KB` denotes binary KiB = `1,024 B`, matching build stats and test assertions.)*

---

## 2. System Architecture & Layering Contracts

### 2.1 Updated Z-Index & Top-Layer Contract

| Layer / Selector | `z-index` / Layer | Notes |
| :--- | :---: | :--- |
| `thead th` | `5` | Sticky table header |
| `.table-shell::before` / `::after` | `6` | Scroll overflow edge shadows |
| `#bulk-bar` | `8` | Contextual selection bar overlaying `<thead>` right of `#select-all` |
| `th.check-cell` | `9` | Sticky top-left corner cell (`left: 0; top: 0`) |
| `#floating-dock` (`#toast-container` + `#upload-status`) | `35` | Bottom-right dock (`right: 16px; bottom: 40px;`; `right: 12px;` at `<= 480px`), strictly above single-line `.app-footer` and beneath floating menus |
| `.dropdown-panel` (`#upload-more-panel`, `#conflict-panel`, `#row-menu`, `#crumb-menu`) | `40` | All dropdowns, `···` toggle menus, and right-click context menus |
| `#name-tooltip` (outside modals) | `45` | Custom hover popover for truncated table filenames and symlink targets (`pointer-events: none`) |
| `#drop-zone` | `50` | Full-viewport drag-and-drop overlay |
| `<dialog class="modal">` (`#preview-dialog`, `#picker-dialog`, `#prompt-dialog`, `#confirm-dialog`, `#help-dialog`) | Native Top Layer | Above all normal-flow elements |
| `#toast-container.in-modal` | `20` inside topmost open `<dialog>` | Dynamically reparented into the topmost open `<dialog>` (`position: fixed; right: 16px; bottom: 16px;`; `12px` at `<= 480px`), painting in the Top Layer strictly above `::backdrop` and modal content; returned to `#floating-dock` on modal close |
| `#name-tooltip.in-modal` | `25` inside topmost open `<dialog>` | Reparented cleanly when hovering a truncated `#preview-title`, painting strictly above `::backdrop` and modal content; returned to `document.body` on hide |

### 2.2 On-Demand External Filesystem Watcher Dataflow

```text
+----------------------------------------------------------------------------+
| Browser Tab                                                                |
|   on WS open & after loadDirectory() -> {"type": "watch", "path": "/dir"}  |
+-------------------------------------+--------------------------------------+
                                      | RFC 6455 WebSocket (/_tfb/ws)
                                      v
+----------------------------------------------------------------------------+
| FileBrowserHandler.handle_websocket()                                      |
|   client text frame (opcode == 1) -> server.fs_watcher.set_client_watch()  |
|   on disconnect (finally)         -> server.fs_watcher.remove_client()     |
+-------------------------------------+--------------------------------------+
                                      |
                                      v
+----------------------------------------------------------------------------+
| DirectoryWatcher (src/tfb/watcher.py — 100% Python stdlib)                 |
|   Ref-counted active dirs + ancestor chain up to --root (0 watches idle)   |
|   • Linux:   inotify via ctypes.CDLL(None) + select() + self-pipe wakeup   |
|   • Fallback: 1.5s os.scandir() fingerprint polling (macOS/Windows/ENOSPC) |
|   • Filters .tfb-tmp-* temp files                                          |
|   • 200ms debounce (structural) / 1.0s throttle (IN_MODIFY) + CLOSE_WRITE  |
|   • Fingerprint dedup + suppress self-mutations via mark_internal_change() |
+-------------------------------------+--------------------------------------+
                                      |
                                      v
+----------------------------------------------------------------------------+
| WebSocketHub.broadcast()                                                   |
|   {"type": "changed", "action": "external" | "external_removed",           |
|    "path": "/dir", "client_id": ""}                                        |
+-------------------------------------+--------------------------------------+
                                      |
                                      v
+----------------------------------------------------------------------------+
| Browser Sync Handler (src/tfb/static/app.js)                               |
|   • Folder changed -> loadDirectory(currentPath, { preserveScroll: true,   |
|     fromSync: true }) (keeps preview editor buffer; invalidates stale      |
|     SHA-256 and EXIF caches)                                               |
|   • Current/ancestor folder deleted -> walk up to surviving parent via     |
|     history.replaceState + recovery toast                                  |
+----------------------------------------------------------------------------+
```

### 2.3 Cold-Start Performance Proof (WireGuard TCP Window Analysis)

Growth in single-file bundle size is acceptable only as long as **first-load latency stays effectively unchanged**:

| Path / Metric | `v2.1.3` Baseline | `v2.2.0` Projected | Real-World Impact |
| :--- | :---: | :---: | :--- |
| CLI launch (`curl --compressed ... \| python3 -`) | `46.1 KB` | `~58–61 KB` (`+12–15 KB`) | `< 15ms` transfer delta on `10 Mbps+` links; Python compile `< 3ms`; `DirectoryWatcher` starts with `0` watches / `0` dir scans (`0ms`) |
| Browser cold boot RTTs | `2 RTTs` | **`2 RTTs`** | Unchanged: `GET /` -> `GET /_tfb/api/list?path=/&include_info=1`. `GET /_tfb/api/exif` is 100% lazy on-demand; WS `watch` runs asynchronously post-render |
| Cold `ShellAsset.gzip` vs WireGuard `MTU 1420` | `22.4 KB` | `~28–30 KB` | Over WireGuard (`MTU 1420`), `initcwnd` (10 MSS) `~13.8 KB` and 2nd congestion window cumulative capacity `~41.4 KB`. Both `v2.1.3` and `v2.2.0` land in the **exact same 2nd congestion window -> `0` extra TCP RTTs** |
| Warm reload (`If-None-Match`) | `0 B` (`304`) | **`0 B` (`304`)** | Unchanged |
| JS parse + initial DOM overhead | `~50 KB` min JS | `~70 KB` min JS | V8 parse `~2–4ms`; `#name-tooltip` is an `O(1)` singleton; picker, image stage & EXIF drawer mount lazily |

**Hard ceiling:** Keeping `ShellAsset.gzip` strictly **`< 34 KB`** (`34,816 B`) preserves comfortable safety margin below the `~38–41 KB` 3rd-window cliff over WireGuard links.

### 2.4 Code Modularization & Maintainability Architecture

#### Frontend Source Split (`src/tfb/static/js/` & `src/tfb/static/css/`)
Appending nine major features onto the existing 2,334-line `src/tfb/static/app.js` would push it to `~3,500–3,800` lines (`~145 KB`), increasing regression risk across sessions. Split sources into small, deterministic, ordered modules while preserving **zero-build dev mode** and **single-shell production output**:

- **JS modules (`src/tfb/static/js/`):**
  1. `01-core.js` — constants, `state`, DOM cache (`el`), API helpers, `openModalStack`, `syncToastHost()`, `openPrompt()` / `openConfirm()`, `copyText()` returning `Promise<boolean>`, `WeakMap`-backed `flashButtonCopied()` / `resetButtonFeedback()`.
  2. `02-tooltip.js` — singleton `#name-tooltip`, selective truncation/symlink trigger, `data-saved-title` suppression/restoration, `.in-modal` Top-Layer hosting.
  3. `03-table.js` — `loadDirectory()` + `fromSync` ancestor recovery, recursive search, breadcrumbs & address bar, `renderTable()`, selection & `#bulk-bar`, `renderFooter()`, scroll overflow cues, column resizers.
  4. `04-menus.js` — toggleable `···` `#row-menu`, smart right-click context menu (`Shift+Right-Click` passthrough, bulk & single-row), unified dropdown controller.
  5. `05-picker.js` — Google Drive-style `#picker-dialog`, inline `+ New folder`, `Ctrl+L` path edit, live validation matrix, dialog-scoped keyboard nav, fixed `"Copied"` / `"Moved"` toasts.
  6. `06-preview.js` — `#preview-dialog`, fullscreen + 2-stage `Escape`, text viewer/editor, `#preview-sha-bar`, Image Viewer Pro (zoom/pan/Fit/1:1/alpha grid) + EXIF drawer, dialog-scoped shortcuts.
  7. `07-uploads.js` — collapsible upload dock, FIFO queue, `createEmptyDirs()`, drag/drop, clipboard paste, `downloadBulkZip()` + `parseContentDispositionFilename()`, CRUD triggers.
  8. `08-boot.js` — WebSocket live sync + `watch` subscription + root-prefix fix, theme toggle, global shortcuts, 2-RTT bootstrap.
- **CSS stylesheets (`src/tfb/static/css/`):**
  1. `01-tokens-base.css` — Light/Dark tokens (incl. `--ok-soft` and alpha checkerboard tones), reset, buttons, icons, dropdown system.
  2. `02-layout-table.css` — header, address bar, toolbar, `#table-shell`, `#bulk-bar`, table, `.menu-open`, footer, `#floating-dock`, `#upload-status`, `#drop-zone`.
  3. `03-modals-preview.css` — all `<dialog>` modals, `#picker-dialog`, `#preview-dialog` + `.is-fullscreen` + `.modal-window-controls` + `#preview-sha-bar` + `.preview-body.is-image-mode` + Image Viewer Pro + EXIF drawer, `#name-tooltip`, `#toast-container.in-modal`, responsive `@media` & `prefers-reduced-motion`.
- **Shared assembly pipeline:** Both [src/tfb/assets.py](../src/tfb/assets.py) (dev mode: zero build step, multi-file `(mtime_ns, size)` live-reload cache key, wraps `sorted(js/*.js)` in a single IIFE) and [scripts/build.py](../scripts/build.py) (production: pipes assembled CSS & single-IIFE JS through pinned `esbuild@0.28.2` for cross-module minification/mangling) consume the exact same deterministic `sorted()` module order. Legacy `src/tfb/static/app.js` and `app.css` are retired once replaced, keeping `render_shell_html()` unchanged.

#### Backend Thin-Router Discipline & Flat-Namespace Safety
- Keep [src/tfb/http_handler.py](../src/tfb/http_handler.py) as a thin HTTP/auth/CSRF/JSON/broadcast router.
- Delegate domain logic to dedicated modules:
  - [src/tfb/archive.py](../src/tfb/archive.py) — smart descriptive archive naming (`build_archive_basename()`).
  - `src/tfb/exif.py` *(new)* — bounded pure-stdlib EXIF & image dimension extraction.
  - `src/tfb/watcher.py` *(new)* — on-demand Linux `inotify` / `1.5s` polling watcher.
  - [src/tfb/fs.py](../src/tfb/fs.py) — atomic 2-pass `plan_move_operations()` and `plan_copy_operations()` helpers.
- Because [scripts/build.py](../scripts/build.py) concatenates every module in `MODULE_ORDER` into a single standalone namespace inside `file_browser.py`, prefix all module-private helpers/constants uniquely (`_ARCHIVE_*`, `_EXIF_*`, `_WATCH_*`, `_IN_*`) and keep stdlib import aliases uniform across modules (e.g., `import datetime as _dt`).

---

## 3. Detailed Component Design

### 3.1 Smart Descriptive Multi-Item Archive Naming

#### Design Goals
- Keep single-item downloads clean and unchanged (`docs.zip`, `report.pdf.zip`).
- Make multi-item archive names immediately tell the user **where** they came from, **what** is inside, **how many** items were selected, and **when** they were downloaded — preventing silent collisions while staying safe across Linux, macOS, and Windows filesystems.
- Make the **backend the single source of truth**, covering `.zip`, `.tar`, and `.tar.gz` downloads consistently for both browsers and CLI clients (`curl -OJ`).

#### Backend Naming Helpers (`src/tfb/archive.py`)
1. **`_sanitize_archive_token(raw: str, max_len: int) -> str`**
   - Strips ASCII control characters (`\x00-\x1f`, `\x7f`) and OS-forbidden filename characters (`<>:"/\|?*`).
   - Collapses consecutive whitespace and separator runs into single hyphens (`-`).
   - Strips leading/trailing `.`, `-`, and `_`.
   - Preserves Unicode letters/digits (e.g., CJK, accented Latin) cleanly.
   - Truncates to `max_len` without breaking valid code points, stripping trailing separators after truncation.

2. **`build_archive_basename(root: Path, targets: list[Path], now: datetime | None = None) -> str`**
   - **Single target (`len(targets) == 1`):**
     - If `targets[0].resolve() == root.resolve()`, return `root.name or "root"`.
     - Otherwise return `targets[0].name` (preserving existing `docs.zip` and `report.pdf.zip` behavior).
   - **Multiple targets (`len(targets) >= 2`):**
     - **Deterministic ordering:** Sort targets by `(not p.is_dir(), p.name.lower(), str(p).lower())` so naming never depends on checkbox click order.
     - **Context segment (`context`, max `24` chars):** Compute the lowest common ancestor directory across all targets' parent directories (`os.path.commonpath`), clamped to `root`. If that resolves to `root`, use `root.name or "files"`. Sanitize with `_sanitize_archive_token()`.
     - **Item token extraction:** Directories keep their full `name` (so `v2.1` is not truncated to `v2`); files use `Path(name).stem` (falling back to `name` when stripping leading dots yields an empty stem, e.g., `.env` -> `env`).
     - **Items segment (`items_part`):**
       - `n == 2`: extract `t1` and `t2` (each max `18` chars). If both are non-empty, distinct case-insensitively (`t1.lower() != t2.lower()`), and `len(t1) + len(t2) + 1 <= 28`, use `f"{t1}_{t2}"`. Otherwise use `f"{t1}+1more"` (fallback `"2-items"` if `t1` is empty).
       - `n >= 3`: extract `t1` (max `22` chars) -> `f"{t1}+{n - 1}more"` (fallback `f"{n}-items"` if `t1` is empty).
     - **Timestamp segment (`stamp`):** `(now or datetime.now()).strftime("%Y%m%d-%H%M")` (server local time, matching `fs.format_time()`). Parameter `now` allows deterministic unit testing.
     - **Hard length cap (`<= 80` chars):** Join non-empty `[context, items_part, stamp]` with `_`. If the result exceeds `80` characters, trim `context` first (down to `0` if extreme) and then the leading item token — **never** truncating `+{k}more` or `_{stamp}`.

| Scenario | Selected Targets | Generated Archive Name (`.zip`) |
| :--- | :--- | :--- |
| Single root download | `/` (root `workspace`) | `workspace.zip` |
| Single folder | `/docs` | `docs.zip` |
| Single file | `/report.pdf` | `report.pdf.zip` |
| 2 short distinct items | `/reports/q1.pdf`, `/reports/q2.pdf` | `reports_q1_q2_20261225-1930.zip` |
| 2 long items | `/reports/annual-financial-summary.pdf`, `/reports/executive-deck-final.pptx` | `reports_annual-financial-s+1more_20261225-1930.zip` |
| 5 items in subfolder | `/reports/q1.pdf` + 4 more | `reports_q1+4more_20261225-1930.zip` |
| Recursive search across dirs | `/logs/a/err.log`, `/logs/b/out.log`, `/logs/c/sys.log` | `logs_err+2more_20261225-1930.zip` |
| Duplicate basenames across dirs | `/a/notes.txt`, `/b/notes.txt` (under `proj`) | `proj_notes+1more_20261225-1930.zip` |
| Unicode filenames | `/资料/季度报告.pdf`, `/资料/预算表.xlsx` | `资料_季度报告_预算表_20261225-1930.zip` |

#### HTTP Header & Frontend Parsing (`src/tfb/http_handler.py`, `src/tfb/static/app.js`)
- Update [`api_archive_post()`](../src/tfb/http_handler.py#L1003) and [`handle_archive_get()`](../src/tfb/http_handler.py#L980) to call `build_archive_basename()`.
- Update [`_send_archive()`](../src/tfb/http_handler.py#L1024-L1028) to emit dual `Content-Disposition` parameters:
  - `ascii_fallback`: ASCII-safe variant replacing non-ASCII / quote / backslash chars with `_` (falling back to `"archive"` if empty).
  - Header value: `f'attachment; filename="{ascii_fallback}{ext}"; filename*=UTF-8\'\'{filename_encoded}'`.
- Add `parseContentDispositionFilename(header)` in [`src/tfb/static/app.js`](../src/tfb/static/app.js) (preferring RFC 5987 `filename*=` with `decodeURIComponent`, falling back to quoted/unquoted `filename=`).
- Update [`downloadBulkZip()`](../src/tfb/static/app.js#L1256-L1264) to derive `a.download` from `parseContentDispositionFilename(resp.headers.get("Content-Disposition") || "")`, using a safe dynamic fallback (`archive.zip`) only if the header is somehow absent. **Zero** `"selection.zip"` literals remain in `src/tfb/static/app.js`.

---

### 3.2 Google Drive-Style Interactive Move / Copy Folder Picker & Atomic 2-Pass Backend Validation

#### Backend Atomic 2-Pass Validation (`src/tfb/fs.py`, `src/tfb/http_handler.py`)
Extract reusable Pass-1 planning helpers (`plan_move_operations()` and `plan_copy_operations()`) into [src/tfb/fs.py](../src/tfb/fs.py) so [src/tfb/http_handler.py](../src/tfb/http_handler.py) stays a thin HTTP/auth/CSRF/JSON/broadcast layer. Refactor both [`api_move()`](../src/tfb/http_handler.py#L674-L729) and [`api_copy()`](../src/tfb/http_handler.py#L730-L784) into strict **Pass 1 (validate all) -> Pass 2 (mutate & broadcast)** pipelines:

1. **`api_move()`:**
   - **Pass 1 (pre-validate every source before touching disk):**
     - Resolve `entry` via `resolve_entry_path()`; reject outside-root (`403`), browse root (`400`), or missing non-symlink (`404`).
     - Reject moving a real directory (`not entry.is_symlink() and entry.is_dir()`) into itself or any descendant (`400`).
     - Compute `target = dest_dir / entry.name`. Skip exact no-ops (`target == entry`).
     - Reject if `target` already exists or is a symlink (`409 Conflict`).
     - **Intra-batch duplicate basename guard:** Track `planned_targets: set[Path]`; if two distinct sources (e.g., `/a/notes.txt` and `/b/notes.txt` from recursive search) map to the same destination path, return `409 Conflict` (`f"duplicate item name '{entry.name}' in selection"`) **before** moving anything.
   - **Pass 2 (execute & reliably notify):**
     - Perform `shutil.move()` for each validated `(entry, target)` pair inside `try / finally`.
     - Record `touched_parents` and call `self.broadcast_change("move", parent)` in `finally` whenever `len(moved) > 0`, ensuring partial OS errors never leave WebSocket clients stale.
     - Note: if every item was a no-op (`target == entry`), return `{"ok": True, "moved": [], "count": 0}`.
2. **`api_copy()`:**
   - **Pass 1 (pre-validate every source):**
     - Resolve via `resolve_entry_path()`; reject outside-root (`403`), browse root (`400`), missing non-symlink (`404`), real dir-into-self/descendant (`400`), and unsupported special file types (`not is_symlink and not is_dir and not is_file`, `400`).
   - **Pass 2 (execute & reliably notify):**
     - Use `unique_path(dest_dir / entry.name)` so copying into the same directory (or duplicate basenames across recursive search results) cleanly creates `name (1).ext`.
     - Broadcast `dest_dir` in `finally` whenever `len(copied) > 0`.

*(Zero new backend HTTP endpoints are needed for the picker: folder browsing reuses `GET /_tfb/api/list?path=...` and inline folder creation reuses `POST /_tfb/api/mkdir`.)*

#### Frontend DOM (`src/tfb/static/index.html`)
Add `<dialog id="picker-dialog" class="modal picker-modal">` immediately after `#confirm-dialog`:

```html
<!-- Interactive Move / Copy Folder Picker Dialog -->
<dialog id="picker-dialog" class="modal picker-modal">
    <div class="modal-header">
        <div class="modal-title-group">
            <strong id="picker-title">Move</strong>
            <span id="picker-subtitle" class="muted-meta"></span>
        </div>
        <button class="icon-button" id="picker-cancel-x" type="button" aria-label="Close">&times;</button>
    </div>
    <div class="picker-toolbar">
        <div class="address-bar picker-address-bar" id="picker-address-bar">
            <button class="address-btn back-button" id="picker-up-btn" type="button" disabled title="Up one folder" aria-label="Up one folder">
                <svg class="ui-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 12.5V3.75M4.25 7.25L8 3.5L11.75 7.25"/></svg>
            </button>
            <div class="path-region" id="picker-path-region">
                <nav class="path" id="picker-breadcrumbs" aria-label="Destination folder"></nav>
                <form class="path-edit-form" id="picker-path-form" hidden>
                    <input class="path-edit-input" id="picker-path-input" type="text" spellcheck="false" autocomplete="off" aria-label="Go to destination path">
                </form>
            </div>
            <button class="address-btn" id="picker-path-edit-btn" type="button" title="Edit path (Ctrl+L)" aria-label="Edit destination path">
                <svg class="ui-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11.5 2.5l2 2L5 13H3v-2l8.5-8.5z"/></svg>
            </button>
        </div>
        <button class="button compact-btn" id="picker-mkdir-btn" type="button" title="Create new folder here">+ New folder</button>
    </div>
    <form id="picker-mkdir-form" class="picker-mkdir-bar" hidden>
        <input id="picker-mkdir-input" class="text-input" type="text" placeholder="New folder name" autocomplete="off" aria-label="New folder name">
        <button class="button compact-btn primary" id="picker-mkdir-submit" type="submit">Create</button>
        <button class="button compact-btn" id="picker-mkdir-cancel" type="button">Cancel</button>
    </form>
    <div id="picker-list-wrap" class="picker-list-wrap" role="listbox" aria-label="Folders">
        <div id="picker-list" class="picker-list"></div>
    </div>
    <div id="picker-status" class="picker-status" hidden aria-live="polite"></div>
    <div class="modal-footer picker-footer">
        <span id="picker-dest" class="muted-meta picker-dest"></span>
        <div class="picker-footer-actions">
            <button class="button" id="picker-cancel-btn" type="button">Cancel</button>
            <button class="button primary" id="picker-submit-btn" type="button">Move here</button>
        </div>
    </div>
</dialog>
```

#### CSS (`src/tfb/static/app.css`)
- `.picker-modal`: `width: min(540px, 94vw); max-height: min(82vh, 600px);`, with `.picker-modal[open] { display: flex; flex-direction: column; }`.
- `.picker-toolbar`: `display: flex; align-items: center; gap: 8px; padding: 10px 14px; border-bottom: 1px solid var(--line);`.
- `.picker-mkdir-bar`: `display: flex; align-items: center; gap: 6px; padding: 8px 14px; background: var(--surface-soft); border-bottom: 1px solid var(--line);` (keeps input `min-width: 0; flex: 1 1 auto;`).
- `.picker-list-wrap`: `flex: 1 1 auto; min-height: 180px; max-height: 320px; overflow: auto; padding: 6px;`, reusing the same rounded thin scrollbar styling as `.table-wrap`.
- `.picker-row`: flex row with `.item-icon.icon-dir`, truncating name, optional `.tag-pill` (`link`, `Selected`), and trailing `.picker-enter-btn` (`›`) button (`flex: 0 0 auto;`). States: `:hover` (`--surface-soft`), `.is-selected` (`--accent-soft` + `--accent` border/text), `.is-disabled` (`opacity: 0.52; cursor: not-allowed;`).
- `.picker-status`: compact status strip (`padding: 7px 14px; border-top: 1px solid var(--line); font-size: 12px;`) styled by `.info` (`--muted`), `.warn` (`--warn` / `--warn-soft`), `.error` (`--danger` / `--danger-soft`).
- `.picker-footer`: `justify-content: space-between; align-items: center; gap: 10px;` with `.picker-dest` truncating cleanly (`min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;`) and `.picker-footer-actions { display: flex; gap: 8px; flex: 0 0 auto; }` so long destination names never push buttons out of view.
- `#picker-submit-btn`: `max-width: 210px; overflow: hidden; text-overflow: ellipsis;`.
- At `@media (max-width: 480px)`: stack `.picker-footer` (`flex-direction: column; align-items: stretch;`) with right-aligned action buttons and keep `.picker-toolbar` compact so `360px` viewports stay strictly free of horizontal overflow.

#### JS Interaction & Validation Rules (`src/tfb/static/app.js`)
- **Initial location:** Open at the lowest common parent directory of `paths` (for normal single-directory browsing this equals `state.currentPath`). Guard concurrent `loadPickerDir()` fetches with a monotonic `pickerReqId`.
- **Listed entries:** Display only navigable folders (`e.is_dir && !e.broken && !e.escaped`, honoring `state.showHidden`; show `"No subfolders here"` when empty). Separately retain `allChildNames = new Set(data.entries.map((e) => e.name))` for real-time Move collision checks against files as well as folders.
- **Google Drive desktop selection + touch ergonomics:**
  - **Single click** on an enabled folder row selects it as `selectedPath` (re-clicking the selected row or clicking empty space inside `#picker-list-wrap` deselects, reverting target destination to `browsePath`).
  - **Double click** on an enabled folder row **or single click on the trailing `›` button** navigates into that folder (`loadPickerDir(entry.path)`), keeping mobile/touch navigation effortless.
  - **Dynamic primary CTA:** When no subfolder is selected -> **`Move here` / `Copy here`**; when a subfolder is selected -> **`Move to "<name>"` / `Copy to "<name>"`** (with full path in `title` and `#picker-dest`).
- **Inline `+ New folder`:** Toggles `#picker-mkdir-form` open (no stacked modal), focuses `#picker-mkdir-input`, submits to `POST /_tfb/api/mkdir` for `browsePath`. On success, refreshes `browsePath` and **auto-selects** the newly created folder so a single confirmation click moves/copies directly inside it. On conflict/error, displays the error inline in `#picker-status` while keeping the input focused.
- **Toggleable manual path input:** Clicking empty space in `#picker-path-region`, clicking `#picker-path-edit-btn`, or pressing `Ctrl+L` (`Cmd+L`) inside `#picker-dialog` toggles `#picker-path-form`. Submitting normalizes via `normalizeInputPath()` and calls `loadPickerDir(target)`. Invalid or non-directory paths display an inline error in `#picker-status` without closing the dialog.
- **Live validation matrix:**

| Condition | Move | Copy | UI Behavior |
| :--- | :---: | :---: | :--- |
| Destination is a selected **real** folder (`kind === "dir"`) or any descendant | Blocked | Blocked | Row marked `Selected` & `.is-disabled`; if reached via manual path input, submit disabled + `"Cannot move/copy a folder into itself"` |
| Selected item is a valid **symlink to dir** (`kind === "symlink"`) | Allowed as target check (not treated as moving real dir into itself) | Allowed | Matches backend `not entry.is_symlink() and entry.is_dir()` semantics |
| All sources already reside in destination (`parent === dest`) | Blocked | **Allowed** | Move disables submit + `"Already in this folder"`; Copy proceeds and server appends ` (1)` |
| Two sources share the same basename (e.g., recursive search) | Blocked | Allowed | Move disables submit + `"Duplicate item names in selection"` |
| Destination is currently loaded `browsePath` and `allChildNames` contains any moved item's name | Blocked | Allowed | Move disables submit + `'"<name>" already exists in this folder'` |
| Selected child folder not yet expanded hits backend `409 Conflict` | Server error | N/A | Keep `#picker-dialog` open and display the server error inline in `#picker-status` |

- **Keyboard navigation & layered `Escape` (bound directly on `el.pickerDialog`):**
  - Bind `keydown` directly on `el.pickerDialog` (with `inInput` guard) so shortcuts work cleanly without bypassing global `hasOpenModal()` isolation or bleeding into stacked modals.
  - `ArrowDown` / `ArrowUp` move selection across enabled subfolder rows (scrolling into view); `ArrowRight` enters the selected folder; `Backspace` (outside text inputs) navigates up to parent; `Ctrl+L` / `Cmd+L` opens path editing.
  - Layered `Escape` handling: ① close `#picker-mkdir-form` if open -> ② exit `#picker-path-form` edit mode if active -> ③ close `#picker-dialog` without clearing `state.selected`.
- **Modal registration & grammar fix:**
  - Register `el.pickerDialog` in [`hasOpenModal()`](../src/tfb/static/app.js#L220-L227), in [`copyText()`](../src/tfb/static/app.js#L1077)'s topmost-dialog host lookup, and in the global modal stack.
  - Replace the `"Copyd"` bug at [app.js#L1174](../src/tfb/static/app.js#L1174) with `"Moved N item(s) to <dest>"` / `"Copied N item(s) to <dest>"`.

---

### 3.3 Global Top-Layer Modal Toast Sync, Unified Button Copy Feedback & Dismissible Preview SHA-256 Bar

#### Top-Layer Toast Host Sync (`src/tfb/static/app.js`, `src/tfb/static/app.css`)
- Maintain an `openModalStack` array (or ordered check synchronized via `syncToastHost()`) covering all 5 `<dialog>` elements (`previewDialog`, `pickerDialog`, `promptDialog`, `confirmDialog`, `helpDialog`).
- Add helper `getTopOpenDialog()` returning the topmost currently open `<dialog>` (falling back to checking DOM open state in stacking order).
- Inside `syncToastHost()`:
  - When a `<dialog>` is open, append `el.toastContainer` to that `<dialog>` and add class `.in-modal`:
    ```css
    .toast-container.in-modal {
        position: fixed;
        right: 16px;
        bottom: 16px;
        z-index: 20;
        pointer-events: none;
    }
    @media (max-width: 480px) {
        .toast-container.in-modal { right: 12px; bottom: 12px; }
    }
    ```
    Because `dialog.modal` has no `transform` and no `overflow: hidden`, `position: fixed` pins toasts cleanly to the viewport bottom-right **without** expanding `dialog.scrollWidth`, while placing `#toast-container` inside the active `<dialog>` promotes it into the Top Layer **strictly above `::backdrop` and modal contents**.
  - Attach a `close` event listener to every `<dialog>` so closing a modal immediately calls `syncToastHost()`, returning `#toast-container` either to the next open `<dialog>` below it or back as the **first child of `#floating-dock`** (above `#upload-status`). Any active toast continues its remaining `3.4s` timer smoothly with zero loss or layout shift.
  - Also call `syncToastHost()` at the start of `toast()` before appending the new toast node, guaranteeing correct placement even for dialogs opened directly via `.showModal()`.
  - Existing `#toast-container .toast` selectors and `v2.1.3` zero-collision dock invariants remain completely unchanged.

#### Unified In-Button Copy Feedback (`src/tfb/static/app.js`, `src/tfb/static/app.css`)
- Update [`copyText(text, successMsg)`](../src/tfb/static/app.js#L1067-L1107) to return `Promise<boolean>`:
  - `true` when `navigator.clipboard.writeText()` succeeds or Tier 1 `execCommand("copy")` succeeds.
  - `false` when it falls back to the Tier 2 manual read-only `#prompt-dialog` (ensuring buttons do **not** falsely display `✓ Copied` when automatic copy failed).
- Add semantic theme tokens and button success styles in `src/tfb/static/app.css`:
  ```css
  :root { --ok-soft: #e7f6ed; }
  :root[data-theme="dark"] { --ok-soft: #153022; }
  .button.is-copied,
  .address-btn.is-copied {
      color: var(--ok);
      border-color: var(--ok);
      background: var(--ok-soft);
  }
  .button.is-copied:hover,
  .address-btn.is-copied:hover {
      background: var(--ok-soft);
      color: var(--ok);
  }
  ```
- Implement `WeakMap`-backed helpers `flashButtonCopied(btn, { label = "✓ Copied", iconHtml = "", duration = 1800 })` and `resetButtonFeedback(btn)`:
  - Stores each button's original markup (`innerHTML`), `disabled` state, and pending reset timer so rapid repeated clicks safely restart the timer without corrupting the original label.
  - Reused across every copy entry point (including the new EXIF drawer in §3.9):
    1. **`#preview-sha-btn`:** `disabled = true`, text `"Hashing..."` -> on auto-copy success, green `.is-copied` **`"✓ Copied"`** for `2000ms` -> restores `"SHA-256"`.
    2. **`#preview-copy-btn`:** on auto-copy success, green `.is-copied` **`"✓ Copied"`** for `1800ms` -> restores `"Copy"`.
    3. **`#preview-sha-copy-btn`:** on auto-copy success, green `.is-copied` **`"✓ Copied"`** for `1800ms` -> restores `"Copy"`.
    4. **`#copy-path-btn`:** on auto-copy success, swaps icon to a crisp green checkmark SVG with `.is-copied` for `1800ms` -> restores copy icon SVG.
    5. **EXIF drawer `"Copy GPS"` / `"Copy all"` buttons (§3.9):** on auto-copy success, green `.is-copied` **`"✓ Copied"`** for `1800ms`.

#### Dismissible Full 64-Char SHA-256 Bar (`src/tfb/static/index.html`, `src/tfb/static/app.css`, `src/tfb/static/app.js`)
- Insert `#preview-sha-bar` inside `#preview-dialog` directly below `#preview-notice` and above `#preview-body`:
  ```html
  <div id="preview-sha-bar" class="preview-sha-bar" hidden>
      <span class="preview-sha-label">SHA-256</span>
      <code id="preview-sha-value" class="preview-sha-value"></code>
      <button class="button compact-btn" id="preview-sha-copy-btn" type="button">Copy</button>
      <button class="icon-button preview-sha-close-btn" id="preview-sha-close-btn" type="button" title="Hide checksum" aria-label="Hide checksum">&times;</button>
  </div>
  ```
- Styling: subtle `--surface-soft` background with bottom hairline border; `.preview-sha-value` uses monospace `12px`, `user-select: all`, `min-width: 0; flex: 1 1 auto; overflow-x: auto; white-space: nowrap;` on desktop and `overflow-wrap: anywhere; white-space: normal;` at `<= 680px` so the full 64-hex string stays selectable without overflowing mobile screens.
- Race protection, caching & invalidation:
  - State fields: `state.previewShaPath = ""`, `state.previewShaDigest = ""`, `previewShaReqId = 0`.
  - Increment `previewShaReqId` on every request, `openPreview()`, `closePreview()`, and `saveTextPreview()`. Discard any async checksum response whose captured ID no longer matches or whose `entry.path !== state.previewEntry?.path`.
  - **Cache hit:** Clicking `#preview-sha-btn` again on the same unmodified file reuses `state.previewShaDigest`, reveals `#preview-sha-bar` (if dismissed), copies to clipboard, and flashes **`✓ Copied`** with zero extra server I/O.
  - **Invalidation:** Cleared automatically in `openPreview()`, `closePreview()`, `saveTextPreview()`, and when WebSocket live sync detects that the currently previewed file's `size` or `mtime` changed on disk.
  - **Noise reduction:** `#preview-sha-btn` omits the redundant `"Computing SHA-256..."` toast (since the button itself shows `"Hashing..."`); invoking `SHA-256 checksum` from `#row-menu` keeps the progress toast.

---

### 3.4 Toggleable `···` Row Action Menu (`src/tfb/static/app.js`, `src/tfb/static/app.css`)
- Track `activeRowMenuAnchor = null` and `activeRowMenuTr = null`.
- On each row's `···` button in [`renderTable()`](../src/tfb/static/app.js#L826-L835), add `moreBtn.setAttribute("aria-haspopup", "menu")` and `moreBtn.setAttribute("aria-expanded", "false")`.
- At the top of `openRowMenu(entry, anchor, tr)`:
  - If `activeRowMenuAnchor === anchor && !el.rowMenu.hidden`, call `closeRowMenu()` and return immediately (mirroring [`openCrumbMenu()`](../src/tfb/static/app.js#L503-L510)).
- In `closeRowMenu()`: reset `activeRowMenuAnchor`'s `aria-expanded` to `"false"`, remove `.menu-open` from `activeRowMenuTr`, clear both references, and hide/empty `#row-menu`.
- In `app.css`: add `tbody tr.menu-open { background: var(--surface-soft); }` and `tbody tr.selected.menu-open { background: var(--accent-soft); }` so the active row stays visually anchored while its menu is open.

---

### 3.5 Smart Right-Click Context Menu (`src/tfb/static/app.js`)
- Attach a `contextmenu` listener on each **data** `<tr>` row in `renderTable()` (never on empty-folder placeholder rows, `<thead>`, toolbar, inputs, textareas, or `#preview-dialog` content).
- **Power-user native menu escape hatch:** `if (ev.shiftKey) return;` lets `Shift + Right-Click` show the browser's native context menu (e.g., Inspect Element, Open Link in New Tab).
- Otherwise `ev.preventDefault(); ev.stopPropagation();` and open `#row-menu` anchored at cursor coordinates `{ x: ev.clientX, y: ev.clientY }` using shared positioning helper `positionMenuAt(menu, { rect, x, y })`:
  - Clamps horizontally to `[8, window.innerWidth - menuW - 8]`.
  - Places top at `y` (or flips upward `y - menuH` when near the bottom viewport edge), clamped to `[8, window.innerHeight - menuH - 8]`.
- **Smart bulk vs single-row mode:**
  - If `state.selected.size >= 2 && state.selected.has(entry.path)`: render **Bulk Context Menu** (`openBulkContextMenu(point, tr)`):
    - Non-interactive muted header label (`${state.selected.size} selected`).
    - `Download ZIP` (calls `downloadBulkZip()`).
    - When `!state.info.read_only`: separator, `Move...`, `Copy...`, separator, `Delete` (`.danger`).
    - Separator, `Clear selection`.
  - Otherwise: render the standard **single-item row menu** for `entry` at `(ev.clientX, ev.clientY)` with `.menu-open` on `tr`.
- Shares the exact same `closeRowMenu()`, `closeAllDropdowns()`, `Escape`, outside-click, scroll, and resize dismissal lifecycle as `···`.

---

### 3.6 On-Demand Kernel Filesystem Watcher (`src/tfb/watcher.py`, `http_handler.py`, `server.py`, `scripts/build.py`, `app.js`)

#### Why On-Demand Active-Directory Watching (Not Recursive Whole-Tree)
Linux `inotify` is **non-recursive**: watching an entire tree requires one kernel watch descriptor (`wd`) per subdirectory. If a user starts the server with `--root ~` or `--root /` (or a folder containing `node_modules` or large datasets), recursive watching stalls startup and risks exhausting the system-wide `fs.inotify.max_user_watches` limit (`ENOSPC`).

Instead, Tiny File Browser adopts an **on-demand, ref-counted active-directory + ancestor-chain** strategy over the existing `/_tfb/ws` socket:
- Only directories currently open in connected browser tabs (plus their ancestor chain back to `--root`) are watched — typically **1–8 watches** total.
- When zero WebSocket clients are connected: **0 watches, 0 polling, sleeping thread**, preserving zero idle CPU and never interfering with `--idle-timeout`.

#### Module Design: `src/tfb/watcher.py`
Added to `scripts/build.py` `MODULE_ORDER` right after `ws.py` (bundled seamlessly into standalone `file_browser.py` using only Python stdlib).

- **Public API (`DirectoryWatcher`):**
  - `__init__(self, root: Path, on_change: Callable[[str, str], None], *, poll_interval: float = 1.5, debounce_s: float = 0.2, modify_throttle_s: float = 1.0, force_polling: bool = False)`
  - `start() -> None` / `stop() -> None` (idempotent; closes all fds & self-pipe cleanly, joins worker thread with short timeout, guaranteeing zero leaked fds/threads across repeated `ReusableTCPServer` start/shutdown cycles).
  - `set_client_watch(self, client_key: object, raw_path: str) -> None`: resolves `raw_path` safely under `root` (ignoring outside-root paths), computes the ancestor chain from `target` up to `root`, updates reference counts atomically, reconciles active watches, and wakes the worker via self-pipe.
  - `remove_client(self, client_key: object) -> None`: drops all refs held by `client_key` and releases unreferenced watches.
  - `mark_internal_change(self, path: Path) -> None` *(race-free self-mutation suppression)*: because Linux `inotify` queues events **synchronously inside `mkdir()`/`shutil.move()`/`os.replace()`** before `broadcast_change()` runs, `mark_internal_change()` both **clears any pre-existing pending debounce entries** for `path` and **re-baselines `known_snapshot[path]`** to the post-mutation directory snapshot (with a short `~0.4s` suppression window). When the `200ms` debounce expires, the watcher compares against `known_snapshot[path]`, eliminating spurious duplicate `"external"` reloads while still firing immediately for any genuine external SFTP write occurring `1ms` later.

- **Backend 1: Linux `inotify` (stdlib `ctypes`, zero dependencies):**
  - Calls `libc = ctypes.CDLL(None, use_errno=True)` and uses **0-argument `inotify_init()`** (avoiding architecture-specific `O_NONBLOCK`/`O_CLOEXEC` bit constants across `x86_64`, `arm64`, `riscv64`, `ppc64le`, `mips`), immediately followed by Python stdlib `os.set_inheritable(fd, False)` and `os.set_blocking(fd, False)`.
  - Watch mask: `IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO | IN_CLOSE_WRITE | IN_ATTRIB | IN_MODIFY | IN_DELETE_SELF | IN_MOVE_SELF | IN_ONLYDIR` (all standardized Linux kernel constants across architectures).
  - Parses events with `struct.unpack_from("=iIII", buf, offset)` and extracts trailing NUL-padded UTF-8 filename (ignoring any name starting with `.tfb-tmp-`).
  - Wakes immediately on `stop()` or watch-set changes via an `os.pipe()` self-pipe monitored alongside `inotify_fd` in `select.select()`.
  - **SFTP transfer storm protection:**
    - Structural events (`CREATE`, `DELETE`, `MOVED_*`, `CLOSE_WRITE`, `ATTRIB`) debounce for **`200ms`**.
    - Continuous write events (`IN_MODIFY` while uploading a large file over SFTP) throttle to at most **1 broadcast per `1.0s`**, with an immediate coalesced flush on `IN_CLOSE_WRITE`.
    - `IN_DELETE_SELF`, `IN_MOVE_SELF`, or `IN_IGNORED` emit `"external_removed"` for that directory path (and drop its stale `wd`).
  - Gracefully falls back to Backend 2 if `inotify_init` fails or `inotify_add_watch` returns `ENOSPC`/`EMFILE`.

- **Backend 2: Cross-Platform Polling Fallback (`1.5s`):**
  - Used automatically on non-Linux OSes (macOS, Windows) or when `inotify` is unavailable/exhausted (and directly testable via `force_polling=True`).
  - Sleeps indefinitely while zero clients are connected, and checks `snapshot_dir()` every `1.5s` only for currently watched directories.

- **Directory Fingerprint Deduplication (`snapshot_dir()`):**
  - Uses `os.scandir()` (skipping `.tfb-tmp-*`), collecting `(name, st_mode, st_size, st_mtime_ns)` tuples up to a `2,000`-entry cap (for huge directories, falls back to `(dir_st.st_mtime_ns, dir_st.st_ctime_ns, entry_count)` so overhead stays bounded).
  - Emits `"external"` only when the fingerprint actually changed and wasn't already covered by `mark_internal_change()`.

#### Server & WebSocket Integration (`src/tfb/server.py`, `src/tfb/http_handler.py`)
- `ReusableTCPServer.__init__()` creates `self.fs_watcher = DirectoryWatcher(config.root, self._on_external_fs_change)` and starts it with 0 watches and a sleeping thread.
- `_on_external_fs_change(action, rel_path)` broadcasts `{"type": "changed", "action": action, "path": rel_path, "client_id": ""}` via `self.ws_hub.broadcast(...)`.
- `ReusableTCPServer.shutdown()` calls `self.fs_watcher.stop()` cleanly before closing the server socket.
- `FileBrowserHandler.broadcast_change()` notifies `self.server.fs_watcher.mark_internal_change(path)` before broadcasting HTTP-initiated mutations.
- `FileBrowserHandler.handle_websocket()`:
  - Handles incoming client text frames (`opcode == 1`): parses JSON safely, and on `msg.get("type") == "watch"` invokes `watcher.set_client_watch(client, str(msg.get("path", "/")))`.
  - In `finally`, invokes `watcher.remove_client(client)`.

#### Frontend Sync Integration (`src/tfb/static/app.js`)
- Track `activeWs = null`. Add `sendWatch(path)` sending `JSON.stringify({ type: "watch", path: path || "/" })` whenever `activeWs && activeWs.readyState === WebSocket.OPEN`.
- Call `sendWatch(state.currentPath)` on WS `open` and whenever `loadDirectory()` changes `state.currentPath`.
- **Fix root-prefix bug ([app.js#L1854](../src/tfb/static/app.js#L1854)):**
  ```js
  const matches = !msg.path
      || msg.path === "/"
      || msg.path === state.currentPath
      || state.currentPath.startsWith(msg.path + "/");
  ```
- **Deleted/renamed current directory recovery (`loadDirectory(path, { fromSync = false })`):**
  - When `fromSync` is `true` and the server returns a 404 / `"path does not exist"` error (or when `msg.action === "external_removed"` matches `state.currentPath` or an ancestor), walk upward segment-by-segment toward `"/"` until `loadDirectory(ancestor, { pushHistory: false })` succeeds, update the URL cleanly with `window.history.replaceState(...)`, and toast `"Folder was moved or removed — opened <ancestor>"` instead of leaving the user stranded.
- **Active preview & editor safety:**
  - External directory refreshes (`preserveScroll: true, fromSync: true`) **never** overwrite an active `#preview-editor-textarea` (`state.previewEditing === true`).
  - If `state.previewEntry` is still open and its fresh metadata shows a different `size` or `mtime`, clear both `state.previewShaDigest`/`state.previewShaPath` (hiding `#preview-sha-bar`) and cached EXIF metadata so stale checksums or metadata are never shown.

---

### 3.7 Custom Styled Hover Popover for Truncated Filenames, Symlinks & Preview Titles

#### Rationale & Selective Trigger Policy
- Browser-native `title` tooltips are small, slow, theme-blind, and awkward for wrapped long paths.
- Use a **single global reusable popover** (`<div id="name-tooltip" class="name-tooltip" role="tooltip" hidden></div>`) rather than per-row DOM nodes, keeping memory overhead `O(1)` even in folders containing thousands of items.
- **Selective trigger policy** (never clutters short, readable names):
  - Table `.name-link`: displays **only** when `.entry-text` is visually truncated (`entryText.scrollWidth > entryText.clientWidth + 1`) **or** `entry.symlink_target` is set.
  - Preview `#preview-title`: displays **only** when truncated (`previewTitle.scrollWidth > previewTitle.clientWidth + 1`).

#### Native `title` Suppression Without Breaking Selectors or Tests
- Keep `title` attributes intact on `.name-link` and `#preview-title` **at rest** (preserving existing Playwright `.name-link[title="..."]` and `#preview-title.title` assertions).
- When hovering or keyboard-focusing a qualifying element, temporarily stash `title` into `data-saved-title` and remove `title` so the browser never spawns a competing native tooltip.
- Unconditionally restore `title` from `data-saved-title` inside `mouseleave`, `blur`, and `hideNameTooltip()`.

#### Visual Styling, Placement & Animation (`src/tfb/static/app.css`, `src/tfb/static/app.js`)
- Card style matches `.dropdown-panel` for visual cohesion across Light and Dark themes:
  - `background: var(--surface); border: 1px solid var(--line); border-radius: 9px; box-shadow: var(--shadow); padding: 8px 11px; max-width: min(480px, calc(100vw - 24px)); pointer-events: none;`.
- Typography:
  - Primary filename line: `13.5px / 1.45`, `font-weight: 550`, `color: var(--text)`, `overflow-wrap: anywhere`.
  - Optional symlink target line: `12px / 1.4` monospace `color: var(--muted)` (`→ <target>`, tinted `--danger` when broken and `--warn` when escaped).
- Gentle timing & motion:
  - `220ms` delay on pointer hover (immediate on `focus-visible` keyboard focus), `120ms ease-out` fade + `2px` vertical slide-in (disabled under `@media (prefers-reduced-motion: reduce)`).
- Positioning & Top-Layer hosting:
  - Anchored below the hovered element (flips above when near the bottom viewport edge), horizontally clamped to `[8, window.innerWidth - tipW - 8]`.
  - When triggered from `#preview-title` inside an open `<dialog>`, reparent `#name-tooltip` into `getTopOpenDialog()` with `.in-modal` (`position: fixed; z-index: 25;`) so it renders strictly above `::backdrop` and modal contents; return it to `document.body` on hide.
  - Immediately dismissed on `mouseleave`, `blur`, `scroll`, `mousedown`, `contextmenu`, opening any dropdown menu, or opening/closing any modal.

---

### 3.8 Viewport-Filling Fullscreen Preview Modal with Light Animations

#### Design Goals
- Provide a **modal-level viewport fullscreen** toggle (`100vw × 100dvh`, `border-radius: 0`) — **not** the intrusive OS browser Fullscreen API — so all existing preview header buttons (`Head`, `Tail`, `Wrap`, `Copy`, `Edit`, `Save`, `SHA-256`, `Download`), `#preview-notice`, `#preview-sha-bar`, and `#toast-container.in-modal` remain 100% intact and functional.
- Works uniformly across **all** preview types: text/code viewer, inline text editor, image viewer, video, audio, and PDF.

#### DOM (`src/tfb/static/index.html`)
Group `#preview-fullscreen-btn` (inline expand/restore SVGs) immediately beside `#preview-close-btn` (`×`) inside `.modal-window-controls` at the trailing end of `#preview-dialog > .modal-header`:

```html
<div class="modal-window-controls">
    <button class="icon-button" id="preview-fullscreen-btn" type="button" title="Fullscreen (f)" aria-label="Enter fullscreen" aria-pressed="false">
        <svg class="ui-icon icon-expand" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10"/></svg>
        <svg class="ui-icon icon-collapse" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 2.5V6H2.5M10 2.5V6h3.5M13.5 10H10v3.5M2.5 10H6v3.5"/></svg>
    </button>
    <button class="icon-button modal-close-btn" id="preview-close-btn" type="button" aria-label="Close preview">&times;</button>
</div>
```

On desktop (`> 680px`), `.modal-window-controls` (`display: flex; align-items: center; gap: 6px; flex: 0 0 auto;`) keeps everything strictly single-row. On mobile (`<= 680px`), **update the existing header rule** ([app.css#L1281-L1284](../src/tfb/static/app.css#L1281-L1284)) from `flex: 1 1 calc(100% - 40px)` to `flex: 1 1 calc(100% - 76px)` and move `order: 2` onto `.modal-window-controls` (leaving `.modal-actions` at `order: 3`), reserving space for both `28px` buttons plus `6px` gap so `[title-group] [⤢] [×]` stay strictly on Row 1 down to `360px` and keep `test_preview_modal_long_filename_keeps_actions_aligned` passing.

#### Smooth Transitions & Full-Height Content Sizing (`src/tfb/static/css/03-modals-preview.css`)
- `.preview-modal` adds gentle transitions:
  ```css
  .preview-modal {
      width: min(1040px, 94vw);
      height: min(82vh, 820px);
      transition: width 0.2s cubic-bezier(0.2, 0.8, 0.2, 1),
                  height 0.2s cubic-bezier(0.2, 0.8, 0.2, 1),
                  max-width 0.2s cubic-bezier(0.2, 0.8, 0.2, 1),
                  max-height 0.2s cubic-bezier(0.2, 0.8, 0.2, 1),
                  border-radius 0.2s ease;
  }
  .preview-modal.is-fullscreen {
      width: 100vw;
      height: 100vh;
      height: 100dvh;
      max-width: 100vw;
      max-height: 100vh;
      max-height: 100dvh;
      border-radius: 0;
      border-width: 0;
  }
  .preview-modal:not(.is-fullscreen) .icon-collapse,
  .preview-modal.is-fullscreen .icon-expand { display: none; }
  ```
- Remove the hardcoded `68vh` / `65vh` height limits at [app.css#L1208-L1221](../src/tfb/static/app.css#L1208-L1221) so `.preview-media-wrap`, `.preview-media-wrap video`, `.preview-image-workspace`, `.preview-iframe`, `.preview-code`, and `.preview-editor` all flex-fill `100%` of `.preview-body` (`flex: 1 1 auto; min-height: 0; max-height: 100%;`).
- Disable all transitions under `@media (prefers-reduced-motion: reduce)`.

#### Layered `Escape` & Dialog-Scoped Shortcuts (`src/tfb/static/js/06-preview.js`)
- Track `state.previewFullscreen = false`. Helper `setPreviewFullscreen(enabled)` toggles `.is-fullscreen` on `#preview-dialog`, updates `aria-pressed`, `title` (`"Fullscreen (f)"` / `"Exit fullscreen (f)"`), and `aria-label`.
- **Two-stage `Escape` exit (safe with stacked modals):** Listen to `#preview-dialog`'s native `cancel` event (fired on `Escape` only when `#preview-dialog` itself is the topmost open modal, so a Tier 2 copy modal opened on top closes cleanly without disturbing underlying fullscreen):
  - If `state.previewFullscreen === true`: call `ev.preventDefault()` and `setPreviewFullscreen(false)` so the **1st `Escape` exits fullscreen** back to the regular preview modal.
  - If `state.previewFullscreen === false`: allow closing `#preview-dialog` cleanly on the **2nd `Escape`**.
  - Clicking `#preview-close-btn` (`×`) always closes immediately in one click regardless of fullscreen state.
- **Dialog-scoped `keydown` listener on `el.previewDialog`:** Bind `f` (fullscreen toggle) and the image shortcuts (`+`/`=`, `-`, `0`, `1`, `g`, `i`) directly on `el.previewDialog` (guarding against `inInput` and ignoring events when another dialog sits above `el.previewDialog` in `openModalStack`) so they stay cleanly decoupled from global `hasOpenModal()`.
- Both `openPreview()` and `closePreview()` unconditionally reset `setPreviewFullscreen(false)`.

---

### 3.9 Image Viewer Pro: Zoom, Pan, Fit/1:1, Toggleable Alpha Checkerboard & Pure-Stdlib EXIF Drawer

#### Backend EXIF Extractor (`src/tfb/exif.py`, `src/tfb/http_handler.py`, `scripts/build.py`)
- New module `src/tfb/exif.py` added to `scripts/build.py` `MODULE_ORDER` right after `fs.py`.
- New read-only endpoint: **`GET /_tfb/api/exif?path=/...`** (routed strictly after `_check_auth()` returning `401` when unauthenticated under `--token`, confined via `resolve_browse_path()` returning `403` on escaped symlinks, verifies `target.exists() and target.is_file()`, safe under `--read-only`, respects `--follow-symlinks`).
- **100% Python standard library (`struct`):** reads strictly bounded header slices (`<= 256 KB` EXIF payload, `<= 1 MB` JPEG marker scan budget -> `< 1ms` I/O, `< 1 KB` JSON response; never reads multi-megabyte pixel bodies).
- **Format support:**
  - **JPEG:** parses `SOF0`/`SOF1`/`SOF2` dimensions + `APP1` `Exif\x00\x00` payload.
  - **PNG:** parses `IHDR` dimensions + standardized `eXIf` chunk (+ optional `tEXt` Software/Description fallback).
  - **WebP:** parses `VP8 ` / `VP8L` / `VP8X` dimensions + `EXIF` chunk.
  - **TIFF:** parses native `II` (little-endian) / `MM` (big-endian) IFD header directly.
  - **GIF / BMP / SVG (and non-EXIF images):** graceful dimension-only response (`has_exif: false`, never returns HTTP errors for missing EXIF).
- **Hardened shared TIFF IFD parser (`_parse_tiff_exif()`):**
  - Supports both `II` and `MM` byte orders.
  - Strict bounds checking before every `struct.unpack_from`.
  - `MAX_IFD_ENTRIES = 256` cap per IFD and `visited_offsets: set[int]` cycle guard preventing infinite loops on malformed/adversarial files.
  - Zero-denominator guards on all `RATIONAL` / `SRATIONAL` fields.
- **Formatted metadata groups:**
  - **Image:** Dimensions (`W × H` + MP), Format, Color Space (`sRGB` / `Uncalibrated`), Orientation.
  - **Camera:** Make, Model, Lens Make/Model, Software.
  - **Exposure:** Aperture (`f/1.8`), Shutter Speed (`1/250 s` or `2.5 s`), ISO, Focal Length (+ 35mm eq.), Exposure Bias (`+0.3 EV`), Metering Mode, Flash, White Balance.
  - **Capture:** Date Taken (+ timezone offset if present), Artist, Copyright, Description.
  - **Location:** GPS decimal coordinates (`lat, lon` formatted locally — **zero** external map/geocoding calls) + Altitude (`m`).
- **Response schema:**
  ```json
  {
      "ok": true,
      "path": "/photos/sunset.jpg",
      "format": "JPEG",
      "width": 4032,
      "height": 3024,
      "has_exif": true,
      "gps": { "lat": 37.774929, "lon": -122.419416, "text": "37.774929, -122.419416", "alt_m": 18.4 },
      "groups": [
          { "title": "Image", "items": [["Dimensions", "4032 × 3024 (12.2 MP)"], ["Format", "JPEG"]] },
          { "title": "Camera", "items": [["Camera", "Apple iPhone 15 Pro"], ["Lens", "6.765mm f/1.78"]] },
          { "title": "Exposure", "items": [["Aperture", "f/1.8"], ["Shutter", "1/1200 s"], ["ISO", "80"]] }
      ]
  }
  ```

#### Frontend Image Workspace (`src/tfb/static/index.html`, `src/tfb/static/css/03-modals-preview.css`, `src/tfb/static/js/06-preview.js`)
When `entry.preview === "image"`, add `.is-image-mode` on `#preview-body` (`.preview-body.is-image-mode { padding: 0; overflow: hidden; }`, removing the default `12px` text/media padding so the canvas and side EXIF drawer sit flush edge-to-edge while leaving text/editor/PDF/audio/video untouched) and mount a flexible workspace:
```text
+----------------------------------------------------------------+
| .preview-body (image mode)                                     |
| +-------------------------------------------+----------------+ |
| | .preview-image-stage                      | #preview-exif- | |
| |                                           | drawer         | |
| |          [ #preview-image ]               |  Image         | |
| |       (translate3d + scale;               |  Camera        | |
| |        optional .has-grid checkerboard)   |  Exposure      | |
| |                                           |  Capture       | |
| |    +-----------------------------------+  |  Location      | |
| |    | - | 100% | + | Fit | 1:1 | Grid | i |  |  [Copy GPS]    | |
| |    +-----------------------------------+  |  [Copy all]    | |
| +-------------------------------------------+----------------+ |
+----------------------------------------------------------------+
```

- **Zoom & Pan engine:**
  - Single GPU-composited `transform: translate3d(tx, ty, 0) scale(scale)` on `#preview-image` (`draggable="false"`, `transform-origin: center center`).
  - Zoom range: `0.1` (`10%`) to `8.0` (`800%`).
  - Initial `Fit` scale: `Math.min(stageW / natW, stageH / natH, 1)` (scales large photos down to fit cleanly without upscaling small icons past `100%` on open).
  - **Cursor-anchored wheel / pinch zoom:** `wheel` handler adjusts `(tx, ty)` so the pixel beneath the cursor stays stationary during zooming; disables transition during continuous wheel events for zero lag.
  - **Pointer drag-to-pan:** uses `pointerdown` / `pointermove` / `pointerup` / `pointercancel` + `setPointerCapture` (supports mouse & touch; `cursor: grab` -> `grabbing`; disables transition during active drag).
  - **Double-click zoom toggle:** smoothly toggles between `Fit` and `1:1` (or `2×` when image naturally fits at `100%`), centered on the click point.
  - **Gentle animation:** button zooms (`+`/`−`), `Fit`, `1:1`, double-click, and fullscreen/drawer resize re-fits toggle `.is-animating` (`transition: transform 0.16s cubic-bezier(0.2, 0.8, 0.2, 1)`), disabled under `prefers-reduced-motion: reduce`.
  - **`ResizeObserver` on `.preview-image-stage`:** automatically re-fits the image when in `Fit` mode across fullscreen toggles, EXIF drawer open/close, and window resizes.

- **Toggleable Alpha Transparency Checkerboard (`.has-grid`):**
  - Subtle themed 2-tone CSS `conic-gradient` checkerboard (`16px × 16px` tile) applied directly behind `#preview-image` (`#f2f4f7` / `#dfe5ec` light; `#222933` / `#181d24` dark), keeping alpha boundaries crisp without turning the entire modal background noisy.
  - Smart format default: **ON** by default for alpha-capable extensions (`.png`, `.svg`, `.webp`, `.gif`, `.ico`, `.avif`); **OFF** by default for opaque formats (`.jpg`, `.jpeg`, `.bmp`, `.tif`, `.tiff`).
  - Always toggleable ON/OFF on **any** image via `#preview-img-grid-btn` (`aria-pressed`, `.active`, shortcut `g`).

- **Floating Compact Image Toolbar (`.preview-img-toolbar`):**
  - Centered near the bottom edge of `.preview-image-stage` (`background: var(--surface); border: 1px solid var(--line); border-radius: 999px; box-shadow: var(--shadow); padding: 4px 6px;`):
    - **`−`** (`#preview-img-zoom-out`), live zoom readout button (`#preview-img-zoom-val`, clicking resets to `Fit`), **`+`** (`#preview-img-zoom-in`)
    - Divider, **`Fit`** (`#preview-img-fit-btn`), **`1:1`** (`#preview-img-actual-btn`)
    - Divider, **`Grid`** (`#preview-img-grid-btn`, toggleable alpha checkerboard)
    - Divider, **`EXIF`** (`#preview-exif-btn`, toggles `#preview-exif-drawer`)
  - Compacts gracefully at `<= 480px` with `max-width: calc(100% - 16px); flex-wrap: nowrap; overflow-x: auto;`.
  - Intentionally omits rotation controls to keep the toolbar clean and minimal.

- **Collapsible EXIF Drawer (`#preview-exif-drawer`):**
  - Desktop (`> 680px`): slides cleanly from the right (`width: 280px`, `border-left: 1px solid var(--line)`, `180ms ease-out`) alongside the zoomable image stage.
  - Mobile (`<= 680px`): stacks beneath the stage as a scrollable bottom panel (`max-height: 42%`, `border-top: 1px solid var(--line)`).
  - **Lazy fetch + cache + race guard:** Fetches `GET /_tfb/api/exif?path=...` only when opened, guarded by monotonic `previewExifReqId` and cached per file (`state.previewExifPath`, `state.previewExifData`). Cache clears on `openPreview()`, `closePreview()`, or when live sync detects modified `size`/`mtime`.
  - Includes **`Copy GPS`** (when `gps` is present) and **`Copy all`** buttons wired to `copyText()` + `.is-copied` green button feedback (§3.3) with Top-Layer toasts.
  - For images without EXIF metadata, gracefully displays basic format/dimensions/file-size plus `"No EXIF metadata found"`.

- **Image preview keyboard shortcuts** (active only when `#preview-dialog` is open on an image and focus is not in `INPUT`/`TEXTAREA`/`SELECT`):
  - `+` / `=` zoom in, `-` zoom out, `0` Fit, `1` 1:1, `g` toggle alpha grid, `i` toggle EXIF drawer, `f` toggle fullscreen.

---

## 4. Version-Bump Inventory & Bundle Size Budget (`v2.1.3` -> `v2.2.0`)

### 4.1 Semantic Versioning Rationale (`v2.2.0`)
Compared to `v2.1.x` patch refinements, this release adds major backwards-compatible capabilities — an interactive Move/Copy folder picker, smart right-click context menu, on-demand kernel filesystem live watcher, custom styled hover popover, viewport-filling fullscreen preview modal, and Image Viewer Pro with a new read-only `GET /_tfb/api/exif` endpoint — with zero breaking CLI or API changes. Per [Semantic Versioning](https://semver.org/), this is a **minor** release: **`v2.2.0`**.

### 4.2 Planned File Inventory (Implementation Phases)

| File | Planned Update |
| :--- | :--- |
| [AGENTS.md](../AGENTS.md) | Updated in Phase 0 with durable language, zero-runtime-dependency, cold-start, frontend consistency, permanent `dev`/confirmation, and verification-gate invariants |
| `src/tfb/exif.py` *(new)* | Pure-stdlib bounded EXIF & image-dimension parser (`_EXIF_*` private prefix) |
| `src/tfb/watcher.py` *(new)* | `DirectoryWatcher` (`_WATCH_*` / `_IN_*` private prefixes): Linux `inotify` (`ctypes`) + `1.5s` `scandir` polling fallback, ref-counted active dirs + ancestor chain, race-free `mark_internal_change()`, `.tfb-tmp-*` filter |
| [src/tfb/fs.py](../src/tfb/fs.py) | Add atomic 2-pass `plan_move_operations()` and `plan_copy_operations()` helpers keeping `http_handler.py` thin |
| [src/tfb/assets.py](../src/tfb/assets.py) | Assemble ordered `src/tfb/static/css/*.css` and IIFE-wrapped `src/tfb/static/js/*.js` with multi-file `(mtime_ns, size)` dev live-reload cache signature |
| [scripts/build.py](../scripts/build.py#L39-L48) | Insert `"exif.py"` after `"fs.py"` and `"watcher.py"` after `"ws.py"` in `MODULE_ORDER`; reuse shared deterministic `css/*.css` & `js/*.js` assembly before `esbuild@0.28.2` |
| [src/tfb/archive.py](../src/tfb/archive.py) | Add `_ARCHIVE_*` helpers: `_sanitize_archive_token()` and `build_archive_basename()` |
| [src/tfb/http_handler.py](../src/tfb/http_handler.py) | Docstring `v2.2.0`; thin routes for `GET /_tfb/api/exif` (behind `_check_auth()` + `resolve_browse_path()`); dual `Content-Disposition` + `build_archive_basename()`; delegate Move/Copy validation to `fs.py` planners with `finally` broadcast; `mark_internal_change()` in `broadcast_change()`; WS `watch` frame handling + cleanup |
| [src/tfb/server.py](../src/tfb/server.py#L124-L168) | Own `self.fs_watcher` on `ReusableTCPServer`, broadcast external changes via `ws_hub`, stop cleanly in `shutdown()` |
| [src/tfb/config.py](../src/tfb/config.py#L9) | `__version__ = "2.2.0"` |
| [VERSION](../VERSION) | `2.1.3` -> `2.2.0` |
| [src/tfb/static/index.html](../src/tfb/static/index.html) | Add `<dialog id="picker-dialog">`, `#preview-sha-bar`, `#name-tooltip`, `.modal-window-controls` with `#preview-fullscreen-btn` |
| `src/tfb/static/css/` *(3 ordered files, replacing `app.css`)* | `01-tokens-base.css`, `02-layout-table.css`, `03-modals-preview.css` (incl. `calc(100% - 76px)` mobile preview header fix, `.preview-body.is-image-mode`, `.picker-modal`, `.toast-container.in-modal`, `--ok-soft`, `#name-tooltip`, `.preview-modal.is-fullscreen`, Image Viewer Pro & EXIF drawer) |
| `src/tfb/static/js/` *(8 ordered files, replacing `app.js`)* | `01-core.js` through `08-boot.js` covering all 9 features cleanly with dialog-scoped shortcuts on `el.pickerDialog` and `el.previewDialog` |
| [file_browser.py](../file_browser.py) | Deterministically rebuilt via `python3 scripts/build.py` (including final rebuild after version bump) |
| [tests/__init__.py](../tests/__init__.py#L1), [tests/test_fs_multipart.py](../tests/test_fs_multipart.py#L15) | Version bump to `2.2.0` |
| [tests/test_transfers_archive.py](../tests/test_transfers_archive.py) | Archive naming matrix + dual `Content-Disposition` unit tests |
| [tests/test_http_api.py](../tests/test_http_api.py) | 2-pass `plan_move_operations()` / `api_move()` / `api_copy()` atomicity + intra-batch collision tests + `GET /_tfb/api/exif` tests (JPEG/PNG/WebP/non-EXIF/corrupted/escaped symlink/token auth `401` & `--read-only` `200`) |
| [tests/test_ws_security_cli.py](../tests/test_ws_security_cli.py) | `DirectoryWatcher` unit & integration tests (real `inotify`, `.tfb-tmp-*` ignore, race-free `mark_internal_change` dedup, forced polling fallback, 0 idle watches, clean shutdown & 0 leaked fds) |
| [tests/test_edge_cases_and_cli.py](../tests/test_edge_cases_and_cli.py#L50-L62) | Static guards across assembled JS sources for `#picker-dialog`, `#preview-sha-bar`, `#name-tooltip`, `#preview-fullscreen-btn`, `#preview-exif-drawer`, zero `"selection.zip"`, zero native `confirm`/`prompt`/`alert` |
| [tests/test_frontend_build_and_http.py](../tests/test_frontend_build_and_http.py#L101-L104) | Per-module `node --check` on every `js/*.js` + assembled/minified JS; multi-file dev live-reload cache invalidation test; updated size ceilings per §4.3 (`ShellAsset.gzip < 34 KB`) |
| [tests/test_e2e_browser.py](../tests/test_e2e_browser.py) | Full Playwright E2E coverage for all 9 pillars (§6.2), 2-RTT zero-EXIF-on-boot cold-start check, and extended preview header alignment assertions incl. `#preview-fullscreen-btn` |
| [CHANGELOG.md](../CHANGELOG.md), [docs/design.md](../docs/design.md), [README.md](../README.md), [docs/upgrade-v2.2.0.md](./upgrade-v2.2.0.md) | Release notes, updated repo tree (`exif.py`, `watcher.py`, `static/js/`, `static/css/`), API table (`GET /_tfb/api/exif`), UI section (§6.7 `v2.2.0`), measured metrics, links, and acceptance checkboxes |
| `docs/screenshots/*.png` | Mandatory regeneration of all 4 README screenshots (`main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`, `dark-mode.png`) at `1280x800` against rebuilt `v2.2.0` bundle per [AGENTS.md](../AGENTS.md) |

### 4.3 Measured Bundle Size Budget

| Metric | `v2.1.3` Measured | `v2.2.0` Measured | Approved Guard |
| :--- | :---: | :---: | :---: |
| `file_browser.py` disk size | `135.0 KB` (`138,260 B`) | **`197.4 KB` (`202,094 B`)** | **`< 210 KB`** (`215,040 B`) |
| `file_browser.py` `gzip -9` wire | `46.1 KB` (`47,257 B`) | **`66.9 KB` (`68,510 B`)** | **`< 72 KB`** (`73,728 B`) |
| `ShellAsset.gzip` (cold shell) | `22.4 KB` (`22,898 B`) | **`32.0 KB` (`32,719 B`)** | **`< 34 KB`** (`34,816 B`) |

*(Total bundle growth on disk reflects the new zero-dependency `src/tfb/exif.py` (`24.2 KB` source) and `src/tfb/watcher.py` (`19.7 KB` source) modules alongside modularized frontend assets (`app.css`: `42,668 B` -> `33,354 B`, `-21.8%`; `app.js`: `143,271 B` -> `79,030 B`, `-44.8%`; `index.html`: `23,112 B` -> `17,781 B`, `-23.1%`). Crucially, cold `ShellAsset.gzip` remains **`32.0 KB`**, comfortably below `< 34 KB` and inside WireGuard's 2nd MTU-1420 TCP congestion window (`~41.4 KB`) — zero extra startup RTTs. Existing compiler ratio guards remain unchanged.)*

---

## 5. Compatibility, Accessibility, Security & Risk Analysis

| Area | Risk / Consideration | Mitigation |
| :--- | :--- | :--- |
| Read-only mode (`--read-only`) | Mutating actions exposed in picker or bulk right-click, or read-only viewer losing new preview tools | Move/Copy/Delete stay hidden in `--read-only`; bulk right-click keeps only `Download ZIP` and `Clear selection`; hover popover, fullscreen preview, Image Viewer Pro, `GET /_tfb/api/exif`, and live watcher all work fully in read-only mode |
| Light / Dark themes | Contrast issues on `--ok-soft`, `#name-tooltip`, `#picker-dialog`, `#preview-sha-bar`, alpha checkerboard, EXIF drawer, or `.menu-open` | Paired semantic Light/Dark tokens verified in Playwright E2E across both themes |
| Mobile `360px` viewports & preview header | Existing `calc(100% - 40px)` clips `[⤢][×]`; stacked picker footer overflow; long SHA-256 hex horizontal scroll; oversized image toolbar or EXIF drawer | Update mobile header rule to `calc(100% - 76px)` with `order: 2` on `.modal-window-controls`; stack `.picker-footer` at `<= 480px`; wrap `#preview-sha-value` at `<= 680px`; compact scrollable `.preview-img-toolbar`; bottom-docked EXIF drawer (`max-height: 42%`); `12px` modal toast inset; trailing `›` button for single-tap folder drill-down |
| Reduced motion | Unwanted transitions on tooltip, modal fullscreen, image zoom, or EXIF drawer | Disable all new animations/transitions under `@media (prefers-reduced-motion: reduce)` |
| Flat-namespace bundling collisions | Duplicate top-level private helpers or mismatched import aliases when `scripts/build.py` concatenates modules | Unique module prefixes (`_ARCHIVE_*`, `_EXIF_*`, `_WATCH_*`, `_IN_*`), uniform import aliases (`import datetime as _dt`), and unit tests exercising both `src/tfb` and bundled `BUNDLE` |
| Symlink safety & auth | Escaped symlinks in picker/watcher/EXIF, unauthenticated EXIF/GPS access under `--token`, or symlink-to-dir misclassified as real dir | `GET /_tfb/api/exif` runs strictly behind `_check_auth()` (`401`) and `resolve_browse_path()` (`403`); picker excludes `broken`/`escaped` entries and checks `kind === "dir"` for self-nesting; watcher resolves paths strictly inside `--root` |
| Malformed / adversarial image files | Crashes, out-of-bounds reads, or infinite IFD loops in `src/tfb/exif.py` | Bounded header reads (`<= 256 KB` EXIF, `<= 1 MB` JPEG scan), bounds check on every `unpack_from`, `MAX_IFD_ENTRIES = 256`, `visited_offsets` cycle guard, zero-denominator guard on rationals; gracefully returns `has_exif: false` |
| Synchronous `inotify` self-event race | `mkdir()`/`move()`/`os.replace()` queue `inotify` events before `broadcast_change()` runs | `mark_internal_change()` clears pending debounce entries AND re-baselines `known_snapshot[path]` to the post-mutation snapshot |
| `inotify` watch exhaustion (`ENOSPC`) | Hosts with low `max_user_watches` or many concurrent tabs | Non-recursive active-dir + ancestor-chain watching uses only ~1–8 watches per tab; any `ENOSPC`/`EMFILE` degrades cleanly to `1.5s` polling fallback |
| Network filesystems (NFS / SMB / SSHFS) | Remote writes do not emit local Linux kernel `inotify` events | Documented OS kernel boundary (same limitation as third-party `watchdog`); manual refresh (`r`) stays instant |
| `--idle-timeout` | Background watcher resetting or blocking idle shutdown | Watcher holds 0 watches when idle, never calls `touch_activity()` or `begin_transfer()`, and stops cleanly in `server.shutdown()` |
| `hasOpenModal()`, stacked modals & layered `Escape` | Shortcuts leaking across modals, or `Escape` closing fullscreen preview when a Tier 2 copy modal is on top | Register `#picker-dialog` in `hasOpenModal()`; bind preview/picker shortcuts directly on their `<dialog>` elements checking `openModalStack`; preview `cancel` event fires only for topmost dialog (`1st Esc` exits fullscreen, `2nd Esc` closes) |
| Image canvas padding | Default `.preview-body { padding: 12px }` adds margins around canvas and side EXIF drawer | Apply `.preview-body.is-image-mode { padding: 0; overflow: hidden; }` only during image preview |
| External FS edits during inline editing | Live sync wiping unsaved text in `#preview-editor-textarea` | `fromSync` refreshes never touch `state.previewEditing` or textarea contents; only file list refreshes and stale SHA-256 / EXIF caches invalidate on `size`/`mtime` change |
| Existing E2E hooks | Breaking `.name-link[title="..."]`, `#preview-title.title`, or `test_preview_modal_long_filename_keeps_actions_aligned` | `title` stays intact at rest (swapped to `data-saved-title` only during active hover/focus and always restored on leave); `.modal-window-controls` keeps desktop single-row and mobile Row 1 aligned |

---

## 6. Test Plan (Unit + Integration + Coverage + Playwright Real-Browser E2E)

### 6.1 Unit, Integration, Coverage & Static Guards
1. **Archive naming (`tests/test_transfers_archive.py`):**
   - Test `build_archive_basename()` across: single root, single folder, single file, 2 short distinct items, 2 long items (`+1more`), 5 items (`+4more`), recursive search across subdirs (common parent context), duplicate basenames across subdirs, dotfile stems (`.env`), illegal chars (`<>:"/\|?*`), Unicode names, deterministic order invariance, `<= 80`-char cap preserving `+{k}more` and `_{stamp}`.
   - Verify HTTP responses from `GET /_tfb/archive/...` and `POST /_tfb/api/archive` emit both quoted ASCII `filename="..."` and RFC 5987 `filename*=UTF-8''...` for `.zip`, `.tar`, and `.tar.gz`.
2. **Atomic 2-pass Move/Copy (`tests/test_http_api.py`):**
   - Batch Move where item #1 is valid and item #2 hits `409 Conflict` -> item #1 was **NOT** moved on disk.
   - Batch Move with intra-batch duplicate basenames (`/a/notes.txt` + `/b/notes.txt` -> `/dst`) -> returns `409` and leaves both untouched.
   - Batch Move where item #1 is valid and item #2 moves a real dir into itself -> returns `400` and leaves item #1 untouched.
   - Batch Copy with duplicate basenames or same-dir destination -> succeeds with ` (1)` unique names.
   - Move into same dir returns `200` with `count: 0`.
3. **Pure-stdlib EXIF parser & API (`tests/test_http_api.py` & `TokenAuth`/`ReadOnly` tests):**
   - Synthetic JPEG with `APP1 Exif\x00\x00` (Make, Model, Aperture, Shutter, ISO, DateTimeOriginal, GPS lat/lon/alt) -> verified `has_exif: true` and formatted groups + `gps.text`.
   - Synthetic PNG with `eXIf` chunk and WebP with `EXIF` chunk -> verified dimensions + parsed EXIF fields.
   - Non-EXIF PNG / GIF / BMP -> `200` with accurate dimensions and `has_exif: false`.
   - Truncated / corrupted / cyclic-IFD JPEG -> `200` gracefully without crash or hang.
   - Outside-root symlink rejected with `403`; unauthenticated request under `--token` rejected with `401`; `--read-only` returns `200`.
4. **External FS watcher (`tests/test_ws_security_cli.py`):**
   - Real Linux `inotify` detects external create, rename, delete, and modify (and emits `external_removed` on watched-folder deletion).
   - `.tfb-tmp-*` temp files are ignored.
   - Race-free `mark_internal_change()` suppresses duplicate `"external"` events even when triggered immediately after `mkdir()`/`move()`/`os.replace()`.
   - Idle watcher holds `0` active watches when zero WS clients are connected.
   - `force_polling=True` fallback detects external changes reliably.
   - `stop()` exits cleanly with no leaked threads or file descriptors (`inotify` fd / self-pipe).
5. **Static guards, modular JS checks & dev cache (`tests/test_edge_cases_and_cli.py`, `tests/test_frontend_build_and_http.py`):**
   - Assert `bundle_html` contains `id="picker-dialog"`, `id="preview-sha-bar"`, `id="name-tooltip"`, `id="preview-fullscreen-btn"`, and `id="preview-exif-drawer"`.
   - Assert assembled JS sources contain zero `"selection.zip"` hardcodes and zero native `confirm`/`prompt`/`alert` calls.
   - Run `node --check` on every individual `src/tfb/static/js/*.js` module AND the assembled/minified JS bundle.
   - Test dev-mode multi-file `(mtime_ns, size)` cache invalidation when editing any single `js/*.js` or `css/*.css` file.
   - Assert `python3 scripts/build.py --check` exits `0` and sizes fit §4.3 ceilings (`ShellAsset.gzip < 34 KB`).
6. **Backend line-coverage audit (Phase 5, Python stdlib `trace`):**
   - Execute unit tests under stdlib `trace.Trace` (zero external `coverage` package needed) and inspect unhit lines across `archive.py`, `exif.py`, `watcher.py`, `fs.py` planners, and modified `http_handler.py` branches to confirm all error/edge paths are exercised.

### 6.2 Playwright Real-Browser E2E (`tests/test_e2e_browser.py`)
1. **Cold-start performance regression check:** verify initial page load executes strictly 2 RTTs (`GET /` + `GET /_tfb/api/list?...&include_info=1`) with **zero** `/_tfb/api/exif` calls before opening EXIF.
2. **Smart bulk ZIP download filenames:** capture real `download.suggested_filename` and `Content-Disposition` for single item, 2 short items, 5 items (`+4more`), and recursive cross-directory selection; verify zero `selection.zip`.
3. **Interactive `#picker-dialog`:** single-click select + CTA update, re-click/blank deselect, dblclick & `›` enter, breadcrumbs, `Ctrl+L` path edit (invalid path inline error), inline `+ New folder` auto-select, self-nesting disabled for real dirs, Move same-dir disabled vs Copy same-dir duplicate ` (1)`, live conflict warning, backend `409` keeping picker open, dialog-scoped keyboard nav (`ArrowDown`/`ArrowUp`/`ArrowRight`/`Backspace`), layered `Escape` (mkdir -> path edit -> close keeping table selection), exact `"Copied"` / `"Moved"` grammar, `360x640` mobile & Dark mode.
4. **Top-layer toast sync, button copy feedback & `#preview-sha-bar`:** open `#preview-dialog`, click `#preview-sha-btn`, `#preview-copy-btn`, `#preview-save-btn` -> verify via `elementFromPoint()` that `#toast-container .toast` renders strictly **above `::backdrop`**; verify `.is-copied` green feedback (`✓ Copied`); full 64-hex SHA-256 matches `hashlib.sha256`; close & re-click hits cache (no 2nd `/_tfb/api/checksum`); saving invalidates cache & hides bar; closing modal returns `#toast-container` as first child of `#floating-dock` with zero `#upload-status` collision; `#copy-path-btn` icon flash; Tier 2 fallback does **NOT** falsely flash `.is-copied` and pressing `Escape` inside Tier 2 does NOT exit underlying preview fullscreen.
5. **Toggleable `···` menu:** open -> `aria-expanded="true"` + `.menu-open`; click same `···` again -> closed + `aria-expanded="false"` + `.menu-open` cleared.
6. **Smart right-click `contextmenu`:** single-row menu near cursor; `>= 2` selected & right-click selected row -> Bulk Context Menu (`N selected`, `Download ZIP`, `Move...`, `Copy...`, `Delete`, `Clear selection`); right-click unselected row -> single-item menu; bottom-right corner edge flip/clamp; `Shift+Right-Click` passthrough; inputs/preview body untouched; `--read-only` hides write actions in bulk context menu.
7. **External FS live sync:** external file create/modify updates browser automatically without manual refresh; external `shutil.rmtree` of current folder recovers automatically to surviving parent with toast; open inline editor unsaved text preserved while stale SHA-256 / EXIF caches invalidate.
8. **Custom `#name-tooltip`:** hover truncated long filename -> `#name-tooltip` visible with full filename (`fontSize >= 13px`) and native `title` temporarily removed (restored on mouseleave); hover short non-truncated filename -> tooltip stays hidden; hover symlink -> shows full name + `→ target`; hover truncated `#preview-title` inside open `#preview-dialog` -> tooltip renders above modal (`.in-modal`).
9. **Fullscreen preview modal & extended header alignment:** across text/editor, image, and PDF previews, `#preview-fullscreen-btn` expands dialog to full viewport (`width == viewport.width`, `height == viewport.height`), existing actions (`Wrap`, `Edit`, `Save`, `SHA-256`, `Copy`) remain usable; **1st `Escape` exits fullscreen** leaving `#preview-dialog` open, **2nd `Escape` closes `#preview-dialog`**; `×` closes directly from fullscreen in 1 click; `f` shortcut toggles fullscreen; `reduced_motion="reduce"` disables transitions; desktop (`1280x800`, `900x600`) & `360x640` mobile header alignment checks include `#preview-fullscreen-btn` alongside `#preview-close-btn` on Row 1.
10. **Image Viewer Pro & EXIF drawer:** `.preview-body.is-image-mode` has `padding === "0px"`; `+`/`−`/wheel updates scale & `%` readout, `1:1` sets `100%`, `Fit` resets transform & pan, pointer drag updates translation, double-click toggles Fit/1:1, alpha checkerboard defaults ON for `.png` and OFF for `.jpg` and toggles cleanly via `#preview-img-grid-btn` (`aria-pressed` + `.has-grid` + shortcut `g`), `#preview-exif-btn` opens EXIF drawer showing parsed JPEG EXIF fields (Camera, Exposure, GPS) with working `Copy GPS` `.is-copied` + top-layer toast, and non-EXIF PNG shows dimensions + `"No EXIF metadata found"` cleanly.

---

## 7. Acceptance Criteria (Definition of Done) & Phased Execution Runbook

### 7.1 Acceptance Criteria
- [x] Frontend is cleanly modularized (`src/tfb/static/js/01-core.js`–`08-boot.js`, `src/tfb/static/css/01-tokens-base.css`–`03-modals-preview.css`) with zero-build dev hot-reload and shared `esbuild` production assembly; backend keeps `http_handler.py` thin with `fs.py` planners, `archive.py`, `exif.py`, and `watcher.py` using collision-safe module prefixes.
- [x] Cold boot stays strictly 2 RTTs (`0` startup `/_tfb/api/exif` requests, `0` idle watcher watches, `ShellAsset.gzip < 34 KB` inside WireGuard's 2nd congestion window).
- [x] Multi-item archive downloads use backend-generated `<context>_<items>_<YYYYMMDD-HHMM>` names (dual `Content-Disposition` headers) with zero `"selection.zip"` hardcodes; single-item downloads retain original names.
- [x] Move/Copy use the interactive Google Drive-style `#picker-dialog` (click-to-select, dblclick/`›` enter, inline `+ New folder` with auto-select, `Ctrl+L` path input, live conflict/self-nesting/same-dir guards, dialog-scoped keyboard nav, layered `Escape`, fixed `"Copied"` grammar) backed by atomic 2-pass `plan_move_operations()` / `plan_copy_operations()`.
- [x] Toasts triggered while any `<dialog>` is open render cleanly above `::backdrop` via `#toast-container.in-modal` and return to `#floating-dock` on close; copy actions show in-button green `.is-copied` feedback (never falsely on Tier 2 fallback); `#preview-dialog` displays a dismissible, cached, save-invalidated full 64-char `#preview-sha-bar` with race guard.
- [x] Clicking the same row's `···` button toggles `#row-menu` closed with synchronized `aria-expanded` and `.menu-open` highlight.
- [x] Right-clicking rows opens a viewport-clamped context menu (smart bulk mode when `>= 2` selected & right-clicking a selected row; single-row otherwise; `Shift+Right-Click` native passthrough; inputs untouched; read-only safe).
- [x] On-demand `DirectoryWatcher` (`src/tfb/watcher.py`, Linux `inotify` via stdlib `ctypes` + `1.5s` polling fallback) pushes live external FS changes over `/_tfb/ws` with zero idle watches, `.tfb-tmp-*` filtering, debounce/throttle, race-free self-change suppression, root-prefix fix, deleted-folder ancestor recovery, and preview-editor safety.
- [x] Custom `#name-tooltip` displays crisp larger-font wrapped full names on truncated table filenames, symlinks (`→ target`), and truncated `#preview-title`, suppressing duplicate native `title` tooltips while preserving rest-state `title` attributes.
- [x] `#preview-dialog` supports smooth viewport-filling fullscreen across all preview types (text/editor, image, video, audio, PDF) with `f` shortcut, 2-stage `Escape` (exit fullscreen -> close), 1-click `×` close, `calc(100% - 76px)` mobile Row 1 alignment, and `prefers-reduced-motion` support.
- [x] Image Viewer Pro provides flush edge-to-edge canvas (`.is-image-mode`), cursor-anchored wheel zoom, pointer drag-pan, `Fit`/`1:1`/double-click toggle, floating bottom toolbar, toggleable alpha checkerboard (smart format defaults + `g` toggle), and an on-demand auth-guarded pure-stdlib EXIF drawer (`GET /_tfb/api/exif`, JPEG/PNG/WebP/TIFF + graceful non-EXIF fallback + `Copy GPS`/`Copy all` feedback).
- [x] `python3 scripts/build.py --check`, `python3 scripts/build.py --stats`, per-module `node --check`, stdlib `trace` backend coverage audit, and `python3 -m unittest -v test_file_browser.py` pass 100% with **`0 skipped`**, zero native browser dialogs, and zero unexpected console errors.
- [x] Version `2.2.0` and measured bundle sizes are synchronized across `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `file_browser.py`, `tests/`, `CHANGELOG.md`, `docs/design.md` (repo tree, API table, §6.7), `README.md`, and `docs/upgrade-v2.2.0.md`.
- [x] All 4 README screenshots (`docs/screenshots/main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`, `dark-mode.png`) are regenerated at `1280x800` against the rebuilt `v2.2.0` `file_browser.py` bundle with the `v2.2.0` badge verified in every PNG (mandatory per [AGENTS.md](../AGENTS.md)).
- [ ] Work completed on permanent `dev` branch; **explicit user confirmation obtained before `git commit` and `git push`**; merged via PR into `main` with annotated tag `v2.2.0` while preserving `dev`.

### 7.2 Phased Execution Runbook (After Doc Sign-Off)

| Phase | Actions | Key Files | Verification Gate |
| :--- | :--- | :--- | :--- |
| **Phase 0: Branch, Audit & Rules** | Sync permanent `dev` branch to `main` (`aba14ee`), finalize English `docs/upgrade-v2.2.0.md` (with conflict audit, cold-start proof, modular architecture & coverage plan), and record permanent invariants in `AGENTS.md` (no code edits, no commits). | `docs/upgrade-v2.2.0.md`, `AGENTS.md` | Branch is `dev`; `git status -s` shows only `M AGENTS.md` and `?? docs/upgrade-v2.2.0.md`; user approves plan. |
| **Phase 1: Backend Core & Thin Router** | Implement smart archive naming + dual `Content-Disposition`; `fs.py` 2-pass move/copy planners; `src/tfb/exif.py` + auth-guarded `GET /_tfb/api/exif`; race-free `src/tfb/watcher.py` (`inotify` + polling fallback); wire `server.py`, `http_handler.py` WS `watch` & `mark_internal_change()`, and `scripts/build.py` `MODULE_ORDER` (collision-safe prefixes). | `src/tfb/archive.py`, `src/tfb/fs.py`, `src/tfb/exif.py`, `src/tfb/watcher.py`, `src/tfb/http_handler.py`, `src/tfb/server.py`, `scripts/build.py` | Unit tests for archive naming, 2-pass move/copy, EXIF parser (incl. auth/read-only), and watcher pass cleanly. |
| **Phase 2: Frontend Modularization, HTML & CSS** | Update `src/tfb/assets.py` & `scripts/build.py` for shared ordered `static/css/*.css` and `static/js/*.js` assembly; update `index.html` (`#picker-dialog`, `#preview-sha-bar`, `#name-tooltip`, `.modal-window-controls` / `#preview-fullscreen-btn`); split and write `01-tokens-base.css`, `02-layout-table.css`, `03-modals-preview.css` (incl. `calc(100% - 76px)` mobile fix & `.is-image-mode`). | `src/tfb/assets.py`, `scripts/build.py`, `src/tfb/static/index.html`, `src/tfb/static/css/*.css` | Light/dark, `360px` & reduced-motion CSS review clean; dev-mode multi-file load works; zero `<select>`. |
| **Phase 3: Frontend Modular JS** | Split and implement `src/tfb/static/js/01-core.js` through `08-boot.js` integrating all 9 features cleanly with dialog-scoped shortcuts on `el.pickerDialog` & `el.previewDialog`. | `src/tfb/static/js/*.js` | `node --check` passes on every `js/*.js` file + assembled JS; zero native dialogs & zero `"selection.zip"`. |
| **Phase 4: Build & Size Budget** | Run `npm ci` if needed, rebuild via `python3 scripts/build.py`, verify `--stats` & `--check`, update size ceilings in `tests/test_frontend_build_and_http.py` (`ShellAsset.gzip < 34 KB`). | `file_browser.py`, `tests/test_frontend_build_and_http.py` | `scripts/build.py --check` exits `0`; sizes within §4.3 budget & WireGuard 2-window target. |
| **Phase 5: Full Test, Coverage & E2E Suite** | Implement all §6 unit, integration, static, cold-start, dev-cache & Playwright real-browser E2E tests; run full verbose suite plus stdlib `trace` coverage audit on backend modules. | `tests/test_transfers_archive.py`, `tests/test_http_api.py`, `tests/test_ws_security_cli.py`, `tests/test_edge_cases_and_cli.py`, `tests/test_frontend_build_and_http.py`, `tests/test_e2e_browser.py` | `python3 -m unittest -v test_file_browser.py` passes 100% with **`0 skipped`**; no untested backend error branches. |
| **Phase 6: Version, Rebuild, Screenshots & Docs Sync** | Bump version to `2.2.0` across `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `tests/__init__.py`, `tests/test_fs_multipart.py`; rebuild `file_browser.py`; regenerate all 4 `1280x800` screenshots (`docs/screenshots/*.png`) verifying `v2.2.0` badge; sync `CHANGELOG.md`, `docs/design.md` (tree, API, §6.7), `README.md`, and `docs/upgrade-v2.2.0.md`. | `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `file_browser.py`, `tests/`, `CHANGELOG.md`, `docs/design.md`, `README.md`, `docs/upgrade-v2.2.0.md`, `docs/screenshots/` | Re-run `scripts/build.py --check`, `--stats`, and `python3 -m unittest -v test_file_browser.py` (`0 skipped`). |
| **Phase 7: Confirm & Release** | Verify dynamic Git identity per [AGENTS.md](../AGENTS.md), summarize diff/stats/tests, **ask user before `git commit` and `git push`**, open PR `dev -> main`, tag `v2.2.0`, sync `dev`. | Git `dev` / PR / `main` / tag `v2.2.0` | Branches, PR checks, and commit identity clean. |
