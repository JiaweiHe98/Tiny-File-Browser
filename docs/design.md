# Tiny File Browser — Design Document

> **Version:** `v2.0.0`  
> **Scope:** Architecture, protocols, security model, and build pipeline for `Tiny-File-Browser` v2.0.0.

---

## 1. Overview & Goals

**Tiny File Browser** is a zero-dependency Python 3 web file manager engineered as a fast, ergonomic **SFTP replacement** for remote hosts accessed over trusted VPN tunnels (e.g., WireGuard, Tailscale) or SSH port forwarding.

### Design Principles
1. **Zero runtime dependencies:** 100% Python standard library at runtime (both bundled `file_browser.py` and dev execution require zero third-party packages on the host; build-time tooling is not restricted to stdlib-only).
2. **Single-file remote launch:** Preserves `curl -fsSL <url> | python3 - ...` execution with zero remote installation.
3. **Plain HTTP over VPN:** Transport encryption is delegated to WireGuard/VPN or SSH; the server focuses on HTTP/1.1 transfer speed, resumability, and browser-side safety.
4. **Maintainable source, portable artifact:** Developed as clean modules under `src/tfb/` (with real `.html`, `.css`, `.js` files) and bundled deterministically into `./file_browser.py` via `scripts/build.py`.

### Explicit Non-Goals
- Native TLS/HTTPS termination or ACME certificate management.
- Exposure to untrusted public networks without a VPN or reverse proxy.
- Multi-user accounts, RBAC, or persistent server databases.

---

## 2. Trust Boundary & Security Model

```mermaid
flowchart LR
    Browser["Browser (Client)"] <-->|"Plain HTTP/1.1 + WS inside tunnel"| VPN["WireGuard VPN / SSH Tunnel"]
    VPN <-->|"--bind wg0 / IPv4 / IPv6"| Server["Tiny File Browser v2.0.0"]
    Server <-->|"Confined to --root"| FS["Remote Filesystem"]
```

### Security Controls
1. **Network-interface binding (`--bind`):** Accepts IPv4, IPv6, or Linux/BSD interface names (e.g., `wg0`, `tailscale0`, `lo`), making it easy to bind strictly to a VPN NIC instead of `0.0.0.0`.
2. **Two-tier path confinement (`src/tfb/fs.py`):**
   - `resolve_browse_path()` resolves symlinks and enforces `resolved.relative_to(root)` unless `--follow-symlinks` is explicitly enabled.
   - `resolve_entry_path()` resolves **only the parent directory** inside `root` while keeping the leaf un-dereferenced—so deleting or renaming a symlink acts on the symlink itself (`unlink()`/`rename()`), never the target directory.
   - `inspect_entry()` uses `lstat()` so broken symlinks remain visible/deletable and outside-root symlinks never leak external file sizes.
3. **CSRF protection on mutating `POST` endpoints:** Validates `Sec-Fetch-Site` (`same-origin`/`none`) and `Origin` (must match `Host`), blocking cross-site browser attacks even over plain HTTP while keeping CLI `curl` usable.
4. **Optional lightweight access token (`--token`):** Constant-time `hmac.compare_digest` check supporting `?token=...` (sets `HttpOnly; SameSite=Lax` cookie and 302-redirects to strip token from URL), `Authorization: Bearer`, and `X-TFB-Token`.
5. **Read-only mode (`--read-only`):** Hard-blocks all mutating endpoints (`403`) and hides write controls in the UI.
6. **Sandboxed inline previews (`/_tfb/raw/*`):** Sends `X-Content-Type-Options: nosniff` and strict `Content-Security-Policy` (`sandbox` for `.html`/`.htm`/`.svg`/`.xml`) so uploaded files cannot execute scripts in the app origin.
7. **Atomic writes:** Uploads and inline text saves write to hidden `.tfb-tmp-<rand>` siblings and commit via `os.replace()`, unlinking temp files on abort or error.

---

## 3. Repository & Build Architecture

```text
Tiny-File-Browser/
├── VERSION                      # Single source of truth for SemVer (2.0.0)
├── CHANGELOG.md                 # Keep a Changelog history
├── docs/
│   ├── design.md                # This document
│   ├── improvement-plan.md      # v1.0.0 -> v2.0.0 audit & roadmap
│   └── screenshots/             # Real UI screenshots referenced by README.md
├── src/tfb/
│   ├── config.py                # APP_NAME, __version__, ServerConfig dataclass
│   ├── fs.py                    # Path confinement, lstat inspection, search, Range parser, SHA-256
│   ├── multipart.py             # Streaming multipart parser + RFC 5987 Content-Disposition
│   ├── archive.py               # Chunked streaming ZIP & TAR/TAR.GZ (zero temp disk)
│   ├── ws.py                    # Thread-safe RFC 6455 WebSocketHub (per-client lock, async queue, ping)
│   ├── assets.py                # Dev-mode loader for src/tfb/static/*
│   ├── http_handler.py          # HTTP/1.1 routing, HEAD/Range/sendfile, APIs, CSRF/token guards
│   ├── server.py                # Dual-stack IPv4/IPv6 server, NIC resolution, idle watchdog
│   ├── cli.py                   # CLI parser, auto-port fallback, startup banner
│   └── static/
│       ├── index.html           # SPA HTML shell (unified custom dropdowns, modals, no native <select>)
│       ├── app.css              # Light/dark responsive stylesheet with unified dropdown system & [hidden] guard
│       └── app.js               # Vanilla JS SPA (preview/editor with Wrap & Head/Tail toggles, sort/search, upload queue, WS)
├── scripts/
│   └── build.py                 # Stdlib AST bundler -> generates ./file_browser.py (--check supported)
├── tests/                       # Modular unittest suites (44 tests, ~86% coverage) running against generated bundle
├── test_file_browser.py         # Unittest discovery entrypoint
└── file_browser.py              # Auto-generated standalone single-file distribution
```

### Bundling Pipeline (`scripts/build.py`)
1. Verifies `VERSION` matches `__version__` in `src/tfb/config.py`.
2. Parses each module in topological order using Python's `ast` module, strips relative imports and module docstrings, and hoists deduplicated stdlib imports to the top.
3. Embeds `index.html`, `app.css`, and `app.js` as lossless string literals with placeholder replacement (no f-string brace escaping).
4. Syntax-checks the generated bundle via `ast.parse()` before writing `./file_browser.py`.

---

## 4. Runtime Component Architecture

```mermaid
flowchart TD
    CLI["cli.py (parse_args, NIC resolve, auto-port)"] --> Server["ReusableTCPServer (IPv4/IPv6 + ServerConfig)"]
    Server --> Watchdog["Idle Timeout Watchdog (paused during transfers)"]
    Server --> Hub["WebSocketHub (async broadcast queue + ping heartbeat)"]
    Server -->|"1 thread / conn (HTTP/1.1)"| Handler["FileBrowserHandler"]

    Handler --> Guards["Auth Token + CSRF + Read-Only Guards"]
    Guards --> Shell["GET /dir -> SPA Shell"]
    Guards --> API["/_tfb/api/* (JSON endpoints)"]
    Guards --> Download["/_tfb/download/* & /_tfb/raw/* (HEAD, Range/206, sendfile)"]
    Guards --> Archive["/_tfb/archive/* & POST /_tfb/api/archive (Chunked ZIP/TAR)"]
    Guards --> Upload["POST /_tfb/api/upload (Raw stream & Multipart -> atomic os.replace)"]
    Guards --> WS["GET /_tfb/ws (RFC 6455)"]
    WS <--> Hub
    Upload -->|"broadcast(path, client_id)"| Hub
    API -->|"broadcast(path, client_id)"| Hub
```

---

## 5. HTTP/1.1 & WebSocket Protocol Specification

### 5.1 Internal API & Streaming Endpoints (`/_tfb/*`)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/_tfb/api/info` | Server metadata (`version`, `hostname`, `read_only`, limits, disk usage) |
| `GET` | `/_tfb/api/list?path=/...` | Directory entries (`lstat`-safe), breadcrumbs, parent, disk usage |
| `GET` | `/_tfb/api/search?path=/...&q=...` | Bounded recursive case-insensitive filename search |
| `GET` | `/_tfb/api/checksum?path=/...` | On-demand SHA-256 hex digest |
| `GET` | `/_tfb/api/text?path=/...&tail=0\|1` | Safe UTF-8 head/tail preview with truncation & binary detection |
| `POST` | `/_tfb/api/save` | Atomic UTF-8 text save (`{"path", "content"}`) |
| `POST` | `/_tfb/api/mkdir` | Create folder (`{"path", "name"}`) |
| `POST` | `/_tfb/api/rename` | Symlink-safe rename (`{"path", "new_name"}`) |
| `POST` | `/_tfb/api/move` | Move entries (`{"sources": [...], "destination"}`) |
| `POST` | `/_tfb/api/copy` | Copy files/folders/symlinks (`{"sources": [...], "destination"}`) |
| `POST` | `/_tfb/api/delete` | Batch symlink-safe delete (`{"paths": [...]}`) |
| `POST` | `/_tfb/api/upload?path=/...&conflict=rename\|overwrite\|skip` | Atomic raw single-file (`X-TFB-Filename`) or multipart upload (with `empty_dirs`) |
| `GET`/`HEAD` | `/_tfb/download/<path>` | Attachment download with `Accept-Ranges`, `206`/`416`, `ETag`/`304`, `os.sendfile()` |
| `GET`/`HEAD` | `/_tfb/raw/<path>` | Inline preview with `Range` + strict CSP sandbox |
| `GET`/`HEAD` | `/_tfb/archive/<path>?format=zip\|tar&compress=0\|1` | Zero-temp-disk chunked streaming archive of a folder/file |
| `POST` | `/_tfb/api/archive` | Streaming archive for multi-selected `paths` |
| `GET` | `/_tfb/ws` | Scoped live-sync WebSocket (`hello`, `changed` with `path` & `client_id`, Ping/Pong) |

### 5.2 Direct & Backward-Compatible Routes
- `GET /<dir>` serves the SPA shell hydrated for that directory; `GET /<file>` downloads the file directly (`wget`/`curl` friendly).
- Legacy v1 `GET /__ws` and `POST /<path>?action=upload|rename|delete` remain routed through the hardened v2 handlers.
- Early-rejected `POST` responses send `Connection: close` so unread request bodies never corrupt HTTP/1.1 keep-alive sockets.

---

## 6. Versioning Policy

- Follows [Semantic Versioning](https://semver.org/):
  - `VERSION` file is the single source of truth.
  - `scripts/build.py` enforces parity between `VERSION`, `src/tfb/config.py:__version__`, and bundled `file_browser.py:__version__`.
  - Releases are tagged in Git (`v1.0.0`, `v2.0.0`, ...) and documented in `CHANGELOG.md`.
