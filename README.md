# Tiny File Browser

**Tiny File Browser (`v2.1.2`)** is a zero-runtime-dependency, single-file Python 3 web file manager built exclusively on the Python standard library at runtime. It is designed to replace slow, awkward SFTP workflows on remote Python-equipped machines over trusted VPN tunnels (such as **WireGuard**, **Tailscale**, or **SSH port forwarding**) with fast plain HTTP/1.1 transfers.

## Screenshots

### Main Interface & Unified Address Bar
Navigate effortlessly with the unified directory address bar (crisp SVG up-one-folder button, `root_name` breadcrumb hierarchy, automatic `···` overflow dropdown for deep paths, one-click Copy Path, and click/`Ctrl+L` path jump), switch Light/Dark themes from the header toggle (`#theme-btn`, defaulting to OS preference with zero-FOUC persistence), spot scrollable lists via edge fade shadows, thin scrollbars, and `Showing X–Y of N` footer ranges, inspect symlinks and broken links safely, toggle conflict policy (`Rename` / `Overwrite` / `Skip`) via unified custom dropdowns, filter or search recursively, and monitor live WebSocket sync and remote disk usage.

![Main file browser view with unified address bar and custom dropdown](docs/screenshots/main-view.png)

### Multi-Select Bulk Actions & Row Action Menu
Select individual items or ranges (`Shift+Click`) for bulk streaming ZIP downloads, move, copy, or delete, and access per-item tools (`Preview`, `Download`, `Copy curl command`, `SHA-256 checksum`, `Rename`, `Move`, `Copy`, `Delete`).

![Multi-select bulk action bar and row action menu](docs/screenshots/bulk-and-actions.png)

### Keyboard-First Navigation
Built-in shortcuts (`?`), path jump (`Ctrl+L`), clipboard paste upload (`Ctrl+V`), and an in-browser quick preview/editor modal (supporting `Head`/`Tail` slicing for large logs, `Wrap: On/Off`, inline atomic editing, images, PDFs, and range-seekable media).

![Keyboard shortcuts modal](docs/screenshots/shortcuts-modal.png)

### Dark Theme & Scroll-Overflow Cues
Toggle between Light and Dark themes anytime with the header Sun/Moon button (`#theme-btn`, defaulting to OS preference with zero-FOUC persistence), and spot off-screen entries effortlessly via edge fade shadows, thin rounded scrollbars, and `Showing X–Y of N` footer ranges.

![Dark theme and table scroll-overflow cues](docs/screenshots/dark-mode.png)

---

## Highlights

- **Zero runtime dependencies & fast one-liner launch:** Stream `file_browser.py` (`~131.0 KB` on disk, `~43.4 KB` with `curl --compressed`) directly into `python3 -`—nothing to install on the remote host.
- **Fast cold & warm SPA startup:** Build-time `esbuild`-compiled, pre-gzipped frontend shell (`~19.4 KB` cold load, `0 B` `304 Not Modified` warm reload), single-request `?include_info=1` bootstrap (2 RTTs instead of 3), dynamic gzip for JSON responses `>= 1 KB`, and `TCP_NODELAY` (`disable_nagle_algorithm = True`).
- **WireGuard / VPN ergonomics:** Bind directly by network interface name (`--bind wg0`, `--bind tailscale0`, `--bind lo`), IPv4, or IPv6 (`::1`, `fd00::/8`), with automatic free-port fallback (`8000`–`8020` → ephemeral) and optional `--idle-timeout`.
- **Fast resumable HTTP/1.1 transfers:** Full `HEAD`, `Accept-Ranges: bytes`, `206 Partial Content`, `416`, `ETag`/`304`, `If-Range`, and POSIX zero-copy `os.sendfile()` support (`curl -C -`, `wget -c`, `aria2c`, browser resume).
- **Zero-temp-disk streaming archives:** Stream any folder or multi-selection as `.zip` (`ZIP_STORED` default for wire-speed VPN transfer, or `ZIP_DEFLATED`) or `.tar`/`.tar.gz` over HTTP chunked encoding without writing temporary archives to remote disk.
- **Safe atomic uploads:** Concurrent per-file streaming upload queue with progress bar, speed, ETA, cancel button, persistent conflict policy (`Rename` / `Overwrite` / `Skip`), empty-folder support, and `Ctrl+V` clipboard upload. Interrupted uploads clean up sibling `.tfb-tmp-*` files automatically—zero partial files left behind.
- **In-browser quick preview & inline editor:** View text/code/logs (with `Head`/`Tail` toggles for files >512 KB and `Wrap: On/Off`), edit small files atomically (up to 2 MB), and preview images, PDFs, and range-seekable audio/video under strict CSP sandboxing.
- **Symlink-safe & plain-HTTP hardened:** Deleting or renaming a symlink only touches the symlink itself (never its target directory); broken and outside-root symlinks are rendered safely without leaking external metadata; mutating `POST` endpoints enforce `Origin`/`Sec-Fetch-Site` CSRF checks, optional `--read-only` mode, and optional `--token auto` one-click URL login.
- **Polished, responsive UI:** Monotonic `680px`/`480px` breakpoints that keep the toolbar and fixed table columns steady, non-obstructive table scroll-overflow shadows + thin scrollbars + `Showing X–Y of N` footer range, and a manual Light/Dark theme toggle with OS sync and zero-FOUC persistence.
- **Scoped WebSocket live sync:** Thread-safe RFC 6455 hub with async broadcaster, Ping/Pong heartbeat, and per-directory refresh deduplicated by `client_id`.

---

## Quick Start (No Installation)

### Over WireGuard / Tailscale VPN (Bind Directly to VPN Interface)

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --bind wg0
```

Read-only with a one-click auto-generated access token and 30-minute idle auto-exit:

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --bind wg0 --read-only --token auto --idle-timeout 30
```

### Over an SSH Tunnel (Localhost Only)

On the remote host:

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --bind 127.0.0.1 --port 8000
```

On your local computer:

```bash
ssh -L 8000:127.0.0.1:8000 user@server
```

Open `http://127.0.0.1:8000/`.

### Local Copy

```bash
python3 file_browser.py --root . --bind 127.0.0.1 --port 8000
```

> **Trust Model Note:** Tiny File Browser intentionally serves plain HTTP—transport encryption is delegated to WireGuard, Tailscale, or SSH tunneling. Do not bind `0.0.0.0` on untrusted public networks.

---

## CLI Reference

```text
python3 file_browser.py [options]

  --root DIR               Folder to browse (default: current directory)
  --bind, --host TARGET    IPv4, IPv6, localhost, or NIC name like wg0 / tailscale0 (default: 127.0.0.1)
  --port PORT              TCP port (default: 8000 with auto-fallback; 0 picks any free port)
  -r, --read-only          Disable upload, mkdir, rename, move, copy, edit, and delete operations
  --token VALUE            Require access token ('auto' generates a random token + one-click URL)
  --idle-timeout MINUTES   Auto-exit after N idle minutes (paused during active transfers)
  --follow-symlinks        Allow traversing symlinks resolving outside --root (disabled by default)
  -V, --version            Show version and exit
```

---

## Development, Building & Testing

Development code lives in clean modules under `src/tfb/` (with real, unminified `.html`, `.css`, and `.js` assets). Running from source (`python3 -m tfb`) and running the bundled `file_browser.py` both require **zero third-party runtime dependencies**. Rebuilding `./file_browser.py` uses pinned build-time `esbuild` (`devDependencies` in `package.json`) together with `scripts/build.py`:

```bash
# Run directly from modular source during development (100% stdlib, unminified assets)
PYTHONPATH=src python3 -m tfb --root . --bind 127.0.0.1 --port 8000

# One-time install of pinned build-time esbuild (only needed to rebuild file_browser.py)
npm ci

# Rebuild standalone single-file file_browser.py
python3 scripts/build.py

# Verify file_browser.py matches src/tfb/ and VERSION
python3 scripts/build.py --check

# Print per-module and frontend compression breakdown
python3 scripts/build.py --stats

# Run full test suite (unit, integration, HTTP gzip/ETag, stdin CLI & Playwright E2E in tests/test_e2e_browser.py)
python3 -m unittest test_file_browser.py
```

---

## Documentation

- [Design Document](docs/design.md) — architecture, protocols, security model, bundler pipeline, and branching workflow
- [v2.1.0 Upgrade Plan & Design Note](docs/upgrade-v2.1.0.md) — frontend compilation, pre-gzipped shell caching, boot optimization, and benchmarks
- [Audit & Improvement Plan](docs/improvement-plan.md) — v1.0.0 → v2.0.0 audit findings and roadmap
- [Changelog](CHANGELOG.md) — versioned release history (`v1.0.0`, `v2.0.0`, `v2.1.0`, `v2.1.1`, `v2.1.2`)
