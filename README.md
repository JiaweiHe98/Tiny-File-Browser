# Tiny File Browser

**A single-file, zero-runtime-dependency Python 3 web file manager** built exclusively on the standard library. Browse local directories instantly or replace slow SFTP workflows over trusted VPN/SSH tunnels (**WireGuard**, **Tailscale**, or **SSH port forwarding**) with fast plain HTTP/1.1 transfers.

**`v2.3.5`** · Single file (`~518.0 KiB` / `~152.1 KiB` gzipped) · Zero runtime deps · `~68.7 KiB` cold SPA load · Python 3 stdlib

[Quick Start](#quick-start) · [Screenshots](#screenshots) · [Highlights](#highlights) · [CLI Arguments](#cli-arguments) · [Recipes](#common-usage-recipes) · [Development](#development-building--testing) · [Documentation](#documentation)

![Tiny File Browser main list view with unified address bar, view toggle, live sync, and disk usage footer](docs/screenshots/main-view.png)

---

## Quick Start

Serve the current directory on `http://127.0.0.1:8000/` with nothing to install (auto-falls back to the next free port if `8000` is busy):

### Run Directly from GitHub (Zero Install)

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 -
```

Pass any [CLI arguments](#cli-arguments) right after `python3 -`:

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --read-only
```

### Download Once & Run Locally

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" -o file_browser.py
python3 file_browser.py
```

---

## Screenshots

Every view below is served directly out of the standalone `file_browser.py` bundle with zero external assets or CDN calls.

<table>
  <tbody>
    <tr>
      <th width="50%" align="center">Card Mode with Thumbnails &amp; Snippets</th>
      <th width="50%" align="center">Online Split &amp; Unified File Diff</th>
    </tr>
    <tr>
      <td width="50%" align="center" valign="top">
        <img src="docs/screenshots/card-view.png" alt="Google Drive-style Card view showing embedded EXIF thumbnails, transparent PNG checkerboard grid, and text snippets" width="100%">
        <br>
        <sub>Embedded EXIF IFD1 thumbnails, transparency grid for PNG/alpha images, lazy text snippets, and unified sort controls.</sub>
      </td>
      <td width="50%" align="center" valign="top">
        <img src="docs/screenshots/diff-modal.png" alt="Online Split File Diff modal comparing dev and prod JSON configs with word-level highlights, diffstat, and minimap" width="100%">
        <br>
        <sub>Pure-stdlib <code>difflib</code> comparison with word-level marks, <code>+</code>/<code>-</code> diffstat, expandable context, clickable minimap, and lossless <code>.patch</code> export.</sub>
      </td>
    </tr>
    <tr>
      <th width="50%" align="center">Image Viewer Pro &amp; EXIF Drawer</th>
      <th width="50%" align="center">Revision-Pinned Hex Viewer</th>
    </tr>
    <tr>
      <td width="50%" align="center" valign="top">
        <img src="docs/screenshots/preview-exif.png" alt="Dark-mode Image Viewer Pro with alpine sunrise image, gallery counter, and full 5-group EXIF metadata drawer" width="100%">
        <br>
        <sub>Smooth zoom/pan, circular Gallery navigation (<code>←</code>/<code>→</code>), fullscreen (<code>f</code>), and lazy pure-stdlib EXIF/GPS drawer (<code>i</code>).</sub>
      </td>
      <td width="50%" align="center" valign="top">
        <img src="docs/screenshots/hex-view.png" alt="Dark-mode 16 KiB Range-paginated Hex viewer highlighting TFB_TELEMETRY_V2 across Hex and ASCII columns" width="100%">
        <br>
        <sub>Opt-in <code>xxd</code> 8+8 layout over <code>16 KB</code> HTTP <code>Range</code> pages with synced Hex/ASCII selection, <code>Go to offset</code>, and <code>ETag</code> revision pinning.</sub>
      </td>
    </tr>
    <tr>
      <th width="50%" align="center">Multi-Select Bulk Bar &amp; Context Menu</th>
      <th width="50%" align="center">Dark Theme &amp; Scroll-Overflow Cues</th>
    </tr>
    <tr>
      <td width="50%" align="center" valign="top">
        <img src="docs/screenshots/bulk-and-actions.png" alt="Multi-select bulk action bar with Diff button and opaque bulk right-click context menu" width="100%">
        <br>
        <sub>Zero-shift bulk bar with smart <code>Download</code>/<code>ZIP</code>, 2-file <code>Diff</code>, Move/Copy picker trigger, and context-aware right-click menus.</sub>
      </td>
      <td width="50%" align="center" valign="top">
        <img src="docs/screenshots/dark-mode.png" alt="Dark theme table view showing vertical scroll-overflow edge fade shadows and footer range" width="100%">
        <br>
        <sub>OS-aware Light/Dark themes with zero-FOUC persistence, thin scrollbars, edge fade indicators, and <code>Showing X–Y of N items</code>.</sub>
      </td>
    </tr>
  </tbody>
</table>

<details>
<summary><strong>Keyboard Shortcuts Reference</strong> (press <code>?</code> in the UI)</summary>

<br>

| Key | Action | Key | Action |
| :--- | :--- | :--- | :--- |
| `/` | Focus filter / search | `Ctrl+L` | Edit path / jump to folder |
| `v` | Toggle List / Card view | `Ctrl+S` | Save text editor changes |
| `Enter` | Open focused or selected item | `Ctrl+V` | Paste file / image from clipboard to upload |
| `Backspace` | Go to parent folder | `← / →` | Previous / next image in gallery |
| `r` | Refresh current folder | `[ / ]` | Previous / next diff change |
| `u` | Upload files | `Shift+Click` | Select range of items |
| `n` | Create new folder | `Right-click` | Item, bulk, or blank-canvas menu |
| `f` | Toggle preview / diff fullscreen | `Esc` | Close modal, exit fullscreen, menus, or clear selection / focus |
| `Ctrl+A` | Select all visible items | | |

![Keyboard shortcuts modal](docs/screenshots/shortcuts-modal.png)

</details>

---

## Highlights

- **Zero-Install & VPN-First Ergonomics:** Stream `file_browser.py` (`~518.0 KiB` on disk, `~152.1 KiB` gzipped) straight into `python3 -` or run locally with zero dependencies. Cold SPA loads in 2 RTTs (`~68.7 KiB` pre-gzipped shell, `0 B` `304` warm reload). Bind directly by interface name (`--bind wg0`, `--bind tailscale0`, `--bind lo`), IPv4, or IPv6, with auto port fallback and optional `--idle-timeout`.
- **Modern Dual-View File Management:** Switch between **List** and Google Drive-style **Card** views (`v`) with lazy EXIF IFD1 thumbnails and text snippets. Unified address bar with `···` breadcrumb overflow, Copy Path, and `Ctrl+L` jump; drag-and-drop uploads and in-UI Move / `Alt`-Copy; blank-space Marquee selection; fixed-height Move/Copy folder picker; and responsive `360px` mobile layouts with zero horizontal overflow.
- **Built-In Preview, Editor, Diff & Hex Suite:** Fullscreen modal preview (`f`) with Image Viewer Pro (smooth zoom/pan, circular Gallery, lazy EXIF/GPS drawer with `Pin`), opt-in `16 KB` Range-paginated Hex viewer (`xxd` 8+8 layout, `Go to offset`, `Copy Hex`), pure-stdlib Split/Unified Diff (word-level marks, minimap, lossless `.patch` export, large-file Head/Tail defense), and conflict-safe UTF-8 Text Editor (`<= 2 MiB`, `Unsaved` badge, `Ctrl+S`).
- **Fast Transfers, Streaming Archives & Upload Dock:** Full HTTP/1.1 `HEAD`, `Range`/`206`, `ETag`/`304`, `If-Match`/`If-Range`, and POSIX `os.sendfile()` fast path for eligible large downloads; copyable `curl` commands; zero-temp-disk streaming `.zip` and `.tar`/`.tar.gz` archives with smart names; and a collapsible bottom-right upload dock with FIFO batching, speed/ETA, cancel, conflict policy (`Rename` / `Overwrite` / `Skip`), and `Ctrl+V` clipboard paste upload.
- **Live Browser & Filesystem Sync:** Scoped RFC 6455 WebSocket updates paired with an on-demand `DirectoryWatcher` (Linux `inotify` via stdlib `ctypes` plus `1.5s` polling fallback; zero idle watches and zero idle CPU when no client is connected).
- **Symlink-Safe & Plain-HTTP Hardened:** Strict root confinement, `O_NOFOLLOW` mutations that touch symlinks without following targets, atomic staging writes with default no-clobber publication, CSRF protection, optional `--read-only` and `--token auto` login, and zero external outbound calls. See [File Operation Semantics & Non-Goals](docs/architecture/file-semantics.md) and [Security Model](docs/architecture/security-model.md) for exact guarantees, cross-storage escape hatches, and active-file behavior.

---

## CLI Arguments

All options work identically across all three invocation styles:

```bash
# Local standalone file
python3 file_browser.py [options]

# Streamed directly from GitHub
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - [options]

# Modular source during development
PYTHONPATH=src python3 -m tfb [options]
```

| Option | Alias | Default | Description |
| :--- | :--- | :--- | :--- |
| `--root DIR` | — | `.` (current directory) | Folder to browse. Must be an existing directory; `~` is expanded and resolved. |
| `--bind TARGET` | `--host` | `127.0.0.1` | IPv4, IPv6, `localhost`, or network interface name (e.g. `wg0`, `tailscale0`, `eth0`, `lo`). |
| `--port PORT` | — | `8000` (auto-fallback) | TCP port to listen on. Use `0` to let the OS pick any free ephemeral port. |
| `--read-only` | `-r` | off | Disable upload, rename, move, copy, mkdir, edit, and delete operations (`403` on writes; hides write UI). |
| `--token VALUE` | — | none | Require an access token. Pass `auto` to generate a random token and print a one-click URL. |
| `--idle-timeout MINUTES` | — | `0` (disabled) | Auto-exit after `N` minutes of inactivity (decimal values allowed; must be `>= 0`). |
| `--follow-symlinks` | — | off | Allow traversing symlinks that resolve outside `--root`. |
| `--version` | `-V` | — | Print `Tiny File Browser <version>` and exit. |

### Argument Behavior Notes

- **`--bind` / `--host`:** Accepts IPv4 addresses, IPv6 addresses (URL displayed in brackets, e.g. `http://[::1]:8000/`), `localhost`, or interface names. On Linux, interface IPs are resolved via `ioctl` (IPv4) and `/proc/net/if_inet6` (IPv6, preferring global/ULA addresses over link-local); macOS/BSD falls back to `ifconfig`. If lookup fails, the error lists available interfaces on the host.
- **`--port`:** When omitted, the server tries `8000`–`8020` in order and falls back to OS ephemeral port `0`. Passing an explicit `--port` binds only that port (failing if already occupied); passing `--port 0` immediately chooses any free port.
- **`--token`:** Checked on all requests using constant-time `hmac.compare_digest`. Opening the printed `?token=...` URL in a browser sets an `HttpOnly; SameSite=Lax; Path=/` cookie (`tfb_token`) and `302`-redirects to a clean URL without the query parameter. For `curl`/scripts, pass `Authorization: Bearer <token>`, `X-TFB-Token: <token>`, the cookie, or `?token=<token>`.
- **`--idle-timeout`:** Supports fractional minutes (e.g. `--idle-timeout 0.5`). The idle timer pauses automatically while active file uploads, downloads, or archive streams are in progress.
- **`--read-only` & `--follow-symlinks`:** Both flags are completely independent of `--bind`—you can use `--read-only` on local browsing, over SSH tunnels, or over VPNs alike. By default (`--follow-symlinks` off), symlinks pointing outside `--root` remain visible and safe to unlink/rename but cannot be traversed or read.

---

## Common Usage Recipes

Every recipe below works with either `python3 file_browser.py` or `curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 -`, and flags can be combined freely.

### Local Browsing (Custom Directory or Read-Only)

From a local copy:

```bash
python3 file_browser.py --root ~/Downloads --read-only --port 9000
```

Or streamed directly from GitHub without downloading first:

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root ~/Downloads --read-only --port 9000
```

### Locked-Down Temporary Share (Local, SSH, or VPN)

Combine `--read-only`, `--token auto`, and `--idle-timeout` regardless of how you bind (`127.0.0.1`, `wg0`, `tailscale0`, etc.):

```bash
python3 file_browser.py --root "$PWD" --read-only --token auto --idle-timeout 30
```

*(Add `--bind wg0` for VPN access, or swap `python3 file_browser.py` for the `curl ... | python3 -` pipeline.)*

### Remote Host over SSH Port Forwarding

On the remote host (either local file or GitHub one-liner):

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --bind 127.0.0.1 --port 8000
```

On your local computer:

```bash
ssh -L 8000:127.0.0.1:8000 user@server
```

Open `http://127.0.0.1:8000/` in your browser.

### Remote Host over WireGuard / Tailscale VPN

Bind directly to the VPN interface (`wg0`, `tailscale0`, etc.) so the server is only reachable inside the tunnel:

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --bind wg0
```

> **Trust Model Note:** Tiny File Browser intentionally serves plain HTTP—transport encryption is delegated to WireGuard, Tailscale, or SSH tunneling. Do not bind `0.0.0.0` on untrusted public networks.

---

## Development, Building & Testing

Development code lives in clean modules under `src/tfb/` (with real, unminified `.html`, `.css`, and `.js` assets). Running from source (`python3 -m tfb`) and running the bundled `file_browser.py` both require **zero third-party runtime dependencies**. Rebuilding `./file_browser.py` uses pinned build-time `esbuild` (`devDependencies` in `package.json`) together with `scripts/build.py`:

```bash
# Run directly from modular source during development (100% stdlib, unminified assets)
PYTHONPATH=src python3 -m tfb --root . --bind 127.0.0.1 --port 8000

# One-time install of pinned build-time esbuild (only needed to rebuild file_browser.py)
npm ci

# Rebuild standalone single-file file_browser.py
python3 -BP scripts/build.py

# Verify file_browser.py matches src/tfb/ and VERSION
python3 -BP scripts/build.py --check

# Print per-module and frontend compression breakdown
python3 -BP scripts/build.py --stats

# Run unified verification gate (guardrails, test integrity, build check, JS syntax & Playwright E2E with 0 skipped)
python3 -BP scripts/verify.py --full

# Run full test suite directly (unit, integration, HTTP gzip/ETag, stdin CLI, security matrix & Playwright E2E)
python3 -BP -m unittest test_file_browser.py
```

---

## Documentation

- [Documentation Index](docs/README.md) — master index of living architecture docs, screenshots, budgets, waivers, and archives
- [Design Document](docs/design.md) — stable architecture entry point linking to living specs under `docs/architecture/`
- [File Operation Semantics & Non-Goals](docs/architecture/file-semantics.md) — hard guarantees, best-effort defaults, escape hatches, and explicit non-goals
- [v2.4.0 Upgrade Plan](docs/upgrade-v2.4.0.md) — Reliability, Inspector, Preferences & Dual Distribution (`#55`, `#56`, `#58`, `#43`, `#44`, `#45`, `#57`, `#52`, `#54`)
- [Changelog](CHANGELOG.md) — versioned release history (`v1.0.0` – `v2.3.5`)

<details>
<summary>Archived Upgrade Plans (v1.0.0 – v2.3.4)</summary>

- [v2.3.4 Upgrade Plan](docs/archive/upgrade-v2.3.4.md) — UI bug fixes (#39, #40, #48) and unified file-type icons (#49)
- [v2.3.3 Upgrade Plan](docs/archive/upgrade-v2.3.3.md) — UI bug fixes (#23–#26) and friendly integrity UX polish
- [v2.3.2 Upgrade Plan](docs/archive/upgrade-v2.3.2.md) — cross-storage and heterogeneous mount escape hatches
- [v2.3.1 Upgrade Plan](docs/archive/upgrade-v2.3.1.md) — active-file ergonomics, best-effort defaults, and inode-stable selection
- [v2.2.5 Upgrade Plan & Design Note](docs/archive/upgrade-v2.2.5.md) — cross-storage data integrity, snapshot consistency, and reliability plan
- [v2.2.4 Upgrade Plan & Design Note](docs/archive/upgrade-v2.2.4.md) — data integrity, concurrency safety, and lossless operations plan
- [v2.2.3 Upgrade Plan & Design Note](docs/archive/upgrade-v2.2.3.md) — functional code modularization plan
- [v2.2.2 Upgrade Plan & Design Note](docs/archive/upgrade-v2.2.2.md) — Agent-First framework, governance, and independent Dev/Test workflow plan
- [v2.2.1 Upgrade Plan & Design Note](docs/archive/upgrade-v2.2.1.md) — Drag & Drop, Card Mode, Marquee, Gallery, Hex Mode, online Diff, and Edit Mode guards
- [v2.2.0 Upgrade Plan & Design Note](docs/archive/upgrade-v2.2.0.md) — smart archive naming, Move/Copy picker, live FS watcher, fullscreen preview, and EXIF drawer
- [v2.1.3 Upgrade Plan & Design Note](docs/archive/upgrade-v2.1.3.md) — zero-shift bulk bar, collapsible upload dock, and unified confirmation modal
- [v2.1.0 Upgrade Plan & Design Note](docs/archive/upgrade-v2.1.0.md) — frontend compilation, pre-gzipped shell caching, boot optimization, and benchmarks
- [Audit & Improvement Plan](docs/archive/improvement-plan.md) — `v1.0.0` → `v2.0.0` audit findings and roadmap

</details>
