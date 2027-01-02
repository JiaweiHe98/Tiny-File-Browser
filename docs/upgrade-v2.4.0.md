# Tiny File Browser v2.4.0 — Reliability, Inspector, Preferences & Dual Distribution

> **Current Step:** `Wave 2a` (implemented on `dev`, ready for `Wave 2b` independent QA) | **Progress:** `Prep-A ✓` · `Wave 1a ✓` · `Wave 1b ✓` · `Wave 2a ✓` · `Wave 2b ▶` · `Wave 3a ○` · `Wave 3b ○` · `Gov-1 ○` · `Wave 4b ○` · `Release-A ○` · `Release-B ○` · `Release-C ○`  
> **Baseline:** `v2.3.5` (`65dbbe3`) | **Delivery:** Multi-wave (`3 Dev/Test Waves` + `1 isolated Governance Wave` + `Release-A/B/C`)  
> **Canonical Contracts:** [architecture/overview.md](architecture/overview.md) · [architecture/file-semantics.md](architecture/file-semantics.md) · [architecture/backend-and-api.md](architecture/backend-and-api.md) · [architecture/frontend-ui.md](architecture/frontend-ui.md) · [architecture/icons.md](architecture/icons.md) · [architecture/security-model.md](architecture/security-model.md) · [architecture/build-and-budget.md](architecture/build-and-budget.md) · [architecture/dev-test-workflow.md](architecture/dev-test-workflow.md)

---

## 1. Architectural Rationale & Lessons Learned from `v2.3.0`–`v2.3.5`

### Why `v2.4.0` (Not `v2.3.6` and Not `v3.0.0`)
- `v2.3.0`–`v2.3.2` established the backend integrity kernel (`src/tfb/integrity.py`) and practical POSIX semantics ([architecture/file-semantics.md](architecture/file-semantics.md)); `v2.3.3`–`v2.3.5` stabilized core UI interactions, unified file-type icons, and fixed List/Card alignment.
- `v2.4.0` adds backward-compatible read-only inspection APIs (`/api/entry-info`, `/api/directory-summary`, multi-algorithm `/api/checksum`), client-side preferences & opt-in draft recovery, upload/search reliability fixes, header decluttering in preparation for future `v3.0` windowed mode, and dual standard/LZMA release distributions. Because every existing CLI flag, HTTP API contract, and zero-runtime-dependency guarantee remains 100% backward-compatible, this is a **minor feature release (`v2.4.0`)** rather than a breaking `v3.0.0`.

### Design Lessons Carried Forward from Prior Releases
1. **Separate Hard Guarantees, Best-Effort Bounds, and Explicit Non-Goals up front** *(lesson from `v2.3.0` -> `v2.3.2`)*: Writing clear contract boundaries before coding prevents both over-engineering theoretical edge cases and shipping silent data-loss bugs.
2. **Specify exact multi-viewport, DPR, and `localStorage` invariants** *(lesson from `v2.3.4` `#48` requiring `v2.3.5`)*: UI layout changes (moving `#refresh-btn`, `#prefs-btn`, `#help-btn` into `.header-row`, adding the search truncation banner, and adding Get Info / Preferences) MUST be verified across `360px`–`3440px+`, DPR 1 & 2, live window resizes, and corrupted/legacy `localStorage` entries — never only at `1280×800`.
3. **Enforce visual disambiguation for icons at `16×16`** *(lesson from `v2.3.4` `#49`)*: Specifying only category names and colors allowed `config` to look like the theme `Sun` and `pdf` to blur at `16×16`. All UI chrome and file-type SVGs now follow [architecture/icons.md](architecture/icons.md) as a dedicated SSOT.
4. **Enforce full modal & top-layer registration for every new `<dialog>`** *(lesson from `#26`, `#39`)*: Any new modal (`#prefs-dialog`) MUST register in `MODAL_DIALOGS`, `openModalStack`, `syncToastHost()`, `hasOpenModal()`, neutral `tabindex="-1"` focus, and `bindDialogBackdropClick()`.
5. **Keep heavy epics decoupled** *(lesson from multi-issue scope creep)*: Large write/security epics (`#41` resumable uploads, `#46` server-side compress/extract, `#47` archive browsing) stay deferred to dedicated releases so `v2.4.0` remains tightly scoped, low-risk, and fast to verify.

---

## 2. Goals

`v2.4.0` delivers **9 open issues** plus the **header decluttering & icon correctness audit** across four cohesive outcomes:

1. **Eliminate silent upload/search blind spots (`Wave 1` — `#55`, `#56`, `#58`):**
   - Never report `"Saved on server"` or `"Saved as ..."` when an interrupted upload's outcome is unconfirmed (`#55`).
   - Warn users via `beforeunload` before leaving or refreshing while uploads are active or queued (`#56`).
   - Surface truncated recursive search results with a persistent, scrolling-safe banner that distinguishes result-limit vs time-limit truncation and provides a clear next action (`#58`).
2. **Prepare the header for `v3.0` windowed mode & establish a clean icon/preferences/inspector foundation (`Wave 2` — `#43`, `#44`, `#45`, [architecture/icons.md](architecture/icons.md)):**
   - Keep `.title-row` minimal (global `#theme-btn` + `#sync-status` only) and place `#refresh-btn`, `#prefs-btn`, and `#help-btn` on `.header-row` alongside `#address-bar`, `#view-toggle`, and `#download-dir-btn` (`ZIP`).
   - Resolve all icon audit defects (`config` sliders vs `Sun` vs `#prefs-btn` closed gear, crisp `pdf`, dedicated `font` category, missing extensions, dead CSS tokens).
   - Provide client-side configurable date/time formatting (`#43`) applied consistently across Table, Card, Diff, and Get Info without affecting numeric sorting.
   - Support selectable file checksum algorithms (`#44`: `md5`, `sha1`, `sha256` default, `sha384`, `sha512`, `blake2b`, `blake2s`) with `(path, rev, algo)` caching and full backward compatibility.
   - Add a dedicated **Get Info** tab (`#45`) for files and folders with exact metadata, copyable fields, refresh, on-demand checksums, and cancellable on-demand recursive folder statistics.
3. **Protect long-running text edits against accidental reload/crash loss (`Wave 3` — `#57`):**
   - Provide opt-in (default OFF) debounced local draft recovery scoped by `(origin, root, path, base_rev)` with external-change detection, Compare/Restore/Discard actions, expiration, byte caps, and a clear-all control in Preferences.
4. **Automate compact dual-variant GitHub Releases (`Gov-1` + `Wave 4b` — `#52`, `#54`):**
   - Build a deterministic stdlib-only LZMA + Base85 self-extracting variant (`file_browser.lzma.py`) on demand via `scripts/build.py` (never committed to Git).
   - Automate GitHub Release publication (`.github/workflows/release.yml`) attaching versioned and stable filenames for both distributions plus `SHA256SUMS`.

---

## 3. Hard Guarantees, Best-Effort Bounds & Explicit Non-Goals

Following the contract discipline of [architecture/file-semantics.md](architecture/file-semantics.md), `v2.4.0` separates what is strictly guaranteed from what is cooperatively bounded and what is explicitly out of scope.

### 3.1 Hard Guarantees (Always Enforced)
1. **Zero false-positive upload confirmations (`#55`):** An interrupted upload with `outcome_unknown` MUST NEVER display definitive `"Saved on server"` or `"Saved as ..."`, and MUST NEVER attribute an unchanged pre-existing file (or a same-size numbered file) to the interrupted transfer.
2. **Strict path confinement & zero host-path leakage (`#45`):** `/_tfb/api/entry-info` and `/_tfb/api/directory-summary` enforce `_check_auth()` and browse-root confinement. Symlink targets are returned **only** when the resolved target remains strictly inside the shared root; host filesystem paths outside root are never exposed.
3. **Internal SHA-256 integrity preservation (`#44`):** Supporting alternative checksum algorithms MUST NOT weaken internal SHA-256 `rev` generation, `expected_rev` precondition checks, or 2-pass open-file stability verification.
4. **Opt-in, non-destructive draft recovery (`#57`):** Draft persistence defaults to **OFF** (never storing file contents locally without explicit user opt-in) and **never** auto-overwrites the server file on restore.
5. **Zero startup latency regression & 100% API backward compatibility:** Cold boot stays strictly 2-RTT (preferences live in `localStorage`; `/api/entry-info`, `/api/directory-summary`, and `/api/checksum` stay lazy on-demand). Existing `mtime_str`, `truncated`, and `/_tfb/api/checksum` (without `algo`) responses remain backward-compatible.
6. **Zero runtime dependencies & single-file parity (`#52`):** Both `file_browser.py` and `file_browser.lzma.py` run strictly on the Python 3 standard library with zero temp files and full CLI/`stdin` (`curl | python3 -`) parity.
7. **Frontend UI & accessibility invariants:** Zero native dialogs (`alert`/`confirm`/`prompt`), zero `<select>`, full modal top-layer registration for `#prefs-dialog`, Light/Dark parity, `prefers-reduced-motion: reduce`, `--read-only` compatibility, `0px` horizontal overflow from `360px` to `3440px+`, and `0.00px` `#select-all`/`#card-select-all` alignment (`#48`).

### 3.2 Best-Effort & Cooperatively Bounded Semantics
1. **Browser-controlled `beforeunload` prompt (`#56`):** Modern browsers ignore custom `beforeunload` strings and may suppress prompts if the page has had no prior user interaction. The app guarantees registering/clearing `ev.preventDefault()` accurately around active/queued uploads.
2. **Bounded recursive operations (`#58`, `#45`):** Both `/_tfb/api/search` (`limit=200`, `max_seconds=2.0`) and `/_tfb/api/directory-summary` (`max_entries=50000`, `max_seconds=5.0`) use cooperative limits; an individual slow OS syscall on network storage may slightly exceed the soft deadline, and capped results are always explicitly flagged (`truncated: true` / `partial: true`).
3. **Platform-dependent metadata (`#45`):** `birthtime`, `owner`, `group`, and POSIX permission bits are returned when exposed by the host OS/Python runtime and gracefully omitted (`null`) on platforms or mounts that do not provide them.
4. **Browser `localStorage` quotas (`#43`, `#57`):** Private browsing modes or full storage may reject writes (`QuotaExceededError`); preferences fall back to in-memory defaults and draft recovery degrades gracefully without disrupting editing or saving.

### 3.3 Explicit Non-Goals (`v2.4.0` & Product Boundaries)
`v2.4.0` explicitly does **not** attempt to:
1. **Implement `v3.0` multi-window / split-pane browsing:** `v2.4.0` only declutters `.title-row` so future `v3.0` window chrome has clean room; single-pane browsing remains unchanged.
2. **Provide resumable/chunked uploads or cryptographic proof of lost-response uploads (`#41`):** Proving whether a lost-response upload committed identical bytes requires resumable upload sessions/tokens (`#41`), which is deferred to a future release. `#55` guarantees honest unconfirmed status, not resumable transfer recovery.
3. **Provide server-side compression/extraction (`#46`) or in-browser archive browsing (`#47`):** Deferred to a dedicated Archive Suite release (`v2.5.0`).
4. **Build the GitHub Pages website or client-side interactive demo (`#50`, `#53`):** Tracked separately outside the core single-file Python runtime release.
5. **Store preferences or editor drafts on the server, or sync drafts across browser tabs/devices:** Consistent with [architecture/overview.md](architecture/overview.md), Tiny File Browser has no user accounts or server-side database; preferences and optional drafts are strictly local to the browser profile.
6. **Commit `file_browser.lzma.py` into Git:** `file_browser.py` remains the sole committed standalone bundle; `file_browser.lzma.py` is built deterministically on demand and published as a GitHub Release asset.
7. **Add per-language brand logos or content-sniffing during directory listing:** Icon classification remains lightweight and metadata/name-driven per [architecture/icons.md](architecture/icons.md).

---

## 4. Locked Design Decisions & Cross-Cutting Invariants

1. **Header layout for future `v3.0` windowed mode:**
   - `.title-row` -> `.header-actions` retains **only** `#theme-btn` and `#sync-status`.
   - `.header-row` houses `#address-bar`, `#refresh-btn`, `#view-toggle`, `#download-dir-btn` (`ZIP`), `#prefs-btn`, and `#help-btn`.
2. **Icon SSOT:** All SVG glyphs, color tokens, and extension mappings follow [architecture/icons.md](architecture/icons.md) (`config` = horizontal sliders, `#prefs-btn` = closed toothed gear, `#theme-btn .icon-sun` = sun with detached rays).
3. **Self-healing `localStorage` schemas:** Both `tfb_prefs_v1` (`#43` + `#57` toggle) and `tfb_drafts_v1` (`#57`) validate every loaded field on read and ignore malformed/corrupt values cleanly without throwing.
4. **Strict 3-branch & 4-role isolation:** Runtime waves (`Wave 1a`, `Wave 2a`, `Wave 3a`) edit only `src/tfb/**` (excluding `AGENTS.md`), rebuilt `file_browser.py`, and ordinary living docs on `dev`. Governance-Protected edits (`#52`, `#54` under `scripts/**` and `.github/workflows/**`) run in an isolated Governance commit (`Gov-1`) with zero `src/tfb/` runtime edits. Zero `tests/` edits on `dev`; all new/updated tests are authored in fresh Independent Test Conversations on `test`.

---

## 5. Wave Breakdown & Technical Contracts

### Wave 1 — Upload Reliability & Truncated Search Visibility (`#55`, `#56`, `#58`)

#### `#55` — Eliminate False-Positive Success on Interrupted Uploads
- **Files:** `src/tfb/static/js/uploads-queue.js`
- **Contract:**
  - Before starting an upload batch/item, capture a pre-upload snapshot of existing entries in the target directory (`name -> { rev, size, mtime }`) instead of only `preNames`.
  - In `_reconcileUncertainUploads`, never emit definitive `"Saved on server"` or `"Saved as ..."` when the HTTP response was lost (`outcome_unknown`):
    - Never attribute an unchanged pre-existing entry (matching pre-upload `rev` or `mtime`+`size`) to an interrupted upload under Overwrite, Rename, or Skip.
    - Never treat matching file size alone as proof of a committed upload.
    - Keep visible text and CSS status strictly aligned with `dataset.outcome = "outcome_unknown"` (e.g. `"Unconfirmed — check server"`), reserving `"Not saved"` for cases where the target entry is confirmed absent after refresh.
- **Acceptance:** Interrupted Overwrite, Rename, and Skip uploads never falsely claim `"Saved on server"` / `"Saved as ..."`; lost-response-after-commit displays an explicit unconfirmed prompt rather than silently misreporting.

#### `#56` — Unload Warning During Active or Queued Uploads
- **Files:** `src/tfb/static/js/uploads-queue.js`, `src/tfb/static/js/events-boot.js`
- **Contract:**
  - Expose `hasActiveUploads()` covering in-flight XHR transfers, pending queued items, and the transition window between sequential files in an active upload session.
  - Update `window.addEventListener("beforeunload", ...)` to guard when `isPreviewDirty() || hasActiveUploads()`.
  - Immediately clear the guard once all uploads complete, fail, or are explicitly canceled. Internal SPA directory navigation (`pushState`) must not trigger browser unload prompts.

#### `#58` — Prominent, Actionable Truncated Recursive Search Banner
- **Files:** `src/tfb/fs.py`, `src/tfb/http_api_read.py`, `src/tfb/static/index.html`, `src/tfb/static/css/layout-header.css`, `src/tfb/static/js/state-selection.js`
- **Contract:**
  - Backend `search_entries()` returns truncation reason (`"limit"` | `"timeout"` | `None`) while preserving existing resource bounds (`limit=200`, `max_seconds=2.0`).
  - `GET /_tfb/api/search` preserves `truncated: bool` and adds `truncation_reason: "limit" | "timeout" | null` and `result_limit: int`.
  - Frontend displays a persistent partial-results banner above the table/card list (visible while scrolling in both List and Card views, Light/Dark, `360px` mobile):
    - `limit`: `"Showing first 200 matches. Additional results may exist. Refine your search."`
    - `timeout`: `"Search time limit reached. Some directories were not scanned."` with a `Retry` button.
  - Footer avoids presenting partial counts as total matches (e.g. `Showing X–Y of 200+ matches (partial)`), and the banner clears when a complete search finishes or search exits.

---

### Wave 2 — Header Cleanup, Icon Correctness, Preferences, Multi-Algo Checksums & Get Info (`#43`, `#44`, `#45`)

#### Header Layout Refactor & Icon Correctness Audit ([architecture/icons.md](architecture/icons.md))
- **Files:** `src/tfb/static/index.html`, `src/tfb/static/css/tokens-base.css`, `src/tfb/static/css/layout-header.css`, `src/tfb/static/css/view-table.css`, `src/tfb/static/css/diff-modal.css`, `src/tfb/static/js/state-selection.js`
- **Contract:**
  - `.title-row` -> `.header-actions` contains only `#theme-btn` and `#sync-status`.
  - `.header-row` contains `#address-bar`, `#refresh-btn`, `#view-toggle`, `#download-dir-btn`, `#prefs-btn`, and `#help-btn`.
  - Implement all icon audit fixes specified in [architecture/icons.md](architecture/icons.md): replace the sun-like `config` glyph with horizontal sliders, refine `pdf` for `16×16` clarity, add dedicated `font` type (`.ttf`/`.otf`/`.woff`/`.woff2`), add missing extensions (`.cts`, `.ipynb`, `.pages`, `.numbers`, `.epub`, `.jxl`, `.dng`, `.arw`, `.m2ts`), use a closed toothed gear for `#prefs-btn`, and remove dead `--folder-icon-tab` / `--file-icon-fold` CSS tokens.
  - Preserve `0px` horizontal overflow across `360px`–`3440px+`, Light/Dark parity, and `#select-all` / `#card-select-all` exact alignment (`#48`: `dx = 0.00px`, `dy = 0.00px`).

#### `#43` — Configurable Date & Time Formats + Preferences Dialog
- **Files:** `src/tfb/static/index.html`, `src/tfb/static/css/modals-base.css`, `src/tfb/static/js/core.js`, `src/tfb/static/js/table-render.js`, `src/tfb/static/js/card-render.js`, `src/tfb/static/js/diff-render.js`, `src/tfb/static/js/events-boot.js`
- **Contract:**
  - Keep backend `mtime` (epoch seconds) and `mtime_str` intact for API compatibility; format displayed timestamps client-side from `mtime`.
  - Preferences (`localStorage: tfb_prefs_v1`):
    - `dateFormat`: `"iso"` (`YYYY-MM-DD`, default), `"dmy"` (`DD/MM/YYYY`), `"mdy"` (`MM/DD/YYYY`), `"locale"` (browser locale).
    - `timeFormat`: `"24h"` (default) | `"12h"`.
    - `showSeconds`: `false` (default) | `true`.
    - `defaultChecksumAlgo`: `"sha256"` (default) or any algorithm in `CHECKSUM_ALGOS` (`md5`, `sha1`, `sha256`, `sha384`, `sha512`, `blake2b`, `blake2s`). Pre-selected in `#preview-sha-algo-dropdown` and checked in `#row-menu` Checksum submenu.
  - Render via themed `<dialog id="prefs-dialog">` registered in `MODAL_DIALOGS`, `openModalStack`, `syncToastHost()`, `hasOpenModal()`, neutral `tabindex="-1"` focus, and `bindDialogBackdropClick()`, using `.tfb-dropdown` controls (zero native `<select>`).
  - Re-render Table, Card, Diff, and Get Info immediately on change without altering numeric `mtime` sorting.

#### `#44` — Multi-Algorithm File Checksums
- **Files:** `src/tfb/integrity.py`, `src/tfb/http_api_read.py`, `src/tfb/static/index.html`, `src/tfb/static/js/preview-image.js`, `src/tfb/static/js/preview-modal.js`, `src/tfb/static/js/menus.js`
- **Contract:**
  - `GET /_tfb/api/checksum?path=...&algo=sha256` accepts optional `algo` (case-insensitive, default `"sha256"`).
  - Supported allowlist: `md5`, `sha1`, `sha256`, `sha384`, `sha512`, `blake2b`, `blake2s`. Validate against `hashlib.algorithms_available`; return HTTP `400` for unsupported names or `501` if a listed algorithm is unavailable on the host Python build.
  - Preserve 2-pass open-file stability verification and `expected_rev` conflict detection; never weaken internal SHA-256 `rev` / integrity checks (`rev` continues to be returned for `sha256`; non-SHA-256 responses preserve `algorithm`, `digest`, `size`, `path`, and base revision metadata).
  - Frontend caches results in `state.checksumCache` bridged across 6-colon metadata `rev`, 7-colon content `rev`, and 8-colon coarse `rev` (still invalidated on save/refresh and guarding stale content hashes). Exposes one shared Checksum toggle icon button (`#preview-sha-btn`, `aria-pressed`) in the Preview/Get Info modal header that lazily opens the floating `#preview-sha-bar` (single `.tfb-dropdown` `#preview-sha-algo-dropdown` initialized to `defaultChecksumAlgo`; opening or changing algorithms performs `0` HTTP requests when uncached and shows `Click Copy to compute <ALGO>` until `#preview-sha-copy-btn` is clicked to compute, display, and copy), plus a `Checksum` submenu in `#row-menu` (single-highlight hover state with delayed flyout close, default algorithm checked, desktop `#row-submenu` flyout / `<= 480px` inline accordion) for direct compute-and-copy without opening the modal.
  - Clearly displays the algorithm name alongside the digest and supports explicit one-click copy.

#### `#45` — Get Info Tab for Files & Folders
- **Files:** `src/tfb/fs.py`, `src/tfb/http_api_read.py`, `src/tfb/http_handler.py`, `src/tfb/static/index.html`, `src/tfb/static/css/modals-base.css`, `src/tfb/static/css/diff-modal.css`, `src/tfb/static/js/menus.js`, `src/tfb/static/js/preview-modal.js`
- **Contract:**
  - `GET /_tfb/api/entry-info?path=...` (read-only, `_check_auth()`, symlink-safe `resolve_entry_path()`, ad-blocker-safe path replacing `/stat`):
    - Returns `name`, `path` (relative to root), `kind`, `extension`, `mime`, `size`, `mtime`, `ctime`, `atime`, optional `birthtime`, `mode_octal`, `mode_str`, optional `owner`/`group` (best-effort, `null` if unavailable), `symlink_target` (**only** if resolved target stays within shared root; never expose host paths outside root), and optional `image_dimensions` (`{ width, height }` for regular image files only; symlinks to FIFOs/special files return `size: null`, `mime: ""`, `preview: null`, `image_dimensions: null`).
  - `GET /_tfb/api/directory-summary?path=...` (read-only, `_check_auth()`, `resolve_browse_path()`, ad-blocker-safe path replacing `/dir-stats`):
    - On-demand recursive folder calculation with cooperative bounds (`max_seconds=5.0`, `max_entries=50000`, `visited_dirs` inode cycle guard, skips active staging paths); returns `total_bytes`, `file_count`, `dir_count`, `symlink_count`, `partial: bool`, `reason`.
  - Context menu adds `"Get Info"` for both files and folders, opening a dedicated read-only **Get Info** tab inside the preview modal shell (icon-only `#info-refresh-btn` with spin feedback, icon-only per-field `.info-copy-btn` with `CHECK_ICON_SVG` flash + `.in-modal` toast, `#43` date/time formatting with second-level precision + timezone, cancellable on-demand folder stats for folders, shared header `#preview-sha-btn` / lazy floating `#preview-sha-bar` for regular files with zero bottom pop-in, unified neutral `#download-dir-dropdown` / `#preview-download-dropdown` archive format split-buttons defaulting to `ZIP` with `TAR.GZ` and `TAR`, shared `#preview-delete-btn` when writable and non-editing, stable `.has-exif-open` width and `140ms` inner-panel tab transition with `#preview-notice` and zoom/pan preserved across tab switches, actionable network/content-blocker error messages, `--read-only`, Light/Dark, `360px` mobile, and `prefers-reduced-motion`). Unified `16×16` icon-only action buttons carry fast delegated hover/focus-visible tooltips via `#name-tooltip.is-action-tip` (`.in-modal` inside dialogs) and descriptive `aria-label`s.

---

### Wave 3 — Optional Local Editor Draft Recovery (`#57`)

- **Files:** `src/tfb/static/js/core.js`, `src/tfb/static/js/preview-modal.js`, `src/tfb/static/js/diff-modal.js`, `src/tfb/static/js/events-boot.js`, `src/tfb/static/css/modals-base.css`
- **Contract:**
  - Controlled by `draftRecovery` preference (default `false` / opt-in) in `#prefs-dialog`, accompanied by a `"Clear all local drafts"` button and current storage summary.
  - When enabled, debounced saves (`~800ms`) persist drafts under `localStorage: tfb_drafts_v1` keyed by `(origin, root_name, path)` storing `{ content, base_rev, saved_at, size }`.
  - Enforce hard bounds: per-draft cap (`256 KiB`), total draft store cap (`2 MiB`, LRU eviction), and expiration (`7 days`), handling `QuotaExceededError` gracefully without disrupting editing.
  - On reopening a file with a valid stored draft:
    - Compare stored `base_rev` against the file's current server `rev` and flag external changes clearly.
    - Display a non-destructive recovery bar offering **Restore** (loads draft into editor as dirty — never auto-saves to server), **Compare** (shows diff between current server text and recovered draft), and **Discard** (deletes draft).
  - Clear the corresponding draft automatically after a confirmed save or explicit discard; preserve all existing unsaved-change and conflict protections (`editorPhase` FSM).

---

### Gov-1 & Wave 4b — Dual Distribution & Automated GitHub Releases (`#52`, `#54`)

- **Governance-Protected Commit (`Gov-1` on `dev`, zero `src/tfb/` edits):**
  - **`scripts/build.py` (`#52`):** Add deterministic LZMA + Base85 self-extracting generator (`--lzma [PATH]` / `--all`) emitting `file_browser.lzma.py` using stdlib `lzma` + `base64.b85decode` + in-memory `exec(..., {"__name__": "__main__", "__file__": ...})`, zero temporary files, compatible with both direct execution and `curl | python3 -`, and clear diagnostic error if Python lacks `_lzma`.
  - **`.github/workflows/release.yml` (`#54`):** Triggered on `v*` tag push (and `workflow_dispatch` dry-run):
    - Verifies tag matches `VERSION` and `python3 -BP scripts/build.py --check`.
    - Builds `file_browser.py` and `file_browser.lzma.py`, creates byte-identical versioned copies (`file_browser-vX.Y.Z.py`, `file_browser-vX.Y.Z.lzma.py`), generates `SHA256SUMS`, and publishes all 5 assets to the GitHub Release.
  - Update `scripts/verify.py`, `scripts/AGENTS.md`, and [architecture/build-and-budget.md](architecture/build-and-budget.md) in the same isolated Governance commit.
- **Independent QA (`Wave 4b` on `test`):**
  - Add parity tests verifying `file_browser.lzma.py` reproducibility, CLI parity, `stdin` (`python3 -`) execution parity, and missing-`_lzma` error handling.

---

## 6. Explicitly Out of Scope — What Does NOT Change

- **Zero changes to existing write/mutation integrity semantics** in [architecture/file-semantics.md](architecture/file-semantics.md) (atomic staging, Force Escape Hatches, `EXDEV` move, secondary-data handling).
- **Zero changes to deferred epics:** `#41` (resumable uploads), `#46` (server-side compress/extract), `#47` (archive preview), `#50`/`#53` (GitHub Pages website & demo), and `v3.0` windowed mode.
- **Zero `tests/` edits on `dev`**; zero runtime `src/tfb/` edits mixed into `Gov-1`; `VERSION` stays `2.3.5` until `Release-A`.

---

## 7. Verification & Release Gate

- Every Dev wave runs `node --check` on modified JS, `python3 -BP scripts/build.py`, `python3 -BP scripts/build.py --check --stats` (within [architecture/budgets.json](architecture/budgets.json)), and `python3 -BP scripts/verify.py --full --mode dev-provenance --base origin/main` (`0 skipped`).
- Every Test wave (`Wave 1b`, `Wave 2b`, `Wave 3b`, `Wave 4b`) runs Two-Pass adversarial QA in a fresh Independent Test Conversation on `test` covering all 5 layers (Unit/Boundary, HTTP/API & Security, Bundle Parity/CLI, Playwright E2E across `360px`–`3440px+` + DPR 1/2 + Light/Dark + `--read-only`, Adversarial/Regression) → `--no-ff` PR `test -> dev`.
- `Release-A/B/C` synchronizes `VERSION` (`2.4.0`), `src/tfb/config.py`, `src/tfb/http_handler.py`, rebuilt `file_browser.py`, all 8 `1280×800` screenshots under `docs/screenshots/`, `CHANGELOG.md`, `README.md`, `docs/design.md`, and living architecture docs, followed by final Test sign-off, `--no-ff` PR `dev -> main`, `v2.4.0` tag (triggering `#54` Release assets), and fast-forward sync of `dev` then `test`.
