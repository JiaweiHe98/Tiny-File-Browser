# Tiny File Browser

**Tiny File Browser (`v2.3.3`)** is a zero-runtime-dependency, single-file Python 3 web file manager built exclusively on the Python standard library at runtime. Use it for quick local directory browsing or to replace slow, awkward SFTP workflows on remote Python-equipped machines over trusted VPN tunnels (such as **WireGuard**, **Tailscale**, or **SSH port forwarding**) with fast plain HTTP/1.1 transfers.

[Screenshots](#screenshots) · [Highlights](#highlights) · [Quick Start](#quick-start) · [CLI Arguments](#cli-arguments) · [Common Usage Recipes](#common-usage-recipes) · [Development](#development-building--testing) · [Documentation](#documentation)

## Screenshots

### Main Interface, Unified Address Bar & View Switcher
Navigate effortlessly with the unified directory address bar (crisp SVG up-one-folder button, `root_name` breadcrumb hierarchy, automatic `···` overflow dropdown for deep paths, one-click Copy Path, and click/`Ctrl+L` path jump), switch between **List** and Google Drive-style **Card** views (`#view-toggle` beside `ZIP`, `v` shortcut), drag local files or in-UI items directly onto folders/breadcrumbs, toggle conflict policy (`Rename` / `Overwrite` / `Skip`) via custom dropdowns, filter or search recursively, and monitor live WebSocket + kernel filesystem sync and remote disk usage.

![Main file browser view with unified address bar, view toggle, and custom dropdown](docs/screenshots/main-view.png)

### Multi-Select Bulk Actions, Diff & Context Menu
Select individual items, ranges (`Shift+Click`), or Card Mode blank-space Marquee boxes using the zero-shift bulk header bar (with indeterminate Select All, honest mixed counts, smart `Download` vs `Download ZIP`, 2-file `Diff`, and zero-jump Move/Copy picker), toggle per-row `···` menus, or right-click rows, cards, or blank canvas for smart single/bulk/canvas context menus (`Compare files (Diff)`, `Compare with...`, `Download ZIP`, `Move to...`, `Copy to...`, `Delete`).

![Multi-select bulk action bar with Diff and smart bulk right-click context menu](docs/screenshots/bulk-and-actions.png)

### Keyboard-First Navigation
Built-in shortcuts (`?`), view toggle (`v`), open focused or selected item (`Enter`), select all (`Ctrl+A`), path jump (`Ctrl+L`), save editor (`Ctrl+S`), clipboard paste upload (`Ctrl+V`), fullscreen preview/diff toggle (`f`), Gallery arrows (`← / →`), Diff change jumps (`[ / ]`), and an in-browser preview/editor/hex/diff modal suite.

![Keyboard shortcuts modal](docs/screenshots/shortcuts-modal.png)

### Dark Theme & Scroll-Overflow Cues
Toggle between Light and Dark themes anytime with the header Sun/Moon button (`#theme-btn`, defaulting to OS preference with zero-FOUC persistence), and spot off-screen entries effortlessly via edge fade shadows, thin rounded scrollbars, and `Showing X–Y of N` footer ranges.

![Dark theme and table scroll-overflow cues](docs/screenshots/dark-mode.png)

---

## Highlights

- **Zero runtime dependencies & fast one-liner launch:** Stream `file_browser.py` (`~512.4 KiB` on disk, `~148.2 KiB` with `curl --compressed`) directly into `python3 -` or run a local copy—nothing to install on the host.
- **Fast cold & warm SPA startup:** Build-time `esbuild`-compiled, pre-gzipped frontend shell (`~64.6 KiB` cold load, `0 B` `304 Not Modified` warm reload), single-request `?include_info=1` bootstrap (2 RTTs, zero eager EXIF/thumb/snippet/diff fetches), dynamic gzip for JSON responses `>= 1 KB`, and `TCP_NODELAY`.
- **WireGuard / VPN ergonomics:** Bind directly by network interface name (`--bind wg0`, `--bind tailscale0`, `--bind lo`), IPv4, or IPv6 (`::1`, `fd00::/8`), with automatic free-port fallback (`8000`–`8020` → ephemeral) and optional `--idle-timeout`.
- **Coherent resumable HTTP/1.1 transfers:** Full `HEAD`, `Accept-Ranges: bytes`, `206 Partial Content`, `416`, `ETag`/`304`, strong `If-Match` (`412`), `If-Range`, and POSIX zero-copy `os.sendfile()` (only for `> 64 MiB` quiescent fine-volume full downloads); `<= 2 MiB` responses serve verified RAM snapshots, size-unbounded two-pass open-fd coherence guards coarse-volume, `< 5 s` recent, and `<= 64 MiB` downloads plus `O(send_len)` `Range` slices (aborting short of `Content-Length` on drift while preserving open-fd delivery on atomic pathname replacement), and `Copy curl command` emits a non-clobbering `mktemp` transfer with `ln`+`rm` or guarded `mv -n` fallback.
- **Zero-temp-disk fail-loud streaming archives with smart naming:** Preflight readability and refuse POSIX special files (`403 unsupported_archive_member`), preserve empty dirs after filtering, and stream any folder or multi-selection as `.zip` (`ZIP_STORED` default or `ZIP_DEFLATED`) or `.tar`/`.tar.gz` without temp disk usage (size-unbounded two-pass per-member checks for coarse-volume, `< 5 s` recent, and `<= 64 MiB` members abort cleanly without closing CD/EOF/chunk terminators on drift), using descriptive `<context>_<items>_<YYYYMMDD-HHMM>` filenames and dual `Content-Disposition` headers.
- **Google Drive-style Drag & Drop & zero-jump Move/Copy picker:** Non-occluding dashed drop frame and floating `#drop-pill` supporting targeted external uploads and in-UI Move (dimmed source) / live `Alt`-Copy across folder rows, cards, breadcrumbs, and `#back-btn`, paired with fixed-height `<dialog id="picker-dialog">` (`mode: "folder" | "file"`, `+ New folder`, `Ctrl+L`, independent case-folding and Unicode-normalization collision checks). Backed by unified `StagingScope` (`parent_fd`, `dir_fd` cleanup with `0555` `fchmod`, permanent orphan quarantine), destination `dir_id` binding (`expected_dest_id`), cross-platform atomic no-clobber (`renameat2` / `renameatx_np` / `os.link` with `409 no_clobber_unsupported` refusal), verified coherent Copy, uniform root/nested/empty directory & file secondary-data read-back preservation with Darwin AppleDouble companion reconciliation, `BatchInodeTracker` same-volume hard-link tracking, cross-volume hard-link preservation or preflight refusal (`409 hard_link_cross_volume_unsupported`), and `verify_published_dest_intact()` `rmdir`-only `EXDEV` Move (`409 partial_source_retained`).
- **List & Card Modes with two-state interaction:** Switch via `#view-toggle` (white inactive vs soft light-blue active tint in Day/Dark themes) or `v` between table and Google Drive-style `Folders` + `Files` Card grids (joined `Sort: Name ▾ | ↑ Asc` control, `360px` 2-col mobile), with lazy pure-stdlib EXIF IFD1 thumbnails (`GET /_tfb/api/thumb`) + `?snippet=1` text previews, smart `cover`/`contain` + `.has-grid`, single-click `.focused` highlight when unselected and click-to-toggle Selection Mode once entered (auto-exiting at `0` selected, document-level blank-click clear, capture-phase menu dismissal, `dblclick` open, touch single-tap fallback when unselected), mouse-only blank-space Marquee selection, blank-canvas context menus, Card Mode `Showing X–Y of N items` footer range, immutable pinned selection (`resolvePinnedEntry()`) auto-deselecting changed items on refresh/search/sync/`409`/upload-Overwrite with explicit notices, named bulk prompts, and smart single-file `#bulk-bar` direct `Download`.
- **Fullscreen preview, Image Viewer Pro, Gallery & revision-pinned Hex Mode:** Viewport-filling modal fullscreen (`f`, 2-stage `Escape`), floating zero-shift `#preview-sha-bar` (unconditional 2-pass `/_tfb/api/checksum` with continuity guards), smooth `deltaMode`-normalized trackpad/pinch zoom (`gesture*` guarded), circular Image Gallery (`←`/`→`, swipe, preserved fullscreen/EXIF), lazy pure-stdlib EXIF drawer (`i`) with optional persistent `Pin` and auto-widening preview modal, smart text/binary detection (`.pem`/`.crt`/`.key`/`.pub` & unknown text files open directly as text), and strictly opt-in `16 KB` Range-paginated Hex Mode (`#preview-binary-card`, `xxd` 8+8 layout, 53-bit dynamic-width offsets, `BigInt`-validated `Go to offset`, strong `If-Match`/`ETag` pinning with `Reload`, synced hover, `Copy Hex`, `Text ↔ Hex` / `Image ↔ Hex`).
- **Online File Diff & conflict-safe Text Editor:** Pure-stdlib `difflib` diff engine (`GET /_tfb/api/diff`) with 2-pass open-fd coherence, truthful whole-file verdicts, strict `\r\n`/`\n`/`\r` line splitting preserving `U+2028`/`U+2029`/`NEL`/`FF`, bare `CR` & `lossy_decode` detection, unified modal header (`Swap A↔B`/`↻ Reload` + inline verdict pills), grouped Split/Unified views (`[A]`/`[B]` badges, `2px` center divider), 2-layer red/green + Unicode code-point word marks, 5-block diffstat summary, CRLF/LF & BOM notices, 3-tier large-file defense (revision-pinned expandable gaps returning `409 file_changed`, Head/Tail `1 MB` bounded diff + SHA-256, `500`-row progressive render), single-side copy guard, clickable minimap, strictly gated lossless `.patch` copy/download (`trailing_nl_hunk`, per-side EOLs, `\ No newline at end of file`), unified 3-column non-text `.diff-meta-table`, and live WebSocket stale banner. Text Edit Mode loads complete UTF-8 files up to `2 MiB` (`?mode=edit`), refuses edits through leaf symlinks, requires strict 7-colon content `rev` tokens with `fcntl.flock` + final pre-replace re-verification, runs an explicit `editorPhase` FSM (`viewing | editing | saving | conflict | reloading`) with monotonic `editorDraftEpoch` locking the editor during reloads, freezes immutable queued save snapshots, keeps drafts open on failed conflict reload, isolates Discard during in-flight saves, and adds `Cancel`, `Unsaved` badge, `Ctrl+S`/`Cmd+S`, and 3-way confirmation guards.
- **Safe atomic uploads & collapsible dock:** Bottom-right floating upload dock (shared with stacked toasts, collapsible tray, minimize-on-close while active, serialized FIFO multi-batch queue, speed, ETA, cancel button, persistent conflict policy with visible `Overwrite` secondary-data notice, destination-bound `X-TFB-Dest-Id`, empty-folder creation with honest partial `dir_results` reporting, complete multipart per-part `results`/`failed`/`submitted_count` accounting, post-send ACK-loss / malformed-`2xx` `outcome_unknown` reconciliation, strict POSIX `/` paths rejecting `\` and padded segment whitespace with `400`, and `Ctrl+V` clipboard upload). Interrupted uploads clean up inode-verified sibling `.tfb-tmp-*` files via `dir_fd` (refreshing renumbered staging inodes on macOS FSKit `exfat`) and isolate unrecovered orphans.
- **Symlink-safe, precondition-locked & plain-HTTP hardened:** Mutating writes enforce strict `428`/`409` revision/type/destination preconditions (metadata-mismatch-first precedence, continuity-verified SHA-256 disclosure for coarse `> 2 MiB` files, and `409 active_upload_in_parent` / `409 active_operation_in_parent` ancestor guards), `O_NOFOLLOW` + ancestor `(st_dev, st_ino)` checks, and atomic no-clobber publication; recursive folder-delete scope is disclosed explicitly in the confirmation modal; deleting or renaming a symlink touches only the symlink itself; broken and outside-root symlinks render safely without leaking metadata; mutating `POST` endpoints enforce `Origin`/`Sec-Fetch-Site` CSRF checks, optional `--read-only`, and optional `--token auto` one-click URL login (guarding `/exif`, `/thumb`, `/diff`, and `?snippet=1`).
- **Live browser + external FS sync:** Scoped RFC 6455 WebSocket hub paired with an on-demand ref-counted `DirectoryWatcher` (Linux `inotify` via stdlib `ctypes` + `1.5s` polling fallback; 0 idle watches/CPU, registered-only staging ignore, race-free self-change suppression, `>2,000`-entry `inotify` edit forwarding and polling `freshness: "uncertain"` status badges, and deleted-folder recovery).

---

## Quick Start

Both launch methods below accept the exact same [CLI arguments](#cli-arguments) and work identically for local, SSH, and VPN runs. With no flags, the server serves the current directory on `http://127.0.0.1:8000/` (falling back to the next free port if `8000` is busy).

### 1. Run Directly from GitHub (Zero Install)

Stream `file_browser.py` straight into `python3 -` without saving anything to disk:

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 -
```

Append any CLI options right after `python3 -`:

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" | python3 - --root "$PWD" --read-only
```

### 2. Download Once & Run from a Local File

Save a reusable copy locally (or use `file_browser.py` from a cloned repo):

```bash
curl --compressed -fsSL "https://raw.githubusercontent.com/JiaweiHe98/Tiny-File-Browser/refs/heads/main/file_browser.py" -o file_browser.py
python3 file_browser.py
```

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
- [v2.3.3 Upgrade Plan](docs/upgrade-v2.3.3.md) — UI bug fixes (#23–#26) and friendly integrity UX polish
- [v2.3.2 Upgrade Plan (Archived)](docs/archive/upgrade-v2.3.2.md) — cross-storage and heterogeneous mount escape hatches
- [v2.3.1 Upgrade Plan (Archived)](docs/archive/upgrade-v2.3.1.md) — active-file ergonomics, best-effort defaults, and inode-stable selection
- [v2.2.5 Upgrade Plan & Design Note (Archived)](docs/archive/upgrade-v2.2.5.md) — cross-storage data integrity, snapshot consistency, and reliability plan (`26` A/C audit findings + `6` remaining risks)
- [v2.2.4 Upgrade Plan & Design Note (Archived)](docs/archive/upgrade-v2.2.4.md) — data integrity, concurrency safety, and lossless operations plan (`47` audit findings + `6` risk investigations)
- [v2.2.3 Upgrade Plan & Design Note (Archived)](docs/archive/upgrade-v2.2.3.md) — functional code modularization plan (backend `http_*.py`, shared static manifest, JS/CSS split, zero forward refs, and Playwright E2E split)
- [v2.2.2 Upgrade Plan & Design Note (Archived)](docs/archive/upgrade-v2.2.2.md) — Agent-First framework, governance, and independent Dev/Test workflow plan
- [v2.2.1 Upgrade Plan & Design Note (Archived)](docs/archive/upgrade-v2.2.1.md) — Google Drive Drag & Drop, Card Mode, unified click/dblclick & Marquee, smooth zoom & Gallery, opt-in Hex Mode, online Diff, zero-jump picker/SHA bar & Edit Mode guards
- [v2.2.0 Upgrade Plan & Design Note (Archived)](docs/archive/upgrade-v2.2.0.md) — smart archive naming, interactive Move/Copy picker, live FS watcher, fullscreen preview, Image Viewer Pro & EXIF drawer
- [v2.1.3 Upgrade Plan & Design Note (Archived)](docs/archive/upgrade-v2.1.3.md) — zero-shift table-header bulk bar, collapsible upload dock, honest sizing, and unified confirmation modal
- [v2.1.0 Upgrade Plan & Design Note (Archived)](docs/archive/upgrade-v2.1.0.md) — frontend compilation, pre-gzipped shell caching, boot optimization, and benchmarks
- [Audit & Improvement Plan (Archived)](docs/archive/improvement-plan.md) — v1.0.0 → v2.0.0 audit findings and roadmap
- [Changelog](CHANGELOG.md) — versioned release history (`v1.0.0`, `v2.0.0`, `v2.1.0`, `v2.1.1`, `v2.1.2`, `v2.1.3`, `v2.2.0`, `v2.2.1`, `v2.2.2`, `v2.2.3`, `v2.2.4`, `v2.2.5`, `v2.3.0`, `v2.3.1`, `v2.3.2`, `v2.3.3`)
