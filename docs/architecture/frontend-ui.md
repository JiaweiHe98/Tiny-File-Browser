# Frontend UI & Responsive Architecture

> **Baseline:** `v2.2.1`  
> **Scope:** Current SPA static asset inventory, subsystem design, responsive/theme invariants, and z-index / top-layer contract.

---

## 1. Static Asset Inventory (`src/tfb/static/`)

| File | Role |
| :--- | :--- |
| `src/tfb/static/index.html` | Unminified SPA HTML shell (includes pre-paint theme bootstrap, unified address bar, List/Card containers, `#floating-dock`, and all 6 `<dialog>` modals) |
| `src/tfb/static/css/01-tokens-base.css` | CSS design tokens (Light/Dark palettes), base resets, focus states, and utility classes |
| `src/tfb/static/css/02-layout-table.css` | Header, address bar, toolbar, List table, Card Mode grid, Marquee box, Drag & Drop overlay, bulk bar, footer, dock, and responsive breakpoints |
| `src/tfb/static/css/03-modals-preview.css` | Shared `<dialog>` styling, Move/Copy/File picker, Preview modal, Image Viewer Pro, EXIF drawer, Hex viewer, and Online Diff modal |
| `src/tfb/static/js/01-core.js` | Storage keys, shared `state`/`el` bindings, `MODAL_DIALOGS` stack, `syncToastHost()`, API helpers, themed `<dialog>` helpers, clipboard copy with `.is-copied` feedback |
| `src/tfb/static/js/02-tooltip.js` | Singleton `#name-tooltip` hover popover for truncated names, symlink targets, and `#preview-title` (`.in-modal` reparenting) |
| `src/tfb/static/js/03-table.js` | Directory loading, recursive search, breadcrumbs, selection state, List/Card rendering, lazy thumbnail/snippet queue, Marquee selection, scroll indicators, resizable columns |
| `src/tfb/static/js/04-menus.js` | Toggleable `···` `#row-menu`, single/bulk/blank-canvas context menus, and unified `.tfb-dropdown` controller |
| `src/tfb/static/js/05-picker.js` | Fixed-height Google Drive-style `#picker-dialog` (`mode: "folder" \| "file"`) with live conflict/self-nesting validation and inline `+ New folder` |
| `src/tfb/static/js/06-preview.js` | Preview modal, fullscreen toggle, floating `#preview-sha-bar`, Image Viewer Pro (zoom/pan/grid/Gallery), lazy EXIF drawer with `Pin`, smart binary card, opt-in `16 KB` Range Hex viewer, dirty-guarded Text Edit Mode |
| `src/tfb/static/js/07-uploads.js` | Mutations (`mkdir`, `rename`, `delete`), smart `Content-Disposition` bulk archive download, `copyCurlCommand()`, FIFO upload queue, empty-dir creation, folder drop traversal |
| `src/tfb/static/js/08-diff.js` | Online Diff modal (`#diff-dialog`), Split/Unified views, 3-tier large-file defense, expandable gaps, minimap, `.patch` copy/download, aligned binary/image `.diff-meta-table`, live WS stale banner |
| `src/tfb/static/js/09-boot.js` | WebSocket live sync, global event & shortcut wiring, capture-phase outside-click menu dismissal, Drag & Drop coordinator, theme toggle, strictly 2-RTT bootstrap |

All JS modules are concatenated in lexicographical order into a single `"use strict"` IIFE closure (both in `src/tfb/assets.py` dev mode and `scripts/build.py` bundles). **18 cross-file forward references** currently exist between earlier and later JS files; refactoring JS/CSS monoliths and introducing a shared asset manifest are deferred to `v2.2.3`.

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
- **Scroll cues & footer range:** `.table-shell` renders `pointer-events: none` top/bottom fade shadows synchronized via `--thead-h`, `--vscroll-w`, and `--hscroll-h`, paired with cross-browser thin visible scrollbars and a `requestAnimationFrame`-throttled `O(log N)` binary-search tracker updating `#footer-stats` to `Showing X–Y of N items` only when overflowing.

### 2.3 Two-State Interaction, Selection Mode, Marquee & Drag & Drop
- **Desktop two-state model (shared across List & Card):** Single-click moves `.focused` highlight only; Selection Mode is entered explicitly via checkbox, right-click/`···` `Select`, `Ctrl/Cmd+Click`, `Shift+Click`, `Ctrl/Cmd+A`, or mouse-only blank-space Marquee (`#marquee-box`), auto-exiting when count hits `0`. Double-click or `Enter` opens items (no unsolicited download). Touch viewports keep single-tap opening with visible checkboxes.
- **Zero-shift `#bulk-bar`:** Overlays `thead` right of `th.check-cell` (or `.card-header-bar` in Card Mode) with `0px` layout shift. Uses `state.selectedMeta` for honest byte summaries (never partial sums when folders or unknown-size entries are selected) and shows `Download` for a single regular accessible file vs. `Download ZIP` otherwise.
- **Layered dismissal:** Capture-phase outside-click closes open menus/dropdowns first; document-level blank clicks clear selection and focus on the next click; `Escape` unwinds modals -> menus -> Selection Mode -> focus.
- **Google Drive Drag & Drop:** Non-occluding dashed `#drop-zone` frame and floating `#drop-pill` support targeted external uploads and internal single/batch Move (`.is-drag-source` dim) or live `Alt`-Copy (`.is-drag-copy-source` restore, neutral `setDragImage` ghost) across folder rows, cards, breadcrumbs, and `#back-btn`. Unselected single-item drags preserve `state.selected`. Disabled in `--read-only`.

### 2.4 Menus, Custom Dropdowns & Interactive Picker
- Zero native `<select>` elements anywhere: all selectors use `.tfb-dropdown`.
- Re-clicking `···` toggles `#row-menu` closed (`aria-expanded`, `.menu-open`). Right-clicking rows, cards, or blank canvas opens viewport-clamped single/bulk/canvas context menus (`Shift+Right-Click` native passthrough; `--read-only` guards empty menus on broken/escaped symlinks).
- Fixed-height `<dialog id="picker-dialog">` (`min(500px, 82vh)`, mobile `min(540px, 88vh)`) mounts `#picker-status.is-empty` permanently for zero vertical jump, supports `mode: "folder" | "file"` (reused by Move/Copy and Diff `Compare with...`), inline `+ New folder`, `Ctrl+L` path jump, keyboard navigation, and live conflict/self-nesting/same-dir validation backed by 2-pass atomic server checks.

### 2.5 Preview Modal, Image Viewer Pro, Gallery, Hex & Text Edit
- **Header & fullscreen:** `#preview-close-btn` sits directly under `.modal-header` alongside `#preview-fullscreen-btn` (`f` shortcut, 2-stage `Escape`). Desktop keeps a single-row header; `<= 680px` pins title + controls on Row 1 and wraps `.modal-actions` cleanly to Row 2.
- **Floating SHA-256 bar:** `#preview-sha-bar` floats (`position: absolute`) inside `.preview-content-shell` (`0px` shift, `0` Image Viewer re-fits) with fixed-width copy buttons and `preventScroll: true` clipboard fallback.
- **Image Viewer Pro & circular Gallery:** `deltaMode`-normalized exponential cursor-anchored zoom (Safari `gesture*` guarded), drag-pan, `Fit`/`1:1`/dblclick, alpha checkerboard (`g`), circular `<`/`>` Gallery (`←`/`→`, swipe, `<= 8 MB` neighbor preload) preserving fullscreen and EXIF drawer, and lazy auth-guarded EXIF drawer (`i`) with persisted `Pin` (`tfb_exif_pin_v2`) and `.has-exif-open` auto-widen (`min(1320px, 96vw)`).
- **Smart text/binary detection & opt-in Hex Mode:** Known text configs/keys (`.pem`, `.crt`, `.key`, `.pub`) and unknown text probes open directly as text. Known binary extensions open zero-request `#preview-binary-card`. Hex Mode is strictly opt-in, pulling `16 KB` Range-paginated `xxd` `8 + 8` chunks with synced Hex/ASCII hover, `Go to offset`, `Copy Hex`, and `Text <-> Hex` / `Image <-> Hex`.
- **Dirty-guarded Text Edit Mode:** Shows `Cancel` and `#preview-dirty-badge` (`Unsaved`), hides `Head`/`Tail`/`Wrap`/`Copy`, binds `Ctrl+S` / `Cmd+S`, and guards `×`/`Esc`/`Cancel`/`Hex`/`beforeunload` via 3-way `#confirm-dialog` (`openConfirmChoice()`).

### 2.6 Online File Diff (`#diff-dialog`)
- Entry points: 2-file `#bulk-diff-btn` and single-file `Compare with...` (`picker-dialog` in `mode: "file"`).
- Unified `.modal-header` displays inline `#diff-summary-bar`, `Swap A↔B`, and `↻ Reload` (hiding `#diff-toolbar` on non-text diffs).
- Text diffs provide Split/Unified views (auto-Unified at `<= 680px`), `[A]`/`[B]` badges with `2px` center divider, single-side copy guard, 3-tier large-file defense (colon-delimited `slice_a`/`slice_b` gap expansion capped at `200` lines, Head/Tail `1 MB`/`15,000`-line bounded diff + SHA-256 `<= 100 MB`, `500`-row progressive rendering), clickable `#diff-minimap`, `.patch` copy/download, live WS `#diff-stale-banner`, and fullscreen (`f` + 2-stage `Escape`).
- Binary and image diffs share an aligned 3-column `.diff-meta-table` (row 1 `Preview` for `0px` centerline alignment, soft rose `.is-diff-mismatch`, neutral `Modified` row, per-side SHA-256 copy, `View EXIF` for images, and opt-in Hex links).

### 2.7 Upload Dock, Themed Modals & Cross-Environment Invariants
- `#floating-dock` stacks `#toast-container` (`:empty { display: none; }`) above the collapsible `#upload-status` tray (`border-radius: 12px` in both states, full-width bottom `4px` `<progress>` bar, FIFO queue serialization, minimize-on-close while active, empty-dir creation with captured `targetDir` and abort support).
- Zero native `window.alert()`, `window.confirm()`, or `window.prompt()` calls; zero `<select>` elements. All prompts/confirmations use themed `<dialog>` modals registered in `MODAL_DIALOGS`, `openModalStack`, `syncToastHost()`, and `hasOpenModal()`.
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
