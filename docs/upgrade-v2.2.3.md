# Tiny File Browser v2.2.3 — Upgrade Plan & Modularization Spec

> **Baseline:** `v2.2.2` (archived plan: [archive/upgrade-v2.2.2.md](archive/upgrade-v2.2.2.md))  
> **Target:** `v2.2.3` (Functional Code Modularization — zero user-facing behavior changes)  
> **Workflow:** First functional release executed end-to-end under the `v2.2.2` 4-role governance and Two-Pass (`dev` + `test`) protocol (using **Plan A** pre-rename test decoupling).  
> **Budgets & Waivers:** [architecture/budgets.json](architecture/budgets.json) · [waivers.json](waivers.json)

---

## 1. Executive Summary & Hard Invariants

`v2.2.3` decomposes the remaining backend, frontend, CSS, and Playwright E2E monoliths deferred from `v2.2.2` into focused, maintainable modules while preserving **100% behavioral, API, UI, and security parity**.

### Non-Negotiable Invariants

1. **Pure structural modularization (zero feature drift):**
   - Zero intentional changes to HTTP/WS API contracts, UI appearance, keyboard shortcuts, Light/Dark palettes, `360px` mobile layout, `prefers-reduced-motion`, or `--read-only` behavior.
   - Zero bug-fix piggybacking or speculative features mixed into refactor commits.
2. **Zero runtime dependencies & single-file parity:**
   - Both bundled `file_browser.py` and dev execution (`PYTHONPATH=src python3 -m tfb`) stay 100% Python standard library at runtime.
   - Build-time tooling remains strictly pinned to `esbuild@0.28.2` (`devDependencies` only). Fresh environments must run `npm ci` to install `node_modules/.bin/esbuild` before Phase 2/3 builds.
   - `file_browser.py` is never edited directly; rebuild deterministically via `python3 -BP scripts/build.py` and verify with `python3 -BP scripts/build.py --check --stats`.
3. **Zero `budgets.json` ceiling increases (0 budget waivers):**
   - Current `v2.2.2` baseline: `file_browser.py` `258,196 B` disk (ceiling `276,480 B`), `96,072 B` gzip wire (ceiling `98,304 B`), cold `ShellAsset.gzip` `53,018 B` (ceiling `53,248 B` / `52 KiB` — only **`230 B` headroom**).
   - Modularization must **not** add glue overhead that breaches any ceiling in [architecture/budgets.json](architecture/budgets.json). Target: reclaim `>= 1,024 B` (`>= 1 KB`) of cold-shell gzip headroom by deduplicating helper patterns during extraction where cleanly safe.
4. **Scoped-doc byte budget (`<= 6,000 B`):**
   - `src/tfb/static/AGENTS.md` is currently `4,156 B` (13 asset entries). Splitting CSS/JS grows the catalog to ~26–28 files, all required by `scripts/check_guardrails.py`. Keep `src/tfb/static/AGENTS.md` compact (`<= 5,400 B`, leaving comfortable headroom under `agent_context.max_scoped_agents_bytes: 6000`).
5. **4-role strict path separation:**
   - Governance-Protected Paths (`scripts/**`, `**/AGENTS.md`, `docs/waivers.json`, `docs/architecture/budgets.json`, `.agents/**`, `.github/**`, `package*.json`, `.gitignore`) are modified **only** in isolated Governance commits on `dev`, never mixed with runtime `src/tfb/**` edits.
   - Test-Code Paths (`tests/**`, `test_file_browser.py`) are modified **only** in a fresh Independent Test Conversation on permanent branch `test`, merged into `dev` via Merge Commit (`--no-ff`) PR.
   - Push `origin/dev` **before** pushing `test`.
6. **Zero skipped tests & real-browser verification:**
   - `python3 -BP scripts/verify.py --full` must pass with `0 skipped`, `0 failures`, `0 errors`, `min_e2e_tests: 23`, and `min_agent_framework_tests: 12` (current baseline: `113` total tests, `24` E2E, `22` framework self-tests).

---

## 2. Workstreams

### Workstream 1 — Flat Backend Modularization (`src/tfb/http_handler.py`)

**Current state:** `src/tfb/http_handler.py` (`1,603` lines) contains `2` module-level helpers (`_client_accepts_gzip`, `_etag_matches`) and `FileBrowserHandler` (`50` methods) handling transport, auth/CSRF/writable guards, routing, read/write JSON APIs, Range/`sendfile`, streaming archives, raw/multipart uploads, and WebSocket upgrade.

**Decision — Flat sibling `http_*.py` mixin modules (not a `handlers/` subpackage):**
Flat sibling files directly match `scripts/build.py`'s flat single-file bundling namespace and avoid multi-level relative-import stripping or directory-traversal changes in `scripts/check_guardrails.py` and `scripts/check_test_integrity.py`.

**Target decomposition:**

| Module (planned) | Responsibility | Key Methods / Helpers |
| :--- | :--- | :--- |
| `src/tfb/http_base.py` | Transport helpers, request/response writers, auth/CSRF/writable guards | `_client_accepts_gzip`, `_etag_matches`, `_HttpBaseMixin` (`cfg`, `root`, `log_message`, `_touch`, `_begin_transfer`, `_end_transfer`, `_extract_cookie_token`, `_check_auth`, `_check_csrf`, `_check_writable`, `read_urlencoded_form`, `read_json_body`, `send_json`, `send_shell_response`, `send_html`, `send_error_page`) |
| `src/tfb/http_api_read.py` | Read-only JSON API endpoints | `_HttpReadApiMixin` (`_build_info_payload`, `api_info`, `api_list`, `api_search`, `api_checksum`, `api_text`, `api_exif`, `api_thumb`, `api_diff`) |
| `src/tfb/http_api_write.py` | Mutating JSON API endpoints | `_HttpWriteApiMixin` (`api_save_text`, `api_mkdir`, `api_rename`, `_perform_rename`, `api_move`, `api_copy`, `api_delete`, `_perform_delete`) |
| `src/tfb/http_transfer.py` | File serving, Range/`sendfile`, and streaming archives | `_HttpTransferMixin` (`_serve_file_path`, `send_file_response`, `_stream_open_file`, `handle_archive_get`, `api_archive_post`, `_send_archive`) |
| `src/tfb/http_upload.py` | Atomic raw single-file and multipart uploads | `_HttpUploadMixin` (`_parse_content_length`, `_commit_atomic_upload`, `upload_files`, `_upload_raw_single_file`) |
| `src/tfb/http_handler.py` | Routing, WebSocket upgrade, final handler composition | `FileBrowserHandler(_HttpReadApiMixin, _HttpWriteApiMixin, _HttpTransferMixin, _HttpUploadMixin, _HttpBaseMixin, http.server.BaseHTTPRequestHandler)` (`do_HEAD`, `do_GET`, `do_POST`, `_route_get`, `_route_post`, `broadcast_change`, `handle_websocket`) |

**Backend invariants:**
- **Hard AST-check invariant:** `class FileBrowserHandler` and its `_route_get` and `_route_post` methods **MUST remain directly in `src/tfb/http_handler.py`** (never moved into a mixin), because `tests/test_ws_security_cli.py:408-423` AST-parses `src/tfb/http_handler.py` directly to verify `/_tfb/*` route security-matrix completeness.
- Prefix any new module-private helpers/constants uniquely (`_HTTP_*`).
- Keep stdlib import aliases consistent across all `MODULE_ORDER` files (`import datetime as _dt`, `import stat as _stat`, etc.).
- Preserve zero duplicate top-level `def`, `class`, or constant names across the concatenated bundle.
- Preserve security guard ordering identically — including the intentional read-only-safe exception where `POST /_tfb/api/archive` runs `_check_auth()` and `_check_csrf()` **before** `_check_writable()`.
- Keep `watcher.py` accessed safely via `getattr(self.server, "fs_watcher", None)`.
- Update `scripts/build.py`'s `MODULE_ORDER` in Phase 1 (Governance Mode) to declare `http_base.py`, `http_api_read.py`, `http_api_write.py`, `http_transfer.py`, `http_upload.py`, `http_handler.py` right after `watcher.py` (so `embedded_assets`, emitted right after `ws.py`, precedes all HTTP modules). Commit Phase 1 and Phase 2 separately and push both together to `origin/dev` so per-commit `governance-audit` passes cleanly while CI `verify-full` builds at `HEAD`.

---

### Workstream 2 — Shared Static Asset Manifest (`src/tfb/static/manifest.json`)

**Current state:** Both `src/tfb/assets.py` (dev mode) and `scripts/build.py` (bundler) independently glob and lexicographically sort `src/tfb/static/css/*.css` and `src/tfb/static/js/*.js`, relying on fragile numeric prefixes (`01-`..`09-`).

**Target design:**
- Create `src/tfb/static/manifest.json` declaring exact ordered arrays:
  ```json
  {
    "schema_version": 1,
    "css": ["css/..."],
    "js": ["js/..."]
  }
  ```
- **Staged rollout (Plan A compatible):**
  - **Phase 1 (Governance Mode):** Update `scripts/build.py` to read `manifest.json` when present (validating every listed path exists, stays within `src/tfb/static/`, and has no duplicates, falling back to sorted glob only until `manifest.json` lands in Phase 2). Update `scripts/check_test_integrity.py:is_runtime_source_path()` to include `src/tfb/static/manifest.json` so `governance-audit` classifies it cleanly as a runtime source path.
  - **Phase 2 (Dev):** Introduce `src/tfb/static/manifest.json` **initially listing the existing `01-..09-` CSS/JS filenames**, and update `src/tfb/assets.py` to read `manifest.json` for `_iter_static_paths()`, `_load_static_assets()`, and `_static_signature()` (invalidating the dev cache when `manifest.json` itself changes). This lets both `assets.py` and `build.py` adopt the manifest immediately while keeping existing `tests/` 100% green before Plan A decoupling.
  - **Phase 3 (Dev):** Rewrite `manifest.json` to the new semantic CSS/JS filenames after Phase 2b removes hardcoded filenames from `tests/`.
- Keep identical `(function () {\n"use strict";\n...\n}());\n` single-IIFE framing across `assets.py` and `build.py`.

---

### Workstream 3 — Frontend JS Modularization & Zero Forward References

**Current state:** `9` JS files concatenated into one `"use strict"` IIFE closure, including 4 oversized modules:
- `src/tfb/static/js/03-table.js` (`1,499 L`)
- `src/tfb/static/js/06-preview.js` (`1,321 L`)
- `src/tfb/static/js/08-diff.js` (`789 L`) — **added to scope beyond original `v2.2.2` backlog**
- `src/tfb/static/js/09-boot.js` (`728 L`)

There are currently **`18` cross-file forward references** (earlier files calling functions defined in later files):

| Source File | Forward-Referenced Function | Current Defining File |
| :--- | :--- | :--- |
| `01-core.js` | `hideNameTooltip()` | `02-tooltip.js` |
| `03-table.js` | `beginInternalDrag()` | `09-boot.js` |
| `03-table.js` | `closeAllDropdowns()` | `04-menus.js` |
| `03-table.js` | `invalidatePreviewCaches()` | `06-preview.js` |
| `03-table.js` | `openBulkContextMenu()` | `04-menus.js` |
| `03-table.js` | `openPreview()` | `06-preview.js` |
| `03-table.js` | `openRowMenu()` | `04-menus.js` |
| `03-table.js` | `sendWatch()` | `09-boot.js` |
| `04-menus.js` | `copyCurlCommand()` | `07-uploads.js` |
| `04-menus.js` | `createFolder()` | `07-uploads.js` |
| `04-menus.js` | `deleteEntries()` | `07-uploads.js` |
| `04-menus.js` | `downloadBulkZip()` | `07-uploads.js` |
| `04-menus.js` | `moveOrCopyEntries()` | `05-picker.js` |
| `04-menus.js` | `openDiff()` | `08-diff.js` |
| `04-menus.js` | `openPreview()` | `06-preview.js` |
| `04-menus.js` | `pickFileForDiff()` | `05-picker.js` |
| `04-menus.js` | `renameEntry()` | `07-uploads.js` |
| `04-menus.js` | `showChecksum()` | `06-preview.js` |

**Plan A prerequisite (`Phase 2b` — `test -> dev` PR before renaming JS/CSS):**
Three existing tests hardcode legacy static filenames and would fail with `FileNotFoundError` if Phase 3 renamed them directly on `dev`:
- `tests/test_agent_framework.py:143` (`src/tfb/static/js/01-core.js`)
- `tests/test_frontend_build_and_http.py:148` (`js/09-boot.js`)
- `tests/test_frontend_build_and_http.py:160` (`css/03-modals-preview.css`)

In **Phase 2b**, an Independent Test Conversation on `test` decouples all three to read paths dynamically from `src/tfb/static/manifest.json` (e.g., first/last CSS or JS entry) and merges `test -> dev` via Merge Commit (`--no-ff`) PR so every commit in Phase 3 passes `verify.py --full` cleanly.

**Target decomposition (cohesive ~200–450 line semantic modules, ordered via `src/tfb/static/manifest.json`):**

| Area | Planned Semantic Modules | Target Size |
| :--- | :--- | :--- |
| Core & Tooltip | `js/core.js`, `js/tooltip.js` | `~440 L`, `~115 L` |
| Navigation & WS Transport | `js/ws.js` (extracted from `09-boot.js` — `setSyncLive`, `sendWatch`, `connectWebSocket`) | `~100 L` |
| Uploads & Mutations | `js/uploads-core.js`, `js/uploads-queue.js` (split from `07-uploads.js`) | `~260 L`, `~260 L` |
| Picker | `js/picker.js` (from `05-picker.js`, split only if > 500 L) | `~450–597 L` |
| Preview Suite | `js/preview-image.js`, `js/preview-hex.js`, `js/preview-modal.js` (split from `06-preview.js`) | `~420 L`, `~420 L`, `~460 L` |
| Diff Suite | `js/diff-render.js`, `js/diff-modal.js` (split from `08-diff.js`) | `~400 L`, `~390 L` |
| Drag & Drop Coordinator | `js/dnd.js` (extracted from `09-boot.js`) | `~270 L` |
| Menus & Dropdowns | `js/menus.js` (from `04-menus.js`) | `~370 L` |
| Directory View & Selection | `js/state-selection.js`, `js/breadcrumbs.js`, `js/table-render.js`, `js/card-render.js`, `js/marquee-scroll.js` (split from `03-table.js`) | `~220–360 L` each |
| Boot & Global Events | `js/theme.js`, `js/events-boot.js` (split from `09-boot.js`) | `~40 L`, `~320 L` |

**Forward-reference elimination strategy (target: `0` across all JS modules):**
1. **Topological ordering via `manifest.json`:** Move pure leaf/action modules earlier than their callers (`tooltip`, `ws`, `dnd`, `uploads-*`, `picker`, `preview-*`, `diff-*`, `menus`, then `table-*`/`card-*`, and `events-boot` last).
2. **Late-bound hook object (`hooks`) in `js/core.js` for genuine mutual cycles:** Only `hideNameTooltip()` (called during modal close inside `core.js`) and `invalidatePreviewCaches()` (called on directory reload) represent mutual dependencies with lower layers. Register those callbacks into a tiny shared registry initialized when the owning module loads, keeping `file_browser.py` size impact near zero.
3. Preserve all single-IIFE runtime semantics, zero native dialogs, zero `<select>`, zero external URLs, and 2-RTT cold boot.
4. Validate every JS file individually with `node --check` and the assembled bundle via `esbuild` + `node --check`.

---

### Workstream 4 — Frontend CSS Modularization

**Current state:** `3` CSS files (`2,627` total lines), with two oversized monoliths:
- `src/tfb/static/css/02-layout-table.css` (`1,221 L`)
- `src/tfb/static/css/03-modals-preview.css` (`1,112 L`)

**Target decomposition (ordered strictly in `src/tfb/static/manifest.json` to preserve exact CSS cascade):**

- `css/tokens-base.css` (from `01-tokens-base.css`, `~295 L`)
- Split `02-layout-table.css` into:
  - `css/layout-header.css` — header, address bar, breadcrumbs, toolbar
  - `css/view-table.css` — List table, sticky selection column, scroll cues, resizable columns
  - `css/view-card.css` — Card Mode grid, section headers, joined `.sort-control-group`
  - `css/dnd-marquee-dock.css` — Marquee box, Drag & Drop overlay/pill, bulk bar, footer, floating upload/toast dock, responsive breakpoints
- Split `03-modals-preview.css` into:
  - `css/modals-base.css` — shared `<dialog>` chrome, `#picker-dialog`, `#confirm-dialog`, tooltips/toasts (`.in-modal`)
  - `css/preview-image-exif.css` — preview modal shell, fullscreen, `#preview-sha-bar`, Image Viewer Pro, Gallery, EXIF drawer
  - `css/preview-hex.css` — binary summary card and opt-in Hex viewer
  - `css/diff-modal.css` — `#diff-dialog`, Split/Unified panes, minimap, binary/image `.diff-meta-table`

**CSS invariants:**
- Exact selector cascade order preserved (zero unintended specificity shifts).
- Light/Dark theme parity, `360px` mobile zero horizontal overflow, and `prefers-reduced-motion: reduce` preserved.
- Single `esbuild --loader=css --minify` pass compiles identically; zero extra runtime bytes in `file_browser.py`.

---

### Workstream 5 — Playwright E2E Suite Modularization (`test` Branch)

**Current state:** `tests/test_e2e_browser.py` (`3,126 L`, `24` test methods in `BrowserE2EAndIntegrationTests`).

**Target decomposition (authored strictly in a fresh Independent Test Conversation on `test`):**

- `tests/e2e_harness.py` — shared `_SubprocessServer`, `E2EBaseCase` (holding the single `@unittest.skipUnless(sync_playwright is not None, "playwright is not installed")` decorator), Playwright lifecycle, `_open_page()` (keyword-only `allow_console_errors`), `pageerror`/`console`/`dialog` listeners, zero-outbound-network guard, temp-dir & viewport helpers.
- Split `24` E2E tests into domain-focused `tests/test_e2e_*.py` modules inheriting from `E2EBaseCase` (matching `scripts/verify.py:114` discovery pattern `test_e2e_*.py` and `budgets.json` `min_e2e_tests: 23`):
  1. `tests/test_e2e_core_layout.py` — boot/version/stdin parity, theme toggle, responsive toolbar, scroll cues/footer, breadcrumbs/path jump, layout shift/dark/reduced-motion
  2. `tests/test_e2e_crud_upload.py` — CRUD/shortcuts, WS live sync, readonly/token auth, upload dock/FIFO/empty dirs, confirm modal/clipboard fallback
  3. `tests/test_e2e_views_dnd.py` — selection/Shift clamp/Escape/sizing, cold start 2-RTT/smart ZIP/context menus, picker dialog & zero-jump, drag & drop move/copy/self-nest/readonly, Card Mode/marquee/touch/mobile
  4. `tests/test_e2e_preview_diff.py` — long-filename preview, modal toast/SHA bar/tooltip/fullscreen/EXIF, external FS live sync, smooth zoom/Gallery/Hex, online Diff all modes, Edit Mode cancel/`Ctrl+S`/dirty guards, harness self-check
- Keep test-method names intact where possible (only module/class IDs change) and preserve **100% of existing assertions** (`>= 24` E2E tests, `>= 113` total tests, `0 skipped`).

**Mandatory Phase 1 Governance prerequisites (before Test starts Workstream 5):**
1. **Single skip allowlist relocation:** Add `("tests/e2e_harness.py", "E2EBaseCase", "playwright is not installed")` to `LEGACY_SKIP_ALLOWLIST` in `scripts/check_test_integrity.py` (do **not** duplicate the skip decorator across each `tests/test_e2e_*.py` file, preventing `_compare_test_regression()` from flagging newly added skips).
2. **Playwright listener guard update:** Update `_check_static_test_file()` (`scripts/check_test_integrity.py:438-447`) so the `pageerror`/`console`/`dialog` listener guard checks `E2EBaseCase._open_page` in addition to `BrowserE2EAndIntegrationTests._open_page`.
3. **Relocate (never expand) console-error baseline:** Update `ALLOW_CONSOLE_ERRORS_BASELINE` in `scripts/check_test_integrity.py` to match the split `tests/test_e2e_*.py` class/method IDs for the exact 5 pre-existing error-path exemptions.
4. **Register `test-rename` waiver:** Record Human-approved `WAIVER-v2.2.3-01` (`category: "test-rename"`) in [waivers.json](waivers.json) covering the E2E module/class ID relocations from `tests/test_e2e_browser.py::BrowserE2EAndIntegrationTests.*` to the new `tests/test_e2e_*.py` suites, while keeping net test count `>=` baseline.

---

### Workstream 6 — Anti-Regression Guardrails & Scoped-Doc Hygiene (Governance Mode)

Split cleanly across **two isolated Governance commits** with zero bypass toggles:

1. **Phase 1 Governance commit (before Phase 2):**
   - `scripts/build.py`: update `MODULE_ORDER` for flat `http_*.py` modules and add `src/tfb/static/manifest.json` loader (fallback to sorted glob only until `manifest.json` lands in Phase 2).
   - `scripts/check_guardrails.py`: add **Static Manifest Schema & Orphan-File Coverage Check** (activates automatically whenever `src/tfb/static/manifest.json` exists — validates `schema_version == 1`, non-empty unique normalized `css`/`js` arrays, all paths exist, zero orphan `.css`/`.js` files, and both `build.py` and `assets.py` reference `manifest.json`).
   - `scripts/check_test_integrity.py`: add `src/tfb/static/manifest.json` to `is_runtime_source_path()`, add `E2EBaseCase` to `LEGACY_SKIP_ALLOWLIST` and listener guard, and relocate `ALLOW_CONSOLE_ERRORS_BASELINE` for the 5 pre-existing error-path exemptions.
   - `docs/waivers.json`: register Human-approved `WAIVER-v2.2.3-01` (`test-rename`).
   - `<dir>/AGENTS.md`: pre-declare new modules in `src/tfb/AGENTS.md` and `src/tfb/static/AGENTS.md` (keeping `src/tfb/static/AGENTS.md <= 5,400 B`, comfortably below `6,000 B`), and remove stale `Planned (Phase 4/5)` labels in `scripts/AGENTS.md` and `tests/AGENTS.md`.
2. **Phase 3b Governance commit (isolated commit after Phase 3 eliminates all 18 forward refs):**
   - `scripts/check_guardrails.py`: activate the unconditional **Zero Cross-File JS Forward-Reference Guardrail** across `manifest.json`-ordered JS modules (stripping comments/string literals safely, collecting top-level `function <name>(` declarations per file, failing if an earlier file invokes a function declared in a later file), and remove the temporary sorted-glob fallback in `scripts/build.py` so `manifest.json` is strictly required.
   - `src/tfb/static/AGENTS.md`: prune legacy `01-..09-` filenames once replaced by semantic modules, keeping byte count `<= 5,400 B`.
   - Phase 4 adds positive & negative self-tests for both guardrails in `tests/test_agent_framework.py`.

---

## 3. Clean Per-Commit Governance Discipline

Because `governance-audit` rejects any single non-merge commit that mixes Governance-Protected Paths and runtime `src/tfb/**` paths, **every Governance edit lands in its own isolated commit**:

- **Phase 0 commit (Dev):** Docs only (`docs/archive/upgrade-v2.2.2.md`, `docs/upgrade-v2.2.3.md`, `docs/design.md`, `docs/README.md`, `docs/architecture/{overview,dev-test-workflow}.md`, `README.md`).
- **Phase 1 commit (Governance Mode):** `scripts/build.py`, `scripts/check_guardrails.py`, `scripts/check_test_integrity.py`, `docs/waivers.json`, `src/tfb/AGENTS.md`, `src/tfb/static/AGENTS.md`, `tests/AGENTS.md`, `scripts/AGENTS.md`. Zero edits to `src/tfb/*.py`, `src/tfb/static/{index.html,css,js}`, `file_browser.py`, or `tests/`.
- **Phase 2 commit (Dev):** Backend split (`src/tfb/http_*.py` keeping `FileBrowserHandler` + `_route_get`/`_route_post` in `http_handler.py`), initial `src/tfb/static/manifest.json` (listing existing `01-..09-` files), `src/tfb/assets.py` manifest loader, rebuilt `file_browser.py`. Zero Governance or `tests/` edits.
  - *Push batching note:* Push Phase 1 and Phase 2 together to `origin/dev` so CI validates `governance-audit` per commit and `verify-full` at `HEAD` (where all declared `http_*.py` modules exist).
- **Phase 2b PR (`test -> dev`, Plan A decoupling, Independent Test Conversation):** Update the 3 hardcoded static paths (`tests/test_agent_framework.py:143`, `tests/test_frontend_build_and_http.py:148`, `tests/test_frontend_build_and_http.py:160`) to read dynamically from `src/tfb/static/manifest.json`. Merged via Merge Commit (`--no-ff`) PR.
- **Phase 3 commit (Dev):** Frontend JS/CSS semantic split + `src/tfb/static/manifest.json` update + eliminate all 18 forward refs + rebuilt `file_browser.py`. Zero Governance or `tests/` edits.
- **Phase 3b commit (Governance Mode):** Activate unconditional JS zero-forward-ref guardrail in `scripts/check_guardrails.py`, make `manifest.json` mandatory in `scripts/build.py`, prune legacy `01-..09-` entries from `src/tfb/static/AGENTS.md`. Zero runtime or `tests/` edits.
- **Phase 4 PR (`test -> dev`, Independent Test Conversation):** Test-Code Paths only (`tests/e2e_harness.py`, `tests/test_e2e_*.py`, removal of `tests/test_e2e_browser.py`, updates to `tests/test_agent_framework.py` & `tests/test_frontend_build_and_http.py` for manifest/guardrail coverage). Merged via Merge Commit (`--no-ff`) PR.
- **Phase 5 Release (`dev` -> `test` -> `main`):** Phase 6a version sync (`VERSION` = `2.2.3`, `src/tfb/config.py`, `src/tfb/http_handler.py` docstring, rebuilt `file_browser.py`, 4 regenerated screenshots via `scripts/generate_screenshots.py`, `CHANGELOG.md`, `README.md`, `docs/design.md`, `docs/architecture/*.md`, `docs/upgrade-v2.2.3.md`), Phase 6b sign-off on `test`, Phase 6c Human release gate PR `dev -> main` + annotated tag `v2.2.3`.

---

## 4. Phased Execution Runbook & Acceptance Criteria

### 4.1 Phased Runbook

| Phase | Owner & Branch | Scope | Verification Gate |
| :--- | :--- | :--- | :--- |
| **Phase 0: Plan & Archive** *(done — `39245e1`)* | Dev (`dev`) | Archive `docs/upgrade-v2.2.2.md` -> `docs/archive/upgrade-v2.2.2.md`; publish `docs/upgrade-v2.2.3.md` (with Plan A & audit findings); update living-doc links. | `check_guardrails.py --base origin/main`, `governance-audit --base origin/main`, user approval to commit. |
| **Phase 1: Governance Prep** *(done — `cf43ac1`)* | Governance Mode (`dev`, isolated commit) | Upgrade `scripts/build.py` (flat `http_*.py` `MODULE_ORDER` + `manifest.json` loader), `scripts/check_guardrails.py` (manifest schema/orphan coverage), `scripts/check_test_integrity.py` (`is_runtime_source_path`, `E2EBaseCase` skip/listener guards, relocated console-error baseline), `docs/waivers.json` (`WAIVER-v2.2.3-01`), and `<dir>/AGENTS.md` catalogs (keeping `static/AGENTS.md <= 5,400 B`, cleaning stale `Planned` tags). | `check_guardrails.py --base origin/main`, `governance-audit --base origin/main`, user approval to commit. |
| **Phase 2: Backend Split & Initial Manifest** *(done — `dae0172`)* | Dev (`dev`) | Run `npm ci` (if `esbuild` missing); split `src/tfb/http_handler.py` into flat `src/tfb/http_*.py` mixins (keeping `FileBrowserHandler` + `_route_get`/`_route_post` in `http_handler.py`); add `src/tfb/static/manifest.json` (listing current `01-..09-` files) and wire `src/tfb/assets.py`; rebuild `file_browser.py`. Push Phase 1 + Phase 2 together to `origin/dev`. | `build.py --check --stats`, `verify.py --full --mode dev-provenance --base origin/main` (`113/113`, `0 skipped`). |
| **Phase 2b: Test Path Decoupling (Plan A)** *(done — PR #14 / `5f113df`)* | **Independent Test Conversation** (`test`, lightweight PR) | Update the 3 hardcoded static paths (`test_agent_framework.py:143`, `test_frontend_build_and_http.py:148,160`) to read dynamically from `manifest.json`. Merge Commit PR `test -> dev`. | `verify.py --full --mode test-diff --base origin/dev` (`117/117`, `0 skipped`), CI green. |
| **Phase 3: Frontend JS/CSS Split & 0 Forward Refs** *(done — `c60da77`)* | Dev (`dev`) | Split `03-table.js`, `06-preview.js`, `08-diff.js`, `09-boot.js`, `02-layout-table.css`, `03-modals-preview.css`; update `src/tfb/static/manifest.json` to semantic paths; eliminate all 18 forward refs; rebuild `file_browser.py`. | `build.py --check --stats` (0 budget waivers), `node --check` on every JS module, `verify.py --full --mode dev-provenance --base origin/main` (`0 skipped`). |
| **Phase 3b: Lock Anti-Regression Guardrails** *(done — `596757a`)* | Governance Mode (`dev`, isolated commit) | Activate unconditional zero cross-file JS forward-ref guardrail in `scripts/check_guardrails.py`; remove glob fallback in `scripts/build.py` (making `manifest.json` mandatory); prune legacy `01-..09-` entries from `src/tfb/static/AGENTS.md` (`<= 5,400 B`). | `check_guardrails.py --base origin/main`, `governance-audit --base origin/main`, `verify.py --full --mode dev-provenance --base origin/main`. |
| **Phase 4: Independent Test & E2E Split** *(done — PR #15 / `c6b7463`)* | **Independent Test Conversation** (`test`, fresh session) | Two-Pass audit; split `tests/test_e2e_browser.py` into `tests/e2e_harness.py` (`E2EBaseCase` holding single Playwright skip) + `tests/test_e2e_*.py`; add tests for manifest dev/bundle parity, orphan detection, and JS forward-ref guardrail; Merge Commit PR `test -> dev`. | `verify.py --full --mode test-diff --base origin/dev` (`0 skipped`, `>= 24` E2E, `>= 113` total), SHA-Bound Test Evidence Report. |
| **Phase 5: Release Sync (`v2.2.3`)** *(Phase 6a prepared on `dev`; Commit A `17096b3`; Phase 6b/6c pending)* | Dev (`dev`) -> Test (`test`) -> Human (`main`) | Phase 6a sync (`VERSION`, `config.py`, `http_handler.py`, rebuild `file_browser.py`, 4 screenshots, `CHANGELOG.md`, `README.md`, `docs/design.md`, `docs/architecture/*.md`); Phase 6b sign-off on `test`; Phase 6c push `dev` before `test`, Merge Commit PR `dev -> main`, tag `v2.2.3`, fast-forward `dev` & `test`. | `verify.py --full --mode dev-provenance --base origin/main`, `verify.py --full --mode static` on `test`, CI green, Human approval at every git/PR/tag step. |

### 4.2 Acceptance Criteria

- [x] `docs/upgrade-v2.2.2.md` archived verbatim to `docs/archive/upgrade-v2.2.2.md` and `docs/upgrade-v2.2.3.md` published with zero broken links and zero CJK characters.
- [x] `src/tfb/http_handler.py` split cleanly into focused flat `src/tfb/http_*.py` modules with `FileBrowserHandler`, `_route_get`, and `_route_post` retained in `src/tfb/http_handler.py`, identical `/_tfb/*` behavior, flat namespace hygiene, and unchanged `POST /_tfb/api/archive` read-only-safe guard ordering (`src/tfb/http_handler.py:161-166`).
- [x] Single `src/tfb/static/manifest.json` drives both `scripts/build.py` (mandatory post-Phase 3b) and `src/tfb/assets.py`, classified under `is_runtime_source_path()`, with zero orphan CSS/JS assets and zero dev/bundle load-order drift.
- [x] Plan A decoupling PR (`Phase 2b`) removes all 3 hardcoded legacy CSS/JS filenames from `tests/` before Phase 3 renames static files.
- [x] `03-table.js`, `06-preview.js`, `08-diff.js`, and `09-boot.js` split into focused modules with **`0` cross-file JS forward references** (enforced unconditionally by `scripts/check_guardrails.py` post-Phase 3b).
- [x] `02-layout-table.css` and `03-modals-preview.css` split into component-scoped stylesheets preserving cascade order, Light/Dark parity, `360px` mobile zero overflow, and `prefers-reduced-motion`.
- [x] Zero `budgets.json` ceiling increases (`0` budget waivers); wire gzip improved `-37 B` (`96,035 B`) and cold shell gzip improved `-26 B` (`52,992 B`, `256 B` headroom) vs. `v2.2.2` without inflating any ceiling (note: the aspirational `>= 1,024 B` cold-shell reduction target was not reached purely through modularization/dedup without altering behavior); `src/tfb/static/AGENTS.md` is `3,669 B` (`<= 5,400 B`, well below `6,000 B` cap).
- [x] `tests/test_e2e_browser.py` split into `tests/e2e_harness.py` (`E2EBaseCase` with single Playwright skip guard and listener check) + domain-focused `tests/test_e2e_*.py` suites in a fresh Independent Test Conversation on `test`, covered by approved `WAIVER-v2.2.3-01` (`test-rename`), preserving `0 skipped`, `>= 24` E2E tests, and zero regressions (`118` total tests: `24` E2E, `25` framework self-tests).
- [x] All living docs (`docs/architecture/*.md`, `docs/README.md`, `docs/design.md`, `README.md`, `CHANGELOG.md`) and `**/AGENTS.md` catalogs match the final `v2.2.3` layout with zero stale paths or obsolete `Planned` labels.
- [ ] `v2.2.3` released via Merge Commit PR `dev -> main` with annotated tag `v2.2.3`, all 4 `1280×800` screenshots regenerated, and permanent `dev` and `test` branches synced to `main` *(screenshots regenerated in Phase 6a; Phase 6b sign-off and Phase 6c release PR/tag pending)*.
