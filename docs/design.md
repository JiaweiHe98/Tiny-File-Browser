# Tiny File Browser — Design Document

> **Status:** As-Built Baseline (v1.0.0)  
> **Scope:** Documents the v1.0.0 architecture, design intent, protocols, security model, and known limitations of `Tiny-File-Browser`.

---

## 1. Overview & Motivation

**Tiny File Browser** is a zero-dependency, single-file Python 3 web file manager built exclusively on the Python standard library.

### Primary Use Case
When working with a remote machine that has Python installed, users often want to browse, upload, and download files without configuring an SFTP client, dealing with SFTP's poor throughput/UX, or installing third-party packages on the remote host. Tiny File Browser is designed to be launched in seconds—either from a local copy or streamed directly over HTTP into `python3 -`—and accessed immediately from any web browser.

### Core Constraints
1. **Zero third-party dependencies:** Runs on any remote host with a standard Python 3 installation (`stdlib` only).
2. **Instant single-file launch:** Must support one-liner execution (`curl ... | python3 - --root "$PWD" ...`) without leaving packages or build artifacts on the remote host.
3. **Plain HTTP by design:** Transport encryption is explicitly delegated to the underlying network tunnel (e.g., WireGuard VPN, Tailscale, or SSH local port forwarding). The server does not implement TLS/HTTPS.
4. **Confined root directory:** All filesystem operations must stay strictly within the user-specified `--root` directory.

### Explicit Non-Goals
- **Public internet exposure:** Not intended to be exposed directly to untrusted networks.
- **Transport-layer encryption (TLS/HTTPS):** Handled externally by WireGuard/VPN or SSH tunneling.
- **Multi-user accounts / RBAC / persistent database:** Designed as an ephemeral, single-operator utility.

---

## 2. Trust Boundary & Security Model

```mermaid
flowchart LR
    Browser["User Browser (Client Machine)"] <-->|"Plain HTTP / WS inside encrypted tunnel"| VPN["WireGuard VPN / SSH Tunnel"]
    VPN <-->|"Bound NIC IP or 127.0.0.1"| Server["file_browser.py (Remote Host)"]
    Server <-->|"Confined to --root"| FS["Remote Filesystem"]
```

### Current Security Guarantees
- **Network isolation via `--bind`:** Defaults to `127.0.0.1`. Operators explicitly choose a VPN interface IP (e.g., WireGuard IP) or `0.0.0.0`.
- **Root confinement (`safe_join`, `safe_child`, `safe_upload_target`):**
  - URL paths are percent-decoded, normalized via `posixpath.normpath`, joined to `root`, resolved with `Path.resolve()`, and checked with `resolved.relative_to(root)`.
  - Symlinks pointing outside `root` are rejected with HTTP `403 Forbidden`.
  - Rename targets reject `/`, `\`, `.`, `..`, and empty names.
  - Upload paths normalize `\` to `/`, strip `.` and `..`, and verify the resolved destination remains under `root`.
- **Root protection:** Renaming or deleting the browse root itself is rejected (`400 Bad Request`).
- **XSS escaping:** Server-rendered filenames, breadcrumbs, and error messages pass through `html.escape(..., quote=True)`.

### Current Security Gaps (Tracked for Improvement)
- **No CSRF / `Origin` protection on mutating `POST` endpoints:** Because `POST` requests with `application/x-www-form-urlencoded`, `multipart/form-data`, or empty bodies are CORS "simple requests", any malicious website open in the user's browser could potentially trigger cross-origin `delete`, `rename`, or `upload` calls against a known VPN/localhost address.
- **Symlink dereferencing on mutations:** Because `safe_join()` calls `resolve()`, deleting or renaming a symlink pointing *inside* `root` operates on the resolved target rather than the symlink itself.
- **No read-only mode or optional session token** for shared VPN environments.

---

## 3. Repository Layout

| File | Size / Lines | Responsibility |
| :--- | :--- | :--- |
| `file_browser.py` | ~71 KB / 1,884 lines | Monolithic single-file server, path helpers, streaming multipart parser, minimal RFC 6455 WebSocket handler, embedded HTML/CSS/JS UI, CLI entrypoint |
| `test_file_browser.py` | ~24 KB / 545 lines | Standard-library `unittest` suite covering helper functions, HTTP endpoints, and WebSocket events |
| `README.md` | ~2 KB / 77 lines | Quickstart commands (`curl \| python3 -`, SSH tunnel, `--bind`, test command) |

---

## 4. System Architecture

### 4.1 High-Level Component Map

```mermaid
flowchart TD
    CLI["CLI Entrypoint (parse_args, main)"] --> Server["ReusableTCPServer (ThreadingTCPServer)"]
    Server -->|"1 thread per connection"| Handler["FileBrowserHandler (BaseHTTPRequestHandler)"]
    Server <-->|"ws_clients + ws_lock"| WSReg["WebSocket Client Registry"]

    Handler -->|"GET /__ws"| WS["RFC 6455 WebSocket Loop"]
    Handler -->|"GET /path"| Browse["render_directory (SSR HTML)"]
    Handler -->|"GET /path?action=download"| Download["send_download (128 KB chunks)"]
    Handler -->|"POST /path?action=upload"| Upload["upload_files + MultipartStreamReader"]
    Handler -->|"POST /path?action=rename"| Rename["rename_path"]
    Handler -->|"POST /path?action=delete"| Delete["delete_path"]

    Browse --> PathSec["Path Confinement Helpers (safe_join, safe_child, safe_upload_target)"]
    Download --> PathSec
    Upload --> PathSec
    Rename --> PathSec
    Delete --> PathSec

    Upload -->|"broadcast_change"| WSReg
    Rename -->|"broadcast_change"| WSReg
    Delete -->|"broadcast_change"| WSReg
    WS <--> WSReg
```

### 4.2 Concurrency & Networking Model
- **`ReusableTCPServer`** subclasses `socketserver.ThreadingTCPServer` with:
  - `allow_reuse_address = True`
  - `daemon_threads = True`
  - IPv4 (`AF_INET`) only.
- **Threading:** Every HTTP request and every persistent WebSocket connection runs in its own daemon thread.
- **HTTP Version:** Inherits `BaseHTTPRequestHandler` default `HTTP/1.0` (connection closes after each HTTP request; no persistent keep-alive).
- **State Sharing:** Currently stores the served root directory on the handler class (`FileBrowserHandler.root`) rather than on the server instance.

### 4.3 Streaming Upload Pipeline (`MultipartStreamReader`)
Standard-library multipart helpers typically buffer entire request bodies in memory or temporary files. To support multi-megabyte/gigabyte uploads within stdlib constraints, `file_browser.py` implements a custom streaming parser:
1. Reads `128 KB` chunks from `self.rfile` up to `Content-Length` into a rolling `bytearray`.
2. Consumes opening `--<boundary>\r\n` and reads each part's headers up to `\r\n\r\n` (capped at 128 KB).
3. Extracts `filename` via `parse_content_disposition()`. Parts without a filename are streamed to `NullWriter`.
4. Resolves the target path via `safe_upload_target()` and avoids overwrites via `unique_path()` (appending ` (1)`, ` (2)`, etc. before the file extension).
5. Streams file payload bytes directly to disk while retaining `len(b"\r\n--" + boundary) - 1` trailing bytes in the rolling buffer so boundaries split across TCP chunks are still detected.

### 4.4 Live Sync via WebSocket (`/__ws`)
- Implements a minimal subset of RFC 6455:
  - SHA-1 + Base64 `Sec-WebSocket-Accept` handshake (`101 Switching Protocols`).
  - Client frame decoding (masked/unmasked, 7-bit / 16-bit / 64-bit payload lengths).
  - Handles Close (`opcode 8`) and Ping (`opcode 9` → replies with Pong `opcode 10`).
  - Server-to-client unmasked text frames (`opcode 1`) carrying JSON payloads.
- On connect, the server registers the client socket and immediately sends `{"type": "hello"}`.
- On any UI-triggered `upload`, `rename`, or `delete`, `broadcast_change()` sends `{"type": "changed", "action": "...", "path": "..."}` to all connected clients.

---

## 5. HTTP & WebSocket Interface Specification

### 5.1 HTTP Endpoints

| Method | Path & Query | Request Body | Success Response | Error Responses |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/__ws` | None (`Upgrade: websocket`) | `101 Switching Protocols` | `400` missing `Sec-WebSocket-Key` |
| `GET` | `/<path>` or `/<path>?action=browse` | None | `200 text/html` (directory) or file download stream (regular file) | `400` unsupported type, `403` outside root / unreadable, `404` missing |
| `GET` | `/<path>?action=download` | None | `200` binary stream with `Content-Disposition: attachment; filename*=UTF-8''...` | `400` not a regular file, `403` forbidden, `404` missing |
| `POST` | `/<path>?action=upload` | `multipart/form-data` | `200 application/json`: `{"ok": true, "saved": [...], "count": N}` | `400` invalid target/type/body, `403`, `404` |
| `POST` | `/<path>?action=rename` | `application/x-www-form-urlencoded` (`name=<new>`) | `200 application/json`: `{"ok": true, "path": "<web_path>"}` | `400` invalid name / root, `403`, `404`, `409` target exists |
| `POST` | `/<path>?action=delete` | Empty | `200 application/json`: `{"ok": true}` | `400` root / unsupported type, `403`, `404` |

### 5.2 WebSocket Messages (Server → Client)

| Event | Payload | Client Behavior |
| :--- | :--- | :--- |
| Handshake ack | `{"type": "hello"}` | Ignored (socket `open` event marks UI as `Live`) |
| Mutation broadcast | `{"type": "changed", "action": "upload"\|"rename"\|"delete", "path": "/..."}` | Re-fetches current page HTML (`cache: "no-store"`) and replaces `.table-wrap` in the DOM |

### 5.3 Upload Sequence

```mermaid
sequenceDiagram
    participant U as Browser UI
    participant S as FileBrowserHandler
    participant FS as Filesystem
    participant WS as Other Open Tabs

    U->>S: POST /dir?action=upload (multipart/form-data via XHR)
    S->>S: MultipartStreamReader streams 128 KB chunks
    loop Each file part
        S->>S: safe_upload_target() + unique_path()
        S->>FS: mkdir(parents=True) & write chunks directly
    end
    S-->>U: 200 {"ok": true, "saved": [...], "count": N}
    S->>WS: WS text frame {"type": "changed", "action": "upload", "path": "/dir"}
    U->>S: GET /dir (refreshListing)
    WS->>S: GET /current-dir (refreshListing)
```

---

## 6. Frontend Architecture

All HTML, CSS (~630 lines), and vanilla JavaScript (~415 lines) are embedded inside `FileBrowserHandler.page()` using a Python f-string.

### Key UI Capabilities
- **Responsive layout:** Fixed header + upload toolbar + scrollable `.table-wrap` container; `@media (max-width: 640px)` hides the `Modified` column and disables column resizers.
- **Theming:** Automatic light/dark themes via CSS custom properties and `prefers-color-scheme: dark`.
- **Navigation:** Back-one-folder button (`←`) and clickable breadcrumb trail.
- **Uploads:**
  - Full-viewport drag-and-drop overlay supporting both files and recursive folders via `DataTransferItem.webkitGetAsEntry()` and `FileSystemDirectoryReader`.
  - Split Upload button: primary click selects files; dropdown selects a folder (`webkitdirectory`).
  - Live progress bar, average throughput display, and scrollable list of saved paths.
- **File table:**
  - Server-sorted `(directories first, case-insensitive name)`.
  - Interactive column resizing between `Name | Size` and `Size | Modified` with minimum width constraints.
  - Floating `<details>` action popover (`Download` for files, `Rename`, `Delete`) positioned dynamically within viewport bounds.
- **Live sync indicator:** Green `Live` / Red `Offline` badge with 1.5s automatic WebSocket reconnect timer.

---

## 7. CLI Configuration

| Flag | Alias | Default | Description |
| :--- | :--- | :--- | :--- |
| `--root` | — | `.` | Root directory to serve (resolved via `expanduser().resolve()`) |
| `--bind` | `--host` | `127.0.0.1` | IPv4 address to bind (`127.0.0.1`, `0.0.0.0`, or specific NIC/VPN IP) |
| `--port` | — | `8000` | TCP port to listen on |

---

## 8. Testing Overview

`test_file_browser.py` uses Python's `unittest` and spins up a live `ReusableTCPServer` on an ephemeral localhost port (`127.0.0.1:0`) backed by `tempfile.TemporaryDirectory()`:
- **`HelperTests` (8 tests):** Unit tests for `human_size`, `safe_join`, `safe_child`, `safe_upload_target`, `unique_path`, `display_path_for`/`web_path_for`, `breadcrumb_html`, and `parse_args`.
- **`HttpFeatureTests` (21 tests):** End-to-end HTTP checks for directory rendering, downloads, rename, delete, multipart uploads (including 3 MB upload, nested paths, conflicts, bad requests), and symlink traversal rejection.
- **`WebSocketTests` (1 test):** Verifies `101 Switching Protocols` handshake, `hello` frame, and `changed` broadcast on upload.

> **Observed Baseline Issue:** Running `python3 -B -m unittest test_file_browser.py` currently finishes 29/30 tests in ~15.6s and fails `WebSocketTests.test_websocket_receives_hello_and_file_change_events` with `TimeoutError`. The test's `connect_websocket()` reads up to 4,096 bytes in a single `recv()` call, which on Linux loopback consumes both the HTTP `101` response headers and the immediately-sent `{"type": "hello"}` WebSocket frame together, causing the subsequent `recv_ws_frame()` to block until timeout.

---

## 9. Summary of Architectural Limitations

1. **SFTP-replacement feature gaps:** No folder download (zip/tar streaming), no `mkdir`, no move/bulk actions, no inline preview for logs/images/text, no sorting/filtering, no resumable downloads (`Range` / `206` / `HEAD`), and no upload cancel or overwrite mode.
2. **Reliability hazards:** Interrupted uploads leave corrupted partial files on disk; symlinks are dereferenced on delete/rename; WebSocket socket writes are not per-client locked and lack timeouts/keepalives; `send_download` attempts to write an error page after headers are already sent.
3. **VPN ergonomics:** No interface-name binding (e.g., `--bind wg0`), no IPv6 support, no auto-port fallback, no idle shutdown timer, and no CSRF mitigation for plain-HTTP browser sessions.
4. **Maintainability:** Embedding >1,000 lines of CSS/JS inside a Python f-string with escaped `{{` / `}}` braces makes editing and reviewing UI changes fragile, and HTML-string assertions in unit tests tightly couple tests to CSS/markup formatting.

See [`docs/improvement-plan.md`](./improvement-plan.md) for the full code audit and phased modification proposal.
