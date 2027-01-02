# Architecture Overview

> **Baseline:** `v2.3.5` (`VERSION` is the single source of truth)  
> **Scope:** Product identity, design principles, non-goals, repository layout, and runtime topology for Tiny File Browser.

---

## 1. Product Identity & Design Principles

**Tiny File Browser** is a zero-runtime-dependency, single-file Python 3 web file manager engineered as a fast, ergonomic **SFTP replacement** for remote hosts accessed over trusted VPN tunnels (for example, WireGuard or Tailscale) or SSH port forwarding.

### Core Principles
1. **Zero runtime dependencies:** Both bundled `file_browser.py` and dev execution (`PYTHONPATH=src python3 -m tfb`) run strictly on the Python 3 standard library. Build-time tooling is limited to pinned `esbuild@0.28.2` in `package.json` (`devDependencies` only).
2. **One-command remote launch:** Preserves `curl --compressed -fsSL <url> | python3 - ...` execution with zero installation on remote hosts.
3. **Plain HTTP over VPN:** Transport encryption is delegated to WireGuard/VPN or SSH; the server focuses on HTTP/1.1 transfer speed, resumability, and browser-side safety.
4. **Maintainable source, deterministic single-file artifact:** Source lives cleanly under `src/tfb/` (with real, unminified `.html`, `.css`, and `.js` assets ordered by `src/tfb/static/manifest.json`) and bundles deterministically into `file_browser.py` via `scripts/build.py`.

### Explicit Non-Goals
- Native TLS/HTTPS termination or ACME certificate management.
- Direct exposure to untrusted public networks without a VPN or reverse proxy.
- Multi-user accounts, RBAC, persistent server-side databases, or server-side user-preference/draft synchronization (user preferences and optional editor drafts stay strictly client-side in the browser).
- Database-style snapshot isolation or POSIX ACID transactions across external writers (see [File Operation Semantics & Explicit Non-Goals](file-semantics.md)).
- External runtime dependencies, CDN assets, or third-party icon fonts.

---

## 2. Repository Layout

```text
Tiny-File-Browser/
├── VERSION                      # Single source of truth for SemVer
├── CHANGELOG.md                 # Keep a Changelog release history
├── README.md                    # Public overview, CLI usage & screenshots
├── AGENTS.md                    # Root constitutional rules for AI agents
├── package.json                 # Build manifest pinning esbuild@0.28.2 (devDependencies only)
├── package-lock.json            # Deterministic npm lockfile
├── file_browser.py              # Auto-generated standalone bundle (never edit directly)
├── test_file_browser.py         # Unittest discovery entrypoint for tests/
├── docs/
│   ├── README.md                # Documentation index & task-routing guide
│   ├── design.md                # Stable entry point linking to architecture specs
│   ├── upgrade-v2.4.0.md        # Active upgrade plan (archived when superseded)
│   ├── waivers.json             # Canonical approved-exception registry
│   ├── architecture/            # Living subsystem specs & budgets.json
│   ├── audits/                  # Immutable independent audit reports (verbatim)
│   ├── archive/                 # Immutable historical plans & upgrade notes
│   └── screenshots/             # 8 README screenshots (1280x800 PNGs)
├── src/tfb/                     # 20 Python modules (17 bundled + 3 package/dev-only)
│   ├── __init__.py              # Package metadata export
│   ├── __main__.py              # `python3 -m tfb` entrypoint
│   ├── assets.py                # Dev-mode static loader driven by manifest.json (replaced in bundle)
│   ├── config.py                # APP_NAME, __version__, ServerConfig
│   ├── integrity.py             # Backend integrity kernel: volume caps, 2-pass hashing, StagingScope, dir/file xattrs & AppleDouble, hard links
│   ├── fs.py                    # Path confinement, lstat, 2-pass planners, staged tree copy / EXDEV move, search, Range, SHA-256
│   ├── exif.py                  # Pure-stdlib EXIF/IFD1 thumbnail & dimension parser
│   ├── diff.py                  # Pure-stdlib text/binary/image diff engine
│   ├── multipart.py             # Streaming multipart parser & RFC 5987 Content-Disposition
│   ├── archive.py               # Chunked streaming ZIP/TAR + smart archive naming
│   ├── ws.py                    # Thread-safe RFC 6455 WebSocketHub
│   ├── watcher.py               # Ref-counted inotify + polling DirectoryWatcher
│   ├── http_base.py             # Transport helpers, auth/CSRF/writable guards, response writers
│   ├── http_api_read.py         # Read-only JSON API mixin (/info, /list, /search, /exif, /thumb, /diff)
│   ├── http_api_write.py        # Mutating JSON API mixin (/save, /mkdir, /rename, /move, /copy, /delete)
│   ├── http_transfer.py         # File serving, Range/sendfile, streaming archives
│   ├── http_upload.py           # Atomic raw single-file and multipart uploads
│   ├── http_handler.py          # FileBrowserHandler composition, routing, WS upgrade
│   ├── server.py                # Dual-stack TCP server, NIC resolution, idle watchdog
│   ├── cli.py                   # CLI parser, auto-port fallback, startup banner
│   └── static/
│       ├── index.html           # Unminified SPA HTML shell
│       ├── manifest.json        # Ordered css/js manifest shared by assets.py & build.py
│       ├── css/                 # 9 semantic stylesheets (cascade order via manifest.json)
│       └── js/                  # 20 semantic IIFE scripts (0 cross-file forward refs)
├── scripts/
│   ├── build.py                 # Deterministic AST + esbuild single-file bundler
│   ├── check_guardrails.py      # Pure-stdlib docs, manifest, forward-ref & context-cap checker
│   ├── check_test_integrity.py  # 5-mode anti-tampering & governance-audit checker
│   ├── verify.py                # Unified verification gate runner with JSON receipts
│   ├── generate_screenshots.py  # Deterministic 1280x800 Playwright screenshot generator
│   └── guard_hook.py            # Antigravity SessionStart/PreToolUse safety hook
└── tests/                       # Unit, HTTP/API, CLI, framework & split E2E suites
    ├── e2e_harness.py           # Shared _SubprocessServer & E2EBaseCase
    ├── test_e2e_core_layout.py  # Boot, theme, responsive toolbar, scroll cues, breadcrumbs
    ├── test_e2e_crud_upload.py  # CRUD, WS sync, auth/read-only, upload dock, modals
    ├── test_e2e_views_dnd.py    # Selection, cold boot, menus, picker, Drag & Drop, Card Mode
    ├── test_e2e_preview_diff.py # Preview, EXIF, Gallery, Hex, online Diff, Edit Mode
    └── test_e2e_cross_storage.py # Mounted-volume (APFS/HFSX/FAT32/exFAT) & Linux E2E
```

---

## 3. Runtime Component Topology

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
    Guards --> Download["/_tfb/download/* & /_tfb/raw/* (HEAD, Range/206, 2-pass coherence / sendfile)"]
    Guards --> Archive["/_tfb/archive/* & POST /_tfb/api/archive (Smart naming, ZIP/TAR)"]
    Guards --> Upload["POST /_tfb/api/upload (Raw stream & Multipart -> StagingScope, no-clobber / os.replace)"]
    Guards --> WS["GET /_tfb/ws (RFC 6455 + watch frames)"]
    WS <--> Hub
    WS -->|"set_client_watch / remove_client"| Watcher
    Watcher -->|"external / external_removed"| Hub
    Upload -->|"mark_internal_change + broadcast"| Hub
    API -->|"mark_internal_change + broadcast"| Hub
```

---

## 4. Related Living Documents

- [Documentation Index](../README.md) — master guide to all living docs, screenshots, and archives
- [File Operation Semantics & Non-Goals](file-semantics.md) — hard guarantees, best-effort defaults, escape hatches, and explicit non-goals
- [Backend Modules & HTTP/WS API](backend-and-api.md) — module catalog, flat namespace rules, and `/_tfb/*` contract
- [Frontend UI & Responsive Architecture](frontend-ui.md) — SPA subsystems, state/interaction model, and z-index contract
- [Security Model](security-model.md) — VPN trust boundary, confinement, CSRF, token auth, CSP, and atomic writes
- [Build Pipeline & Budgets](build-and-budget.md) — `scripts/build.py` pipeline and [budgets.json](budgets.json)
- [Dev/Test Workflow & Governance](dev-test-workflow.md) — 4-role ownership, 3-branch Git topology, and anti-tampering defense
