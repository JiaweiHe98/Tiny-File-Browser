# Frontend UI & Responsive Architecture

> **Baseline:** `v2.3.3`  
> **Scope:** Current SPA static asset inventory, subsystem design, responsive/theme invariants, and z-index / top-layer contract.

---

## 1. Static Asset Inventory (`src/tfb/static/`)

| File | Role |
| :--- | :--- |
| `src/tfb/static/index.html` | Unminified SPA HTML shell (includes pre-paint theme bootstrap, unified address bar, List/Card containers, `#floating-dock`, and all 6 `<dialog>` modals) |
| `src/tfb/static/manifest.json` | Canonical `schema_version: 1` manifest declaring exact ordered `css` (9 files) and `js` (20 files) arrays shared by `src/tfb/assets.py` and `scripts/build.py` |
| `src/tfb/static/css/tokens-base.css` | CSS design tokens (Light/Dark palettes), base resets, focus states, and utility classes |
| `src/tfb/static/css/layout-header.css` | Header, unified address bar, breadcrumbs, toolbar, and custom dropdowns |
| `src/tfb/static/css/view-table.css` | Table shell, List table, sticky selection column, scroll cues, and resizable columns |
| `src/tfb/static/css/view-card.css` | Card Mode grid, section headers, joined `.sort-control-group`, and touch rules |
| `src/tfb/static/css/dnd-marquee-dock.css` | Marquee box, Drag & Drop overlay/pill, bulk bar, footer (`tabular-nums` range readout), and floating upload/toast dock |
| `src/tfb/static/css/modals-base.css` | Shared `<dialog>` chrome (neutral `.modal:focus` reset), `#picker-dialog`, and `#confirm-dialog` |
| `src/tfb/static/css/preview-image-exif.css` | Preview modal shell, fullscreen, `#preview-sha-bar`, Image Viewer Pro, Gallery, EXIF drawer, and top-layer tooltips/toasts (`.in-modal`) |
| `src/tfb/static/css/preview-hex.css` | Binary summary card and opt-in `16 KB` Range Hex viewer |
| `src/tfb/static/css/diff-modal.css` | `#diff-dialog`, Split/Unified panes, minimap, `.diff-meta-table`, responsive & reduced-motion media rules |
| `src/tfb/static/js/core.js` | Storage keys (`lsGet`/`lsSet`), shared `state`/`el` bindings (`state.editorPhase`, `state.editorDraftEpoch`, `isEditorActive()`), `MODAL_DIALOGS` stack, neutral `tabindex` dialog focusing in `openDialog()`, `syncToastHost()`, API (`opts.signal`)/dialog/clipboard helpers, `formatApiError()` (structured formatting for `active_operation_in_parent`, `secondary_data_unsupported`, `hard_link_cross_volume_unsupported`, `partial_source_retained`), and minifiable IIFE-local late-bound callback slots (`_hideTooltip`, `_onWsChanged`, `_onWsStatus`, `_onWsReconnect`, `_renderView`, `_renderHeader`, `_scheduleScroll`, `_updateScroll`, `_invalidatePreviewCaches`, `_closeAllDropdowns`, `_teardownCardPreviews`, `_openPreview`) |
| `src/tfb/static/js/tooltip.js` | Singleton `#name-tooltip` hover popover for truncated names, symlink targets, and `#preview-title` (`.in-modal` reparenting) |
| `src/tfb/static/js/theme.js` | Light/Dark theme state, OS `prefers-color-scheme` tracking, and `#theme-btn` toggle |
| `src/tfb/static/js/ws.js` | WebSocket live-sync transport (`syncStatusBadge` displaying `Manual` for large polling folders, `setSyncLive`, `sendWatch`, `connectWebSocket`, `watch_status` & reconnect hook) |
| `src/tfb/static/js/state-selection.js` | Directory loading/filtering, abortable recursive search (`include_hidden`, stale dimming), immutable frozen `state.selectedMeta` (`freezePinnedEntry()`, `resolvePinnedEntry()`), same-inode-aware `reconcileSelection()`, `invalidateSelectedPaths()` (with `{ notify }` option), `formatSelectionSummary()` (hidden-by-filter disclosure), synchronous footer scroll sync, and `syncSelectionDom()` |
| `src/tfb/static/js/breadcrumbs.js` | Breadcrumb rendering, `ResizeObserver` `···` overflow folding, and inline `Ctrl+L` path jump |
| `src/tfb/static/js/marquee-scroll.js` | Mouse-only blank-space Marquee selection, scroll-overflow cues, clamped scroll / Card overscroll compensation, and `O(log N)` footer range tracker |
| `src/tfb/static/js/uploads-core.js` | Mutations (`mkdir`, `rename`, `delete`), concise Force/xattr/hard-link/folder-delete dialogs with clean cancel notices, named bulk Delete prompts, smart `Content-Disposition` bulk archive download, and hardened `copyCurlCommand()` (`mv -n` fallback) |
| `src/tfb/static/js/uploads-queue.js` | Serialized FIFO upload queue, empty-dir creation, abort support, friendly post-send interruption/reconciliation labels (`data-outcome="outcome_unknown"`), silent deselect on self-`Overwrite`, and folder drop traversal |
| `src/tfb/static/js/picker.js` | Fixed-height Google Drive-style `#picker-dialog` (`mode: "folder" \| "file"`) with live conflict/self-nesting validation, inline `+ New folder`, frozen pinned selection resolution, clean escape-hatch cancellation, and named multi-item subtitle with kind counts |
| `src/tfb/static/js/preview-image.js` | Image Viewer Pro (exponential zoom/pan/grid, `cancelDrag()` + `lostpointercapture`/window cleanup, circular Gallery, lazy EXIF drawer with `Pin`) |
| `src/tfb/static/js/preview-hex.js` | Smart binary summary card and opt-in `16 KB` Range-paginated `xxd` Hex viewer |
| `src/tfb/static/js/preview-modal.js` | Preview modal orchestration, fullscreen toggle, floating `#preview-sha-bar`, concise notices, and explicit `editorPhase` FSM (`viewing \| editing \| saving \| conflict \| reloading`) + monotonic `editorDraftEpoch` with locked `"reloading"` state |
| `src/tfb/static/js/diff-render.js` | Pure diff DOM rendering for Split/Unified panes, contiguous changed-row block navigation, gap expansion, minimap, and aligned binary/image `.diff-meta-table` |
| `src/tfb/static/js/diff-modal.js` | `#diff-dialog` lifecycle, reload/swap controls, `.patch` copy/download, fullscreen, and live WS stale banner |
| `src/tfb/static/js/dnd.js` | Google Drive-style external & internal Drag & Drop coordinator (`#drop-zone`, `#drop-pill`, Move/Copy ghost), frozen drag-item pinning (`internalDragItems`), and clean escape-hatch cancellation |
| `src/tfb/static/js/menus.js` | Toggleable `···` `#row-menu` with frozen entry capture in `openRowMenu()`, single/bulk (`Move to...`/`Copy to...`)/blank-canvas context menus, clean single-line Upload `Overwrite` option, and unified `.tfb-dropdown` controller |
| `src/tfb/static/js/card-render.js` | Google Drive-style `Folders`/`Files` Card Mode grid and lazy `IntersectionObserver` thumbnail/snippet queue |
| `src/tfb/static/js/table-render.js` | List table rendering, sticky check column, resizable columns, and shared view dispatch |
| `src/tfb/static/js/events-boot.js` | Global event & shortcut wiring, capture-phase outside-click menu dismissal, and strictly 2-RTT bootstrap |

All JS modules are concatenated in the topological order declared in `src/tfb/static/manifest.json` into a single `"use strict"` IIFE closure (both in `src/tfb/assets.py` dev mode and `scripts/build.py` bundles), with **`0` cross-file forward references** (enforced unconditionally by `scripts/check_guardrails.py`). Mutual lifecycle callbacks across layers use minifiable IIFE-local `let` slots declared in `js/core.js`.

---

## 2. Subsystems (Current State)

### 2.1 Header, Unified Address Bar & Breadcrumbs
- Single `32px`-tall `#address-bar` aligned with the `ZIP` button, `#view-toggle` (white inactive fill vs. soft light-blue active tint across Light/Dark themes), and `#theme-btn` (inline Sun/Moon SVGs).
- Displays `root_name` as the root breadcrumb with distinct parent (hover pill) and current folder (`aria-current="page"`) styling and descender-safe line height.
- `ResizeObserver`-driven single-line folding collapses intermediate ancestors into a `···` dropdown (`#crumb-menu`, viewport-clamped for `360px` mobile); clicking empty bar space or pressing `Ctrl+L` / `Cmd+L` opens inline path jump editing.

### 2.2 Responsive Toolbar, List View & Card View
- **Two-stage monotonic narrow breakpoints:**
  - `<= 680px`: `.toolbar` locks to `flex-direction: column; align-items: stretch;`, `.col-modified` hides, and `.col-name` absorbs freed width (`table-layout: fixed; width: 100%`).
  - `<= 480px`: `.dropdown-prefix` hides, `#filter-input` narrows, and Card Mode's `.sort-dir-label` compacts to `↑` / `↓`.
- **List Mode & Card Mode (`#view-toggle`, `v` shortcut, `localStorage: tfb_view_v2`):**
  - Card Mode displays Google Drive-style `Folders` and `Files` sections (`360px` 2-column mobile grid) with a zero-shift `.card-header-bar` and joined `.sort-control-group`.
  - Lazy `IntersectionObserver` + 4-slot concurrency queue loads pure-stdlib IFD1 thumbnails (`GET /_tfb/api/thumb`) with `<= 5 MB` raw fallback and `?snippet=1` text cards, applying `is-cover` (opaque photos) vs. `is-contain` + `.has-grid` (alpha/SVG assets).
- **Scroll cues & footer range:** `.table-shell` renders `pointer-events: none` top/bottom fade shadows synchronized via `--thead-h`, `--vscroll-w`, and `--hscroll-h`, paired with cross-browser thin visible scrollbars and a synchronous-on-render / `requestAnimationFrame`-throttled-on-scroll `O(log N)` binary-search tracker updating `#footer-stats` (`font-variant-numeric: tabular-nums`) with clamped scroll bounds and Card overscroll compensation. `Showing X–Y of N items` stays visible whenever the view is scrollable (`sh > ch + 2`) and hides when all items fit.

### 2.3 Two-State Interaction, Selection Mode, Marquee & Drag & Drop
- **Desktop two-state model (shared across List & Card):** Single-click moves `.focused` highlight only; Selection Mode is entered explicitly via checkbox, right-click/`···` `Select`, `Ctrl/Cmd+Click`, `Shift+Click`, `Ctrl/Cmd+A`, or mouse-only blank-space Marquee (`#marquee-box`), auto-exiting when count hits `0`. Double-click or `Enter` opens items (no unsolicited download). Touch viewports keep single-tap opening with visible checkboxes.
- **Zero-shift `#bulk-bar` & immutable `PinnedSelection`:** Overlays `thead` right of `th.check-cell` (or `.card-header-bar` in Card Mode) with `0px` layout shift. `state.selected` remains `Set<path>` while `state.selectedMeta` stores `Object.freeze({...})` snapshots created by `freezePinnedEntry()`. Mutations (`Delete`, `Rename`, `Move`, `Copy`, DnD, Picker, single-row `openRowMenu()`) strictly read frozen snapshots via `resolvePinnedEntry(path)` and never silently rebind to live `state.entries`/`state.searchEntries`. On `loadDirectory()`, `runRecursiveSearch()`, WS sync, and manual Refresh, `reconcileSelection()` keeps entries matching `(kind, rev)` or the same `(kind, dev, ino)` inode (refreshing `selectedMeta`), auto-deselects vanished/type-changed/replaced items with a warning toast naming invalidated items (first 3 + `+N more`), and `invalidateSelectedPaths(..., { notify: false })` silently deselects items replaced by the user's own `Overwrite` upload. Bulk bar uses `state.selectedMeta` for honest byte summaries (never partial sums when folders or unknown-size entries are selected), discloses counts hidden by active filters/toggles (also in Delete and Move/Copy dialogs alongside named items — first 3 + `+N more` — and kind counts `files`, `folders`, `symlinks`), and shows `Download` for a single regular accessible file vs. `Download ZIP` otherwise. Multi-selection `POST /_tfb/api/archive` ZIP downloads buffer chunks into an in-memory browser `Blob` (bounded by available browser RAM/storage; large trees should use folder `GET /_tfb/archive/...` links) and switch the button to `Cancel ZIP` (`AbortController`) while streaming.
- **Layered dismissal:** Capture-phase outside-click closes open menus/dropdowns first; document-level blank clicks clear selection and focus on the next click; `Escape` unwinds modals -> menus -> Selection Mode -> focus.
- **Google Drive Drag & Drop:** Non-occluding dashed `#drop-zone` frame and floating `#drop-pill` support targeted external uploads and internal single/batch Move (`.is-drag-source` dim) or live `Alt`-Copy (`.is-drag-copy-source` restore, neutral `setDragImage` ghost) across folder rows, cards, breadcrumbs, and `#back-btn`. Unselected single-item drags preserve `state.selected`. Disabled in `--read-only`. Canceling Force Move, `secondary_data_unsupported`, or `hard_link_cross_volume_unsupported` dialogs emits a neutral cancellation notice (`Move canceled` / `Copy canceled` or partial count) and refreshes silently when needed.

### 2.4 Menus, Custom Dropdowns & Interactive Picker
- Zero native `<select>` elements anywhere: all selectors use `.tfb-dropdown`. The Upload conflict policy selector (`#conflict-dropdown.is-overwrite`) keeps a clean single-line `Overwrite` option matching `Rename` and `Skip`, highlighting the trigger in amber with a concise tooltip (`Upload conflict policy: Overwrite replaces existing files`) and no warning toast on selection.
- Re-clicking `···` toggles `#row-menu` closed (`aria-expanded`, `.menu-open`); `openRowMenu()` captures a frozen entry snapshot for single-row actions. Single-item and bulk context menus label actions `Move to...` and `Copy to...` (compact `#bulk-bar` buttons keep `Move`/`Copy` with `title="Move to..."`/`title="Copy to..."` for `360px` mobile width). Right-clicking rows, cards, or blank canvas opens viewport-clamped single/bulk/canvas context menus (`Shift+Right-Click` native passthrough; `--read-only` guards empty menus on broken/escaped symlinks).
- Fixed-height `<dialog id="picker-dialog">` (`min(500px, 82vh)`, mobile `min(540px, 88vh)`) mounts `#picker-status.is-empty` permanently for zero vertical jump, renders a named multi-item subtitle with kind counts, supports `mode: "folder" | "file"` (reused by Move/Copy and Diff `Compare with...`), inline `+ New folder`, `Ctrl+L` path jump, keyboard navigation, clean escape-hatch dialog cancellation, and live conflict/self-nesting/same-dir validation backed by 2-pass atomic server checks.

### 2.5 Preview Modal, Image Viewer Pro, Gallery, Hex & Text Edit
- **Header & fullscreen:** `#preview-close-btn` sits directly under `.modal-header` alongside `#preview-fullscreen-btn` (`f` shortcut, 2-stage `Escape`). Desktop keeps a single-row header; `<= 680px` pins title + controls on Row 1 and wraps `.modal-actions` cleanly to Row 2.
- **Floating SHA-256 bar:** `#preview-sha-bar` floats (`position: absolute`) inside `.preview-content-shell` (`0px` shift, `0` Image Viewer re-fits) with fixed-width copy buttons and `preventScroll: true` clipboard fallback.
- **Image Viewer Pro & circular Gallery:** `deltaMode`-normalized exponential cursor-anchored zoom (Safari `gesture*` guarded), drag-pan with `cancelDrag()` (never firing touch swipe), `lostpointercapture`, mouse `(ev.buttons & 1) === 0` release guard, and `window` `blur`/`pointerup` cleanup unregistered in `teardownImageViewer()`, `Fit`/`1:1`/dblclick, alpha checkerboard (`g`), circular `<`/`>` Gallery (`←`/`→`, swipe, `<= 8 MB` neighbor preload) preserving fullscreen and EXIF drawer, and lazy auth-guarded EXIF drawer (`i`) with persisted `Pin` (`tfb_exif_pin_v2`) and `.has-exif-open` auto-widen (`min(1320px, 96vw)`).
- **Smart text/binary detection & opt-in Hex Mode:** Known text configs/keys (`.pem`, `.crt`, `.key`, `.pub`) and unknown text probes open directly as text. Known binary extensions open zero-request `#preview-binary-card`. Hex Mode is strictly opt-in, pulling `16 KB` Range-paginated `xxd` `8 + 8` chunks with 53-bit-safe dynamic-width offsets (`BigInt`-validated `Go to offset`), ETag tracking during paging (showing `File changed on disk — click Reload to refresh.` on `412` or ETag mismatch, without an alarmist weak-validator banner when opening normal `> 2 MiB` files), synced Hex/ASCII hover, `Copy Hex`, and `Text <-> Hex` / `Image <-> Hex`.
- **Dirty-guarded Text Edit Mode & Editor FSM:** Driven by an explicit `state.editorPhase` (`"viewing" | "editing" | "saving" | "conflict" | "reloading"`) and monotonic `state.editorDraftEpoch`. Shows `Cancel` and `#preview-dirty-badge` (`Unsaved`), hides `Head`/`Tail`/`Wrap`/`Copy`, binds `Ctrl+S` / `Cmd+S`, displays concise user-friendly notices (`Non-UTF-8 file — read-only preview.`, `Mixed line endings — read-only preview.`, `File was modified externally.`, `Saved — you have newer unsaved edits`), and guards `×`/`Esc`/`Cancel`/`Hex`/`beforeunload` via 3-way `#confirm-dialog` (`openConfirmChoice()`). Entering `"reloading"` visibly locks `#preview-editor-textarea` (`readOnly = true`, `aria-busy="true"`, `.is-reloading`), disables Save/Cancel, and blocks `Ctrl+S`/`Cmd+S`. Reload completion verifies `previewSessionId`, `previewViewReqId`, and `editorDraftEpoch === reloadStartEpoch` (re-prompting in `"conflict"` if the draft changed); failed reload restores `"editing"` (or `"saving"`) with `<error> — your unsaved changes are still here.`.

### 2.6 Online File Diff (`#diff-dialog`)
- Entry points: 2-file `#bulk-diff-btn` and single-file `Compare with...` (`picker-dialog` in `mode: "file"`).
- Unified `.modal-header` displays inline `#diff-summary-bar`, `Swap A↔B`, and `↻ Reload` (hiding `#diff-toolbar` on non-text diffs).
- Text diffs provide Split/Unified views (auto-Unified at `<= 680px`), `[A]`/`[B]` badges with `2px` center divider, single-side copy guard, contiguous changed-row block navigation (`1/K..K/K`, keeping `@@` hunk headers intact and disabling `#diff-prev-btn`/`#diff-next-btn` when `total === 0`), 3-tier large-file defense (revision-pinned `slice_a`/`slice_b` + `rev_a`/`rev_b` gap expansion marking stale on `409`, Head/Tail `1 MB`/`15,000`-line bounded diff + SHA-256 `<= 100 MB`, `500`-row progressive rendering), Unicode code-point intraline marks, truthful empty/non-identical verdicts, clickable `#diff-minimap`, guarded `.patch` copy/download (grouped `-/+`, `\ No newline at end of file`, tab-terminated whitespace paths, `trailing_nl_hunk`, CRLF preservation when both sides are CRLF), live WS `#diff-stale-banner`, and fullscreen (`f` + 2-stage `Escape`).
- Binary and image diffs share an aligned 3-column `.diff-meta-table` (row 1 `Preview` for `0px` centerline alignment, soft rose `.is-diff-mismatch`, neutral `Modified` row, per-side SHA-256 copy, `View EXIF` for images, and opt-in Hex links).

### 2.7 Upload Dock, Themed Modals & Cross-Environment Invariants
- `#floating-dock` stacks `#toast-container` (`:empty { display: none; }`) above the collapsible `#upload-status` tray (`border-radius: 12px` in both states, full-width bottom `4px` `<progress>` bar, FIFO queue serialization, minimize-on-close while active, empty-dir creation with captured `targetDir` and abort support). Unsent canceled items display `Canceled`; post-send XHR errors, empty-dir network failures, and malformed `2xx` responses retain `data-outcome="outcome_unknown"` and `data-state="warn"` while displaying friendly copy (`Interrupted` / `Connection lost — check folder` before check, `Saved on server` / `Saved as <name>` / `Not saved` after reconciliation, summary `N interrupted`), triggering directory refresh and best-effort server reconciliation (including server-renamed `stem (N).ext` matches).
- Zero native `window.alert()`, `window.confirm()`, or `window.prompt()` calls; zero `<select>` elements. All prompts/confirmations use themed `<dialog>` modals registered in `MODAL_DIALOGS`, `openModalStack`, `syncToastHost()`, and `hasOpenModal()`. `#preview-dialog`, `#diff-dialog`, and `#help-dialog` use neutral `tabindex="-1"` focus containers (`.modal:focus { outline: none; }`) focused via `dialog.focus({ preventScroll: true })` on open so header buttons are not auto-highlighted while preserving `Tab` and `:focus-visible`. Large polling folders (`> 2,000` items, internal `watch_freshness === "uncertain"` / `.uncertain` hook) show the `Manual` badge and `manual refresh (>2,000 items)` footer suffix. `formatApiError(err)` renders structured backend rejection details for `active_operation_in_parent`, `secondary_data_unsupported` (`failed_paths`/`failed_attrs`), `hard_link_cross_volume_unsupported` (linked groups + Copy hint), and `partial_source_retained` (retained sources + reconciliation hint). `copyCurlCommand()` emits a hardened linkless fallback (`mv -n "$t" "$f" 2>/dev/null && [ ! -e "$t" ]`) with temp cleanup and non-zero exit if a competing creator wins `"$f"`.
- Theme defaults to OS `prefers-color-scheme`, persists in `localStorage` (`tfb_theme_v2`), applies pre-paint to avoid FOUC, and follows live `matchMedia` changes when unset.
- Every UI change must preserve Light/Dark parity, `360px` mobile zero horizontal overflow, `prefers-reduced-motion: reduce`, and `--read-only` compatibility.

---

## 3. Z-Index & Top-Layer Contract

| Layer / Selector | `z-index` / Layer | Notes |
| :--- | :---: | :--- |
| `thead th` / `.card-header-bar` | `5` | Sticky table header (List) or compact select-all + sort bar (Card) |
| `.table-shell::before` / `::after` | `6` | Scroll-overflow edge fade shadows |
| `#marquee-box` | `7` inside `#table-wrap` | Mouse-only blank-space rubber-band rectangle (`position: absolute; pointer-events: none;`) |
| `#bulk-bar` | `8` | Contextual selection bar overlaying header right of `#select-all` (`0px` shift) |
| `th.check-cell` / `.card-check-slot` | `9` | Sticky top-left corner cell (`left: 0; top: 0`) |
| `.preview-img-nav` (`<` / `>`) | `10` inside `.preview-image-stage` | Floating circular Gallery navigation buttons |
| `#preview-sha-bar` | `15` inside `.preview-content-shell` | `position: absolute` floating overlay bar (`0px` shift on `#preview-body`) |
| `#floating-dock` (`#toast-container` + `#upload-status`) | `35` | Bottom-right dock above `.app-footer`, beneath dropdown menus |
| `.dropdown-panel` (`#upload-more-panel`, `#conflict-panel`, `#sort-panel`, `#row-menu`, `#crumb-menu`) | `40` | All dropdowns, `···` toggle menus, and right-click context menus |
| `#name-tooltip` (outside modals) | `45` | Singleton hover popover (`pointer-events: none`) |
| `#drop-zone` | `48` | Non-occluding dashed viewport frame (`pointer-events: none`) |
| `#drop-pill` | `49` | Floating bottom-center target & action badge (`pointer-events: none`) |
| `<dialog class="modal">` (`#preview-dialog`, `#diff-dialog`, `#picker-dialog`, `#prompt-dialog`, `#confirm-dialog`, `#help-dialog`) | Native Top Layer | Above all normal-flow elements; all 6 registered in `MODAL_DIALOGS` |
| `#toast-container.in-modal` | `20` inside topmost open `<dialog>` | Reparented above `::backdrop` and modal content |
| `#name-tooltip.in-modal` | `25` inside topmost open `<dialog>` | Reparented above `::backdrop` and modal content |
