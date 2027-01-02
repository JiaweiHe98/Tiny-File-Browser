# Changelog

All notable changes to **Tiny File Browser** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.3.5] - 2027-01-02

### Fixed
- **Issue `#48` (Select All alignment across wide viewports, resized columns, and border model):** Removed inline `style="width: 54%"` from `<col class="col-name">` (`src/tfb/static/index.html`) so `Name` stays `auto` and absorbs surplus width above `1500px` without widening `col-check` (`38px`) or `col-actions` (`112px`). Switched `.file-table` to `border-collapse: separate; border-spacing: 0;` (`src/tfb/static/css/view-table.css`) to eliminate the `0.25px` / `1px` vertical offset against `.card-header-bar`, painting the `3px` left focus accent bar on `tbody tr.focused > td:first-child` / `tbody tr.selected.focused > td:first-child`. Locked outer columns (`38px` / `auto` / `112px`) and ignored legacy `saved[0]`/`saved[1]`/`saved[4]` entries in `localStorage: tfb_col_widths_v2` inside `initResizableColumns()` (`src/tfb/static/js/marquee-scroll.js`), and reset `#file-table .col-size` to `14% !important` at `<= 680px` (`src/tfb/static/css/diff-modal.css`).
- **Wave 1b QA defect fix (`8a68f8b`):** Resolved `DEF-v2.3.5-01` by separating desired resized `Size`/`Modified` widths from rendered clamped widths, removing the `if (wrapW >= 680)` skip in favor of unconditional `Math.max(680, el.tableWrap.clientWidth)` clamping (with exact integer excess partition for dual columns and default `14%`/`22%` reservation for single-column restores), exposing `syncResizableColumns()` (guarded during active drags) in `src/tfb/static/js/marquee-scroll.js`, and calling it from both `#table-wrap`'s `ResizeObserver` and `window.resize` in `src/tfb/static/js/events-boot.js` so `col-name` never collapses on narrow desktop loads or live shrinking.

### Changed / Improved
- **Card Mode sort control alignment & typography (`71ec85f`):** Set `.card-header-bar { padding-right: 14px; }` (mobile `10px` at `<= 480px`), right-aligned `.sort-control-group` with `margin-left: auto;`, unified `.sort-control-group .dropdown-trigger` (`padding: 0 9px; font-size: 12px;`) with `.sort-dir-btn`, and right-anchored `#sort-panel { left: auto; right: 0; }` (`src/tfb/static/css/view-card.css`, `src/tfb/static/css/diff-modal.css`).
- **Trigger-matched inline dropdown widths (`455df94`):** Removed `min-width: max(100%, 160px);` from `.dropdown-panel` and scoped `min-width: 100%; width: max-content; max-width: calc(100vw - 24px);` plus `white-space: nowrap;` items strictly to `.tfb-dropdown > .dropdown-panel` (`src/tfb/static/css/tokens-base.css`), preserving `.menu-popover { min-width: 164px; }` for `#row-menu` and `#crumb-menu`; tightened `#conflict-panel .menu-item` (`padding: 6px 8px; gap: 6px;`, `src/tfb/static/css/layout-header.css`) and `#sort-panel .menu-item` (`padding: 6px 8px; font-size: 12px; gap: 6px;`, `src/tfb/static/css/view-card.css`).
- **Upload dropdown typography & split-button polish (`8089191`):** Unified `#upload-more-panel .menu-item` (`padding: 6px 8px; justify-content: center;`, inheriting `13px` to match `#conflict-panel`), widened `.button.upload-main-button` (`padding: 6px 16px;`) to keep button and panel flush at `114.3px` (`src/tfb/static/css/layout-header.css`), and added `.toolbar-left { gap: 6px; }` at `<= 480px` (`src/tfb/static/css/diff-modal.css`) so mobile toolbar controls stay on one row.

### Tests & Documentation
- **Independent Test PR (`test -> dev`, Merge Commit `--no-ff`):** PR `#61` (`73d6e37`, `f5c94b8`, `613cd5e`), adding 5-layer coverage (unit/boundary, CSS/bundle parity, and Playwright E2E across wide viewports `<= 2560px+`, DPR 1/2, drag/shrink/widen round-trips, poisoned `tfb_col_widths_v2`, Card Mode sort alignment, inline dropdown width matching, `.menu-popover` preservation, `360px`/`480px` mobile, Light/Dark, and `--read-only`) for `#48` and `DEF-v2.3.5-01` (`327` tests, `80` E2E, `26` framework self-tests, `0 skipped`).
- **Release sync (`Release-A`):** Synchronized `VERSION`, `src/tfb/config.py`, and `src/tfb/http_handler.py` docstring to `2.3.5`; rebuilt `file_browser.py` (`530,394 B` / `518.0 KiB` disk, `11,664` lines, `155,772 B` / `152.1 KiB` `gzip -9` wire; cold shell `70,365 B` / `68.7 KiB` gzipped; plain shell `264,902 B` / `258.7 KiB`; SHA-256 `698b16a49e6ba26edd003366794ec57a7ac2c3893d498e8e1f8be14439e61c61`); regenerated all 8 `1280×800` screenshots in `docs/screenshots/`; updated `README.md`, `docs/design.md`, `docs/architecture/overview.md`, `docs/architecture/frontend-ui.md`, and `docs/upgrade-v2.3.5.md`.

## [2.3.4] - 2027-01-01

### Fixed
- **Issue `#39` (Backdrop click dismissal with unsaved-edit guard):** Added shared strict outside-rect `bindDialogBackdropClick(dialog, onBackdropClick)` in `src/tfb/static/js/core.js` requiring both primary `pointerdown` and `click` directly on the dialog strictly outside its bounding rect while topmost. Wired non-fullscreen `#preview-dialog` (`src/tfb/static/js/preview-modal.js`, `src/tfb/static/css/modals-base.css`, `src/tfb/static/css/diff-modal.css`) to close immediately via `closePreview()` when clean, or trigger damped `shakePreviewDialog()` (`@keyframes modalShake`, static `var(--warn)` ring under `prefers-reduced-motion: reduce`), brief `#preview-dirty-badge.is-attention` highlight, and a deduplicated rate-limited `.in-modal` warning toast when dirty, saving, or reloading — preserving `×`/`Esc` routing through `requestExitPreview("close")` and keeping `#confirm-dialog`/`#prompt-dialog`/`#picker-dialog` immune. Also wired non-fullscreen `#diff-dialog` (`src/tfb/static/js/diff-modal.js`) and `#help-dialog` (`src/tfb/static/js/events-boot.js`).
- **Issue `#40` (Diff toolbar toggle layout stability):** Reserved centered `min-width` widths on `#diff-context-btn` (`76px`) and `#diff-wrap-btn` (`96px`) and applied `font-variant-numeric: tabular-nums` on `.diff-hunk-pos` (`src/tfb/static/css/diff-modal.css`) so sibling controls stay aligned (`<= 0.5px`) when toggling `Context`/`Full` or `Wrap: On`/`Wrap: Off`.
- **Issue `#48` (List / Card Select All checkbox alignment):** Unified `.file-table thead th` height (`39px`, `padding-top: 0; padding-bottom: 0`) with `.card-header-bar`, normalized `.check-cell` (`width: 38px; padding: 0; text-align: center`) across header and body cells, and neutralized native checkbox margins in both List and Card views (`src/tfb/static/css/view-table.css`, `src/tfb/static/css/view-card.css`).
- **Wave 1b QA defect fix (`6019915`):** Resolved `DEF-v2.3.4-01` by null-prototyping `FILE_SPECIAL_NAMES`, `FILE_SPECIAL_BADGES`, `FILE_EXT_TYPES`, and `FILE_TYPE_ICONS` via `Object.setPrototypeOf(..., null)` and guarding lookups with `Object.prototype.hasOwnProperty.call(...)` in `src/tfb/static/js/state-selection.js` so filenames matching `Object.prototype` keys (e.g., `constructor`, `toString`) never misclassify.

### Added / Improved
- **Issue `#49` (Unified inline SVG file-type icon system):** Added `resolveFileType()`, `getFileTypeBadge()`, `createFileTypeSvg()`, and `createEntryIcon()` in `src/tfb/static/js/state-selection.js` backed by 12 Light/Dark semantic `--icon-*` tokens in `src/tfb/static/css/tokens-base.css`, covering directories, symlinks, special extensionless filenames/dotfiles (`Dockerfile`, `Makefile`, `.env`, `.env.*`, `.gitignore`, etc.), compound extensions (`.tar.gz`, `.d.ts`, `.min.js`, etc.), single extensions (with `.ts`/`.mts` video-vs-code disambiguation), and preview/MIME fallbacks. Reused consistently across List rows (`src/tfb/static/js/table-render.js`, `src/tfb/static/css/view-table.css`), Card titles and `34×34` preview wells (`src/tfb/static/js/card-render.js`, `src/tfb/static/css/view-card.css`), and `#picker-dialog` rows (`src/tfb/static/js/picker.js`), syncing `docs/architecture/frontend-ui.md`.

### Tests & Documentation
- **Independent Test PR (`test -> dev`, Merge Commit `--no-ff`):** PR `#59` (`724aa72`, `51fa30e`, `779ea1a`), adding 5-layer coverage (unit/boundary, static/bundle parity, and Playwright E2E across Desktop, `360px` mobile, Light/Dark, `prefers-reduced-motion`, and `--read-only`) for `#39`, `#40`, `#48`, `#49`, and `DEF-v2.3.4-01` (`323` tests, `77` E2E, `26` framework self-tests, `0 skipped`).
- **Release sync (`Release-A`):** Synchronized `VERSION`, `src/tfb/config.py`, and `src/tfb/http_handler.py` docstring to `2.3.4`; rebuilt `file_browser.py` (`529,630 B` / `517.2 KiB` disk, `11,657` lines, `155,292 B` / `151.7 KiB` `gzip -9` wire; cold shell `69,799 B` / `68.2 KiB` gzipped; plain shell `263,121 B` / `257.0 KiB`; SHA-256 `fa356cb1957d412dd0c3d059666738316614d87f6f02a46aef04d48ef3b5727e`); regenerated all 8 `1280×800` screenshots in `docs/screenshots/`; updated `README.md`, `docs/design.md`, `docs/architecture/overview.md`, `docs/architecture/frontend-ui.md`, and `docs/upgrade-v2.3.4.md`.

## [2.3.3] - 2026-12-31

### Fixed
- **Issue `#23` (Image Viewer drag release outside window):** Added `cancelDrag()` (without triggering touch swipe), a `lostpointercapture` handler on the stage, a mouse `pointermove` `(ev.buttons & 1) === 0` guard, and `window` `blur`/`pointerup` cleanup unregistered in `teardownImageViewer()` (`src/tfb/static/js/preview-image.js`).
- **Issue `#24` (Footer range flicker during fast scroll / overscroll):** Clamped List and Card scroll bounds to `[0, Math.max(0, sh - ch)]`, kept `Showing X–Y of ` visible whenever scrollable (`sh > ch + 2`), applied `font-variant-numeric: tabular-nums` on `#footer-stats`, and eliminated the 1-frame flash in `renderFooter()` (`src/tfb/static/js/marquee-scroll.js`, `src/tfb/static/js/state-selection.js`, `src/tfb/static/css/dnd-marquee-dock.css`).
- **Issue `#25` (Diff change-block navigation & disabled controls):** Indexed navigable diff targets by contiguous changed-row blocks (`del`/`ins`/`rep` runs) while keeping `@@` hunk headers and `.patch` export intact, synced `disabled` state on `#diff-prev-btn` / `#diff-next-btn`, and supported stepping cleanly `1/K..K/K` in Full mode and single-hunk multi-edit diffs (`src/tfb/static/js/diff-render.js`).
- **Issue `#26` (Neutral modal initial focus):** Added `tabindex="-1"` and `.modal:focus { outline: none; }` neutral focus targets on `#preview-dialog`, `#diff-dialog`, and `#help-dialog`, focusing the dialog with `{ preventScroll: true }` in `openDialog()` so opening previews no longer auto-highlights `#preview-sha-btn` while preserving `Tab` navigation and `:focus-visible` outlines (`src/tfb/static/index.html`, `src/tfb/static/css/modals-base.css`, `src/tfb/static/js/core.js`).
- **Wave 1b QA defect fixes (`2ede497`):** Resolved `DEF-v2.3.3-01` (recompute remaining items from `pickerState.items` after applying partial batch `results` before naming the single remaining item in `submitPicker()` Force Move prompts in `src/tfb/static/js/picker.js`) and `DEF-v2.3.3-02` (guard `_jumpToHunk()` and navigation buttons with `diffState.loading || !diffState.data` and reset diff render state via `_resetDiffRenderState()` on load error, `openDiff()`, and `#diff-dialog` close in `src/tfb/static/js/diff-render.js` and `src/tfb/static/js/diff-modal.js`).

### Changed / Improved
- **Friendly Integrity UX & context-menu polish (Part B, items 1–11):**
  - Renamed single-item and bulk context menu items to **`Move to...`** / **`Copy to...`** (`src/tfb/static/js/menus.js`) while keeping compact `Move` / `Copy` button labels on `#bulk-bar` with `title` tooltips (`src/tfb/static/index.html`).
  - Cleaned up `On conflict: Overwrite` into a single-line option (`src/tfb/static/index.html`, `src/tfb/static/js/menus.js`, `src/tfb/static/css/layout-header.css`), removing the verbose `.menu-item-meta` sublabel and redundant warning toast on selection while keeping the amber `.is-overwrite` accent and tooltip.
  - Simplified Force Delete/Rename/Move confirmation wording (`src/tfb/static/js/uploads-core.js`), routed **Cancel** on Force / `secondary_data_unsupported` / `hard_link_cross_volume_unsupported` dialogs to clean neutral cancellation notices with silent directory refresh (`src/tfb/static/js/uploads-core.js`, `src/tfb/static/js/picker.js`, `src/tfb/static/js/dnd.js`), and removed the redundant `"; please refresh"` suffix from `409 conflict` backend error strings (`src/tfb/http_api_write.py`) without altering status codes, JSON `code` fields, or integrity invariants.
  - Replaced legalistic folder-delete copy with plain confirmation text (`src/tfb/static/js/uploads-core.js`), removed the alarmist `> 2 MiB` Hex weak-validator banner while retaining real `412`/ETag change alerts (`src/tfb/static/js/preview-hex.js`), renamed the `> 2,000`-item polling badge from `Uncertain` to **`Manual`** and footer suffix to `manual refresh (>2,000 items)` (`src/tfb/static/js/ws.js`, `src/tfb/static/js/state-selection.js`), and replaced `Outcome uncertain` / `Canceled (not sent)` upload queue labels with human-readable statuses (`Canceled`, `Interrupted`, `Connection lost — check folder`, `Saved on server`, `Saved as <name>`, `Not saved`) while preserving `data-outcome="outcome_unknown"` and `data-state="warn"` attributes (`src/tfb/static/js/uploads-queue.js`).
  - Tightened Preview/Editor and cross-storage xattr/hard-link dialog notices (`src/tfb/static/js/preview-modal.js`, `src/tfb/static/js/uploads-core.js`), silently deselected entries overwritten by self-initiated `Overwrite` uploads (`src/tfb/static/js/state-selection.js`, `src/tfb/static/js/uploads-queue.js`), and removed dead `v2.3.0` coarse pre-hash scaffolding (`src/tfb/static/js/uploads-core.js`, `src/tfb/static/js/picker.js`, `src/tfb/static/js/dnd.js`, `src/tfb/static/index.html`) while syncing `docs/architecture/frontend-ui.md`.

### Tests & Documentation
- **Independent Test PR (`test -> dev`, Merge Commit `--no-ff`):** PR `#38` (`f485f3b`, `0406dd2`), updating superseded `v2.3.2` UI copy assertions in-place and adding unit, HTTP/API, static/bundle parity, and Playwright E2E coverage for `#23`–`#26`, Part B items 1–11, and `DEF-v2.3.3-01` / `DEF-v2.3.3-02` (`316` tests, `0 skipped`).
- **Release sync (`Release-A`):** Synchronized `VERSION`, `src/tfb/config.py`, and `src/tfb/http_handler.py` docstring to `2.3.3`; rebuilt `file_browser.py` (`524,681 B` / `512.4 KiB` disk, `11,611` lines, `151,784 B` / `148.2 KiB` `gzip -9` wire; cold shell `66,134 B` / `64.6 KiB` gzipped; plain shell `250,833 B` / `245.0 KiB`; SHA-256 `dc8bc5372f8434b814884dd1240ffefa57a4013ee18753ae63ab78265c85c524`); regenerated all 4 `1280×800` screenshots in `docs/screenshots/`; updated `README.md`, `docs/design.md`, `docs/architecture/overview.md`, and `docs/upgrade-v2.3.3.md`.

## [2.3.2] - 2026-12-30

### Changed / Improved
- **Cross-filesystem `xattr` / resource-fork escape hatch (`ignore_secondary_data: true`):**
  - Preserved default detection (`409 secondary_data_unsupported` with `failed_attrs` and `failed_paths`) when destination storage cannot store user xattrs or macOS resource forks, while allowing user-confirmed opt-in (`ignore_secondary_data: true`) across `/_tfb/api/copy`, `/_tfb/api/move`, and `/_tfb/api/save` (`src/tfb/fs.py`, `src/tfb/http_api_write.py`).
  - Added themed `<dialog>` confirmation (**"Continue without attributes"**) in `uploads-core.js`, `picker.js`, `dnd.js`, and `preview-modal.js`.
- **Cross-filesystem hard-link move escape hatch (`break_hard_links: true`):**
  - Preserved default detection (`409 hard_link_cross_volume_unsupported` with `hard_link_groups`) when moving folders containing intra-tree hard links onto volumes without hard-link support (e.g., FAT32/exFAT), while allowing user-confirmed opt-in (`break_hard_links: true`) to materialize independent verified copies and retire source directories cleanly (`src/tfb/fs.py`, `src/tfb/http_api_write.py`).
  - Added themed `<dialog>` confirmation (**"Move as independent copies"**) in `uploads-core.js`, `picker.js`, and `dnd.js` with cumulative retry flags and partial-batch accounting.
- **Non-atomic mount fallback (FUSE / SMB / NFS):**
  - Updated `_fs_publish_file_once_no_clobber()`, `_fs_copy_tree_staged_with_manifest()`, `rename_dir_no_clobber()`, and `move_entry_no_clobber()` in `src/tfb/fs.py` to fall back to a directory-locked existence check + `os.replace`/`os.rename` when destination mounts lack both `RENAME_NOREPLACE`/`RENAME_EXCL` and hard-link support, eliminating permanent `409 no_clobber_unsupported` dead-ends while still preventing overwrites of existing targets (`FileExistsError`).
- **Behavioral contract & roadmap sync:**
  - Promoted all three cross-storage ergonomics items to Active in `docs/architecture/file-semantics.md` and archived `docs/upgrade-v2.3.1.md` to `docs/archive/upgrade-v2.3.1.md`.

### Tests & Documentation
- **Independent Test PR (`test -> dev`, Merge Commit `--no-ff`):** PR `#36` (`bcd14ef`, `fa6d2f2`), updating legacy `no_clobber_unsupported` assertions in-place to the `v2.3.2` fallback contract and adding unit, HTTP/API, cross-storage, and Playwright E2E coverage for `ignore_secondary_data`, `break_hard_links`, and non-atomic mount fallback (Linux + macOS 4-volume `APFS`/`HFSX`/`FAT32`/`exFAT` Playwright CI green, `0 skipped`).
- **Release sync (`Release-A`):** Synchronized `VERSION`, `src/tfb/config.py`, and `src/tfb/http_handler.py` docstring to `2.3.2`; rebuilt `file_browser.py` (`525,551 B` / `513.2 KiB` disk, `11,617` lines, `152,305 B` / `148.7 KiB` `gzip -9` wire; cold shell `66,625 B` / `65.1 KiB` gzipped; plain shell `251,981 B` / `246.1 KiB`; SHA-256 `059e2e44416482917bd993d1fc190720294ae9c3d2caaddd9a642752c3e68788`); regenerated all 4 `1280×800` screenshots in `docs/screenshots/`; updated `README.md`, `docs/design.md`, `docs/architecture/overview.md`, and `docs/upgrade-v2.3.2.md`.

## [2.3.1] - 2026-12-30

### Changed / Improved
- **Dedicated File Semantics & Explicit Non-Goals Contract (`docs/architecture/file-semantics.md`):**
  - Published a concise single-source-of-truth behavioral contract separating **Hard Guarantees** (path confinement, atomic temp-file writes, default `no-clobber`, strict Edit Mode `/save` + `?mode=edit`, explicit `If-Match`/`If-Range`), **Best-Effort Defaults & Escape Hatches**, and **Explicit Non-Goals** (no database-style snapshot isolation / POSIX ACID transactions, no forced multi-pass SHA-256 pre-hashing on large `> 2 MiB` files).
  - Archived `docs/upgrade-v2.3.0.md` to `docs/archive/upgrade-v2.3.0.md` and published focused single-pass plans `docs/upgrade-v2.3.1.md` and `docs/upgrade-v2.3.2.md`.
- **Active-file escape hatch & removal of forced large-file pre-hashing (`src/tfb/http_api_write.py`, `uploads-core.js`, `picker.js`, `dnd.js`):**
  - Added `force: true` support on `/_tfb/api/delete`, `/_tfb/api/rename`, and `/_tfb/api/move`: still verifies identical `(kind, st_dev, st_ino)` (blocking swapped/replaced files with `409`) while permitting `size`/`mtime`/`ctime` drift on actively written files such as live logs.
  - Added a themed `<dialog>` **Force** prompt on `409 conflict` across Delete, Rename, Picker Move, and Drag & Drop Move, preserving partial-batch completion accounting on Force cancel or failure.
  - Stopped returning `409 coarse_timestamp_unverifiable` or forcing pre-action 2-pass `/checksum` SHA-256 hashing on `> 2 MiB` coarse-timestamp files when metadata `(dev, ino, size, mtime, ctime)` matches.
- **Best-effort default downloads, ZIP/TAR archives & read-only previews (`http_transfer.py`, `archive.py`, `http_api_read.py`):**
  - Switched unconditional downloads and `Range` requests (without `If-Match`/`If-Range`), ZIP/TAR streaming archives (`_ArchiveBestEffortReader`), and read-only previews (`mode=preview`) to single-pass best-effort streaming (`os.sendfile()` enabled where supported), eliminating mid-stream aborts and `409 file_changed` refusals on actively appended logs.
  - Preserved strict coherence when `If-Match`/`If-Range` is supplied and kept Edit Mode (`mode=edit` + `/save`) strictly enforced.
- **Inode-stable directory selection (`src/tfb/static/js/state-selection.js`):**
  - Updated `reconcileSelection()` to keep items selected across directory refreshes when the same `(kind, dev, ino)` merely updates `size`/`mtime` (silently refreshing `selectedMeta`), auto-deselecting only on removal, kind change, or inode replacement.

### Fixed
- Resolved Wave 1b QA defects (`1533399`): `DEF-v2.3.1-01` (loop-read and zero-pad short reads in `_ArchiveBestEffortReader.read()` on mid-stream TAR member truncation) and `DEF-v2.3.1-02` (preserve and report cumulative partial-batch completion counts when Force Delete/Move is canceled or fails).

### Governance & CI
- Optimized `.github/workflows/ci.yml` (`f393fbd`): added `workflow_dispatch`, non-`main` `concurrency` cancellation, and gated `macos-storage` to `pull_request`, `main`, and manual runs so routine `dev`/`test` pushes complete quickly.

### Tests & Documentation
- **Independent Test PR (`test -> dev`, Merge Commit `--no-ff`):** PR `#34` (`338bbb7`), updating legacy `v2.3.0` strict-refusal assertions in-place to the `v2.3.1` contract and adding live-log Force Delete/Rename/Move, best-effort Download/Archive/Preview, and inode-stable selection coverage (**`305` tests, `65` E2E, `26` framework self-tests, `0 skipped`**; Linux + macOS 4-volume `APFS`/`HFSX`/`FAT32`/`exFAT` Playwright CI green).
- **Release sync (`Release-A`):** Synchronized `VERSION`, `src/tfb/config.py`, and `src/tfb/http_handler.py` docstring to `2.3.1`; rebuilt `file_browser.py` (`523,219 B` / `511.0 KiB` disk, `11,567` lines, `151,882 B` / `148.3 KiB` `gzip -9` wire; cold shell `66,437 B` / `64.9 KiB` gzipped; plain shell `251,589 B` / `245.7 KiB`; SHA-256 `7c56533eda02102c39bb2927f594344552647ff20b59b70cf15c696174955f3c`); regenerated all 4 `1280×800` screenshots in `docs/screenshots/`; updated `README.md`, `docs/design.md`, `docs/architecture/overview.md`, and `docs/upgrade-v2.3.1.md`.

## [2.3.0] - 2026-12-30

### Added / Hardened
- **Dedicated backend integrity kernel (`src/tfb/integrity.py`, `_INT_*`):**
  - Extracted volume capability & Darwin AppleDouble probes, two-pass open-fd coherence verifiers, unified `StagingScope` + `dir_fd` cleanup & orphan isolation, uniform file/directory secondary-data preservation, `BatchInodeTracker`, and cross-volume hard-link planning into `src/tfb/integrity.py` (`17` bundled modules in `MODULE_ORDER`, `20` total `.py` files under `src/tfb/`), keeping 100% Python stdlib runtime execution and `BUNDLE` patch compatibility.
- **Backend-authoritative identity, continuity-verified checksums & immutable `PinnedSelection` (`D01`, `D09`, `C01`, `C05`):**
  - Replaced blind coarse-file `/checksum` token minting with `_verifyCoarseFileContinuity()` sending frozen `expected_rev`/`expected_kind` parameters (`409 conflict` on before/mid/after `lstat` mismatch), asserting exact `(dev, ino, size, mtime, ctime)` prefix continuity on `200 OK`, and disclosing the verified SHA-256 digest inside `#confirm-dialog` / `#prompt-dialog` / `#picker-dialog` (opening confirmation for Drag & Drop on coarse `> 2 MiB` files).
  - Turned `state.selectedMeta` into an immutable frozen `Map` (`resolvePinnedEntry()`) with automatic deselection and user notification across directory refreshes, recursive search, WebSocket sync, post-`409` recovery, and upload `Overwrite`; captured frozen entries on `openRowMenu()`; upgraded bulk prompts with item names and kind counts; and enforced metadata-mismatch-first precedence (`409 conflict` before `409 coarse_timestamp_unverifiable`) in `_http_verify_entry_precondition()`.
- **Size-unbounded two-pass open-fd coherence across reads, ranges & exports (`D02`, `D04`, `A07`, `A08`, `R6`):**
  - Restricted the `2 MiB` cutoff strictly to eager strong-`ETag` computation and RAM snapshots while removing every coherence-disable guard.
  - Enabled unconditional 2-pass open-fd SHA-256 (`verify_open_file_sha256()`, `409 file_changed`) on `/_tfb/api/checksum`, 2-pass verification on `/_tfb/api/text` and `src/tfb/diff.py`, and `should_double_pass_verify()` (all coarse-volume sizes, `< 5 s` recent files, and `<= 64 MiB` files) on downloads, `O(send_len)` `Range` (`206`) slices via `verify_open_range_sha256()`, and streaming ZIP/TAR/TAR.GZ archives — disabling blind `os.sendfile()` when enabled and aborting short of `Content-Length` / closing CD / EOF / trailer / `0\r\n\r\n` on drift.
  - Tightened `_fs_is_coarse_timestamp_dev()` to eliminate the premature `or` fast-path and avoid permanently caching unprobed `False` results.
- **Unified `StagingScope`, `dir_fd` cleanup & permanent orphan isolation (`D06`, `C04`, `R3`):**
  - Routed raw/multipart Upload, Save, single/tree Copy, `EXDEV` Move, and case-only Rename through `StagingScope` holding `parent_fd`, generalized active-ancestor locks (`409 active_upload_in_parent` / `409 active_operation_in_parent`), pre-publish `verify_parent_unchanged()` (`409 dest_changed`), `rmtree_staging_by_dir_fd()` (with best-effort `os.fchmod(..., mode | 0o700)` for `0555` subdirs; zero prefix sweeps), and permanent `_INT_ORPHAN_STAGING_INODES` quarantine hiding unrecovered staging entries from listings, search, Copy, and archives.
- **Uniform directory/file secondary-data preservation & Darwin AppleDouble reconciliation (`D03`, `D07`, `C08`):**
  - Preserved and independently read-back-verified safe user xattrs uniformly across root, nested, and empty directories as well as regular files (plus Darwin regular-file resource forks) in post-order before `os.utime()` / `os.chmod()` / `os.rmdir()`, failing closed with `409 secondary_data_unsupported` (`failed_attrs`, `failed_paths`) on Save, Copy, and `EXDEV` Move.
  - Added cached Darwin `uses_appledouble_xattrs()` detection and 3-condition `is_darwin_appledouble_sidecar()` classification (volume flag, sibling `<base>`, AppleDouble magic) sorting non-`._*` entries first to reconcile genuine companions while copying literal user `._*` files via `O_EXCL` + SHA-256.
- **Hard-link-aware batch tracking, cross-volume policy & post-publication verification (`D08`, `D10`, Audit Section `4.1`):**
  - Added `BatchInodeTracker` + `tainted_inodes` to allow self-inflicted `(st_nlink, st_ctime_ns)` updates on separately selected same-volume hard links while rejecting external edits with `409 conflict`.
  - Added `plan_tree_hard_links()` preflight for cross-volume `EXDEV` moves (preserving intra-tree links via `os.link()` when `supports_hardlink == True`, or refusing `409 hard_link_cross_volume_unsupported` before retiring any source) and `verify_published_dest_intact()` checking both unchanged source and intact published destination before source unlink / `os.rmdir()` (`409 partial_source_retained`).
- **Editor FSM & Section-4 contract closures (`D05`, `C03`, `4.2`, `A16`):**
  - Refactored Text Edit Mode to explicit `state.editorPhase` (`viewing | editing | saving | conflict | reloading`) and monotonic `state.editorDraftEpoch`, locking the textarea and actions during `"reloading"` so delayed responses never discard post-decision typing while failed reloads keep drafts editable.
  - Hardened `copyCurlCommand()` linkless fallback to `mv -n "$t" "$f" 2>/dev/null && [ ! -e "$t" ]` with temp cleanup (`4.4` / `C03`), added visible Upload `Overwrite` secondary-data disclosure (`4.2`), and documented `code: "conflict"` + `reason: "edit_baseline_required"` (`A16`).

### Fixed
- Resolved Wave 1b QA defects: `DEF-v2.3.0-01` (`d871673`, `f5a71c7`: defaulted read/copy/precondition checks and `make_entry_rev()` conflict payloads to `allow_probe=False`, switched `uses_appledouble_xattrs()` to zero-write Darwin `getattrlist(ATTR_VOL_CAPABILITIES)` with read-only sidecar fallback, and updated `os.supports_dir_fd` checks for Python `<= 3.12.10` on macOS) and `DEF-v2.3.0-02` (`919dfa0`: evicted superseded placeholder inodes in `register_staging_path()`, `register_staging_inode()`, and `StagingScope.bind_inode()`, added `_int_quarantine_staging_inode()`, refreshed staging inodes via `os.fstat(fd)` post-write and before fd close across uploads, `api_save_text`, and `copy_file_verified`, preserved `expected_ino` guard on `CopyCoherenceError` cleanup, and added Darwin-only inode-verified NFC/NFD fallback in `rmtree_staging_by_dir_fd()` and `api_delete()` on `errno.ENOTEMPTY`).

### Governance & Budgets
- Archived `docs/audits/audit-v2.2.5.md` and `docs/archive/upgrade-v2.2.5.md` verbatim and published `docs/upgrade-v2.3.0.md` (`Prep-A`, `fe2b5cc`).
- Registered Human-approved `WAIVER-v2.3.0-01` (`2 MiB / 512 KiB / 160 KiB` = `2,097,152 / 524,288 / 163,840 B`) in `docs/waivers.json` and `docs/architecture/budgets.json`, added `integrity.py` build slot and `src/tfb/AGENTS.md` entry, and upgraded `.github/workflows/ci.yml` `macos-storage` with disposable `exFAT` (MBRSPUD) and Playwright/Chromium E2E (`Prep-B`, `ffbc675`; `hdiutil create -type UDIF` fix `e13129e`).
- Removed the temporary `_OPTIONAL_UNTIL_INTEGRITY_SPLIT` bridge from `scripts/build.py` and registered `tests/test_e2e_cross_storage.py` (plus `exFAT` on `tests/test_cross_storage.py`) in `tests/AGENTS.md` (`Prep-C`, `c8d6493`).

### Tests & Documentation
- **Independent Test PR (`test -> dev`, Merge Commit `--no-ff`):** PR `#32` (`fb4f6d5`), expanding the suite to **`302` tests (`64` E2E, `26` framework self-tests, `0 skipped`)** with Linux and macOS 4-volume (`APFS`/`HFSX`/`FAT32`/`exFAT`) Playwright CI passing (`4/4` green on runs `52658567444` / `52658561045`).
- **Release sync (`Release-A`):** Synchronized `VERSION`, `src/tfb/config.py`, and `src/tfb/http_handler.py` docstring to `2.3.0`; rebuilt `file_browser.py` (`521,967 B` / `509.7 KiB` disk, `11,535` lines, `150,957 B` / `147.4 KiB` `gzip -9` wire; cold shell `65,525 B` / `64.0 KiB` gzipped; plain shell `248,354 B` / `242.5 KiB`; SHA-256 `eb9021e3212e76fdd44e396bbeed8e7d8e51ed42b4bed8e0a3db3d36445d418a`); regenerated and visually verified all 4 `1280×800` screenshots in `docs/screenshots/`; updated `README.md`, `docs/README.md`, `docs/design.md`, `docs/architecture/*.md`, and `docs/upgrade-v2.3.0.md`.

## [2.2.5] - 2026-12-29

### Added / Hardened
- **Immediate containment & contract alignment (Workstream 1 — `C03`, `A06`, `A10`, `A13`, `A16`):**
  - Replaced blind `-C -` continuation in `copyCurlCommand()` with non-clobbering `mktemp` + no-clobber commit semantics (`ln`+`rm` or guarded `mv`) to eliminate cross-file prefix splicing and `416` exit-`0` false success.
  - Froze queued save payloads as immutable snapshots in `preview-modal.js` so overlapping saves drain submitted bytes strictly without committing subsequent edits (`A06`), and kept the editor and draft mounted on failed conflict reload (`A10`).
  - Added explicit recursive folder-delete scope disclosure in the Delete confirmation `<dialog>` (`A13`), rejected leading/trailing whitespace in `safe_child()` with `400 Bad Request`, emitted `409 etag_not_revision` when quoted download ETags are passed to write endpoints, enforced mandatory `expected_kind` (`428`), and clarified `can_load_full_edit` (`A16`).
- **Volume capabilities, strict token separation & destination binding (Workstream 2 — `A01`, `A02`, `A04`, `C01`, `C05`, `C06`, `C07`, `A09`):**
  - Added cached per-`st_dev` volume capability probing (`case_insensitive`, `unicode_normalizing`, `coarse_timestamps`, `supports_hardlink`, `supports_rename_noreplace`) separating case folding from Unicode normalization so case-sensitive normalizing volumes (HFSX) catch NFC/NFD collisions before mutating disk (`C06`).
  - Added `dir_id` (`d1:<dev>:<ino>`) directory identity binding via `expected_dest_id` (`/move`, `/copy`) and `X-TFB-Dest-Id` (`/upload`, legacy `?action=upload`) with strict `428 precondition_required` / `409 dest_changed` enforcement (`C07`, `A09`).
  - Enforced strict 7-colon content-bound `rev` tokens on `/_tfb/api/save` (`409 edit_baseline_required` on metadata/coarse tokens) paired with best-effort `fcntl.flock` and final pre-`os.replace()` full `stat`, SHA-256, and secondary-data re-verification (`A01`, `A02`).
  - Bound destructive mutations on coarse-timestamp volumes (`<= 2 MiB`) to content-bound digests (`409 coarse_timestamp_unverifiable` above cutoff), emitted weak `W/` ETags for files `> 2 MiB` (`C01`), added locked per-item Pass-2 source/destination revalidation in `api_move` (`A04`), and enforced source `(kind, rev)` preconditions on `api_copy` (`C05`, `428` lock in Wave `1c`).
- **Descriptor-anchored staging, atomic no-clobber, secondary streams & safe cross-device moves (Workstream 3 — `C04`, `A05`, `C08`, `C02`, `A03`):**
  - Keyed `_FS_ACTIVE_STAGING` by `(st_dev, st_ino)` with `dir_fd` inode-verified cleanup and active-upload ancestor refcounts blocking TFB Rename/Move/Delete of active upload ancestors (`409 active_upload_in_parent`, `C04`).
  - Unified cross-platform atomic no-clobber publication (`renameat2(RENAME_NOREPLACE)` -> `renameatx_np(RENAME_EXCL)` -> `os.link` + `os.unlink`), removing `os.replace()` and `os.rename()` fallbacks across uploads, renames, `copy_tree_staged()` (`strict_no_clobber=True`), and same-device `move_entry_no_clobber()` moves (`409 no_clobber_unsupported`, `A05`).
  - Added pure-stdlib macOS `com.apple.ResourceFork` and safe user xattr preservation with independent read-back verification (`409 secondary_data_unsupported`) plus aligned `os.utime` timestamps across standalone files and directory trees (`C08`).
  - Verified file Copy coherence (`fstat`, byte count, coarse-volume SHA-256, and secondary streams; max 1 tree retry; `409 file_changed`, `C02`) and routed all cross-device `EXDEV` moves unconditionally through `move_entry_exdev_verified()` using verified leaf `unlink()` + `os.rmdir()` only (zero `shutil.rmtree(src)`, `409 partial_source_retained` with `retained_sources`, `A03`).
- **Coherent streams, honest upload accounting & exact patch export (Workstream 4 — `A07`, `A14`, `A08`, `A11`, `A12`, `A15`):**
  - Refused POSIX special files in archives during preflight (`403 unsupported_archive_member`, `unsupported_entries`), preserved empty directory records after filtering (`A14`), and enforced per-member fail-loud `fstat`/`stat`/coarse-SHA-256 checks without emitting closing CD/EOF/trailer/`0\r\n\r\n` frames on drift (`A07`).
  - Snapshotted pinned `<= 2 MiB` `If-Match`/`If-Range` downloads in RAM and held back the final byte on streamed responses for `fstat`/coarse-SHA-256 checks while preserving open-fd delivery on atomic pathname replacement (`A08`).
  - Classified post-send ACK-loss and malformed `2xx` responses symmetrically as `outcome_unknown` (`data-state="warn"`) with directory refresh reconciliation in `uploads-queue.js` (`A11`).
  - Replaced silent `NullWriter` drops in `http_upload.py` with complete multipart per-part `results`/`failed`/`submitted_count` accounting (`400 invalid_upload_target` with bounded `unattempted` drain, preserving symlinks and targets untouched, `A12`).
  - Replaced `text.splitlines()` in `src/tfb/diff.py` with strict `\r\n`/`\n`/`\r` splitting preserving `U+2028`, `U+2029`, `NEL`, and `FF` for byte-exact `git apply` patches (`A15`).
- **Reproducible builds & multi-storage CI (Workstream 5 — `A17`, `A18`):**
  - Normalized RFC 1952 gzip OS header byte offset 9 to `0x03` in `scripts/build.py` for byte-identical Linux and macOS `file_browser.py` builds (`A17`), added capability-aware fixtures and bounded cleanup waits (`A18`), and added a GitHub Actions macOS `hdiutil` CI job exercising real APFS, case-sensitive HFS+, and FAT32 disk images.

### Fixed
- Resolved Wave 1–3 QA defects: `DEF-v2.2.5-01` (write secondary streams before `fchmod` on read-only files, `ba390e9`), `DEF-v2.2.5-02` (classify HTTP `2xx` `empty_dirs` responses missing a boolean `ok` field as `outcome_unknown` in `createEmptyDirs()`, `fcc10a0`), and `DEF-v2.2.5-03` (permit `st_ctime_ns` advance in `_stream_open_file()` strictly alongside `st_nlink` decrement on atomic pathname replacement and retry final coarse SHA verification once on mid-hash replacement, `fcc10a0`), plus Wave 1b fixes for padded upload segments, capability-probe staging cleanup (`9c81f25`), and pure NFC/NFD alias rejection in case-only renames (`7aa8be4`).

### Governance & Budgets
- Adopted canonical `Prep -> Wave -> Release` lifecycle naming and immutable `docs/audits/` records (`0cd0e22`, `436894b`), archived `docs/upgrade-v2.2.4.md` verbatim to `docs/archive/upgrade-v2.2.4.md`, and published `docs/upgrade-v2.2.5.md` (`Prep-A`, `7d0a8c0`).
- Registered Human-approved `WAIVER-v2.2.5-01` (`420 / 146 / 72 KiB` = `430,080 / 149,504 / 73,728 B`) in `docs/waivers.json` and `docs/architecture/budgets.json`, upgraded `.agents/skills/independent-testing/` templates, added macOS `hdiutil` CI (`Prep-B`, `fa4cbff`), and registered `tests/test_cross_storage.py` in `tests/AGENTS.md` (`bc2ae77`).

### Tests & Documentation
- **Independent Test PRs (`test -> dev`, Merge Commit `--no-ff`):** PR `#22` (`Wave 1b`, `81023f9`), PR `#27` (`Wave 1d`, `a249f25`), PR `#28` (`Wave 2b`, `f569d68`), PR `#29` (`Wave 2d`, `5cc6525`), and PR `#30` (`Wave 3b`, `051ef96`), expanding the suite to **`271` tests (`56` E2E, `26` framework self-tests, `0 skipped`)** with Linux and macOS `hdiutil` CI passing (`4/4` green on `051ef96`).
- **Release sync (`Release-A`):** Synchronized `VERSION`, `src/tfb/config.py`, and `src/tfb/http_handler.py` docstring to `2.2.5`; rebuilt `file_browser.py` (`429,989 B` / `419.9 KiB` disk, `9,373` lines, `132,502 B` / `129.4 KiB` `gzip -9` wire; cold shell `62,000 B` / `60.5 KiB` gzipped; plain shell `237,495 B` / `231.9 KiB`; SHA-256 `462f8311e9e99a19402657c165bc366f953b6d6712103c7e329dec3937358eed`); regenerated and visually verified all 4 `1280×800` screenshots in `docs/screenshots/`; updated `README.md`, `docs/design.md`, `docs/architecture/*.md`, and `docs/upgrade-v2.2.5.md`.

## [2.2.4] - 2026-12-27

### Added / Hardened
- **Content-bound revision tokens & uniform strict preconditions (Workstream 1 — Findings `01`, `02`, `04`, `37`–`40`, `43`–`45`, `R1`):**
  - Added `v1:file:<dev>:<ino>:<size>:<mtime_ns>:<ctime_ns>:<sha256>` content-bound revision tokens and `lstat`-safe entry revisions across listings, previews, saves, renames, moves, deletes, diffs, and Hex reads.
  - Enforced strict `428 Precondition Required` when identity/revision preconditions are missing (including whitespace-only `expected_rev`) and `409 Conflict` on mismatch across `/_tfb/api/save`, `/_tfb/api/delete`, `/_tfb/api/rename`, `/_tfb/api/move`, and legacy `POST /<path>?action=rename|delete` (rolled out via staged Waves `1a`–`1d`).
  - Added `GET /_tfb/api/text?mode=edit` full-file strict UTF-8 fetch up to `2 MiB` (`max_edit_bytes`) so truncated `512 KiB` previews never enter the editor; blocked inline editing through leaf symlinks while preserving symlink-only rename/delete semantics.
- **Kernel no-clobber publication & safe Text Edit Mode (Workstreams 2–3 — Findings `03`, `05`–`10`, `15`, `20`, `R5`):**
  - Enforced `O_NOFOLLOW` plus ancestor `(st_dev, st_ino)` checks on saves, kernel no-clobber publication (`renameat2` `RENAME_NOREPLACE` / hard-link fallback) on copy/move/upload, and hard-link sibling rename conflict detection (`409`).
  - Hardened Text Edit Mode session isolation (`previewSessionId` bumping on Discard during in-flight save, conflict recovery modal, consistent `binary` flag for late NUL bytes, and registered-only staging path suppression in `DirectoryWatcher`).
- **Atomic 2-pass batch operations, upload reconciliation & fail-loud streaming (Workstreams 4–5 — Findings `11`–`14`, `16`–`19`, `21`–`24`, `34`–`36`, `41`–`42`, `R2`, `R3`):**
  - Enforced strict POSIX `/` separators in uploads (`X-TFB-Filename`, multipart `filename`, `empty_dirs`), validating every `empty_dirs` entry for literal `\` before mutating disk (`400 Bad Request`).
  - Hardened `plan_move_operations()` / `plan_copy_operations()` (order-independent overlap, duplicate, and nested-FIFO Pass-1 rejection), `copy_tree_staged()` auto-rename on existing folders, `ChunkedStreamWriter.abort()` fail-loud archive streaming after `preflight_archive_items()`, active-transfer watchdog wrapping (including releasing `_end_transfer()` before archive preflight `403`/`404` and `HEAD` responses), `BrokenPipeError`-safe WS broadcast/accounting in batch `finally:` blocks, target-parent WS broadcasts for nested uploads, and honest `dir_results` rendering on partial `409` responses.
- **Incremental search, watcher freshness, lossless Diff/patch & 53-bit Hex (Workstreams 6–7 — Findings `25`–`33`, `46`–`47`, `R4`, `R6`):**
  - Rewrote `search_entries()` to stream `os.scandir()` incrementally with `include_hidden` pruning before `limit` and cooperative soft `max_seconds` deadlines; wired `AbortController` recursive search, WS reconnect reconciliation, and hidden-by-filter disclosures (`#bulk-hidden-badge` sibling pill, Delete confirm hint, Move/Copy picker subtitle).
  - Forwarded Linux `inotify` events past coarse `("large", ...)` snapshots (`> 2,000` entries) while preserving exact snapshot suppression on smaller directories; surfaced polling `watch_freshness: "uncertain"` via `/_tfb/api/list` and WS `watch_status` (live-refreshed in `set_client_watch()` on same-path re-subscription) and `.sync-status.uncertain`.
  - Added single-fd diff stability checks, `rev_a`/`rev_b` gap-slice preconditions (`409 file_changed`, matching `v1:file:` 7-colon content revisions), bare `CR` and `lossy_decode` detection, whole-file `verdict` (`"different"` on truncated diffs even when the compared window matches while keeping v2.2.1 window-level `text_identical`), strict `patch_exportable` gating in backend and UI (blocking `ignore_ws`, mismatched/`CR`/`Mixed` EOL, and UTF-8 BOM on either side), `trailing_nl_hunk` (including when `hunks` is non-empty and EOF sits in `gap_after`), lossless unified `.patch` export (per-side EOLs, `\ No newline at end of file`, grouped `-/+`, tab-terminated whitespace paths), and Unicode code-point intraline marks.
  - Enforced RFC 9110 strong `If-Match` (`412 Precondition Failed` with current `ETag`) on file downloads/previews ahead of `If-None-Match` / `If-Range`, and upgraded Hex Mode to 53-bit-safe dynamic-width offsets, `BigInt`-validated `Go to offset`, and `If-Match`/`ETag` pinning with a `Reload` control.

### Fixed
- Resolved all Wave 1–3 QA defects (`DEF-v2.2.4-01` through `DEF-v2.2.4-19`) across editor session isolation, hard-link sibling rename, unregistered `.tfb-tmp-*` watcher events, raw-key move preconditions, late-NUL preview flags, `empty_dirs` pre-validation, whitespace `428` preconditions, copy auto-rename, move overlap/duplicate validation, `createEmptyDirs` error payloads, disconnect `active_transfers` leaks, nested-upload broadcasts, Pass-1 nested FIFO copy checks, Diff UI patch-export gating, `gap_after` trailing-NL and `None <-> CRLF` patch round-trips, truncated diff verdicts/UI labels, same-path polling freshness refresh, BOM patch gating, and `>1 MiB` gap-slice `v1:file:` revision checks.

### Governance & Budgets
- Registered Human-approved bounded budget-ceiling waivers `WAIVER-v2.2.4-01` (`310 / 108 / 58 KiB`) and `WAIVER-v2.2.4-02` (`360 / 124 / 64 KiB` = `368,640 / 126,976 / 65,536 B`) in `docs/waivers.json` and `docs/architecture/budgets.json`, plus `max_values`/`min_values` enforcement in `scripts/check_guardrails.py`.
- Archived `docs/upgrade-v2.2.3.md` verbatim to `docs/archive/upgrade-v2.2.3.md` and published `docs/upgrade-v2.2.4.md`.

### Tests & Documentation
- **Independent Test PRs (`test -> dev`, Merge Commit `--no-ff`):** PR `#17` (Wave 1b, `DEF-v2.2.4-01..05`), PR `#18` (Wave 1d, strict `428`/`\` + `DEF-v2.2.4-06..07`), PR `#19` (Wave 2b, `DEF-v2.2.4-08..13` + Witness `23`), and PR `#20` (Wave 3b, `DEF-v2.2.4-14..19` + Witness `47`), expanding the suite to **`193` tests (`41` E2E, `26` framework self-tests, `0 skipped`)**.
- **Release sync (Phase 6a):** Synchronized `VERSION`, `src/tfb/config.py`, and `src/tfb/http_handler.py` docstring to `2.2.4`; rebuilt `file_browser.py` (`359,765 B` / `351.3 KiB` disk, `7,875` lines, `117,550 B` / `114.8 KiB` `gzip -9` wire; cold shell `59,771 B` / `58.4 KiB` gzipped; plain shell `230,000 B` / `224.6 KiB`); regenerated and visually verified all 4 `1280×800` screenshots in `docs/screenshots/`; updated `README.md`, `docs/design.md`, `docs/architecture/*.md`, and `docs/upgrade-v2.2.4.md`.

## [2.2.3] - 2026-12-27

### Changed / Refactored
- **Backend flat modularization (`src/tfb/http_*.py`):**
  - Split `src/tfb/http_handler.py` into 6 flat sibling modules matching `scripts/build.py`'s single-file namespace (`http_base.py`, `http_api_read.py`, `http_api_write.py`, `http_transfer.py`, `http_upload.py`, and `http_handler.py`), expanding `MODULE_ORDER` to `16` bundled modules (`19` total `.py` files under `src/tfb/`).
  - Retained `FileBrowserHandler`, `_route_get`, and `_route_post` directly inside `src/tfb/http_handler.py` to preserve `EndpointSecurityMatrixTests` AST verification, and kept all `/_tfb/*` behavior and security guard ordering identical (including the read-only-safe `POST /_tfb/api/archive` exception at `src/tfb/http_handler.py:161-166`).
- **Shared static asset manifest (`src/tfb/static/manifest.json`):**
  - Added canonical `schema_version: 1` `manifest.json` declaring exact ordered `css` and `js` arrays shared identically by `src/tfb/assets.py` (dev mode cache invalidation) and `scripts/build.py` (mandatory post-Phase 3b, with sorted-glob fallback removed).
- **Frontend CSS & JS modularization (zero cross-file forward references):**
  - Split `3` CSS files into `9` semantic stylesheets (`css/tokens-base.css`, `css/layout-header.css`, `css/view-table.css`, `css/view-card.css`, `css/dnd-marquee-dock.css`, `css/modals-base.css`, `css/preview-image-exif.css`, `css/preview-hex.css`, `css/diff-modal.css`) preserving exact selector cascade order, Light/Dark parity, `360px` mobile zero horizontal overflow, and `prefers-reduced-motion: reduce`.
  - Split `9` JS files into `20` topologically ordered semantic IIFE modules (`js/core.js` through `js/events-boot.js`), eliminating all `18` cross-file JS forward references (`0` remaining) using minifiable IIFE-local late-bound callback slots in `js/core.js` and deduplicating `localStorage` access (`lsGet`/`lsSet`).
- **Zero user-facing behavior changes & zero budget waivers:** All runtime code remains 100% Python standard library with zero external CDN or outbound calls. Rebuilt `file_browser.py` (`259,335 B` / `253.3 KiB` disk, `5,693 lines`, `96,035 B` / `93.8 KiB` `gzip -9` wire; cold shell `52,992 B` / `51.8 KiB` gzipped; plain shell `207,658 B` / `202.8 KiB`) stays strictly below every untouched ceiling in `docs/architecture/budgets.json` (wire `-37 B` and cold shell `-26 B` vs. `v2.2.2`).

### Governance & Guardrails
- **Phase 1 & Phase 3b isolated Governance commits:**
  - Updated `scripts/build.py` (`MODULE_ORDER`, mandatory `manifest.json` loader), `scripts/check_guardrails.py` (manifest schema/orphan coverage and unconditional zero cross-file JS forward-reference check), and `scripts/check_test_integrity.py` (`manifest.json` classified under `is_runtime_source_path()`, single `E2EBaseCase` skip/listener guard, relocated 5 console-error baseline IDs).
  - Registered Human-approved `WAIVER-v2.2.3-01` (`test-rename`) in `docs/waivers.json` covering the Playwright E2E suite split.
  - Updated all scoped `<dir>/AGENTS.md` catalogs (keeping `src/tfb/static/AGENTS.md` at `3,669 B <= 6,000 B` and `tests/AGENTS.md` at `5,057 B <= 6,000 B`).

### Tests & Documentation
- **Independent Test PR #14 (`test -> dev`, Plan A decoupling):** Decoupled 3 hardcoded legacy static asset paths in `tests/` to read dynamically from `src/tfb/static/manifest.json` and added manifest parity, validation, guardrail, and flat mixin tests.
- **Independent Test PR #15 (`test -> dev`, E2E modularization):** Split `tests/test_e2e_browser.py` into `tests/e2e_harness.py` (`E2EBaseCase` holding the single Playwright skip decorator) plus 4 domain-focused suites (`test_e2e_core_layout.py`, `test_e2e_crud_upload.py`, `test_e2e_views_dnd.py`, `test_e2e_preview_diff.py`), added Phase 3b guardrail self-tests, and verified LIFO temp-dir teardown (`118` tests, `24` E2E, `25` framework self-tests, `0 skipped`).
- **Release sync:** Synchronized `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py` docstring, rebuilt `file_browser.py`, regenerated and visually inspected all 4 `1280×800` screenshots in `docs/screenshots/`, and updated `README.md`, `docs/README.md`, `docs/design.md`, `docs/architecture/*.md`, and `docs/upgrade-v2.2.3.md`.

## [2.2.2] - 2026-12-27

### Added
- **Living Documentation Architecture & Governance Registries (`docs/`):**
  - Added `docs/README.md` (master index, task-routing guide, Information Ownership Table, and `docs/screenshots/` catalog), 6 subsystem specs under `docs/architecture/` (`overview.md`, `backend-and-api.md`, `frontend-ui.md`, `security-model.md`, `build-and-budget.md`, `dev-test-workflow.md`), machine-readable `docs/architecture/budgets.json` (artifact ceilings, Antigravity byte/line caps, and test floors), and `docs/waivers.json` (canonical Human-approved exception registry).
  - Archived 5 historical plan/upgrade docs verbatim into `docs/archive/` (`improvement-plan.md`, `upgrade-v2.1.0.md`, `upgrade-v2.1.3.md`, `upgrade-v2.2.0.md`, `upgrade-v2.2.1.md`) and slimmed `docs/design.md` into a stable permanent entry point.
- **Zero-Duplication Dual-Layer Scoped Rules (`AGENTS.md`, `.agents/rules/`):**
  - Added 5 single-source directory guides (`src/tfb/AGENTS.md`, `src/tfb/static/AGENTS.md`, `tests/AGENTS.md`, `scripts/AGENTS.md`, `docs/AGENTS.md`) paired with 6 flat `.agents/rules/*.md` `trigger: glob` thin wrappers (`@[label](path)` inline includes plus `agent-framework.md`).
- **Modern `.agents/skills/` Workflow Runbooks (6 Skills + 4 Templates):**
  - Added `verify-project`, `dev-feature` (with `references/handoff-manifest.md`), `independent-testing` (with `traceability-matrix.md`, `defect-report.md`, `evidence-report.md`), `release-version`, `regenerate-screenshots`, and `maintain-docs`.
- **Anti-Erosion Tooling Scripts, Native Hooks & CI (`scripts/`, `.agents/hooks.json`, `.github/`):**
  - Added pure-stdlib `scripts/check_guardrails.py`, 5-mode `scripts/check_test_integrity.py` (`static`, `dev-diff`, `test-diff`, `dev-provenance`, `governance-audit`), programmatic `scripts/verify.py` (custom `unittest.TestResult`, exact AST test-ID set inclusion, symlink-overlay `--run-from-ref`, JSON receipts), deterministic Playwright `scripts/generate_screenshots.py`, and Antigravity `SessionStart`/`PreToolUse` `scripts/guard_hook.py` registered in `.agents/hooks.json`.
  - Added `.github/workflows/ci.yml` (`verify-full`, `integrity-audit` with PR source-branch gate & Git DAG provenance, and per-commit `governance-audit`), `.github/CODEOWNERS`, and `.github/pull_request_template.md`.
- **Independent Test Suite Additions (Phase 5 PR #11 on permanent `test` branch):**
  - Added `tests/test_agent_framework.py` (22 self-tests covering guardrails, all 5 integrity modes, live `.agents/hooks.json` execution from `cwd=.agents/`, and strict `verify.py` enforcement).
  - Added the canonical `/_tfb/*` `EndpointSecurityMatrixTests` in `tests/test_ws_security_cli.py` (verifying auth, CSRF, read-only, confinement, and the `POST /_tfb/api/archive` read-only-safe exception) and Playwright zero-outbound-network request guard in `tests/test_e2e_browser.py` (`24` E2E tests total).

### Changed / Documentation
- **Zero functional or runtime code changes:** Runtime logic (`src/tfb/*.py`), HTML, CSS, JS, and `scripts/build.py` remained strictly frozen (runtime code modularization is deferred to `v2.2.3`). Only version strings in `VERSION`, `src/tfb/config.py`, and `src/tfb/http_handler.py` docstring were synchronized (`2.2.1` -> `2.2.2`), and `file_browser.py` was deterministically rebuilt (`ShellAsset.plain` differs strictly in `v2.2.1` -> `v2.2.2`).
- **4-role governance & permanent 3-branch workflow (`main`, `dev`, `test`):** Replaced the single-`dev` workflow in root `AGENTS.md` with mathematically disjoint path ownership, Two-Pass separated Dev/Test conversations, Merge-Commit-only PRs, and `.gitignore` hygiene (`.agents/teamwork/`, `.agents/scratch/`, `.agents/*.local.*`).
- **Hardened `package.json` & decoupled `tests/`:** Upgraded `package.json` scripts to `python3 -BP` (keeping `devDependencies` strictly pinned to `esbuild@0.28.2`); decoupled hardcoded version/budget strings across `tests/__init__.py`, `tests/helpers.py`, `tests/test_fs_multipart.py`, `tests/test_frontend_build_and_http.py`, and `tests/test_e2e_browser.py` (total suite: `113` tests, `0 skipped`).
- Regenerated and visually inspected all 4 `1280×800` screenshots in `docs/screenshots/` via `scripts/generate_screenshots.py` against the rebuilt `v2.2.2` bundle (`file_browser.py`: `252.1 KB` / `258,196 B` disk, `5,657 lines`, `93.8 KB` / `96,072 B` `gzip -9` wire; cold shell: `51.8 KB` / `53,018 B` gzipped).

## [2.2.1] - 2026-12-26

### Added
- **Google Drive-style Drag & Drop (`src/tfb/static/js/09-boot.js`, `07-uploads.js`, `css/02-layout-table.css`):**
  - Replaced the opaque upload curtain with a non-occluding dashed `#drop-zone` frame and floating `#drop-pill` status badge (`pointer-events: none`) showing exact target folder and Move/Copy action.
  - Added targeted external file drops onto subfolder rows, folder cards, ancestor breadcrumbs, and `#back-btn` (blank-canvas fallback uploads to `state.currentPath`), plus internal single/batch drag-to-move and live `Alt`/`Option`-drag-to-copy with source Move dimming (`.is-drag-source`) vs Copy restore (`.is-drag-copy-source`), compact neutral `setDragImage` drag ghost, unselected single-item drag preserving existing `state.selected`, self-nesting/same-dir validation, `blur`/`dragend` cleanup, and full `--read-only` disabling.
- **List & Card Modes, two-state interaction model & Marquee (`src/tfb/static/js/03-table.js`, `04-menus.js`, `09-boot.js`, `src/tfb/exif.py`, `src/tfb/http_handler.py`):**
  - Added `#view-toggle` (`List` / `Card`, `v` shortcut, `localStorage: tfb_view_v2`) in `.header-row` right of `#address-bar` and left of `ZIP` (crisp white/surface inactive fill vs soft light-blue active tint in Day and Dark themes), with Google Drive-style `Folders` and `Files` sections, `360px` 2-column mobile grid, and zero-shift `.card-header-bar` with joined `.sort-control-group` (`↑ Asc` / `↓ Desc`, compact `↑` / `↓` at `<= 480px`) + `#bulk-bar` overlay.
  - Unified two-state desktop interaction across List and Card views: when `0` items are selected, plain single-click moves `.focused` highlight and range anchor only (never toggles checkboxes or opens `#bulk-bar`); explicit Selection Mode enters via checkboxes, right-click/`···` `Select`/`Deselect`, `Ctrl/Cmd+Click`, `Shift+Click` across `Folders` + `Files`, `Ctrl/Cmd+A`, or Marquee (clearing stale `.focused`), where plain clicks append/toggle items (and touch taps toggle while selecting) and deselecting the last item auto-exits back to browse highlight; document-level blank-click clears selection and focus across header, toolbar, footer, and margins; capture-phase `pointerdown`+`click` dismisses menus/dropdowns even when clicking other rows or checkboxes; `dblclick` opens with zero auto-download; `Enter` opens selected/focused item (intercepting focused `<a class="name-link">` so it opens preview instead of downloading); layered `Esc` clears menus -> Selection Mode -> focus; touch single-tap fallback when unselected; blank-canvas right-click context menu (Card & List); Card Mode `Showing X–Y of N items` scroll-footer parity.
  - Added smart `#bulk-zip-btn` behavior (`Download` raw file for 1 regular accessible file; `Download ZIP` for folders or `>= 2` items).
  - Added lazy `IntersectionObserver` + 4-slot queue (`cardPreviewGen`) loading pure-stdlib EXIF IFD1 JPEG thumbnails via `GET /_tfb/api/thumb` (`ETag`/`304`, `nosniff`, `CSP: default-src 'none'`, `204` fallback to raw `<= 5 MB`), opaque `is-cover` vs alpha `is-contain` + `.has-grid`, and `?snippet=1` (`<= 1,024 B`, `<= 10` lines) text previews on `GET /_tfb/api/text`.
- **Circular Image Gallery navigation & EXIF drawer ergonomics (`src/tfb/static/js/06-preview.js`, `css/03-modals-preview.css`):**
  - Added wrap-around `<`/`>` edge buttons, `#preview-img-counter`, `ArrowLeft`/`ArrowRight` shortcuts, fit-mode touch swipe, race-guarded reloads (`previewImgReqId`), and `<= 8 MB` neighbor preloading in the user's active sort/filter order while preserving fullscreen and open EXIF drawer state.
  - Added optional persisted `Pin`/`Pinned` toggle (`tfb_exif_pin_v2`) in `.exif-header` (off by default; `×` temporarily hides without unpinning) and `.has-exif-open` auto-widening (`min(1320px, 96vw)`) so opening EXIF avoids crowding the image stage.
- **Smart text/binary detection & strictly opt-in Hex Mode (`src/tfb/fs.py`, `src/tfb/http_handler.py`, `src/tfb/static/js/06-preview.js`, `css/03-modals-preview.css`):**
  - Expanded `TEXT_EXTENSIONS`/`TEXT_FILENAMES` (incl. `.pem`, `.crt`, `.key`, `.pub`, `authorized_keys`, `Caddyfile`) and added shared `is_binary_bytes()` (handling `0 B`, `\x00`, ANSI `\x1b`, `> 2%` control bytes, and `8 KB` UTF-8 boundary trimming) reused across `api_text()` and `diff.py`.
  - Known binary extensions (`KNOWN_BINARY_EXTS`) open `#preview-binary-card` with zero network requests (`Download` + `Open Hex Viewer`); unknown extensions probe `api/text` cleanly. Once opened, Hex Mode pages `16 KB` HTTP `Range` chunks with `xxd` `8 + 8` layout, dimmed `00` bytes, synced Hex↔ASCII hover, click/`Shift+Click` selection, `Go to offset`, `Copy Hex`, `0 B`/`416` recovery, and `Text ↔ Hex` / `Image ↔ Hex` toggle.
- **Online File Diff (`src/tfb/diff.py`, `GET /_tfb/api/diff`, `src/tfb/static/js/08-diff.js`, `css/03-modals-preview.css`):**
  - Added pure-stdlib diff engine (`_DIFF_*` prefix) with O(N) common prefix/suffix trimming and `autojunk` scaling for large files, `text`/`binary`/`image` routing (using shared `is_binary_bytes()` and returning `mtime_str` + `preview` in `_diff_file_meta()`), BOM & CRLF/LF/Mixed/None detection, word-level intra-line marks (non-whitespace similarity threshold `0.25`, skipped `> 500` chars), and 3-tier large-file defense (expandable `.diff-gap-row` via colon-delimited `slice_a=S:E&slice_b=S:E` capped at 200 lines, Head/Tail `1 MB`/`15,000`-line bounded diff + SHA-256 `<= 100 MB`, `500`-row progressive render).
  - Added `<dialog id="diff-dialog">` reachable via 2-file `#bulk-diff-btn` (`Diff`), bulk context menu (`Compare files (Diff)`), and single-file `Compare with...` (reusing `#picker-dialog` in `mode: "file"`), featuring a unified `.modal-header` (inline `#diff-summary-bar` verdict pills + `Swap A↔B`/`↻ Reload`, hiding `#diff-toolbar` on non-text diffs to match `#preview-dialog`), explicit `<colgroup>` + `colspan="2"` `.diff-pane-head` Split headers (`[A]`/`[B]` badges, `2px` center divider; matching badges in Unified), Split/Unified (auto-Unified `<= 680px`), single-side copy guard, clickable `#diff-minimap`, `Wrap`, `Ignore spaces`, `[`/`]` hunk jump, `Copy`/`Download .patch`, live WebSocket `#diff-stale-banner`, unified 3-column `.diff-meta-table` for binary/image diffs (`Preview` row 1 for `0px` centerline alignment, soft rose `.is-diff-mismatch` highlights, neutral `Modified` row, per-side SHA-256 `Copy`, `View EXIF` for images, opt-in Hex links), and fullscreen (`f` + 2-stage `Escape`).
- **Text Edit Mode `Cancel` & 3-way unsaved-changes guards (`src/tfb/static/js/01-core.js`, `06-preview.js`, `index.html`):**
  - Added `#preview-cancel-edit-btn` and `#preview-dirty-badge` (`Unsaved`), hid `Head`/`Tail`/`Wrap`/`Copy` while editing, bound `Ctrl+S`/`Cmd+S`, and extended `#confirm-dialog` (`#confirm-alt-btn`, `openConfirmChoice()`) to guard `×`, `Esc` (preserving 1st-`Esc` fullscreen exit), `Cancel`, `Hex`, and `beforeunload`.

### Fixed
- **Zero-jump `#picker-dialog` (`css/03-modals-preview.css`, `src/tfb/static/js/05-picker.js`):** Fixed dialog height (`min(500px, 82vh)`, mobile `min(540px, 88vh)`) and kept `#picker-status` permanently mounted with `.is-empty` so `"Already in this folder"` and folder selection never shift the modal vertically.
- **Zero-shift `#preview-sha-bar` & stable copy buttons (`index.html`, `css/03-modals-preview.css`, `01-core.js`):** Floated `#preview-sha-bar` inside `.preview-content-shell` (`position: absolute`, `0px` push and `0` Image Viewer re-fits), added fixed `min-width` + width-preserving `flashButtonCopied()`, and hardened Tier 1 `copyText()` with `left:0;top:0;width:1px;height:1px;opacity:0;pointer-events:none` and `focus({ preventScroll: true })`.
- **Smooth macOS trackpad & pinch image zoom (`src/tfb/static/js/06-preview.js`):** Replaced fixed `1.15×` wheel steps with `deltaMode`-normalized exponential scaling (distinct pinch vs scroll sensitivity) and non-passive Safari `gesturestart`/`gesturechange` guards.
- **Pre-flight hardening & Phase 6.6 polish fixes:** Fixed `Shift+Click` anchor capture before `clearSelection()`, prevented empty `#row-menu` on `--read-only` broken/escaped symlinks, switched bulk `Clear selection` to in-place `syncSelectionDom()` (preserving Card Mode thumbnail blobs), cleared stale `state.focusedPath` on navigation/recovery/filtering, ensured `openHexForEntry()` returns cleanly from Image Diff back to the Image Viewer, fixed List/Card context menus remaining open on outside row/checkbox clicks via capture-phase dismissal, extended blank-click focus/selection clearing to the entire document (two-step when a menu is open: 1st blank click closes the menu while preserving selection, 2nd clears), canceled pending `searchTimer` when toggling recursive search off (preventing spurious re-renders from detaching open row menus), scoped mobile 4th-column hiding to `#file-table` (preserving File B code column on mobile Split Diff), cleared stale `diffState.data` / hid `#diff-toolbar` with safe text rendering on `loadDiff()` errors, guarded document click/pointerdown `ev.target.closest`, stopped propagation on `_appendMenuButton`, and preset `.has-exif-open` before opening `#preview-dialog`.

### Changed / Documentation
- **Frontend module ordering & size hygiene:** Added `src/tfb/static/js/08-diff.js`, renamed `08-boot.js` -> `09-boot.js`, inserted `"diff.py"` into `scripts/build.py` `MODULE_ORDER`, consolidated shared `.has-grid`, `.preview-modal.is-fullscreen`, `mkEl()`, `entryExt()`, and `parentDirOf()` helpers, replaced the 159-entry `el` map in `01-core.js` with a `[id]` camelCase auto-binder (reclaiming ~`1.4 KB` cold-shell gzip), compacted `06-preview.js`/`08-diff.js` DOM helpers, and updated `tests/test_frontend_build_and_http.py` to the approved single-shell ceilings (`< 270 KB` disk / `< 96 KB` gzip wire / `< 52 KB` cold `ShellAsset.gzip`).
- Expanded unit, HTTP/API (including `is_binary_bytes()` matrix, expanded `preview_kind_for()`, `.pem`/`id_ed25519`/DER `.crt`, CJK `tail=1`, auth, read-only, symlink escape, and edge-branch audit coverage), static DOM guards (`.sort-control-group`, `#sort-dir-btn`, `.sort-dir-label`), and Playwright E2E coverage (LIFO `_make_temp_dir()` teardown safety, PIL-verified JPEG fixture, Selection Mode toggle/auto-exit, capture-phase menu dismissal, two-step document-level blank-click clear, EXIF `Pin` + immediate auto-widen, unified Diff header, reload-error toolbar clearing, mobile Split Diff 4th-column visibility, Split/Image centerline geometry assertions, and `View EXIF`) to 89 tests with `0 skipped`.
- Regenerated and visually inspected all 4 `1280×800` screenshots in `docs/screenshots/` (`main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`, `dark-mode.png`) against the rebuilt `v2.2.1` bundle.
- Synchronized `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `tests/__init__.py`, `tests/test_fs_multipart.py`, `docs/design.md`, `README.md`, `CHANGELOG.md`, and `docs/upgrade-v2.2.1.md` with exact measured metrics (`file_browser.py`: `252.1 KB` / `258,196 B` disk, `5,657 lines`, `93.8 KB` / `96,076 B` `gzip -9` wire; cold shell: `51.8 KB` / `53,018 B` gzipped).

## [2.2.0] - 2026-12-26

### Added
- **Smart descriptive archive filenames (`src/tfb/archive.py`, `src/tfb/http_handler.py`, `src/tfb/static/js/04-menus-actions.js`):**
  - Replaced hardcoded `"selection.zip"` bulk archive names with backend-generated `<context>_<items>_<YYYYMMDD-HHMM>` basenames via `build_archive_basename()` (with `_ARCHIVE_*` sanitizers, order invariance, common-parent context for recursive search, `+{k}more` compaction, and `<= 80`-char cap).
  - Emitted dual `Content-Disposition` headers (`filename="..."` ASCII fallback + RFC 5987 `filename*=UTF-8''...`) across `.zip`, `.tar`, and `.tar.gz` responses; frontend parses the header directly and preserves original names on single-item downloads.
- **Google Drive-style interactive Move/Copy picker & atomic 2-pass validation (`src/tfb/fs.py`, `src/tfb/http_handler.py`, `src/tfb/static/index.html`, `src/tfb/static/js/05-picker.js`):**
  - Added `<dialog id="picker-dialog">` with click-to-select, dblclick/`›` folder entry, breadcrumb navigation, `Ctrl+L` inline path editing, inline `+ New folder` with auto-selection, self-nesting / same-dir / live conflict indicators, dialog-scoped keyboard navigation (`ArrowDown`/`ArrowUp`/`ArrowRight`/`Backspace`), layered `Escape`, and fixed `"Moved"` / `"Copied"` grammar.
  - Added atomic 2-pass `plan_move_operations()` and `plan_copy_operations()` so batch conflicts, intra-batch duplicate basenames, self-nesting, or outside-root targets fail before any disk mutation; `api_move()` / `api_copy()` broadcast in `finally` on partial errors.
- **Top-layer modal toast sync, unified copy feedback & `#preview-sha-bar` (`src/tfb/static/js/01-core.js`, `06-preview.js`, `css/03-modals-preview.css`):**
  - Dynamically reparents `#toast-container` (`.in-modal`) into the topmost open `<dialog>` so notifications paint above `::backdrop`, returning it to `#floating-dock` on `close`.
  - Updated `copyText()` to return `Promise<boolean>` and added `WeakMap`-backed green `.is-copied` button feedback (`✓ Copied`), never flashing falsely on Tier 2 read-only prompt fallback.
  - Added dismissible full 64-character `#preview-sha-bar` with monotonic race guard, per-file caching, and automatic invalidation on save or live-sync change.
- **Toggleable `···` row menu & smart right-click context menu (`src/tfb/static/js/04-menus-actions.js`):**
  - Re-clicking the same row's `···` button toggles `#row-menu` closed with synchronized `aria-expanded` and `.menu-open` highlight.
  - Added viewport-clamped `contextmenu` support on file/folder rows: bulk menu when `>= 2` selected and right-clicking a selected row, single-row menu otherwise, `Shift+Right-Click` native passthrough, inputs/preview body untouched, and `--read-only` filtering.
- **On-demand kernel filesystem live watcher (`src/tfb/watcher.py`, `src/tfb/server.py`, `src/tfb/http_handler.py`, `src/tfb/static/js/08-boot.js`):**
  - Added `DirectoryWatcher` using Linux `inotify` via stdlib `ctypes` (0-arg `inotify_init()`, `os.set_inheritable(fd, False)`, `os.set_blocking(fd, False)`, self-pipe wakeup) with automatic `1.5s` `scandir` polling fallback on non-Linux hosts or `ENOSPC`/`EMFILE`.
  - Watches only active client directories plus their ancestor chain (0 watches and 0 CPU when idle), ignores `.tfb-tmp-*` staging files, debounces structural changes (`200ms`), throttles `IN_MODIFY` (`1.0s`), flushes on `IN_CLOSE_WRITE`, suppresses self-mutations race-free via `mark_internal_change()`, skips `external_removed` if root itself vanished, fixes the WS root-prefix match (`msg.path === "/"`), recovers deleted current folders to the nearest surviving parent, and preserves unsaved text in `#preview-editor-textarea`.
- **Custom styled hover popover (`#name-tooltip`):**
  - Single reusable popover for truncated `.name-link`, symlink targets (`→ target`), and truncated `#preview-title` (reparented `.in-modal`), stashing `title` into `data-saved-title` only while shown so rest-state `title` attributes stay intact.
- **Viewport-filling fullscreen preview modal (`#preview-fullscreen-btn`):**
  - Added `.modal-window-controls` (`#preview-fullscreen-btn` + `#preview-close-btn`) with `calc(100% - 76px)` mobile Row-1 header fix, smooth transitions (`prefers-reduced-motion`-aware), `f` shortcut, 1-click `×` close, and 2-stage `Escape` (exit fullscreen -> close) across text, editor, image, video, audio, and PDF previews.
- **Image Viewer Pro & lazy pure-stdlib EXIF drawer (`src/tfb/exif.py`, `GET /_tfb/api/exif`, `src/tfb/static/js/06-preview.js`):**
  - Added flush edge-to-edge `.preview-body.is-image-mode`, GPU `translate3d + scale` zoom (`0.1×–8×`), cursor-anchored wheel zoom, pointer drag-pan, `Fit`/`1:1`/double-click toggle, floating bottom toolbar (no rotate button), toggleable alpha checkerboard (`.has-grid`, smart format default, `g` toggle), and collapsible EXIF drawer (`i` toggle, `Copy GPS`/`Copy all` with `.is-copied` feedback).
  - Added bounded pure-stdlib `src/tfb/exif.py` supporting JPEG, PNG (`eXIf`/`tEXt`), WebP (`VP8X`/`VP8L`/`VP8 ` + `EXIF`), TIFF (`II`/`MM`), and dimension-only GIF/BMP/SVG fallbacks with cycle/bounds/zero-denominator guards, served via auth-guarded, `resolve_browse_path()`-confined `GET /_tfb/api/exif`.

### Changed / Documentation
- **Frontend modularization:** Split monolithic `src/tfb/static/app.css` and `app.js` into ordered `src/tfb/static/css/01-tokens-base.css`–`03-modals-preview.css` and `src/tfb/static/js/01-core.js`–`08-boot.js`, assembled deterministically in both `src/tfb/assets.py` (multi-file `(rel_path, mtime_ns, size)` dev cache) and `scripts/build.py` (`MODULE_ORDER` adds `exif.py` and `watcher.py`).
- Updated `tests/test_frontend_build_and_http.py` (per-module `node --check`, multi-file dev cache invalidation, and approved `v2.2.0` ceilings: `< 210 KB` disk / `< 72 KB` gzip wire / `< 34 KB` cold `ShellAsset.gzip`), `tests/test_edge_cases_and_cli.py`, `tests/test_transfers_archive.py`, `tests/test_http_api.py`, `tests/test_ws_security_cli.py`, and `tests/test_e2e_browser.py` (77 tests, `0 skipped`).
- Regenerated all 4 `1280×800` screenshots in `docs/screenshots/` (`main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`, `dark-mode.png`) against the rebuilt `v2.2.0` bundle.
- Synchronized `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `tests/__init__.py`, `tests/test_fs_multipart.py`, `docs/design.md`, `README.md`, `CHANGELOG.md`, and `docs/upgrade-v2.2.0.md` with exact measured metrics (`file_browser.py`: `197.4 KB` / `202,094 B` disk, `66.9 KB` / `68,510 B` `gzip -9` wire; cold shell: `32.0 KB` / `32,719 B` gzipped).

## [2.1.3] - 2026-12-25

### Added
- **Table-header contextual selection bar (`src/tfb/static/index.html`, `app.css`, `app.js`):**
  - Moved `#bulk-bar` out of `.toolbar-panel` into `#table-shell`, overlaying `<thead>` flush right of sticky `#select-all` (`--check-w`, `39px` `--thead-h` fallback, synchronous `updateTableScrollIndicators()`, `visibility: hidden` on obscured sort/resize controls, seamless `#table-shell.has-selection thead th` tint) for `0px` layout shift.
  - Added single-line narrow-screen compaction (`<= 680px` down to `360px`) via single-span `.bulk-zip-prefix` (`ZIP`), `.bulk-clear-label`/`.bulk-clear-icon` (`×`), `flex-wrap: nowrap`, and single-line ellipsis `#bulk-summary` with full summary in `title`.
- **Google Drive-style collapsible bottom-right upload dock & unified toast stack (`src/tfb/static/index.html`, `app.css`, `app.js`):**
  - Merged `#toast-container` and `#upload-status` into a shared `#floating-dock` (`right: 16px; bottom: 40px; z-index: 35`, `right: 12px` at `<= 480px`, `#toast-container:empty { display: none; }`) so toasts always stack `8px` above the upload tray, clear of single-line `.app-footer` and beneath `#row-menu` (`z-index: 40`).
  - Added expand/collapse tray toggling (`#upload-collapse-btn` + non-button `#upload-header` click guard, `aria-expanded`, `border-radius: 12px` in both states to avoid clipping the `4px` `<progress>` bar, separate WebKit/Moz progress rules, semantic `data-state` colors `uploading`/`done`/`warn`/`error`, vertical `.upload-title-group`, and `prefers-reduced-motion` support).
- **Unified custom confirmation modal (`src/tfb/static/index.html`, `app.css`, `app.js`):**
  - Added `<dialog id="confirm-dialog" class="modal compact-modal">`, `.button.danger-primary`, `.confirm-message { overflow-wrap: anywhere; }`, `openConfirm()` with safe default focus on `Cancel` for destructive actions, unified `close`-event cleanup with re-entrancy guards on both `openConfirm()` and `openPrompt()` (plus `readOnly` support), and `hasOpenModal()` guarding global shortcuts.

### Fixed
- **Honest mixed folder/file selection sizing & footer stats (`src/tfb/static/app.js`, `app.css`):**
  - Centralized selection mutations (`selectEntry`, `deselectPath`, `clearSelection`, `state.selectedMeta`) so filter/search transitions keep metadata and `preserveScroll` refreshes update/prune entries cleanly.
  - Stopped summing partial bytes when folders or unknown-size items (broken/escaped symlinks, `other`) are selected; pure measurable files (including `0 B` empty files) show exact totals while mixed/unknown selections show honest counts with known-file subtotals in `title`.
  - Updated `renderFooter()` to omit `0 B` on folder-only views, label `files: <size>`, classify unknown-size entries under `other`, and lock `.app-footer` to a single line (`~30.4px`) with ellipsis and hover `title`.
- **`#select-all` sync, Shift+Click bounds & dropdown-first `Escape` (`src/tfb/static/app.js`):**
  - Added `syncSelectAllState()` updating both `checked` and `indeterminate` across all selection paths.
  - Clamped Shift+Click range indices to `[0, visible.length - 1]` and reset `lastCheckedIndex` on view/filter/sort/clear changes.
  - Returned a boolean from `closeAllDropdowns()` so `Escape` closes open menus before clearing selection.
- **Upload dock lifecycle & FIFO batch queue (`src/tfb/static/app.js`):**
  - Active-upload `×` idempotently collapses the tray instead of hiding progress and `Cancel`.
  - Hardened `createEmptyDirs(emptyDirs, targetDir, signal)` to honor each batch's captured `targetDir`, check HTTP/JSON errors, and abort cleanly via `AbortController`.
  - Replaced overlapping upload resets with a serialized FIFO queue and session-wide accumulators inside `try/finally`, refreshing only matching directories, fixing empty-folder-only (`1 empty folder created`) and `0 B` regular file summaries (no `"0 B/s avg"`).
- **Zero native browser dialogs (`src/tfb/static/app.js`):**
  - Replaced `window.confirm()` in `deleteEntries()` with contextual `#confirm-dialog` copy (checking `kind === "symlink"` before `is_dir`, checking `kind === "dir"` for bulk recursive hints, and resolving real single-item names on 1-item bulk delete).
  - Replaced `window.prompt()` in `copyText()` with a two-tier plain-HTTP fallback: off-screen `<textarea>` mounted inside the topmost open `<dialog>` (avoiding inert `document.body` when `#preview-dialog` is open) verified via `document.activeElement === ta && document.execCommand("copy")`, falling back to read-only `#prompt-dialog`.

### Changed / Documentation
- Regenerated all 4 `1280×800` screenshots in `docs/screenshots/` (`main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`, `dark-mode.png`) against the rebuilt `v2.1.3` bundle (mandatory per `AGENTS.md`).
- Expanded `tests/test_e2e_browser.py` (global native-dialog guard, `allow_console_errors`, `reduced_motion`, upload-idle close wait fix, `#confirm-dialog` migration, zero layout shift, 4-viewport collision/clipping, `#row-menu` overlap `elementFromPoint`, `700px` horizontal-scroll sticky `#select-all`, dark/light exact colors, indeterminate sync, Shift+Click clamp, honest size/footer matrix, non-blocking FIFO queue & synthetic `drop` empty dirs, and two-tier `copyText()`), plus static guards in `tests/test_edge_cases_and_cli.py` and `test_multipart_upload_empty_dirs_only` in `tests/test_transfers_archive.py`.
- Synchronized `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `tests/__init__.py`, `tests/test_fs_multipart.py`, `docs/design.md`, `README.md`, `CHANGELOG.md`, and `docs/upgrade-v2.1.3.md` to `v2.1.3` with exact metrics (`file_browser.py`: `135.0 KB` / `138,260 B` disk, `46.1 KB` / `47,257 B` `gzip -9` wire; cold shell: `22.4 KB` / `22,898 B` gzipped).
- Updated regression ceilings in `tests/test_frontend_build_and_http.py` to `140 KB` disk / `48 KB` wire / `24 KB` cold shell gzip.

## [2.1.2] - 2026-12-24

### Added
- **Table scroll-overflow cues & visible range (`src/tfb/static/index.html`, `app.css`, `app.js`):**
  - Wrapped `#table-wrap` in `.table-shell` (`#table-shell`) to anchor `pointer-events: none` top/bottom edge fade shadows (`.table-shell::before` / `::after`, toggled via `.can-scroll-up` / `.can-scroll-down`) flush beneath the sticky `<thead>` and clear of vertical/horizontal scrollbars (`--thead-h`, `--vscroll-w`, `--hscroll-h`) with zero overlay obstruction over file rows.
  - Added a `10px` rounded, light/dark-themed thin scrollbar (`::-webkit-scrollbar` with `@supports not selector(::-webkit-scrollbar)` Firefox `scrollbar-width: thin` fallback) so overflow remains clearly discoverable.
  - Added a `requestAnimationFrame`-throttled `O(log N)` binary-search visible-row tracker (`updateTableScrollIndicators()`) displaying `Showing X–Y of N items (...)` in `#footer-stats` only when vertically overflowing (preserving the clean `N items (...)` summary when all entries fit).
- **Manual Light / Dark theme toggle (`src/tfb/static/index.html`, `app.css`, `app.js`):**
  - Added `#theme-btn` with inline Sun/Moon SVG icons in `.header-actions`, switching `:root` (`color-scheme: light`) and `:root[data-theme="dark"]` (`color-scheme: dark`) across custom properties and native controls.
  - Added a lightweight inline `<head>` pre-paint script to eliminate FOUC, persisted explicit selection in `localStorage` (`tfb_theme_v2`), defaulted to OS `prefers-color-scheme`, and listened for live OS `matchMedia` changes when no override is stored.

### Fixed
- **Responsive toolbar bounce at `680px–677px` (`src/tfb/static/app.css`):** Locked `.toolbar` to `flex-direction: column; align-items: stretch;` at `<= 680px` and deferred hiding `.dropdown-prefix` and shrinking `#filter-input` (`220px` → `140px`) to `<= 480px`, eliminating the 2-row → 1-row → 2-row jump across OS fonts and conflict-policy labels.
- **Fixed table column inflation at `<= 680px` (`src/tfb/static/app.css`):** Added `.col-name { width: auto !important; }` alongside hiding `.col-modified` so freed width flows into `Name` while `.col-check` (`38px`) and `.col-actions` (`112px`) remain fixed.
- **Preview modal header wrapping on long filenames (`src/tfb/static/index.html`, `app.css`, `app.js`):** Moved `#preview-close-btn` (`×`) out of `.modal-actions` directly under `.modal-header` (matching `#prompt-dialog` and `#help-dialog`), stacked `#preview-title` above `#preview-meta` inside a `flex: 1 1 0; min-width: 0` container with single-line ellipsis truncation, hover `title` tooltips, and descender-safe `line-height: 1.35`, kept actions and `×` strictly single-row on desktop (`> 680px`), and pinned `×` top-right on Row 1 at `<= 680px` mobile while actions wrap onto Row 2.

### Changed / Documentation
- Refreshed all `1280×800` screenshots in `docs/screenshots/` (`main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`) and added `dark-mode.png` showcasing `v2.1.2`, `#theme-btn` (Sun/Moon icons), table scroll-overflow shadows, thin scrollbar, and `Showing X–Y of N` footer range.
- Added `tests/test_e2e_browser.py` covering real-browser Playwright E2E flows and subprocess integration tests (stdin CLI, dev-mode parity, 2-RTT gzip boot, theme toggle & OS override, `680px`/`480px`/`360px` responsive monotonicity, scroll cues & bidirectional scrollbars, breadcrumb folding & `Ctrl+L` jump, preview modal long-filename header alignment, CRUD/upload/preview/edit/bulk ZIP/filters/sorting/shortcuts, two-tab WebSocket live sync, `--read-only`, and `--token` auth).
- Synchronized `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `tests/__init__.py`, `tests/test_fs_multipart.py`, `docs/design.md`, `README.md`, and `CHANGELOG.md` to `v2.1.2` with exact bundle metrics (`file_browser.py`: `131.0 KB` / `134,114 B` disk, `43.4 KB` / `44,449 B` `gzip -9` wire; cold shell: `19.4 KB` / `19,831 B` gzipped).
- Adjusted the `bundle_gz` regression guard in `tests/test_frontend_build_and_http.py` from `43 KB` to `45 KB` while keeping `file_browser.py` disk (`< 135 KB`) and shell gzip (`< 20 KB`) guards intact.

## [2.1.1] - 2026-12-24

### Added
- **Unified directory address bar (`src/tfb/static/index.html`, `app.css`, `app.js`):**
  - Replaced the standalone Unicode `←` back button and plain `/` path with a unified `32px`-tall address bar aligned with the `ZIP` button.
  - Added crisp inline SVG icons for **Up one folder** (`↑`), **Refresh** (`↻`), **Copy current path**, root home indicator, and breadcrumb chevron separators (`›`).
  - Displayed `root_name` as the root breadcrumb with distinct parent (subtle hover pill) vs. current folder (bold text, `aria-current="page"`) styling.
  - Added smart single-line overflow folding via `ResizeObserver`: collapses intermediate ancestor folders into a `···` floating dropdown (`#crumb-menu`, integrated with `closeAllDropdowns()`) with per-segment ellipsis and `.path.is-tight` fallback for ultra-narrow mobile screens.
  - Added click-empty-space / `Ctrl+L` (`Cmd+L`) inline path edit mode with normalization and Enter-to-jump navigation (documented in the `?` Keyboard Shortcuts modal).

### Fixed
- Eliminated Windows/Segoe UI vertical baseline misalignment on the navigation back arrow and refresh button by switching from Unicode glyphs to `display: block` inline SVGs.
- Prevented breadcrumb flex-shrink slivers at narrow desktop widths by keeping crumbs `flex: 0 0 auto` until intermediate ancestors fold into `···`.
- Clamped `#crumb-menu` to `max-width: calc(100vw - 16px)` with inner item truncation so long folder names stay within `360px` mobile viewports.

### Changed / Documentation
- Refreshed all three `1280×800` screenshots in `docs/screenshots/` (`main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`) to showcase `v2.1.1`, the unified address bar, SVG icons, and the `Ctrl+L` shortcut.
- Synchronized `docs/design.md`, `README.md`, and `docs/upgrade-v2.1.0.md` to `v2.1.1` with exact bundle metrics (`file_browser.py`: `129.0 KB` / `132,062 B` disk, `42.0 KB` / `43,037 B` `gzip -9` wire; cold shell: `17.9 KB` / `18,311 B` gzipped).
- Adjusted the `ShellAsset.gzip` regression guard in `tests/test_frontend_build_and_http.py` from `17 KB` to `20 KB` to accommodate the new address bar UI while keeping `file_browser.py` disk (`< 135 KB`) and gzip wire (`< 43 KB`) guards intact.

## [2.1.0] - 2026-12-24

### Added
- **Build-time frontend compilation (`package.json`, `package-lock.json`, `scripts/build.py`):**
  - Pinned build-time `esbuild@0.28.2` (`devDependencies` only; zero runtime dependencies) compiles and minifies `app.js` (`63,189 B` → `33,955 B`, `-46.3%`) and `app.css` (`21,470 B` → `16,736 B`, `-22.0%`), paired with a stdlib `minify_html()` preserving `<pre>`, `<textarea>`, `<script>`, `<style>`, inline `<svg>`, and quoted attributes (`13,470 B` → `10,016 B`, `-25.6%`).
  - Deterministic `gzip -9 (mtime=0)` + wrapped `base85` embedding (`_EMBEDDED_SHELL_GZIP_B85`) for zero runtime shell-compression CPU in `file_browser.py`.
  - Added `scripts/build.py --stats` to inspect per-module, frontend raw/compiled, shell gzip, and bundle wire sizes.
  - Added `docs/upgrade-v2.1.0.md` documenting design trade-offs, benchmarks, test plan, and the permanent `dev` branch workflow.
- **Asset abstraction & dev caching (`src/tfb/assets.py`):**
  - Introduced immutable `ShellAsset(plain, gzip, etag_plain, etag_gzip)` and `get_shell_asset()` while preserving `render_shell_html()`.
  - Dev mode continues serving unminified `src/tfb/static/*` assets, cached in memory by `(mtime_ns, size)` for instant reload on edits without redundant disk reads or compression.
- **HTTP shell caching & content negotiation (`src/tfb/http_handler.py`):**
  - Added `send_shell_response()` with RFC 9110 `Accept-Encoding: gzip` quality parsing (`q=0` safe), representation-specific ETags (`"<hash>-gz"` vs `"<hash>"`), `If-None-Match` (`exact`, `W/`, comma-separated list, `*`) → `304 Not Modified`, `Cache-Control: no-cache, private`, and `Vary: Accept-Encoding`, enforced strictly after `--token` auth.
  - Added dynamic gzip compression in `send_json()` for responses `>= 1,024 B` when accepted and strictly smaller.
- **Single-request SPA bootstrap:**
  - Added optional `?include_info=1` query parameter to `GET /_tfb/api/list` reusing the single `disk_usage_info(self.root)` call; kept `GET /_tfb/api/info` and default `GET /_tfb/api/list` schemas unchanged.

### Changed
- Enabled `TCP_NODELAY` (`disable_nagle_algorithm = True`) on `FileBrowserHandler` to eliminate HTTP/1.1 keep-alive Nagle / Delayed ACK stalls.
- Updated `src/tfb/static/app.js` bootstrap from serialized `loadInfo().then(() => loadDirectory(...))` to single-call `loadDirectory(..., { includeInfo: true })` with `loadInfo()` fallback.
- Enhanced `scripts/build.py` `_extract_module()` to safely strip function/class docstrings (multi-statement bodies only) and full-line comments from bundled output while keeping `src/tfb/*.py`, top-level bundle header, and readable Python identifiers intact.
- Updated `README.md` Quick Start commands to use `curl --compressed -fsSL` and clarified that zero third-party dependencies applies to runtime only (`docs/design.md`).
- Adopted a unified permanent `dev` branch workflow (`dev` → PR/merge `main` → annotated SemVer tag).

### Performance
- `file_browser.py` disk size: `205.9 KB` (`210,834 B`) → **`126.3 KB` (`129,367 B`, `-38.6%`)**.
- `curl --compressed` bootstrap transfer: `205.9 KB` (unflagged `v2.0.0` README) / `43.6 KB` (`gzip -9`) → **`40.1 KB` (`41,027 B`, `-80.5%` vs unflagged / `-8.1%` vs `v2.0.0` gzip)**.
- Cold-load `GET /` browser wire size: `95.5 KB` → **`15.9 KB` (`16,315 B`, `-83.3%`)**; warm reload: **`0 B` (`304 Not Modified`)**.
- Critical initial SPA boot sequence reduced from **3 sequential RTTs** (2 `disk_usage_info()` calls) to **2 sequential RTTs** (1 `disk_usage_info()` call).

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
