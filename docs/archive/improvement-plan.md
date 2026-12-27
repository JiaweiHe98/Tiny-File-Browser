# Tiny File Browser — Audit & Improvement Plan

> **Status:** Approved Plan — Baseline `v1.0.0`, Target `v2.0.0` (branch `v2.0.0`)  
> **Target Goal:** Evolve `Tiny-File-Browser` from the `v1.0.0` single-file prototype into a fast, reliable, ergonomic **zero-dependency SFTP replacement** for Python-equipped remote machines over trusted VPNs (e.g., WireGuard, Tailscale, SSH tunnels).

---

## 1. Guiding Principles

Every proposed change respects the core product identity:
1. **Zero third-party dependencies:** 100% Python standard library on the remote machine.
2. **One-command remote launch:** Preserve `curl -fsSL <url> | python3 - ...` single-file execution.
3. **Plain HTTP over VPN:** Do not add TLS complexity; instead optimize HTTP performance, VPN-interface ergonomics, and browser-side safety (CSRF / accidental-exposure protection).
4. **Beat SFTP where SFTP hurts:** Fast bulk transfers, resumable large downloads, streaming folder downloads, instant log/image preview, drag-and-drop uploads, and clean UX.

---

## 2. Codebase Audit (Concrete Bugs & Debt)

### 2.1 High-Severity Bugs (Correctness & Data Safety)

| # | Area | Location | Issue & Impact | Proposed Fix |
| :--- | :--- | :--- | :--- | :--- |
| B1 | **Corrupted partial uploads** | `file_browser.py:600-602` | `upload_files()` streams directly into the final destination file. A cancelled tab, dropped VPN link, or malformed multipart body leaves a half-written corrupted file on disk. | Stream into a hidden sibling temp file (e.g., `.tfb-tmp-<rand>`) and atomically `os.replace()` only after the boundary completes; unlink temp file in `except`/`finally`. |
| B2 | **Symlink deletion & rename hazard** | `file_browser.py:59-75`, `518-556` | `safe_join()` calls `candidate.resolve()`. Deleting or renaming a symlink pointing *inside* `root` deletes/renames the **target file/directory** (`shutil.rmtree(target)`) instead of the symlink itself. | Separate `resolve_browse_path()` (for reading/traversing) from `resolve_entry_path()` (resolves parent only, preserves final symlink via `lstat()`/`is_symlink()`). Unlink symlinks with `unlink()`, never `rmtree()`. |
| B3 | **Broken download error recovery** | `file_browser.py:500-516` | `try ... except OSError` wraps both header writing and the body streaming loop. If the client disconnects mid-download (`ConnectionResetError`), `send_error_page()` writes a second HTTP response into the broken socket. | Open and `fstat()` the file **before** calling `send_response()`; catch `BrokenPipeError`/`ConnectionResetError` cleanly during body streaming without sending error HTML. |
| B4 | **Multipart header parsing bugs** | `file_browser.py:249-261`, `571` | 1) `boundary` parsing fails if parameters follow `boundary=...` (e.g., `; charset=utf-8`). 2) `parse_content_disposition()` splits blindly on `;`, truncating filenames containing `;`, and ignores RFC 5987 `filename*=`. 3) `Content-Length` `int()` has no `ValueError` guard. | Parse `Content-Type` parameters properly (extract token up to `;`), parse quoted parameters safely with RFC 5987 `filename*=` decoding, and guard `Content-Length` parsing with `400`/`411`. |
| B5 | **WebSocket race condition & thread leak** | `file_browser.py:648-655`, `656-685`, `1812-1838` | 1) `broadcast()` and Pong replies call `client.sendall()` concurrently with **no per-client lock**, risking interleaved/corrupted frames. 2) No socket timeout on `sendall()`—a silently dropped WireGuard peer can block an HTTP `POST` thread indefinitely. 3) `read_ws_frame()` uses `recv(2)` instead of `recv_exact(2)` and accepts unbounded 64-bit payload lengths (memory DoS). | Wrap each WS client with a per-client write `Lock` and socket write timeout; broadcast asynchronously (or with short timeout + dead-socket pruning); use `recv_exact(2)` and cap incoming client frame size (e.g., 64 KB); add periodic server-side Ping heartbeat. |
| B6 | **Broken symlinks & external symlinks in listing** | `file_browser.py:377-382` | `entry.stat()` follows symlinks: broken symlinks raise `OSError` and vanish silently (impossible to see/delete), while symlinks pointing outside `root` still appear with external file sizes before failing with 403 on click. | Use `entry.lstat()` + explicit symlink inspection: show symlink badge, render broken/escaped symlinks gracefully without leaking external metadata, and allow unlinking them. |
| B7 | **CSRF vulnerability on plain HTTP** | `file_browser.py:323-345` | `POST ?action=delete\|rename\|upload` accept CORS "simple requests" with no `Origin`/`Sec-Fetch-Site` check. Another browser tab could delete remote files via CSRF against `127.0.0.1` or a predictable WireGuard IP. | Enforce `Sec-Fetch-Site` / `Origin` same-origin validation on all mutating endpoints (allowing CLI `curl` with no `Origin` header, or requiring a custom header like `X-TFB-Action: 1` for browser requests). Optionally add `--token`. |
| B8 | **Flaky/failing WebSocket unit test** | `test_file_browser.py:508`, `520` | `connect_websocket()` calls `sock.recv(4096)`, which on Linux loopback swallows the immediately-sent `{"type": "hello"}` frame along with HTTP `101` headers, causing `test_websocket_receives_hello_and_file_change_events` to time out. | Read handshake bytes until `\r\n\r\n` and buffer any trailing bytes for `recv_ws_frame()`. Also reduce test suite runtime (~15.6s → <1s) by using a shorter `poll_interval` in `ServerCase`. |

### 2.2 Medium-Severity Architectural & Performance Debt

| # | Area | Current State | Impact | Proposed Fix |
| :--- | :--- | :--- | :--- | :--- |
| A1 | **HTTP/1.0 & no Range/HEAD** | `BaseHTTPRequestHandler` defaults to `HTTP/1.0`; no `do_HEAD`; no `Accept-Ranges` / `206 Partial Content`. | Large file downloads over VPN cannot resume after hiccups; `curl -C -`, `wget -c`, `aria2c`, and HTML5 video/audio seeking fail. | Upgrade handler to `protocol_version = "HTTP/1.1"` with `Content-Length` on every response (including errors), add `do_HEAD`, and implement RFC 9110 `Range` + `If-Range` / `ETag` / `Last-Modified`. |
| A2 | **Small I/O buffers & no zero-copy** | Fixed 128 KB Python read/write loops for downloads and uploads. | Higher Python CPU usage on gigabit WireGuard/LAN transfers. | Increase default transfer chunk size (e.g., 512 KB–1 MB) and use `os.sendfile()` on POSIX when streaming full/ranged files. |
| A3 | **Class-global state** | `FileBrowserHandler.root` is mutated globally (`file_browser.py:1863`). | Prevents multiple server instances in the same process and complicates testing. | Store configuration (`root`, `read_only`, `token`, `idle_timeout`, etc.) on the server instance (`self.server.config`). |
| A4 | **Routing namespace collision** | `/__ws` collides if a served folder contains a file/dir named `__ws`. | Unreachable file/folder named `__ws`. | Reserve a clean, unmistakable internal prefix (e.g., `/_tfb/ws`, `/_tfb/api/...`) or query-based dispatch for root-level special endpoints, and document the reserved prefix clearly. |
| A5 | **Full HTML swap on WS sync** | Every mutation refreshes *every* tab regardless of path, triggers double-refresh on the originating tab, and wipes scroll position / column widths / open menus. | Janky UX during concurrent usage or large directories. | Move directory data to a JSON API (`/_tfb/api/list?path=...`) and render rows client-side, or scope refreshes to affected parent directories and preserve scroll/sort/column state. |
| A6 | **F-string HTML/CSS/JS monolith** | 1,050+ lines of CSS/JS with doubled `{{`/`}}` inside `page()`. | Hard to maintain, no editor linting/highlighting, error-prone diffs. | Adopt modular `src/` + zero-dependency single-file bundler (see Section 5). |

---

## 3. Target Architecture & Feature Roadmap (SFTP Replacement)

To genuinely replace SFTP over WireGuard, prioritize work in four clear phases.

### Phase 0 — Stability, Safety & Test Foundation (P0)
*Make the existing feature set rock-solid before adding new features.*
- **Fix all P0 bugs (B1–B8):**
  - Atomic temporary-file uploads with automatic cleanup on abort/error.
  - Symlink-safe rename/delete and `lstat()`-based listing (show symlink badge + target indicator).
  - Clean `send_download` error handling after headers are sent.
  - Proper RFC-compliant multipart boundary & `Content-Disposition` (`filename*=`) parsing.
  - Per-client WebSocket write locks, write timeouts, frame-size cap, `recv_exact(2)`, and Ping/Pong heartbeat.
  - CSRF protection (`Origin` / `Sec-Fetch-Site` + custom header `X-Requested-With` / `X-TFB-Action`).
  - Move config off `FileBrowserHandler` class attributes onto server instance.
  - Fix the failing WebSocket test and speed up the test suite.
- **HTTP/1.1 + Resumable Downloads (`Range` / `206` / `HEAD`):**
  - `Accept-Ranges: bytes`, `ETag`, `Last-Modified`, `do_HEAD`, `206 Partial Content`, `416 Range Not Satisfiable`.
  - Enables `curl -C -`, `wget -c`, `aria2c -x 4`, browser pause/resume, and media scrubbing.
  - Use `os.sendfile()` where available for maximum VPN throughput.

### Phase 1 — WireGuard / Remote-Host Ergonomics & Core SFTP Gaps (P1)
*Close the biggest functional gaps vs. SFTP and make launching over WireGuard effortless.*
- **WireGuard / NIC-aware CLI:**
  - `--bind wg0` (bind by network interface name on Linux/macOS, resolving its IPv4/IPv6 address automatically so users never accidentally expose on `0.0.0.0` or manually run `ip addr`).
  - Dual-stack / IPv6 support (`AF_INET6` when binding an IPv6 address such as WireGuard ULA `fd00::/8` or `::1`).
  - `--port 0` or automatic next-free-port fallback when `8000` is busy, printing the exact clickable URL(s) on startup.
  - `--read-only` / `-r` flag to disable all mutating endpoints and hide mutating UI controls.
  - Optional lightweight `--token` (`--token auto` prints a one-click `http://<wg-ip>:<port>/?token=...` URL that sets an `HttpOnly` cookie, protecting shared WireGuard meshes without typing passwords).
  - `--idle-timeout <minutes>` so forgotten ephemeral servers exit cleanly on their own.
- **Folder & Batch Downloads (Streaming Archive):**
  - Stream any folder—or multi-selected files/folders—as a `.zip` (default `ZIP_STORED` for wire-speed transfer with near-zero CPU, optional `?format=tar` or `?compress=1` for text/logs) directly to the HTTP socket using a custom non-seekable streaming wrapper or `tarfile` stream (zero temp disk space required on the remote host!).
- **Core File Operations:**
  - **New Folder (`mkdir`)** button in toolbar.
  - **Move / Copy** files and folders to another directory within root.
  - **Upload Overwrite / Skip / Auto-Rename policy** toggle + **Cancel upload** button.
  - **Per-file queued uploads** (with optional 2–3x concurrency and per-file progress + ETA) instead of a single giant all-or-nothing `FormData` POST, plus support for empty folders and `Ctrl+V` clipboard file/image paste.

### Phase 2 — Fast Inspection & Daily-Driver File Manager UX (P2)
*Make browsing remote servers genuinely faster than terminal + SFTP.*
- **In-Browser Quick Preview Modal (`?action=preview` / inline):**
  - Distinguish **Preview** (click filename or eye icon) vs **Download** (download button) — or configurable default click behavior.
  - Instant preview for:
    - Plain text, logs, code, JSON, CSV, Markdown (capped/tailed safely for huge multi-GB log files, e.g., first/last N KB with "Load more" or "Download full file").
    - Images (`png`, `jpg`, `webp`, `gif`, `svg` rendered safely without script execution via `Content-Security-Policy: sandbox`).
    - Audio / Video (leveraging Phase 0 HTTP `Range` support) and PDFs.
  - Optional lightweight text editor for small config/script files (when not in `--read-only` mode).
- **Table Productivity & Navigation:**
  - Clickable column sorting (**Name**, **Size**, **Modified**, ascending/descending; persisted in `localStorage`).
  - Instant client-side filter box + optional server-side recursive filename search (`/_tfb/api/search?q=...` with result limit and timeout).
  - **Show/hide dotfiles** toggle (`.git`, `.env`, etc.).
  - **Multi-select checkboxes** (with `Shift+Click` range select) + floating bulk action bar (`Download ZIP`, `Move`, `Delete`).
  - **Keyboard shortcuts:** `/` focus filter, `Backspace` parent dir, `u` upload, `n` new folder, `Esc` close modal/menus, `↑`/`↓`/`Enter` navigate.
  - **Status footer:** item count, selected count/size, and remote disk free space (`shutil.disk_usage(root)`).
- **Smarter Live Sync:**
  - Scope WebSocket refresh to matching parent directory (`data.path === currentDir`).
  - Avoid double-refresh on the tab that initiated the mutation.
  - Optional lightweight polling watcher on the currently viewed directory (or manual Refresh button) so files created via SSH/terminal also appear automatically.

### Phase 3 — Polish & Power-User Extras (P3)
*Nice-to-have additions if needed after P0–P2.*
- **Copy direct `curl` / `wget` download command** from row action menu (super handy when transferring between two remote servers over WireGuard!).
- **Terminal QR code** on startup (ASCII/Unicode block chars, pure stdlib) for quickly grabbing files onto a phone connected to WireGuard.
- **Symlink follow policy flag (`--follow-symlinks`)** for power users who intentionally want to traverse symlinks outside `--root` (off by default).
- **Optional checksum action** (SHA-256 / MD5 computed on demand) to verify large transferred artifacts.

---

## 4. Proposed API Design (Decoupled Shell + JSON API)

Moving from SSR-only HTML replacement to a clean **single HTML shell + JSON API** under `/_tfb/api/*` solves multiple problems at once: no state loss on refresh, cleaner sorting/filtering/multi-select, easier testing, and scriptability from `curl`.

```mermaid
flowchart LR
    subgraph Client["Browser App (SPA Shell)"]
        UI["Table / Preview / Upload Queue"]
    end
    subgraph Server["Tiny File Browser (HTTP/1.1)"]
        Shell["GET /<dir> -> HTML Shell (or direct file download)"]
        API["/_tfb/api/* (JSON endpoints)"]
        Raw["/_tfb/raw/<path> (Inline preview w/ Range & CSP sandbox)"]
        DL["/_tfb/download/<path> (Attachment w/ Range & sendfile)"]
        Arc["POST /_tfb/archive (Streaming ZIP / TAR)"]
        WS["GET /_tfb/ws (Scoped Live Sync)"]
    end
    UI <--> API
    UI --> Raw
    UI --> DL
    UI --> Arc
    UI <--> WS
```

### Proposed Endpoints
- `GET /_tfb/api/info` → server capabilities (`read_only`, `hostname`, `root_name`, `disk_free`, `disk_total`, `version`).
- `GET /_tfb/api/list?path=/sub` → JSON directory listing (`entries`: `name`, `kind` (`file`|`dir`|`symlink`), `size`, `mtime`, `symlink_target`, `broken`, `escaped`).
- `GET /_tfb/download/<path>` & `HEAD /_tfb/download/<path>` → attachment download with `Range` + `ETag` + `sendfile`.
- `GET /_tfb/raw/<path>` & `HEAD /_tfb/raw/<path>` → inline preview with `Range` + strict `Content-Security-Policy: default-src 'none'; img-src 'self'; media-src 'self'; style-src 'unsafe-inline'` (prevents stored XSS from uploaded HTML/SVG files!).
- `POST /_tfb/api/upload?path=/sub&conflict=rename|overwrite|skip` → streaming single-file or multipart upload with atomic temp-file commit.
- `POST /_tfb/api/mkdir` → `{"path": "/sub", "name": "new-folder"}`.
- `POST /_tfb/api/rename` → `{"path": "/sub/old", "new_name": "new"}`.
- `POST /_tfb/api/move` → `{"sources": ["/a", "/b"], "destination": "/target"}`.
- `POST /_tfb/api/delete` → `{"paths": ["/a", "/b"]}` (batch delete).
- `POST /_tfb/api/archive` → `{"paths": ["/dir1", "/file2"], "format": "zip"|"tar"}` → streams archive directly.
- `GET /_tfb/ws` → scoped WebSocket events (`hello`, `changed`, server Ping/Pong).

> **Backward Compatibility Note:** Direct `GET /path/to/file.ext` can continue to download the file directly (great for `wget`/`curl` users who copy the URL), while `GET /path/to/dir` serves the UI shell hydrated for that directory.

---

## 5. Codebase Structure Recommendation (Single-File Distribution vs. Maintainability)

Right now, `file_browser.py` is 1,884 lines because Python, HTML, CSS, and JS are all fused into one file. Adding P0–P2 features directly into a single raw Python f-string would push it past 3,500+ lines and make it painful to maintain.

### Option A (Recommended): Modular Source + Zero-Dependency Single-File Bundler
Maintain clean, idiomatic source files during development, and generate the single-file `file_browser.py` via a tiny stdlib build script (`scripts/build.py`):

```text
Tiny-File-Browser/
├── docs/
│   ├── design.md
│   └── improvement-plan.md
├── src/
│   └── tfb/
│       ├── cli.py           # CLI args, interface IP resolution (--bind wg0), idle timer
│       ├── config.py        # ServerConfig dataclass
│       ├── fs.py            # Path confinement, symlink-safe ops, atomic upload, archive streaming
│       ├── http_handler.py  # HTTP/1.1 routing, Range/HEAD/sendfile, CSRF/token checks
│       ├── multipart.py     # Streaming multipart parser + RFC 5987 Content-Disposition
│       ├── server.py        # Dual-stack ThreadingTCPServer + shutdown handling
│       ├── ws.py            # RFC 6455 framing, per-client locks, ping/pong heartbeat
│       └── static/
│           ├── index.html   # Clean HTML template (no Python escaping)
│           ├── app.css      # Real .css file (lintable, IDE-highlighted)
│           └── app.js       # Real .js file (lintable, IDE-highlighted)
├── scripts/
│   └── build.py             # Stdlib-only bundler -> emits standalone ./file_browser.py
├── tests/
│   ├── test_fs.py
│   ├── test_http.py
│   ├── test_range_download.py
│   ├── test_upload.py
│   ├── test_archive.py
│   ├── test_ws.py
│   └── test_bundle.py       # Verifies bundled file_browser.py passes all tests!
├── file_browser.py          # Generated single-file artifact (keeps curl | python3 - working!)
└── README.md
```

- **Pros:** Full IDE syntax highlighting for CSS/JS/HTML, clean small modules, easy code review, **AND** the exact existing `curl ... | python3 -` URL continues to work identically without requiring any package install on remote machines.
- **Guardrail:** CI / unit tests verify that `python3 scripts/build.py --check` matches committed `file_browser.py`, and run the test suite against the bundled `file_browser.py` directly.

### Option B: Keep Single Hand-Edited File (Lightweight Refactor)
Keep everything in `file_browser.py`, but move HTML/CSS/JS out of f-strings into top-level raw strings using `string.Template` or explicit `/*__TOKEN__*/` placeholders so `{` / `}` never need escaping, and organize the file into clear sections with cohesive classes.
- **Pros:** Zero build step; edit one file and commit.
- **Cons:** Still loses native CSS/JS linting and becomes harder to navigate past ~2,500 lines.

---

## 6. Verification & Testing Plan

Once implementation begins, tests should cover:
1. **Unit tests:** Path confinement (including broken symlinks, inside-root symlinks, outside-root symlinks, Windows-style backslashes, Unicode/semicolon filenames), RFC 5987 parsing, Range header parsing, interface IP lookup mocking.
2. **HTTP & Transfer tests:**
   - `HEAD` and `Range` (`bytes=0-9`, suffix range `bytes=-10`, open-ended `bytes=10-`, invalid `416`).
   - Interrupted upload leaves zero partial files in destination directory.
   - Streaming folder `.zip` / `.tar` download validates archive contents with `zipfile`/`tarfile`.
   - CSRF rejection when `Origin` mismatches `Host` or `Sec-Fetch-Site: cross-site`.
   - `--read-only` rejects all mutating endpoints with `403`.
3. **WebSocket tests:** Proper HTTP/WS stream framing split (fixing B8), concurrent broadcasts without frame corruption, Ping/Pong, dead-client pruning without blocking POST requests.
4. **Bundle parity test (if Option A):** Run the full HTTP/WS test suite directly against the generated single-file `file_browser.py` invoked via stdin (`python3 -`).

---

## 7. Open Decisions for Review Before Coding

Before writing or modifying any code, please confirm your preferences on these four architectural choices:

1. **Codebase layout:** **Option A** (modular `src/` + stdlib bundler generating `file_browser.py`, recommended) vs. **Option B** (single hand-edited `file_browser.py`)?
2. **Default click behavior on files:** Should clicking a file name **preview inline** (for text/images/PDF/media, with an explicit Download button) or **download immediately** (with a Preview icon)?
3. **CSRF & optional token:** Always enforce same-origin checks (`Origin` / `Sec-Fetch-Site`) on mutating browser `POST`s (recommended), and should `--token` be **opt-in** (default off for maximum WireGuard convenience) or **auto-generated by default**?
4. **Implementation scope:** Should we start with **Phase 0 + Phase 1** first (bug fixes, HTTP/1.1 Range downloads, WireGuard `--bind <iface>` / IPv6 / `--read-only`, streaming folder ZIP download, `mkdir`, upload cancel/overwrite/queue), then tackle **Phase 2** (preview, sorting, search, multi-select)?
