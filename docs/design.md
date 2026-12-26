# Tiny File Browser — Design Document

> **Version:** `v2.2.1`  
> **Scope:** Architecture, protocols, security model, UI/UX requirements, build pipeline, and branching workflow for `Tiny-File-Browser` v2.2.1.

---

## 1. Overview & Goals

**Tiny File Browser** is a zero-runtime-dependency Python 3 web file manager engineered as a fast, ergonomic **SFTP replacement** for remote hosts accessed over trusted VPN tunnels (e.g., WireGuard, Tailscale) or SSH port forwarding.

### Design Principles
1. **Zero runtime dependencies:** 100% Python standard library at runtime (both bundled `file_browser.py` and dev execution require zero third-party packages on the host; build-time tooling is not restricted to stdlib-only).
2. **Single-file remote launch:** Preserves `curl --compressed -fsSL <url> | python3 - ...` execution with zero remote installation.
3. **Plain HTTP over VPN:** Transport encryption is delegated to WireGuard/VPN or SSH; the server focuses on HTTP/1.1 transfer speed, resumability, and browser-side safety.
4. **Maintainable source, portable artifact:** Developed as clean modules under `src/tfb/` (with real, unminified `.html`, `.css`, `.js` files) and bundled deterministically into `./file_browser.py` via `scripts/build.py` + pinned `esbuild`.

### Explicit Non-Goals
- Native TLS/HTTPS termination or ACME certificate management.
- Exposure to untrusted public networks without a VPN or reverse proxy.
- Multi-user accounts, RBAC, or persistent server databases.

---

## 2. Trust Boundary & Security Model

```mermaid
flowchart LR
    Browser["Browser (Client)"] <-->|"Plain HTTP/1.1 + WS inside tunnel"| VPN["WireGuard VPN / SSH Tunnel"]
    VPN <-->|"--bind wg0 / IPv4 / IPv6"| Server["Tiny File Browser v2.2.1"]
    Server <-->|"Confined to --root"| FS["Remote Filesystem"]
```

### Security Controls
1. **Network-interface binding (`--bind`):** Accepts IPv4, IPv6, or Linux/BSD interface names (e.g., `wg0`, `tailscale0`, `lo`), making it easy to bind strictly to a VPN NIC instead of `0.0.0.0`.
2. **Two-tier path confinement (`src/tfb/fs.py`):**
   - `resolve_browse_path()` resolves symlinks and enforces `resolved.relative_to(root)` unless `--follow-symlinks` is explicitly enabled.
   - `resolve_entry_path()` resolves **only the parent directory** inside `root` while keeping the leaf un-dereferenced—so deleting or renaming a symlink acts on the symlink itself (`unlink()`/`rename()`), never the target directory.
   - `inspect_entry()` uses `lstat()` so broken symlinks remain visible/deletable and outside-root symlinks never leak external file sizes.
3. **CSRF protection on mutating `POST` endpoints:** Validates `Sec-Fetch-Site` (`same-origin`/`none`) and `Origin` (must match `Host`), blocking cross-site browser attacks even over plain HTTP while keeping CLI `curl` usable.
4. **Optional lightweight access token (`--token`):** Constant-time `hmac.compare_digest` check supporting `?token=...` (sets `HttpOnly; SameSite=Lax` cookie and 302-redirects to strip token from URL), `Authorization: Bearer`, and `X-TFB-Token`. Auth checks always execute before shell `ETag`/`304` revalidation and before `GET /_tfb/api/exif`, `GET /_tfb/api/thumb`, `GET /_tfb/api/diff`, and `?snippet=1`.
5. **Read-only mode (`--read-only`):** Hard-blocks all mutating endpoints (`403`) and hides write controls in the UI.
6. **Sandboxed inline previews (`/_tfb/raw/*`):** Sends `X-Content-Type-Options: nosniff` and strict `Content-Security-Policy` (`sandbox` for `.html`/`.htm`/`.svg`/`.xml`) so uploaded files cannot execute scripts in the app origin.
7. **Atomic writes & validated batches:** Uploads and inline text saves write to hidden `.tfb-tmp-<rand>` siblings and commit via `os.replace()`, unlinking temp files on abort or error; Move/Copy run atomic 2-pass planning (`plan_move_operations()`, `plan_copy_operations()`) before mutating disk.
8. **Auditable plaintext backend:** Python runtime code stays unmangled and readable in `file_browser.py` (only docstrings and full-line comments are stripped at build time).

---

## 3. Repository & Build Architecture

```text
Tiny-File-Browser/
├── VERSION                      # Single source of truth for SemVer (2.2.1)
├── CHANGELOG.md                 # Keep a Changelog history
├── package.json                 # Private build manifest pinning esbuild@0.28.2 (devDependency only)
├── package-lock.json            # Deterministic npm lockfile for build-time esbuild
├── docs/
│   ├── design.md                # This document
│   ├── upgrade-v2.2.1.md        # v2.2.0 -> v2.2.1 upgrade plan, architecture & acceptance criteria
│   ├── upgrade-v2.2.0.md        # v2.1.3 -> v2.2.0 upgrade plan, architecture & acceptance criteria
│   ├── upgrade-v2.1.3.md        # v2.1.2 -> v2.1.3 upgrade plan, architecture & acceptance criteria
│   ├── upgrade-v2.1.0.md        # v2.0.0 -> v2.1.0 upgrade plan, benchmarks & acceptance criteria
│   ├── improvement-plan.md      # v1.0.0 -> v2.0.0 audit & roadmap
│   └── screenshots/             # Real UI screenshots referenced by README.md
├── src/tfb/
│   ├── config.py                # APP_NAME, __version__, ServerConfig dataclass
│   ├── fs.py                    # Path confinement, lstat inspection, 2-pass move/copy planners, search, Range, SHA-256
│   ├── exif.py                  # Pure-stdlib bounded EXIF/IFD1 thumbnail & image-dimension parser (JPEG/PNG/WebP/TIFF/GIF/BMP/SVG)
│   ├── diff.py                  # Pure-stdlib text/binary/image diff engine (_DIFF_* prefix, O(N) trim, gap slice, word marks)
│   ├── multipart.py             # Streaming multipart parser + RFC 5987 Content-Disposition
│   ├── archive.py               # Chunked streaming ZIP & TAR/TAR.GZ + build_archive_basename()
│   ├── ws.py                    # Thread-safe RFC 6455 WebSocketHub (per-client lock, async queue, ping)
│   ├── watcher.py               # On-demand ref-counted DirectoryWatcher (Linux inotify via ctypes + 1.5s polling)
│   ├── assets.py                # Dev-mode loader assembling css/*.css & IIFE js/*.js with multi-file mtime/size cache
│   ├── http_handler.py          # HTTP/1.1 (TCP_NODELAY), shell gzip/ETag/304, JSON gzip, Range/sendfile, APIs, WS watch
│   ├── server.py                # Dual-stack IPv4/IPv6 server, NIC resolution, fs_watcher, idle watchdog
│   ├── cli.py                   # CLI parser, auto-port fallback, startup banner
│   └── static/
│       ├── index.html           # Unminified SPA HTML shell (Card Mode, DnD pill, #diff-dialog, Hex/Edit/Gallery controls)
│       ├── css/                 # Ordered stylesheets: 01-tokens-base.css, 02-layout-table.css, 03-modals-preview.css
│       └── js/                  # Ordered ES modules assembled in one IIFE: 01-core.js through 09-boot.js (incl. 08-diff.js)
├── scripts/
│   └── build.py                 # AST bundler + shared static assembly + esbuild compiler + pre-gzip (--check, --stats)
├── tests/                       # Modular unit, subprocess integration & Playwright E2E suites (incl. test_e2e_browser.py)
├── test_file_browser.py         # Unittest discovery entrypoint
└── file_browser.py              # Auto-generated standalone single-file distribution (~247.6 KB, ~91.8 KB gzip)
```

### Bundling Pipeline (`scripts/build.py`)
1. Verifies `VERSION` matches `__version__` in `src/tfb/config.py`, and verifies installed `esbuild --version` matches the exact pin in `package.json` (`0.28.2`).
2. Parses each Python module in topological order (`exif.py` after `fs.py`; `diff.py` after `exif.py`; `watcher.py` after `ws.py`) using `ast`, strips module docstrings, relative imports, multi-statement function/class docstrings, and full-line comments (via `tokenize`, safe against `#` inside multiline strings), keeps all identifiers readable, and hoists deduplicated stdlib imports to the top.
3. Calls shared `load_static_assets()` to deterministically concatenate `sorted(src/tfb/static/css/*.css)` and wrap `sorted(src/tfb/static/js/*.js)` inside a single IIFE, compiles them via `esbuild` (`--loader=js --minify --target=es2020` and `--loader=css --minify`, stdin/stdout, zero temp files), minifies `index.html` via stdlib `minify_html()`, and inlines all assets into the SPA shell.
4. Pre-compresses the compiled shell with `gzip.compress(..., compresslevel=9, mtime=0)`, wraps `base85` bytes into 100-char ASCII literal lines (`_EMBEDDED_SHELL_GZIP_B85`), and emits a thread-safe `ShellAsset` cache (`get_shell_asset()` + backwards-compatible `render_shell_html()`).
5. Syntax-checks the generated bundle via `ast.parse()` before writing `./file_browser.py`. Supports `--check` (byte-exact determinism) and `--stats` (size breakdown).

---

## 4. Runtime Component Architecture

```mermaid
flowchart TD
    CLI["cli.py (parse_args, NIC resolve, auto-port)"] --> Server["ReusableTCPServer (IPv4/IPv6 + ServerConfig)"]
    Server --> Watchdog["Idle Timeout Watchdog (paused during transfers)"]
    Server --> Hub["WebSocketHub (async broadcast queue + ping heartbeat)"]
    Server --> Watcher["DirectoryWatcher (0 idle watches; inotify / polling)"]
    Server -->|"1 thread / conn (HTTP/1.1, TCP_NODELAY)"| Handler["FileBrowserHandler"]

    Handler --> Guards["Auth Token + CSRF + Read-Only Guards"]
    Guards --> Shell["GET /dir -> ShellAsset (pre-gzipped, ETag/304, Vary)"]
    Guards --> API["/_tfb/api/* (JSON gzip >= 1 KB, ?include_info=1, /exif, /thumb, /diff)"]
    Guards --> Download["/_tfb/download/* & /_tfb/raw/* (HEAD, Range/206, sendfile)"]
    Guards --> Archive["/_tfb/archive/* & POST /_tfb/api/archive (Smart naming, ZIP/TAR)"]
    Guards --> Upload["POST /_tfb/api/upload (Raw stream & Multipart -> atomic os.replace)"]
    Guards --> WS["GET /_tfb/ws (RFC 6455 + watch frames)"]
    WS <--> Hub
    WS -->|"set_client_watch / remove_client"| Watcher
    Watcher -->|"external / external_removed"| Hub
    Upload -->|"mark_internal_change + broadcast"| Hub
    API -->|"mark_internal_change + broadcast"| Hub
```

---

## 5. HTTP/1.1 & WebSocket Protocol Specification

### 5.1 Transport & Caching Optimizations
- **`TCP_NODELAY`:** `FileBrowserHandler.disable_nagle_algorithm = True` avoids Nagle / Delayed ACK pauses on HTTP/1.1 keep-alive connections.
- **SPA shell negotiation:** `send_shell_response()` serves pre-gzipped bytes (`50.4 KB` / `51,563 B`, within the approved `< 52 KB` single-shell ceiling) when `Accept-Encoding` allows `gzip` (RFC 9110 `q=0` respected), sets representation-specific ETags (`"<sha256[:16]>-gz"` vs `"<sha256[:16]>"`), `Cache-Control: no-cache, private`, and `Vary: Accept-Encoding`, and replies `304 Not Modified` (`0 B`) on matching `If-None-Match` (`exact`, weak `W/`, comma list, or `*`).
- **Dynamic JSON gzip:** `send_json()` gzips JSON payloads `>= 1,024 B` (`compresslevel=6, mtime=0`) when accepted and strictly smaller, setting `Content-Encoding: gzip` and `Vary: Accept-Encoding`.
- **2-RTT boot sequence:** SPA bootstrap calls `GET /_tfb/api/list?path=...&include_info=1` once (reusing a single `disk_usage_info()` call) instead of serializing `/_tfb/api/info` before `/_tfb/api/list`. All auxiliary endpoints (`/exif`, `/thumb`, `/diff`, `?snippet=1`) are strictly lazy on-demand.

### 5.2 Internal API & Streaming Endpoints (`/_tfb/*`)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/_tfb/api/info` | Server metadata (`version`, `hostname`, `read_only`, limits, disk usage) |
| `GET` | `/_tfb/api/list?path=/...&include_info=0\|1` | Directory entries (`lstat`-safe), breadcrumbs, parent, disk usage, optional coalesced `info` |
| `GET` | `/_tfb/api/search?path=/...&q=...` | Bounded recursive case-insensitive filename search |
| `GET` | `/_tfb/api/checksum?path=/...` | On-demand SHA-256 hex digest |
| `GET` | `/_tfb/api/exif?path=/...` | Lazy on-demand pure-stdlib EXIF & image dimensions (`_check_auth()` + `resolve_browse_path()`) |
| `GET` | `/_tfb/api/thumb?path=/...` | Lazy IFD1 JPEG thumbnail (`200 image/jpeg` + `ETag`/`304`, `nosniff`, `CSP: default-src 'none'`; `204` if absent) |
| `GET` | `/_tfb/api/diff?a=/...&b=/...` | Pure-stdlib diff (`text`/`binary`/`image`, `context`, `ignore_ws`, `tail`, `slice_a=S:E&slice_b=S:E`) |
| `GET` | `/_tfb/api/text?path=/...&tail=0\|1&snippet=0\|1` | Safe UTF-8 head/tail preview (`snippet=1` caps at `<= 1,024 B`, `<= 10` lines) with binary detection |
| `POST` | `/_tfb/api/save` | Atomic UTF-8 text save (`{"path", "content"}`) |
| `POST` | `/_tfb/api/mkdir` | Create folder (`{"path", "name"}`) |
| `POST` | `/_tfb/api/rename` | Symlink-safe rename (`{"path", "new_name"}`) |
| `POST` | `/_tfb/api/move` | Atomic 2-pass validated move (`{"sources": [...], "destination"}`) |
| `POST` | `/_tfb/api/copy` | Atomic 2-pass validated copy (`{"sources": [...], "destination"}`) |
| `POST` | `/_tfb/api/delete` | Batch symlink-safe delete (`{"paths": [...]}`) |
| `POST` | `/_tfb/api/upload?path=/...&conflict=rename\|overwrite\|skip` | Atomic raw single-file (`X-TFB-Filename`) or multipart upload (with `empty_dirs`) |
| `GET`/`HEAD` | `/_tfb/download/<path>` | Attachment download with `Accept-Ranges`, `206`/`416`, `ETag`/`304`, `os.sendfile()` |
| `GET`/`HEAD` | `/_tfb/raw/<path>` | Inline preview with `Range` + strict CSP sandbox |
| `GET`/`HEAD` | `/_tfb/archive/<path>?format=zip\|tar&compress=0\|1` | Zero-temp-disk chunked streaming archive with dual `Content-Disposition` |
| `POST` | `/_tfb/api/archive` | Streaming archive for multi-selected `paths` using smart `build_archive_basename()` naming |
| `GET` | `/_tfb/ws` | Scoped live-sync WebSocket (`hello`, client `watch` frames, internal/external `changed` events, Ping/Pong) |

### 5.3 Direct & Backward-Compatible Routes
- `GET /<dir>` serves the SPA shell hydrated for that directory; `GET /<file>` downloads the file directly (`wget`/`curl` friendly).
- Legacy v1 `GET /__ws` and `POST /<path>?action=upload|rename|delete` remain routed through the hardened v2 handlers.
- Early-rejected `POST` responses send `Connection: close` so unread request bodies never corrupt HTTP/1.1 keep-alive sockets.

---

## 6. Frontend UI & Responsive Design

Each UI requirement is tagged with the version in which it was introduced or revised.

### 6.1 Unified Address Bar & Breadcrumbs (`v2.1.1`)
- Single `32px`-tall unified address bar aligned with the `ZIP` button, replacing standalone Unicode glyphs with crisp `display: block` inline SVGs (`↑`, `↻`, Copy Path, home root icon, and `›` separators).
- Displays `root_name` as the root breadcrumb with distinct parent (hover pill) vs. current folder (bold text, `aria-current="page"`) styling and descender-safe line height (`1.45` / `22px`, including inside `#crumb-menu`).
- `ResizeObserver`-driven single-line overflow folding collapses intermediate ancestor folders into a `···` floating dropdown (`#crumb-menu`, clamped to `max-width: calc(100vw - 16px)` with inner item truncation for `360px` mobile viewports) plus `.path.is-tight` fallback.
- Clicking empty space in the address bar or pressing `Ctrl+L` (`Cmd+L`) opens inline path editing with normalization and Enter-to-jump navigation.

### 6.2 Monotonic Responsive Toolbar & Fixed Table Columns (`v2.1.2`)
- **Two-stage narrow breakpoints (`src/tfb/static/app.css`):**
  - At `<= 680px`, `.toolbar` locks to `flex-direction: column; align-items: stretch;`, eliminating the `680px–677px` **2-row → 1-row → 2-row** height bounce previously triggered across OS fonts and conflict-policy labels (`Rename` / `Overwrite` / `Skip`). `.col-modified` hides and `.col-name { width: auto !important; }` absorbs the freed column width so `.col-check` (`38px`) and `.col-actions` (`112px`) never inflate under `table-layout: fixed; width: 100%`.
  - At `<= 480px`, `.dropdown-prefix` (`On conflict:`) hides and `#filter-input` narrows (`220px` → `140px`) right before individual toolbar rows would wrap on narrow mobile viewports (`360px`).
- Read-only mode hides `#write-controls`, keeping the remaining toolbar row cleanly single-line across all tested widths (`920px` → `360px`).

### 6.3 Table Scroll-Overflow Cues & Visible Range (`v2.1.2`)
- **Zero-overlay edge shadows (`src/tfb/static/index.html`, `app.css`):** An outer `.table-shell` (`#table-shell`) frames `.table-wrap` and renders `pointer-events: none` top/bottom edge fade shadows (`.table-shell::before` / `::after`, toggled via `.can-scroll-up` / `.can-scroll-down`). CSS custom properties `--thead-h`, `--vscroll-w`, and `--hscroll-h` keep the top shadow flush beneath the sticky `<thead>` and ensure both shadows stop cleanly before vertical/horizontal scrollbars with zero persistent scroll-overflow floating pills obstructing file rows (transient upload status and toasts live inside the collapsible bottom-right `#floating-dock`; see §6.6).
- **Cross-browser thin scrollbar (`app.css`):** Always-visible `10px` rounded scrollbar styled for both light and dark themes (`::-webkit-scrollbar` with `@supports not selector(::-webkit-scrollbar)` Firefox `scrollbar-width: thin` fallback) so vertical/horizontal overflow stays discoverable on systems that otherwise hide overlay scrollbars.
- **Conditional footer range (`app.js`):** A `requestAnimationFrame`-throttled `O(log N)` binary-search tracker (`updateTableScrollIndicators()`, triggered on passive `scroll`, `ResizeObserver`, `renderTable()`, `loadDirectory()`, `updateBulkBar()`, and `window.resize`) updates `#footer-stats` to `Showing X–Y of N items (...)` only when vertically overflowing, keeping the plain `N items (...)` summary unchanged when all entries fit on screen.

### 6.4 Light / Dark Theme Toggle (`v2.1.2`)
- Manual `#theme-btn` (inline Sun/Moon SVG icons) in `.header-actions` toggles `:root` (`color-scheme: light`) and `:root[data-theme="dark"]` (`color-scheme: dark`) so both custom properties and native form controls update together.
- Defaults to OS `prefers-color-scheme`, persists explicit user selection in `localStorage` (`tfb_theme_v2`), initializes pre-paint via an inline `<head>` script for zero FOUC, and follows live OS `matchMedia` changes when no explicit override is saved.

### 6.5 Preview Modal Header Layout (`v2.1.2`)
- **Consistent close-button placement (`src/tfb/static/index.html`, `app.css`):** `#preview-close-btn` (`×`) sits directly under `.modal-header` (matching `#prompt-dialog` and `#help-dialog`) rather than inside `.modal-actions`.
- **Single-row desktop header (`> 680px`):** `.modal-title-group` (`flex: 1 1 0; min-width: 0`) stacks `#preview-title` above `#preview-meta` with single-line ellipsis truncation, descender-safe `line-height: 1.35` (`1.25` for meta), and hover `title` tooltips (`src/tfb/static/app.js`), while `.modal-actions` and `×` stay `flex: 0 0 auto; flex-wrap: nowrap;` on a single horizontal row regardless of filename length.
- **Mobile header (`<= 680px`):** Uses CSS flex `order` to keep `#preview-title`/`#preview-meta` and `×` pinned on Row 1 top-right while `.modal-actions` wraps cleanly onto Row 2 with zero horizontal overflow.

### 6.6 Zero-Shift Selection Bar, Collapsible Upload Dock, Honest Sizing & Unified Modals (`v2.1.3`)
- **Three-zone zero-collision spatial layout:** Moves `#bulk-bar` out of `.toolbar-panel` into `#table-shell` overlaying `<thead>` right of sticky `th.check-cell` (`0px` layout shift, dynamic `--check-w`, `39px` `--thead-h` fallback, `visibility: hidden` on obscured `thead` controls, `flex-wrap: nowrap` compaction down to `360px`). Combines `#toast-container` (`:empty { display: none; }`) above `#upload-status` inside a bottom-right `#floating-dock` (`right: 16px; bottom: 40px; z-index: 35`, `right: 12px` at `<= 480px`), strictly above single-line `.app-footer` and beneath `.dropdown-panel` (`z-index: 40`).
- **Collapsible upload dock & FIFO queue:** Starts expanded with `border-radius: 12px` in both expanded and `.is-collapsed` states (preserving full-width bottom `4px` `<progress>` bar with separate `::-webkit-progress-bar`, `::-webkit-progress-value`, and `::-moz-progress-bar` rule blocks). Active-upload `×` idempotently collapses instead of hiding active Cancel controls; `createEmptyDirs(emptyDirs, targetDir, signal)` honors captured `targetDir`, reports HTTP/network failures, and aborts on Cancel; overlapping uploads serialize FIFO in `try / finally` with cumulative session reporting and honest `0 B` / empty-folder-only summaries.
- **Honest selection & footer statistics:** Pure-frontend classification via `state.selectedMeta` never displays partial byte sums when folders or unknown-size entries (broken/escaped symlinks, `kind === "other"`) are selected; `#bulk-summary.title` retains the full summary and subtotal note. Single-line `.app-footer` (ellipsis + `title`) omits `0 B` on folder-only views and labels `files: <size>` / `other`.
- **Selection ergonomics:** `syncSelectAllState()` keeps `#select-all` `checked` and `indeterminate` synchronized across all selection paths; Shift+Click clamps indices safely after filtering/toggling; `Escape` closes open dropdowns before clearing selection; `prefers-reduced-motion: reduce` disables `bulkBarIn` and `dockIn`.
- **Unified confirmation modal & zero native dialogs:** Replaces `window.confirm()` on delete with themed `<dialog id="confirm-dialog" class="modal compact-modal">` (`.button.danger-primary`, safe Cancel default focus, symlink-first delete copy, `kind === "dir"` bulk recursive hint, real single-item name on 1-item bulk delete, `close`-event cleanup, and `hasOpenModal()` shortcut/`Escape` isolation). Hardens `openPrompt()` (`readOnly` mode + `close`-event cleanup) and replaces `window.prompt()` in `copyText()` with a modal-aware two-tier fallback (topmost open `<dialog>` `<textarea>` + `execCommand("copy")`, then read-only `openPrompt()`). Zero native `confirm`/`prompt`/`alert` calls remain in `src/tfb/static/js/*.js`. See [docs/upgrade-v2.1.3.md](upgrade-v2.1.3.md).

### 6.7 Interactive Move/Copy Picker, Smart Menus, Live FS Watcher, Fullscreen Preview & Image Viewer Pro (`v2.2.0`)
- **Smart archive naming & dual headers (`src/tfb/archive.py`, `src/tfb/http_handler.py`):** Multi-item downloads emit `<context>_<items>_<YYYYMMDD-HHMM>` basenames with both ASCII `filename="..."` and RFC 5987 `filename*=UTF-8''...`; frontend parses `Content-Disposition` (zero `"selection.zip"`).
- **Interactive Move/Copy picker (`#picker-dialog`, `05-picker.js`):** Google Drive-style modal with click select, dblclick/`›` enter, breadcrumbs, `Ctrl+L` path input, inline `+ New folder` auto-select, live conflict/self-nesting/same-dir guards, keyboard nav, layered `Escape`, and fixed `"Moved"`/`"Copied"` grammar backed by atomic 2-pass `plan_move_operations()` / `plan_copy_operations()`.
- **Top-layer toast sync, copy feedback & SHA-256 bar:** Reparents `#toast-container.in-modal` into the topmost open `<dialog>` above `::backdrop` (returning to `#floating-dock` on `close`); `copyText()` returns `Promise<boolean>` driving `WeakMap`-backed green `.is-copied` feedback; dismissible full 64-char `#preview-sha-bar` caches per file, guards races, and invalidates on save or live sync.
- **Toggleable `···` menu & smart right-click context menu (`04-menus-actions.js`):** Re-clicking `···` toggles `#row-menu` closed (`aria-expanded`, `.menu-open`); right-clicking rows opens viewport-clamped bulk/single menus (`Shift+Right-Click` native passthrough, inputs untouched, `--read-only` safe).
- **On-demand external FS watcher (`src/tfb/watcher.py`, `08-boot.js`):** Ref-counted Linux `inotify` (`ctypes`, 0 idle watches/CPU) + `1.5s` `scandir` polling fallback, `.tfb-tmp-*` ignore, debounce/throttle, race-free `mark_internal_change()`, root-prefix WS fix, deleted-folder ancestor recovery, and inline-editor safety.
- **Custom hover popover (`#name-tooltip`):** Single global popover for truncated `.name-link`, symlink targets, and truncated `#preview-title` (`.in-modal`), stashing `title` into `data-saved-title` only while shown so rest-state `title` attributes stay intact.
- **Fullscreen preview modal & Image Viewer Pro (`06-preview.js`, `src/tfb/exif.py`):** `.modal-window-controls` (`#preview-fullscreen-btn` + `#preview-close-btn`, `calc(100% - 76px)` mobile Row 1), `f` shortcut, 2-stage `Escape`, `prefers-reduced-motion`, flush `.is-image-mode`, cursor-anchored wheel zoom, drag-pan, `Fit`/`1:1`/dblclick, toggleable alpha checkerboard (`g`), and lazy auth-guarded pure-stdlib EXIF drawer (`GET /_tfb/api/exif`, `i` toggle, `Copy GPS`/`Copy all`). See [docs/upgrade-v2.2.0.md](upgrade-v2.2.0.md).

### 6.8 Drag & Drop, Card Mode, Gallery, Opt-In Hex Mode, Online Diff & Zero-Jump Polish (`v2.2.1`)
- **Zero-jump picker & floating SHA-256 bar (`05-picker.js`, `06-preview.js`, `01-core.js`):** Fixed-height `#picker-dialog` (`min(500px, 82vh)`, mobile `min(540px, 88vh)`) keeps `#picker-status.is-empty` permanently mounted and adds `mode: "file"` (`pickFileForDiff()`). `#preview-sha-bar` floats (`position: absolute`) inside `.preview-content-shell` (`0px` push, `0` Image Viewer re-fits) with fixed-width copy buttons and `preventScroll: true` Tier 1 clipboard fallback.
- **Google Drive Drag & Drop (`09-boot.js`, `07-uploads.js`):** Non-occluding dashed `#drop-zone` frame and floating `#drop-pill` enable targeted external uploads and internal single/batch Move or live `Alt`-Copy across folder rows, cards, breadcrumbs, and `#back-btn`, with `.is-drag-source` Move dimming vs `.is-drag-copy-source` Copy restore, compact neutral `setDragImage` ghost, and unselected single-item drag preserving `state.selected` (disabled `--read-only`).
- **List & Card Modes & two-state interaction (`03-table.js`, `04-menus.js`, `09-boot.js`):** `#view-toggle` (`v`, `localStorage: tfb_view_v2`) sits beside `ZIP` with white inactive fill vs soft light-blue active tint in Day/Dark themes, Google Drive `Folders` + `Files` sections (`360px` 2-col mobile), zero-shift `.card-header-bar` with joined `.sort-control-group` (`↑ Asc` / `↓ Desc`, compact `↑` / `↓` at `<= 480px`) + `#bulk-bar` (`Download` on 1 regular file; `Download ZIP` otherwise), single-click `.focused` highlight when unselected and click-to-toggle Selection Mode once entered (deselecting the last item auto-exits back to browse highlight; checkbox, right-click `Select`/`Deselect`, `Ctrl`/`Shift+Click`, `Ctrl+A`, Marquee), document-level blank-click clear (header/toolbar/footer/margins; two-step when a menu is open so the 1st click closes the menu and the 2nd clears), capture-phase menu/dropdown outside-click dismiss, `dblclick` open, `Enter` intercept on focused `.name-link`, layered `Esc`, touch single-tap fallback when unselected, blank-canvas context menus, `--read-only` empty `#row-menu` guard, in-place `syncSelectionDom()` bulk clear, Card Mode `Showing X–Y of N items` footer range, lazy `IntersectionObserver` IFD1 thumbnails (`GET /_tfb/api/thumb`), `is-cover` vs `is-contain` + `.has-grid`, and `?snippet=1` text cards.
- **Smooth zoom, circular Gallery, EXIF Pin/auto-widen, smart text/binary detection & opt-in Hex Mode (`src/tfb/fs.py`, `06-preview.js`):** `deltaMode`-normalized exponential zoom with Safari `gesture*` guards; circular `<`/`>` Gallery navigation (`←`/`→`, swipe, `<= 8 MB` preload) preserving fullscreen and EXIF drawer; optional persisted EXIF `Pin`/`Pinned` toggle (`tfb_exif_pin_v2`) and `.has-exif-open` auto-widening (`min(1320px, 96vw)`); expanded `TEXT_EXTENSIONS`/`TEXT_FILENAMES` (incl. `.pem`, `.crt`, `.key`, `.pub`) + shared `is_binary_bytes()`; `KNOWN_BINARY_EXTS` zero-request `#preview-binary-card` vs unknown-extension `api/text` probe; `16 KB` Range-paginated `xxd` `8 + 8` Hex view with synced hover, `Go to offset`, `Copy Hex`, and `Text ↔ Hex` / `Image ↔ Hex`.
- **Online File Diff (`src/tfb/diff.py`, `GET /_tfb/api/diff`, `08-diff.js`):** 2-file `#bulk-diff-btn` and `Compare with...` entry points; unified `.modal-header` (inline `#diff-summary-bar` + `Swap A↔B`/`↻ Reload`, hiding `#diff-toolbar` on non-text diffs); explicit `<colgroup>` + `colspan="2"` `.diff-pane-head` Split headers (`[A]`/`[B]` badges, `2px` center divider; matching badges in Unified); 3-tier large-file defense (colon-delimited `slice_a=S:E&slice_b=S:E` expandable gaps max 200 lines, Head/Tail `1 MB`/`15,000`-line bounded diff + SHA-256 `<= 100 MB`, `500`-row progressive render); Split/Unified (`<= 680px` auto-Unified), single-side copy guard, clickable `#diff-minimap`, `.patch` copy/download, live WS `#diff-stale-banner`, unified 3-column `.diff-meta-table` for binary/image diffs (`Preview` row 1 for `0px` centerline alignment, soft rose `.is-diff-mismatch`, neutral `Modified` row, per-side SHA-256 `Copy`, `View EXIF` for images, opt-in Hex links), and fullscreen (`f` + 2-stage `Escape`).
- **Dirty-guarded Text Edit Mode (`01-core.js`, `06-preview.js`):** Adds `Cancel` and `#preview-dirty-badge` (`Unsaved`), hides `Head`/`Tail`/`Wrap`/`Copy`, binds `Ctrl+S`/`Cmd+S`, and guards `×`/`Esc`/`Cancel`/`Hex`/`beforeunload` via 3-way `#confirm-dialog` (`openConfirmChoice()`). See [docs/upgrade-v2.2.1.md](upgrade-v2.2.1.md).

---

## 7. Versioning & Branching Policy

- Follows [Semantic Versioning](https://semver.org/):
  - `VERSION` file is the single source of truth.
  - `scripts/build.py` enforces parity between `VERSION`, `src/tfb/config.py:__version__`, and bundled `file_browser.py:__version__`.
  - Releases are documented in `CHANGELOG.md` and tagged with annotated SemVer tags on `main` (`v1.0.0`, `v2.0.0`, `v2.1.0`, `v2.1.1`, `v2.1.2`, `v2.1.3`, `v2.2.0`, `v2.2.1`, ...).
- Uses a **unified permanent `dev` branch** workflow (no per-version branch proliferation):
  - All development and verification occurs on `dev`.
  - Once verified, `dev` is merged into `main` via Pull Request.
  - `dev` is never deleted after merge; it is synced/fast-forwarded with `main` and reused for subsequent releases.
