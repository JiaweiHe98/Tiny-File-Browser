# Tiny File Browser

Tiny File Browser (`v2.0.0`) is a zero-dependency, single-file Python 3 web file manager built exclusively on the Python standard library. It is designed to replace slow/clunky SFTP workflows on remote machines over trusted VPN tunnels (such as WireGuard, Tailscale, or SSH port forwarding) with fast plain HTTP/1.1 transfers.

## Highlights

- **Zero dependencies & instant one-liner launch:** Stream `file_browser.py` directly into `python3 -`—nothing to install on the remote host.
- **WireGuard / VPN ready:** Bind directly by interface name (`--bind wg0`, `--bind tailscale0`), IPv4, or IPv6 (`::1`, `fd00::/8`), with automatic free-port fallback and optional `--idle-timeout`.
- **Fast resumable transfers:** HTTP/1.1 with `HEAD`, `Range` / `206 Partial Content`, `ETag` / `304`, and zero-copy `os.sendfile()`.
- **Streaming folder & multi-select downloads:** Download any folder or selection as `.zip` or `.tar.gz` streamed on the fly (zero temporary disk usage).
- **Safe atomic uploads:** Per-file upload queue with progress, speed, ETA, cancel, conflict policy (`Rename` / `Overwrite` / `Skip`), empty-folder support, and `Ctrl+V` clipboard paste upload. Aborted uploads leave zero partial files.
- **In-browser quick preview & editor:** View text/code/logs (with `Head` / `Tail` toggle for huge logs), edit small configs atomically, preview images/PDFs/range-seekable video & audio (with strict CSP sandboxing).
- **Daily-driver file manager:** `New folder`, `Rename`, `Move`, `Copy`, `Delete` (symlink-safe), sortable/resizable columns, recursive search, hidden-file toggle, SHA-256 checksums, copyable `curl -C -` download command, and scoped WebSocket live sync.
- **Safety guardrails over plain HTTP:** Same-origin CSRF protection on all mutations, `--read-only` mode, and optional one-click `--token auto` URL authentication.

## Quick Start (No Installation)

### Over WireGuard / Tailscale VPN (Bind Directly to VPN Interface)

```bash
curl -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --bind wg0
```

Read-only with a one-click random token and 30-minute idle auto-exit:

```bash
curl -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --bind wg0 --read-only --token auto --idle-timeout 30
```

### Over an SSH Tunnel (Localhost Only)

On the remote host:

```bash
curl -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --bind 127.0.0.1 --port 8000
```

On your local computer:

```bash
ssh -L 8000:127.0.0.1:8000 user@server
```

Open `http://127.0.0.1:8000/`.

> **Security note:** Tiny File Browser serves plain HTTP intentionally—transport encryption is delegated to WireGuard, Tailscale, or SSH tunneling. Avoid binding `0.0.0.0` on untrusted public networks.

## CLI Options

```text
python3 file_browser.py [options]

  --root DIR               Folder to browse (default: current directory)
  --bind, --host TARGET    IPv4, IPv6, or interface name like wg0 / tailscale0 (default: 127.0.0.1)
  --port PORT              TCP port (default: 8000 with auto-fallback; 0 picks any free port)
  -r, --read-only          Disable all write/mutating operations
  --token VALUE            Require access token ('auto' generates a random token + one-click URL)
  --idle-timeout MINUTES   Auto-exit after N idle minutes (paused during active transfers)
  --follow-symlinks        Allow traversing symlinks resolving outside --root (off by default)
  -V, --version            Show version and exit
```

## Development & Building

Source code is organized cleanly under `src/tfb/` (including standalone `index.html`, `app.css`, and `app.js`), and bundled into the single-file distribution `file_browser.py` using only the Python standard library:

```bash
# Run directly from modular source during development
PYTHONPATH=src python3 -m tfb --root . --bind 127.0.0.1 --port 8000

# Rebuild standalone file_browser.py
python3 scripts/build.py

# Verify file_browser.py matches src/tfb/ and VERSION
python3 scripts/build.py --check

# Run full test suite (tests the bundled file_browser.py + stdin execution)
python3 -m unittest test_file_browser.py
```

## Documentation

- [Design Document](docs/design.md)
- [v2.0.0 Audit & Improvement Plan](docs/improvement-plan.md)
- [Changelog](CHANGELOG.md)
