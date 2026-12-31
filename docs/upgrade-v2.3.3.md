# Tiny File Browser v2.3.3 — Bug Fixes (#23–#26) & Friendly Integrity UX

> **Current Step:** `Release-A` (synced, ready for `Release-B`/`Release-C`) | **Progress:** `Prep-A ✓` · `Wave 1a ✓` · `Wave 1b ✓` · `Release-A ✓` · `Release-B ▶` · `Release-C ○`  
> **Baseline:** `v2.3.2` (`0642560`) | **Delivery:** Single-pass (`1 Dev` → `1 Test` → `Release`)  
> **Canonical Contracts:** [architecture/file-semantics.md](architecture/file-semantics.md) · [architecture/frontend-ui.md](architecture/frontend-ui.md)

---

## 1. Goal

`v2.3.3` is a focused polish and stability release that:
1. Resolves all four open UI/interaction bug issues (`#23`, `#24`, `#25`, `#26`).
2. Replaces overly verbose, technical, or misleading integrity-era UI notices and modal flows with concise, user-friendly messaging while keeping every underlying safety and integrity invariant intact.

---

## 2. In Scope — What Changes

### Part A — Four Open Bug Fixes (`#23`–`#26`)

| Issue | Problem | Planned Fix | Files |
| :--- | :--- | :--- | :--- |
| **`#23`** | Image Viewer pan drag stays stuck if pointer is released outside browser window | Add `cancelDrag()` (never fires touch swipe), `lostpointercapture` handler on stage, mouse `pointermove` `(ev.buttons & 1) === 0` guard, and `window` `blur`/`pointerup` cleanup unregistered in `teardownImageViewer()`. | `src/tfb/static/js/preview-image.js` |
| **`#24`** | Footer `Showing X–Y of N items` flickers and shifts horizontally during fast scroll / elastic overscroll | Clamp scroll bounds to `[0, Math.max(0, sh - ch)]` in List & Card modes (compensating Card overscroll), keep `Showing X–Y of ` visible whenever scrollable (`sh > ch + 2`) while still hiding it when all items fit, add `font-variant-numeric: tabular-nums` on `#footer-stats`, and eliminate the 1-frame flash in `renderFooter()`. | `src/tfb/static/js/marquee-scroll.js`, `src/tfb/static/js/state-selection.js`, `src/tfb/static/css/dnd-marquee-dock.css` |
| **`#25`** | Diff change navigator starts at `0/1` and stays stuck at `1/1` in Full mode or single-hunk multi-edit diffs | Index navigable targets by contiguous changed-row blocks (`del`/`ins`/`rep` runs, anchored to the first rendered `<tr>` of each block; keep `@@` hunk headers intact for display and `.patch` export); sync `disabled` state on `#diff-prev-btn` / `#diff-next-btn` when `total === 0` and step cleanly `1/K..K/K`. | `src/tfb/static/js/diff-render.js` |
| **`#26`** | Opening any file preview auto-focuses and highlights `#preview-sha-btn` | Give `#preview-dialog`, `#diff-dialog`, and `#help-dialog` a neutral focus target (`tabindex="-1"` + `.modal:focus { outline: none; }`) and focus `dialog` with `{ preventScroll: true }` in `openDialog()`, preserving `Tab` and `:focus-visible` outlines. | `src/tfb/static/index.html`, `src/tfb/static/css/modals-base.css`, `src/tfb/static/js/core.js` |

### Part B — Friendly Integrity UX & Context-Menu Polish

1. **Context menu labels (`Move to...` / `Copy to...`):**
   - Rename single-item and bulk context menu items from `Move...` / `Copy...` to **`Move to...`** / **`Copy to...`** in `src/tfb/static/js/menus.js`.
   - Keep compact `Move` / `Copy` button labels on `#bulk-bar` for `360px` mobile zero-overflow and add `title="Move to..."` / `title="Copy to..."` in `src/tfb/static/index.html`.
2. **Clean `On conflict: Overwrite` option (`index.html`, `menus.js`, `layout-header.css`):**
   - Remove the two-line `.menu-item-meta` sublabel (`Replaces data & xattrs/forks; keeps mode`) and unused `.menu-item-text` / `.menu-item-meta` styles so `Overwrite` matches `Rename` and `Skip` as a clean single-line option.
   - Remove the warning toast triggered every time the user selects `Overwrite`; keep the amber `.is-overwrite` trigger accent and concise tooltip (`Upload conflict policy: Overwrite replaces existing files`).
3. **Concise Force Delete / Rename / Move confirmation (`uploads-core.js`):**
   - Simplify `_confirmForceAction()` to plain wording (`Title: "File Modified"`, `Message: "\"<name>\" was modified. Force delete anyway?"` or `"This file was modified. Force delete anyway?"` for multi-item / Rename / Move) and remove the verbose log-example parenthetical and inode-verification `hint`. Backend continues silently enforcing same-`(kind, dev, ino)` verification.
4. **Clean cancellation after Force / xattr / hard-link dialogs (`uploads-core.js`, `picker.js`, `dnd.js`, `http_api_write.py`):**
   - Clicking **Cancel** on Force Delete/Rename/Move, `secondary_data_unsupported`, or `hard_link_cross_volume_unsupported` dialogs no longer falls through to error handling with a red `changed on disk; please refresh` toast.
   - Instead, silently refresh the directory when needed and show a neutral cancellation notice (`Delete canceled`, `Rename canceled`, `Move canceled`, `Copy canceled`, or `Deleted N item(s); remaining canceled` / `N moved; remaining canceled` for partial batches).
   - Remove the redundant `"; please refresh"` suffix from `409 conflict` error strings in `src/tfb/http_api_write.py` (preserving `"changed on disk"` / `"was replaced on disk"` substrings and exact HTTP status / JSON `code` fields).
5. **Plain folder-delete confirmation hint (`uploads-core.js`):**
   - Replace legalistic recursive-race phrasing (`recursively, including all descendants present at execution time (even items added since the list loaded)`) with `"All files and subfolders inside will be permanently deleted. This cannot be undone."` (and `"Selected folders and everything inside them will be permanently deleted. This cannot be undone."` for multi-item selection with folders).
6. **Remove alarmist `> 2 MiB` Hex weak-validator banner (`preview-hex.js`):**
   - Stop showing `"File is changing or has a weak validator — Hex pages may not reflect one snapshot."` when opening normal `> 2 MiB` files in Hex Viewer. Keep the real change banner (`File changed on disk — click Reload to refresh.`) when `412` or ETag mismatch occurs during paging.
7. **Friendly large-folder (`> 2,000` items) polling status (`ws.js`, `state-selection.js`):**
   - Change the header sync badge label from `Uncertain` to **`Manual`** (tooltip: `Auto-refresh paused for large folder (>2,000 items) — click to refresh`) and footer suffix from `freshness uncertain (>2,000 items)` to `manual refresh (>2,000 items)`. Keep internal `watchFreshness === "uncertain"` protocol value and `.uncertain` CSS hook unchanged.
8. **Human-readable upload cancellation / interruption labels (`uploads-queue.js`):**
   - Replace `Outcome uncertain (...)` / `Canceled (not sent)` visible labels with clear user-facing statuses (`Canceled` for unsent queued items; `Interrupted` / `Connection lost — check folder` before check; `Saved on server` / `Saved as <name>` / `Not saved` after reconciliation; summary `N interrupted`), while keeping `data-outcome="outcome_unknown"` and `data-state="warn"` DOM attributes intact.
9. **Concise Preview & Editor notices (`preview-modal.js`):**
   - Simplify technical notices: `Non-UTF-8 file — read-only preview.`, `Mixed line endings — read-only preview.`, `File was modified externally.`, `Saving "<name>" is still in progress. Close anyway?`, `Saved — you have newer unsaved edits`, `"<name>" has N hard links. Saving will unlink it so other hard links keep the old content.`, and concise failed-reload notice (`<error> — your unsaved changes are still here.`).
10. **Concise cross-storage xattr / hard-link dialog wording (`uploads-core.js`):**
    - Tighten `_confirmIgnoreSecondaryData()` (`Attributes Not Supported` / `Destination doesn't support extended attributes. Continue without them?`) and `_confirmBreakCrossVolumeHardLinks()` (`Hard Links Not Supported` / `Destination doesn't support hard links. Move as separate copies instead?`).
11. **Silent deselect on self-Overwrite & `v2.3.0` dead-code removal (`state-selection.js`, `uploads-queue.js`, `uploads-core.js`, `picker.js`, `dnd.js`, `index.html`):**
    - Silently clear selection for items overwritten by the user's own `Overwrite` upload (no noisy warning toast).
    - Remove dead `v2.3.0` coarse pre-hash scaffolding (`_verifyCoarseFileContinuity`, `formatCoarseVerificationNotice`, unused `#picker-notice` coarse wiring) and sync [architecture/frontend-ui.md](architecture/frontend-ui.md).

---

## 3. Explicitly Out of Scope — What Does NOT Change

- **Zero relaxation of Hard Guarantees ([architecture/file-semantics.md](architecture/file-semantics.md)):** Path confinement, leaf-symlink safety (`resolve_entry_path`), atomic `.tfb-tmp-*` staging, default `no-clobber`, Force same-`(kind, dev, ino)` verification rejecting swapped/replaced files, strict inline-editor content-bound `expected_rev` + draft preservation, explicit `If-Match`/`If-Range` checks, and safe `EXDEV` cleanup remain completely unchanged.
- **Zero backend API / protocol / CLI breaking changes:** No endpoint changes, no JSON field or error `code` changes (`conflict`, `dest_changed`, `secondary_data_unsupported`, `hard_link_cross_volume_unsupported`, etc.), no WebSocket schema changes, no CLI flag changes, and no changes to `copyCurlCommand()` no-clobber shell semantics.
- **Zero backend diff-engine changes:** `src/tfb/diff.py` hunk computation and `.patch` generation are untouched.
- **Zero Governance / budget changes:** No edits to `scripts/**`, `package*.json`, `.agents/**`, `.github/**`, `**/AGENTS.md`, `budgets.json`, or `waivers.json`.
- **Zero `v2.4.0` feature work:** Resumable transfers and new feature work remain deferred to `v2.4.0`.
- **Zero `tests/` edits on `dev`:** Existing E2E assertions referencing superseded UI copy (`Move...`/`Copy...`, `xattrs/forks`, `Overwrite replaces`, `File Changed on Disk`, `recursively, including all descendants`, `weak validator`, `Uncertain`, `Outcome uncertain`) will be updated in `Wave 1b` inside a fresh Independent Test Conversation on `test` alongside new regression coverage for `#23`–`#26` and escape-hatch cancellations.

---

## 4. Verification & Roadmap Handoff

- **Dev (`Wave 1a`):** Rebuild `file_browser.py`, verify `python3 -BP scripts/build.py --check --stats`, `node --check src/tfb/static/js/*.js`, and `python3 -BP scripts/check_guardrails.py`.
- **Independent QA (`Wave 1b`):** Full 5-layer coverage + Playwright E2E across Desktop, `360px` mobile, Light/Dark, `prefers-reduced-motion`, and `--read-only`, passing `python3 -BP scripts/verify.py --full` with `0 skipped`.
- **Release (`Release-A/B/C`):** Release `v2.3.3` (`Closes #23`, `Closes #24`, `Closes #25`, `Closes #26`), regenerate all 4 screenshots, and hand off to `v2.4.0`.
