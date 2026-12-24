# Changelog

All notable changes to **Tiny File Browser** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.0] - 2026-12-24

### Added
- **WireGuard & VPN CLI ergonomics:**
  - `--bind <interface>` resolves network interface names (e.g., `wg0`, `tailscale0`, `lo`) directly to their IPv4/IPv6 address using stdlib Linux `ioctl` / `/proc/net/if_inet6` (with `ifconfig` fallback).
  - Dual-stack IPv4 and IPv6 (`AF_INET6`) support (e.g., `--bind ::1`, `--bind ::`, or IPv6 ULA WireGuard interfaces).
  - Automatic port fallback (`8000`–`8020` then ephemeral) when `--port` is omitted, plus `--port 0`.
  - `--read-only` / `-r` mode disabling all mutating APIs and hiding write UI controls.
  - Optional `--token <value|auto>` lightweight access gate supporting one-click `?token=...` login (sets `HttpOnly; SameSite=Lax` cookie and redirects to a clean URL), `Authorization: Bearer`, and `X-TFB-Token`.
  - `--idle-timeout <minutes>` automatic shutdown watchdog (paused while file transfers are active).
  - `--follow-symlinks` opt-in flag (disabled by default).
- **HTTP/1.1 & high-speed resumable transfers:**
  - `HEAD`, `Accept-Ranges: bytes`, `206 Partial Content`, `416 Range Not Satisfiable`, `ETag`, `If-None-Match` (`304`), `If-Range`, `Last-Modified`, and POSIX zero-copy `os.sendfile()`.
- **Zero-temp-disk streaming archives:**
  - Stream any folder or multi-selected files/folders as `.zip` (`ZIP_STORED` by default for wire-speed VPN transfer) or `.tar`/`.tar.gz` over HTTP/1.1 chunked encoding via `GET /_tfb/archive/<path>` and `POST /_tfb/api/archive`.
- **Full SFTP-replacement file manager & SPA UI:**
  - Decoupled HTML shell + `/_tfb/api/*` JSON API (`info`, `list`, `search`, `checksum`, `text`, `save`, `mkdir`, `rename`, `move`, `copy`, `delete`, `upload`, `archive`).
  - In-browser Quick Preview modal for text/code/logs (with active `Head`/`Tail` toggles for huge files, `Wrap: On`/`Wrap: Off` line-wrap toggle, and inline atomic editor), images, PDFs, and range-seekable audio/video.
  - Unified custom dropdown system across the entire UI (`Upload` split dropdown, `On conflict` selector persisted in `localStorage`, and floating `···` row menus—zero OS-native `<select>` controls) with keyboard navigation and mutual exclusion.
  - Sortable and resizable columns (persisted in `localStorage`), instant filter + recursive filename search, dotfiles toggle, multi-select (`Shift+Click`) bulk bar, keyboard shortcuts (`?`), disk free space footer, copyable `curl -C -` download command, and on-demand SHA-256 checksums.
  - Queued per-file raw streaming uploads (2x concurrency, speed + ETA, cancel button, `rename`/`overwrite`/`skip` conflict policy, empty folder preservation, and `Ctrl+V` clipboard paste upload).
- **Modular source & single-file bundler:**
  - Organized development codebase under `src/tfb/` with real `.html`, `.css`, and `.js` assets and a zero-dependency stdlib bundler (`scripts/build.py`) that emits standalone `./file_browser.py` (`--check` verified in tests).
  - Updated `README.md` with real UI screenshots (`docs/screenshots/`) and synchronized `docs/design.md`.

### Fixed
- **Atomic uploads:** Stream uploads to sibling `.tfb-tmp-*` files and commit with `os.replace()`; aborted or malformed uploads leave zero partial files on disk.
- **Symlink-safe mutations & listing:** Separate `resolve_entry_path()` (parent resolved, leaf preserved) prevents deleting/renaming a symlink from deleting/renaming its target directory; `lstat()`-based listing displays broken and outside-root symlinks safely without leaking external metadata.
- **Download error handling:** Open and `fstat()` files before writing HTTP headers so client disconnects never trigger corrupt post-header error HTML.
- **Multipart & RFC 5987 parsing:** Properly parse `boundary` with trailing `Content-Type` parameters, quoted filenames containing `;`, and `filename*=UTF-8''...`.
- **WebSocket concurrency & reliability:** Per-client write locks with timeouts, asynchronous broadcaster thread (never blocks HTTP `POST`), exact header reads, 64 KB client frame cap, server Ping heartbeat, and scoped refresh events with `client_id` deduplication.
- **CSRF protection:** Reject cross-origin/cross-site browser `POST` requests via `Origin` and `Sec-Fetch-Site` validation while preserving CLI `curl` ergonomics.
- **HTTP/1.1 keep-alive error safety:** Send `Connection: close` when rejecting `POST` requests early so unread bodies never desynchronize keep-alive sockets.
- **UI `[hidden]` specificity:** Added global `[hidden] { display: none !important; }` so flex buttons/containers never reveal hidden modal or read-only controls.
- **Test suite:** Fixed the flaky loopback TCP framing bug in WebSocket tests and expanded coverage to 44 tests (~86.3% function-body line coverage) running in ~3.5s.

### Changed
- Moved server state off `FileBrowserHandler` class attributes onto per-instance `ServerConfig`.
- Reserved `/_tfb/*` internal prefix (retaining legacy `/__ws` and `POST /<path>?action=upload|rename|delete` compatibility).

## [1.0.0] - 2026-12-24

### Added
- Baseline versioned release of the single-file, zero-dependency Python standard library web file manager (`file_browser.py`).
- Semantic Versioning tracking via `VERSION`, `__version__`, `--version` / `-V` CLI flag, and `CHANGELOG.md`.
- Core capabilities:
  - Directory browsing with breadcrumb navigation and back button.
  - File downloads and streaming multipart uploads (files and nested folders via drag-and-drop or file picker) with progress bar and transfer speed.
  - Rename and recursive delete for files and folders confined to `--root`.
  - Live tab refresh via built-in RFC 6455 WebSocket endpoint (`/__ws`).
  - Responsive light/dark UI with resizable table columns.
  - Standard-library `unittest` test suite (`test_file_browser.py`).
- Initial architecture design document (`docs/design.md`) and v2.0.0 roadmap (`docs/improvement-plan.md`).
