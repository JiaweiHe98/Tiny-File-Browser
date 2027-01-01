# Tiny File Browser v2.3.4 — UI Bug Fixes (#39, #40, #48) & Unified File-Type Icons (#49)

> **Current Step:** `Release-A` (synced, ready for `Release-B`/`Release-C`) | **Progress:** `Prep-A ✓` · `Wave 1a ✓` · `Wave 1b ✓` · `Release-A ✓` · `Release-B ▶` · `Release-C ○`  
> **Baseline:** `v2.3.3` (`b635da9`; `dev` at `4a909ac`) | **Delivery:** Single-pass (`1 Dev` → `1 Test` → `Release`; no `Prep-B`)  
> **Canonical Contracts:** [architecture/frontend-ui.md](architecture/frontend-ui.md) · [architecture/file-semantics.md](architecture/file-semantics.md) · [architecture/dev-test-workflow.md](architecture/dev-test-workflow.md)

---

## 1. Goal

`v2.3.4` is a frontend-only stability and visual polish release that:
1. Resolves all three open UI/interaction bugs (`#39`, `#40`, `#48`).
2. Introduces a unified, zero-dependency inline SVG file-type icon system across List, Card, and Picker views (`#49`).

There are zero backend Python runtime, HTTP/WebSocket API, CLI, security-contract, or Governance-Protected changes in this release.

---

## 2. In Scope — What Changes

### Part A — Three Open UI/Interaction Bug Fixes (`#39`, `#40`, `#48`)

| Issue | Problem | Planned Fix | Files |
| :--- | :--- | :--- | :--- |
| **`#39`** | Clicking the preview backdrop does not close the active preview modal | Add shared `bindDialogBackdropClick(dialog, onBackdropClick)` in `src/tfb/static/js/core.js`. Wire `#preview-dialog` to close when clean, or shake + warn in-modal when dirty/saving/reloading (never blocking with a confirm modal on backdrop click). Wire read-only `#diff-dialog` (non-fullscreen) and `#help-dialog` for consistency. | `src/tfb/static/js/core.js`, `src/tfb/static/js/preview-modal.js`, `src/tfb/static/js/diff-modal.js`, `src/tfb/static/js/events-boot.js`, `src/tfb/static/css/modals-base.css`, `src/tfb/static/css/diff-modal.css` |
| **`#40`** | Diff toolbar buttons shift horizontally when toggling between `Context` and `Full` | Reserve stable centered `min-width` values on `#diff-context-btn` (`Context` ↔ `Full`, e.g., `72px`) and `#diff-wrap-btn` (`Wrap: On` ↔ `Wrap: Off`, e.g., `78px`), and apply `font-variant-numeric: tabular-nums` on `.diff-hunk-pos`. | `src/tfb/static/css/diff-modal.css` |
| **`#48`** | Select All checkbox shifts position when switching between List and Card views | Unify `thead th` height (`39px`, `padding-top: 0; padding-bottom: 0`) with `.card-header-bar` (`39px`), make `.check-cell` symmetric (`width: 38px; padding: 0; text-align: center`) across `th` and `td`, and neutralize native checkbox margins across both views. | `src/tfb/static/css/view-table.css`, `src/tfb/static/css/view-card.css` |

#### Detailed Contract — `#39` (Backdrop Click Dismissal & Unsaved-Edit Guard)
1. **Shared hit-test helper (`bindDialogBackdropClick(dialog, onBackdropClick)` in `src/tfb/static/js/core.js`):**
   - Requires **both** `pointerdown` (primary button `ev.button === 0` or touch) **and** `click` directly on `dialog` with pointer coordinates strictly outside `dialog.getBoundingClientRect()`, while `getTopOpenDialog() === dialog`.
   - Resets tracking state on `click`, `pointercancel`, and `close`.
   - Prevents accidental dismissal from Image Viewer drag-out (`#23`), text-selection drag-out, scrollbar dragging, `.in-modal` toast clicks, or clicks when a nested confirmation dialog sits above the modal.
2. **`#preview-dialog` behavior (`src/tfb/static/js/preview-modal.js`):**
   - Skip backdrop handling when `state.previewFullscreen` is `true`.
   - **Clean state** (`!isPreviewDirty() && !state.previewSaveInFlight && state.editorPhase !== "reloading"`): close immediately via `closePreview()` (including when Edit Mode is open with zero unsaved edits).
   - **Protected state** (`isPreviewDirty()`, `state.previewSaveInFlight`, or `state.editorPhase === "reloading"`): do **not** close and do **not** open a blocking confirmation dialog; instead:
     1. Trigger `shakePreviewDialog()` (remove/reflow/re-add `.is-shaking` on `#preview-dialog` running `@keyframes modalShake`, ~340 ms damped horizontal `translateX`, cleaned up on `animationend`, fallback timer, and `_resetPreviewChrome()`; under `@media (prefers-reduced-motion: reduce)`, disable motion animation and show a static `var(--warn)` border/ring highlight).
     2. Show a rate-limited/deduplicated `.in-modal` warning toast inside `#preview-dialog` (`"Unsaved changes — save or discard before closing"`, `"Save in progress — please wait"`, or `"Reload in progress — wait or click Close"`), briefly highlight `#preview-dirty-badge` when dirty, and preserve editor focus.
   - Explicit Close (`×`) button and `Escape` key remain routed through `requestExitPreview("close")` (3-way `Save & close` / `Discard` / `Keep editing` confirmation) unchanged.
3. **Read-only dialog consistency & destructive-modal safety:**
   - Wire `bindDialogBackdropClick()` on `#diff-dialog` (skipping when `diffState.fullscreen` is `true`, calling `el.diffDialog.close()` in `src/tfb/static/js/diff-modal.js`) and `#help-dialog` (`el.helpDialog.close()` in `src/tfb/static/js/events-boot.js`).
   - Keep `#confirm-dialog`, `#prompt-dialog`, and `#picker-dialog` immune to backdrop dismissal.

#### Detailed Contract — `#40` (Diff Toolbar Button Stability)
- `#diff-context-btn` (`Context` ↔ `Full`) and `#diff-wrap-btn` (`Wrap: On` ↔ `Wrap: Off`) keep fixed centered `min-width` bounds (e.g., `72px` and `78px`) via `.button`'s flex layout in `src/tfb/static/css/diff-modal.css`.
- `.diff-hunk-pos` uses `font-variant-numeric: tabular-nums`.
- Sibling toolbar controls maintain zero horizontal shift (`<= 0.5px`) when toggling `Context`/`Full` and `Wrap: On`/`Wrap: Off` across Desktop (`1280×800`) and `360px` mobile with zero horizontal overflow.

#### Detailed Contract — `#48` (List / Card Select All Alignment)
- Set `thead th` to `height: 39px; padding-top: 0; padding-bottom: 0;` in `src/tfb/static/css/view-table.css` (preserving horizontal padding and `.resizable-header { padding-right: 16px; }`) to match `.card-header-bar` (`height: 39px`), keeping `--thead-h` and `--check-w` at `39px` / `38px` in both modes.
- Set `.check-cell` to `width: 38px; padding: 0; text-align: center;` across both `th.check-cell` and `td.check-cell`, and neutralize default native checkbox margins (`display: block; margin: 0 auto;` on `.check-cell input`; `display: block; margin: 0;` on `.card-check-slot input`).
- `#select-all` and `#card-select-all` align identically in X/Y/W/H (`<= 0.5px`) across unchecked, checked, and indeterminate states, with/without `#bulk-bar`, with/without scrollbars, Desktop / `680px` / `360px`, and Light/Dark themes.

### Part B — Unified File-Type-Specific Icon System (`#49`)

- **Single source of truth (zero new files, zero forward references):** Add `resolveFileType(entry)` and `createEntryIcon(entry)` in an early-loaded existing script (`src/tfb/static/js/state-selection.js` or `src/tfb/static/js/core.js`, loaded before `picker.js`, `card-render.js`, and `table-render.js`). No changes to `src/tfb/static/manifest.json` or `src/tfb/static/AGENTS.md`.
- **100% inline SVG & dual-theme tokens:** Render crisp `16×16` inline SVGs with zero external network requests or runtime dependencies. Define accessible Light and Dark CSS tokens (`--icon-pdf`, `--icon-doc`, `--icon-sheet`, `--icon-slide`, `--icon-image`, `--icon-video`, `--icon-audio`, `--icon-archive`, `--icon-code`, `--icon-config`, `--icon-db`, `--icon-binary`) in `src/tfb/static/css/tokens-base.css`.
- **Classification precedence (case-insensitive):**
  1. **Directory** → `dir` (preserves `.item-icon.icon-dir` amber folder icon and existing E2E selector compatibility).
  2. **Symlink** → `symlink` (preserves distinct purple `.item-icon.icon-symlink` indicator alongside `link` / `broken link` / `outside root` pills).
  3. **Special extensionless filenames & dotfiles:**
     - `code`: `Dockerfile`, `Containerfile`, `Makefile`, `GNUmakefile`, `Justfile`, `CMakeLists.txt`, `Jenkinsfile`, `Vagrantfile`, `Procfile`, `Rakefile`, `Gemfile`.
     - `doc`: `README`, `LICENSE`, `CHANGELOG`, `AUTHORS`, `NOTICE`, `COPYING`.
     - `config`: `.gitignore`, `.gitattributes`, `.gitmodules`, `.dockerignore`, `.editorconfig`, `.npmrc`, `.yarnrc`, `.nvmrc`, `.eslintrc`, `.prettierrc`, `.babelrc`, `.bashrc`, `.zshrc`, `.profile`, `.htaccess`, `.env`, `.env.*`.
  4. **Compound extensions:**
     - `archive`: `.tar.gz`, `.tar.bz2`, `.tar.xz`, `.tar.zst`, `.tar.lz`, `.tar.lz4`.
     - `code`: `.d.ts`, `.min.js`, `.min.css`, `.spec.ts`, `.test.js`, `.spec.js`, `.test.ts`.
  5. **Single extensions + `entry.preview` fallback:** `pdf`, `doc`, `sheet`, `slide`, `image`, `video`, `audio`, `archive`, `code`, `config`, `db`, `binary` (with explicit `.ts` disambiguation: `video` only when `entry.preview === "video"`, otherwise `code`).
  6. **Generic fallback** → `file` (`.item-icon.icon-file`, with `is-<type>` and `data-file-type="<type>"` on regular files).
- **Consistent reuse across all 4 surfaces:**
  - List view (`src/tfb/static/js/table-render.js`, `16×16`)
  - Card view title bar (`src/tfb/static/js/card-render.js`, `16×16`)
  - Card view preview well (`_buildCardIconWell()` in `src/tfb/static/js/card-render.js`, `34×34` sharing the same SVG path, semantic color token, and compound/special badge labels such as `TAR.GZ`, `DOCKER`, `ENV`)
  - Move/Copy Picker dialog (`src/tfb/static/js/picker.js`, `16×16`)
- **Living doc sync:** Update [architecture/frontend-ui.md](architecture/frontend-ui.md) with the backdrop-dismissal, Select All alignment, and unified icon contracts.
- **Files:** `src/tfb/static/css/tokens-base.css`, `src/tfb/static/css/view-table.css`, `src/tfb/static/css/view-card.css`, `src/tfb/static/js/core.js` / `src/tfb/static/js/state-selection.js`, `src/tfb/static/js/table-render.js`, `src/tfb/static/js/card-render.js`, `src/tfb/static/js/picker.js`, `docs/architecture/frontend-ui.md`.

---

## 3. Explicitly Out of Scope — What Does NOT Change

- **Zero backend runtime / API / CLI / security changes:** No edits under `src/tfb/*.py`, no API/WebSocket/CLI contract changes, and zero relaxation of [architecture/file-semantics.md](architecture/file-semantics.md).
- **Zero Governance-Protected or manifest changes:** No edits to `scripts/**`, `package*.json`, `.agents/**`, `.github/**`, `**/AGENTS.md`, `docs/architecture/budgets.json`, `docs/waivers.json`, or `src/tfb/static/manifest.json`.
- **No multi-tab preview container:** Deferred until `#45`/`#47`.
- **No `v2.4.0+` feature work:** `#41`, `#43`–`#47`, and `#50` remain out of scope.
- **Zero `tests/` edits on `dev`:** All new regression and E2E tests are authored in `Wave 1b` inside a fresh Independent Test Conversation on `test`.

---

## 4. Verification & Release Handoff

- **Dev (`Wave 1a`):** Rebuild `file_browser.py` (`npm ci` if `esbuild` is not yet installed locally, then `python3 -BP scripts/build.py`), verify `python3 -BP scripts/build.py --check --stats`, `node --check src/tfb/static/js/*.js`, `python3 -BP scripts/check_guardrails.py`, and `python3 -BP scripts/verify.py --full` (`0 skipped`).
- **Independent QA (`Wave 1b`):** Two-Pass adversarial QA + 5-layer coverage on `test` → `--no-ff` PR `dev` across Desktop, `360px` mobile, Light/Dark, `prefers-reduced-motion`, and `--read-only`.
- **Release (`Release-A/B/C`):** Bump to `v2.3.4`, regenerate all **8** `1280×800` screenshots in `docs/screenshots/`, update `CHANGELOG.md` and release docs, complete final Test sign-off, merge `--no-ff` PR `dev -> main` (`Closes #39`, `Closes #40`, `Closes #48`, `Closes #49`), tag `v2.3.4`, and fast-forward sync `dev` then `test`.
