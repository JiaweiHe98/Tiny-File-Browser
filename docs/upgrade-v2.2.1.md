# Tiny File Browser — v2.2.1 Upgrade Plan & Design Note

> **Status:** Implemented on `dev` (`22e054a`) — Post-Review UX Polish Revision Planned (Baseline `v2.2.0` @ `4af3f41` -> `v2.2.1`)  
> **Branching:** Unified permanent `dev` branch -> PR/merge to `main` -> annotated tag `v2.2.1`  
> **Scope:** Zero-jump Move/Copy picker modal (`#picker-dialog`) + file-pick mode reuse, zero-shift floating `#preview-sha-bar` overlay + stable copy buttons + `preventScroll` clipboard fallback, full Google Drive-style Drag & Drop (non-occluding targeted local uploads + in-UI Move/Copy with live `Alt`/`Option` copy modifier, `.is-drag-source` Move dimming vs `.is-drag-copy-source` Copy restore + compact neutral `setDragImage` drag ghost), two-state desktop interaction model across List & Card modes (single-click focus highlight only; explicit Selection Mode via checkbox / right-click `Select` / `Ctrl`/`Shift+Click` / `Ctrl+A` / Marquee; touch single-tap fallback; zero auto-download on open; smart single-file `#bulk-bar` direct `Download`), `.header-row` `#view-toggle` beside `ZIP` (crisp white inactive surface vs soft light-blue active fill in Day/Dark themes) + Google Drive sectioned Card Mode (joined `.sort-control-group` `Sort: Name ▾ | ↑ Asc` / `↓ Desc`, smart `cover`/`contain` image fit, pure-stdlib lazy `GET /_tfb/api/thumb` IFD1 thumbnails + `?snippet=1` text cards, minimalist card chrome, mouse-only blank-space Marquee box selection, blank-canvas right-click menu), smooth macOS trackpad/pinch & mouse-wheel image zoom, circular Image Gallery prev/next navigation preserving fullscreen/EXIF state, smart text vs binary detection (expanded `TEXT_EXTENSIONS`/`TEXT_FILENAMES` incl. `.pem`/`.crt`/`.key`/`.pub` + shared `is_binary_bytes()` sniffing on unknown extensions; 0 requests on known binary extensions) + strictly opt-in Range-paginated Hex Mode viewer, pure-stdlib online File Diff (`src/tfb/diff.py`, `GET /_tfb/api/diff`, `#diff-dialog`: 2-layer red/green + word-level intra-line highlighting, GitHub-style summary bar + 5-block diffstat + CRLF/LF & BOM notices, 3-tier large-file defense with expandable gaps / Head-Tail `1 MB` bounded diff + full-file SHA-256 / 500-row progressive rendering, Split single-side copy guard, `8px` minimap, aligned vertical 3-column non-text Diff attribute table `.diff-meta-table` with soft rose mismatch highlighting and neutral `Modified` row, `Wrap`, `Ignore spaces`, `Copy`/`Download .patch`, and live WebSocket `Reload` banner), and Text Edit Mode `Cancel` button + dirty indicator + `Ctrl+S`/`Cmd+S` + 3-way unsaved-changes protection.  
> **Runtime Policy:** 100% Python standard library at runtime (zero third-party runtime dependencies; adds two lightweight read-only endpoints `GET /_tfb/api/thumb` and `GET /_tfb/api/diff`, plus optional `?snippet=1` on `GET /_tfb/api/text`); build-time compilation strictly limited to pinned `esbuild@0.28.2` (`devDependencies` only).

---

## 1. Problem Statement & Empirical Baseline (`v2.2.0`)

### 1.1 Verified UX Bugs & Feature Gaps (`v2.2.0`)

Inspection of `v2.2.0` (`4af3f41`) identified nine concrete bugs, ergonomic gaps, and high-value SFTP-replacement upgrades:

1. **Move picker modal vertical jump when items are already in the current folder**
   - Locations: [src/tfb/static/css/03-modals-preview.css](../src/tfb/static/css/03-modals-preview.css#L15-L58), [src/tfb/static/js/05-picker.js](../src/tfb/static/js/05-picker.js#L51-L62), [05-picker.js#L108-L176](../src/tfb/static/js/05-picker.js#L108-L176), [05-picker.js#L329-L354](../src/tfb/static/js/05-picker.js#L329-L354).
   - `#picker-dialog` sizes dynamically to its content (`min-height: 180px; max-height: 320px` on `.picker-list-wrap`) inside a viewport-centered `<dialog>`.
   - [`moveOrCopyEntries()`](../src/tfb/static/js/05-picker.js#L329-L354) hides `#picker-status` on open (`setPickerStatus("")`), then the async `loadPickerDir(startDir)` response triggers [`validatePickerDestination()`](../src/tfb/static/js/05-picker.js#L108-L140), showing `"Already in this folder"` (~`31px` tall) and shifting the centered modal vertically.
   - Single-clicking any subfolder to select/deselect repeatedly toggles `#picker-status` between `hidden` and visible, making rows shift underneath the cursor.

2. **Preview SHA-256 bar pushing content downward & button-width jitter**
   - Locations: [src/tfb/static/css/03-modals-preview.css](../src/tfb/static/css/03-modals-preview.css#L266-L292), [src/tfb/static/js/06-preview.js](../src/tfb/static/js/06-preview.js#L61-L109), [src/tfb/static/js/01-core.js](../src/tfb/static/js/01-core.js#L434-L494).
   - `#preview-sha-bar` sits in normal flex flow above `#preview-body`. Revealing it shifts previewed text down by ~`38px` and triggers the Image Viewer's `ResizeObserver` to re-run `setImageFit()`, causing the image to visibly jump and shrink.
   - Label changes on `#preview-sha-btn` (`SHA-256` -> `Hashing...` -> `✓ Copied`) and `#preview-sha-copy-btn` / `#preview-copy-btn` (`Copy` -> `✓ Copied`) alter button widths and jitter neighboring toolbar buttons (or wrap `#preview-sha-value` on narrow viewports).
   - Tier 1 clipboard fallback in [`copyText()`](../src/tfb/static/js/01-core.js#L463-L478) places its offscreen `<textarea>` at `left: -9999px` and calls `ta.focus()` without `{ preventScroll: true }`.

3. **Drag-and-drop limited to an opaque full-screen overlay uploading only to `state.currentPath`**
   - Locations: [src/tfb/static/js/08-boot.js](../src/tfb/static/js/08-boot.js#L246-L272), [src/tfb/static/js/07-uploads.js](../src/tfb/static/js/07-uploads.js#L173-L188), [src/tfb/static/css/02-layout-table.css](../src/tfb/static/css/02-layout-table.css#L543-L562).
   - `#drop-zone` (`opacity: 0.96`) covers the entire viewport and hides folder rows during drags, preventing targeted drops into specific subfolders, breadcrumbs, or the parent button.
   - [`uploadQueue()`](../src/tfb/static/js/07-uploads.js#L173-L188) hardcodes `targetDir: state.currentPath`, and there is no in-UI drag-to-move / `Alt`-drag-to-copy even though atomic 2-pass [`api_move()`](../src/tfb/http_handler.py#L697-L744) and [`api_copy()`](../src/tfb/http_handler.py#L746-L794) already exist.

4. **Table-only view & non-desktop interaction model (no Card Mode / visual grid previews)**
   - Locations: [src/tfb/static/js/03-table.js](../src/tfb/static/js/03-table.js), [src/tfb/static/index.html](../src/tfb/static/index.html).
   - Image, photo, and document directories require clicking items one-by-one because there is no Google Drive-style Card Mode with lazy thumbnails or text snippets.
   - Desktop List rows currently navigate/preview/download immediately on a single `.name-link` click while row whitespace does nothing, lacking unified desktop file-manager semantics (`click` to focus/highlight, explicit Selection Mode via checkbox / right-click `Select` / `Ctrl`/`Shift+Click`, `dblclick` to open, `Enter`, `Ctrl/Cmd+A`, Marquee box selection, blank-canvas context menu) shared consistently across List and Card views.

5. **Abrupt / overly fast image zoom on macOS trackpads**
   - Location: [src/tfb/static/js/06-preview.js](../src/tfb/static/js/06-preview.js#L448-L452).
   - The `wheel` listener ignores the magnitude of `ev.deltaY` and applies a fixed `1.15×` multiplier whenever `deltaY < 0` (or `1 / 1.15` otherwise). macOS trackpad two-finger scrolls and pinch gestures (`ev.ctrlKey === true`) emit 60–120Hz micro-deltas (`±1..±3 px`), slamming from Fit to `800%` (or `10%`) within ~`0.25s`.

6. **Single-image preview isolation (no Gallery prev/next navigation)**
   - Location: [src/tfb/static/js/06-preview.js](../src/tfb/static/js/06-preview.js#L336-L558).
   - Stepping through multiple photos forces closing `#preview-dialog` and clicking each file row manually, losing fullscreen mode and EXIF drawer state between images.

7. **Unsolicited downloads / dead-end binary preview & no opt-in Hex Mode**
   - Locations: [src/tfb/fs.py](../src/tfb/fs.py#L269-L287), [src/tfb/static/js/03-table.js](../src/tfb/static/js/03-table.js#L504-L538), [src/tfb/static/js/06-preview.js](../src/tfb/static/js/06-preview.js#L568-L573).
   - Unknown/binary files return `preview: None`, so opening them from the list triggers an unsolicited browser download instead of opening a preview modal; forcing `Preview` via `···` displays only `"Binary file detected. Use Download instead."`. Text files also lack an opt-in Hex viewer to inspect BOMs, CRLF/LF endings, or control bytes — while raw Hex data should never load automatically on binary preview open unless explicitly requested.

8. **No online file comparison (Diff)**
   - Locations: [src/tfb/http_handler.py](../src/tfb/http_handler.py), [src/tfb/static/js/04-menus.js](../src/tfb/static/js/04-menus.js), [src/tfb/static/js/03-table.js](../src/tfb/static/js/03-table.js).
   - Comparing two configs, scripts, or logs requires downloading both files locally even though Python's standard library ships `difflib`.

9. **Text Edit Mode missing `Cancel` button & unsaved-changes guard**
   - Locations: [src/tfb/static/index.html](../src/tfb/static/index.html#L163-L172), [src/tfb/static/js/06-preview.js](../src/tfb/static/js/06-preview.js#L150-L158), [06-preview.js#L602-L680](../src/tfb/static/js/06-preview.js#L602-L680).
   - Clicking `Edit` hides `#preview-edit-btn` and leaves only `Save` — there is **no `Cancel` button** to return to read-only preview.
   - `Head`, `Tail`, `Wrap`, and `Copy` remain visible during editing (clicking `Head`/`Tail` immediately discards edits).
   - There is no `Unsaved` dirty badge, no `Ctrl+S` / `Cmd+S` shortcut, and no confirmation prompt when pressing `Esc`, clicking `×`, switching views, or closing the tab with unsaved text changes.

### 1.2 `v2.2.0` Measured Artifact & Regression Guard Baseline

Per [CHANGELOG.md](../CHANGELOG.md#L39) and [tests/test_frontend_build_and_http.py](../tests/test_frontend_build_and_http.py#L104-L107):

| Metric | `v2.2.0` Measured | Current Test Ceiling | Remaining Headroom |
| :--- | :---: | :---: | :---: |
| `file_browser.py` disk size | `197.4 KB` (`202,094 B`) | `< 210 KB` (`215,040 B`) | `12,946 B` |
| `file_browser.py` `gzip -9` wire | `66.9 KB` (`68,510 B`) | `< 72 KB` (`73,728 B`) | `5,218 B` |
| Cold SPA shell (`ShellAsset.gzip`) | `32.0 KB` (`32,719 B`) | `< 34 KB` (`34,816 B`) | `2,097 B` |

*(Throughout this document, `KB` denotes binary KiB = `1,024 B`, matching build stats and test assertions.)*

---

## 2. System Architecture, Layering Contracts & Cold-Start Analysis

### 2.1 Updated Z-Index & Top-Layer Contract

| Layer / Selector | `z-index` / Layer | Notes |
| :--- | :---: | :--- |
| `thead th` / `.card-header-bar` | `5` | Sticky table header (List) or compact select-all + sort bar (Card) |
| `.table-shell::before` / `::after` | `6` | Scroll overflow edge shadows |
| `#marquee-box` | `7` inside `#table-wrap` | Mouse-only blank-space rubber-band selection rectangle (`position: absolute; pointer-events: none;`, below `#bulk-bar`) |
| `#bulk-bar` | `8` | Contextual selection bar overlaying header right of `#select-all` (`0px` layout shift in both List & Card modes) |
| `th.check-cell` / `.card-check-slot` | `9` | Sticky top-left corner cell (`left: 0; top: 0`) |
| `.preview-img-nav` (`<` / `>`) | `10` inside `.preview-image-stage` | Floating circular Gallery navigation buttons |
| `#preview-sha-bar` | `15` inside `.preview-content-shell` | `position: absolute` floating overlay bar; causes **`0px` layout shift** on `#preview-body` |
| `#floating-dock` (`#toast-container` + `#upload-status`) | `35` | Bottom-right dock clear of `.app-footer`, beneath floating menus (`#view-toggle` sits in normal `.header-row` flow beside `ZIP`) |
| `.dropdown-panel` (`#upload-more-panel`, `#conflict-panel`, `#sort-panel`, `#row-menu`, `#crumb-menu`) | `40` | All dropdowns, `···` toggle menus, and right-click context menus |
| `#name-tooltip` (outside modals) | `45` | Custom hover popover (`pointer-events: none`) |
| `#drop-zone` | `48` | Non-occluding dashed viewport frame (`pointer-events: none`; never hides folder targets) |
| `#drop-pill` | `49` | Floating bottom-center target & action badge (`Drop to upload into ...` / `Move` / `Copy`, `pointer-events: none`) |
| `<dialog class="modal">` (`#preview-dialog`, `#diff-dialog`, `#picker-dialog`, `#prompt-dialog`, `#confirm-dialog`, `#help-dialog`) | Native Top Layer | Above all normal-flow elements; all 6 registered in `MODAL_DIALOGS`, `openModalStack`, `syncToastHost()`, and `hasOpenModal()` |
| `#toast-container.in-modal` | `20` inside topmost open `<dialog>` | Reparented above `::backdrop` and modal content |
| `#name-tooltip.in-modal` | `25` inside topmost open `<dialog>` | Reparented above `::backdrop` and modal content |

### 2.2 Card Mode Lazy Preview & Pure-Stdlib Thumbnail Dataflow

```text
+------------------------------------------------------------------------------+
| Card Mode Viewport (#card-grid-view)                                         |
|   IntersectionObserver (root: #table-wrap, rootMargin: "150px 0px")          |
|   -> pushes visible cards into 4-slot concurrency queue (cardPreviewGen)     |
|      (cancels/ignores stale work immediately on folder nav or view toggle)   |
+---------------------------------------+--------------------------------------+
                                        |
         +------------------------------+------------------------------+
         |                              |                              |
         v                              v                              v
+-------------------+         +-------------------+         +-------------------+
| Image Card        |         | Text / Code Card  |         | Video/PDF/Audio/  |
| JPEG > 128 KB:    |         | GET /_tfb/api/    |         | Archive/Other/    |
|  GET /_tfb/api/   |         |   text?path=...   |         | Huge (>5 MB, no   |
|    thumb?path=... |         |   &snippet=1      |         | EXIF thumb):      |
|  -> 200 image/jpeg|         | (<=1024 B, <=10   |         | crisp SVG icon +  |
|     (IFD1 embed)  |         |  lines, binary-   |         | extension badge + |
|  -> 204 fallback: |         |  safe)            |         | size label        |
|  if <= 5 MB:      |         |                   |         | (0 extra network) |
|   <img loading=   |         |                   |         |                   |
|   "lazy" src=     |         |                   |         |                   |
|   "/_tfb/raw/...">|         |                   |         |                   |
+-------------------+         +-------------------+         +-------------------+
```

### 2.3 Cold-Start Performance Analysis & Relaxed Bundle Budget

- **Strictly 2-RTT cold boot preserved:** `GET /` (single pre-gzipped shell) -> `GET /_tfb/api/list?path=...&include_info=1`.
- **Zero eager endpoint calls on boot:** `/_tfb/api/thumb`, `/_tfb/api/text?snippet=1`, `/_tfb/api/diff`, and `/_tfb/api/exif` are 100% lazy on-demand. Card Mode defaults to `List` unless the user switches to `Card` (`localStorage: tfb_view_v2`).
- **Relaxed bundle budget (approved for `v2.2.1`):** Because this release adds Card Mode, Google Drive Drag & Drop, Hex Mode, pure-stdlib Diff, and Edit Mode guards, the regression ceilings are relaxed modestly while still targeting minimal WireGuard transfer latency:

| Metric | `v2.2.0` Measured | `v2.2.1` Measured | Approved Guard |
| :--- | :---: | :---: | :---: |
| `file_browser.py` disk size | `197.4 KB` (`202,094 B`) | **`252.1 KB` (`258,196 B`, `5,657 lines`)** | **`< 270 KB`** (`276,480 B`) |
| `file_browser.py` `gzip -9` wire | `66.9 KB` (`68,510 B`) | **`93.8 KB` (`96,076 B`)** | **`< 96 KB`** (`98,304 B`) |
| Cold SPA shell (`ShellAsset.gzip`) | `32.0 KB` (`32,719 B`) | **`51.8 KB` (`53,018 B`)** | **`< 52 KB`** (`53,248 B`) |

*(Approved single-shell budget decision: kept a single pre-gzipped SPA shell with no lazy JS/CSS split route; cold boot stays strictly **2 RTTs** with **zero** eager Diff, Thumb, Snippet, or EXIF requests. Replacing the 159-entry `el` map in `01-core.js` with a `[id]` camelCase auto-binder and compacting `06-preview.js` / `08-diff.js` DOM helpers keep `ShellAsset.gzip` at `53,018 B` (`51.8 KB`) with **`230 B` remaining** under the `< 52 KB` (`53,248 B`) ceiling.)*

### 2.4 Code Modularization Architecture

- **Backend (`src/tfb/`):**
  - `src/tfb/diff.py` *(new)* — pure-stdlib text/binary comparison engine (`_DIFF_*` private prefix), inserted directly after `"exif.py"` in [`scripts/build.py`](../scripts/build.py#L39-L50) `MODULE_ORDER`.
  - [src/tfb/exif.py](../src/tfb/exif.py) *(extended)* — add `extract_jpeg_thumbnail()` (`_EXIF_*` private prefix) reading IFD1 embedded JPEG thumbnails safely.
  - [src/tfb/http_handler.py](../src/tfb/http_handler.py) — remains a thin HTTP/auth/CSRF/confinement router adding `api_thumb()`, `api_diff()`, and optional `?snippet=1` support in `api_text()`.
- **Frontend (`src/tfb/static/`):**
  - JS modules (`src/tfb/static/js/`): keep `01-core.js` through `07-uploads.js`, add **`08-diff.js`** (Diff modal, Split/Unified/Context/Ignore-WS/Swap/Jump/Patch copy/Fullscreen), and rename **`08-boot.js` -> `09-boot.js`** so bootstrap remains deterministically last in `sorted()`. Update [tests/test_frontend_build_and_http.py](../tests/test_frontend_build_and_http.py#L138) accordingly.
  - CSS stylesheets (`src/tfb/static/css/`): keep `01-tokens-base.css`, `02-layout-table.css`, and `03-modals-preview.css` cleanly organized with semantic Light/Dark tokens for Card Mode, Hex Mode, Diff highlights, drop highlights, and `#drop-pill`.
  - Zero native `<select>`, `alert()`, `confirm()`, or `prompt()` anywhere.

---

## 3. Detailed Component Design

### 3.1 Zero-Jump Move/Copy Folder Picker (`#picker-dialog`) & File-Pick Mode Reuse

- **Fixed stable geometry ([03-modals-preview.css](../src/tfb/static/css/03-modals-preview.css#L15-L58)):**
  - `.picker-modal`: `width: min(540px, 94vw); height: min(500px, 82vh);` (`height: min(540px, 88vh);` at `<= 480px`).
  - `.picker-list-wrap`: `flex: 1 1 0; min-height: 0; max-height: none; overflow: auto;` absorbs remaining space so navigating between empty folders and 50-subfolder directories never resizes the dialog.
- **Reserved status slot (`#picker-status`):**
  - Keep `#picker-status` **always mounted in layout** (never toggle `hidden`): `min-height: 30px; padding: 6px 14px; border-top: 1px solid var(--line); display: flex; align-items: center; font-size: 12px;`.
  - When there is no active message, apply `.picker-status.is-empty` (`opacity: 0; visibility: hidden;` with non-empty `&nbsp;` fallback or fixed height `30px`) while keeping existing `.info`, `.warn`, and `.error` classes for live feedback.
  - Preserves all existing E2E hooks (`#picker-status:has-text('Already in this folder')`, `#picker-status.error`) while guaranteeing **`0px` vertical jump** on open, folder select/deselect, `+ New folder`, and navigation.
- **File-pick mode reuse (`05-picker.js`):**
  - Extend `pickerState` with `mode: "folder" | "file"`, `excludePath: ""`, and `onResolve: null` so `pickFileForDiff(baseEntry)` reuses `#picker-dialog` without duplicating modal markup.
  - In `mode: "file"`:
    - Title: `"Compare with..."`, subtitle: `baseEntry.name`.
    - Hide `#picker-mkdir-btn` / `#picker-mkdir-form`.
    - List navigable folders (`dblclick` / `›` enters; single click does not enable submit) **plus** selectable regular files (`!e.is_dir && !e.broken && !e.escaped`, honoring `state.showHidden`).
    - Disable `baseEntry.path` with a subtle `"Current"` pill.
    - CTA: `Compare with "<name>"` (disabled until a different regular file is selected).
    - Resolves `Promise<string | null>` with the chosen target path (or `null` on cancel/`Esc`).

### 3.2 Zero-Shift Floating Preview SHA-256 Overlay & Stable Copy Buttons

- **Overlay wrapper ([src/tfb/static/index.html](../src/tfb/static/index.html#L181-L188), `03-modals-preview.css`):**
  - Wrap `#preview-sha-bar` and `#preview-body` inside `<div class="preview-content-shell">` (`position: relative; flex: 1 1 0; min-height: 0; display: flex; flex-direction: column; overflow: hidden;`).
  - Style `#preview-sha-bar` as an elevated floating overlay anchored below `.modal-header` (and below `#preview-notice` when visible):
    ```css
    .preview-sha-bar {
        position: absolute;
        top: 8px;
        left: 12px;
        right: 12px;
        z-index: 15;
        display: flex;
        align-items: center;
        gap: 8px;
        padding: 7px 10px 7px 12px;
        background: var(--surface);
        border: 1px solid var(--line);
        border-radius: 10px;
        box-shadow: var(--shadow);
        font-size: 12px;
    }
    ```
  - Toggling `#preview-sha-bar.hidden` keeps exact E2E selector compatibility (`#preview-sha-bar:not([hidden])`, `#preview-sha-bar[hidden]`) while causing **`0px` layout shift** on `#preview-body` and **`0` `ResizeObserver` re-fits** in Image Viewer Pro.
  - On `<= 680px` mobile, `#preview-sha-value` wraps cleanly inside the floating card (`white-space: normal; overflow-wrap: anywhere; flex-basis: 100%; order: 3;`).
  - Escape key does not dismiss the SHA bar prematurely; clicking `#preview-sha-close-btn` (`×`) dismisses it cleanly as before.
- **Stable button widths (`01-core.js`, `03-modals-preview.css`):**
  - Reserve `min-width` on copy/hash triggers (`#preview-sha-btn { min-width: 86px; }`, `#preview-sha-copy-btn { min-width: 78px; }`, `#preview-copy-btn { min-width: 78px; }`) so transitions between `SHA-256` / `Hashing...` / `✓ Copied` and `Copy` / `✓ Copied` never shift adjacent buttons horizontally.
  - In `flashButtonCopied()`, snapshot the button's rendered width (`minWidth` guard only while active if wider than CSS floor) and clear it upon timer restore so no label swap causes horizontal jitter anywhere (including EXIF drawer and Hex/Diff bars).
- **Tier 1 offscreen copy hardening ([01-core.js](../src/tfb/static/js/01-core.js#L463-L478)):**
  - Change offscreen `<textarea>` positioning to `position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;pointer-events:none;` and call `ta.focus({ preventScroll: true })` so focusing never scrolls dialogs or `document.scrollingElement`.

### 3.3 Full Google Drive-Style Drag & Drop (Targeted Local Upload + In-UI Move/Copy)

- **Non-occluding visual feedback (`index.html`, `02-layout-table.css`):**
  - Convert `#drop-zone` from an opaque `opacity: 0.96` curtain into a crisp non-occluding viewport border frame (`inset: 10px; border: 2px dashed var(--accent); background: color-mix(in srgb, var(--accent-soft) 18%, transparent); z-index: 48; pointer-events: none;`) so every folder row, card, breadcrumb, and `↑` button remains fully visible and interactive underneath.
  - Add `<div id="drop-pill" class="drop-pill" hidden aria-live="polite"></div>` (`position: fixed; left: 50%; bottom: 52px; transform: translateX(-50%); z-index: 49; pointer-events: none;`) showing live context:
    - External upload over folder: `"Drop to upload into <folder>"`
    - External upload over empty canvas: `"Drop to upload into <current folder>"`
    - Internal Move: `"Move N item(s) to <folder>"`
    - Internal Copy (`Alt`/`Option` held): `"Copy N item(s) to <folder> (Alt)"`
- **Unified drop targets (both external `Files` and internal drags):**
  1. Subfolder rows in List Mode (`tr[data-drop-dir]`)
  2. Folder cards in Card Mode (`.folder-card[data-drop-dir]`)
  3. Ancestor breadcrumb links (`.crumb-item[data-drop-dir]`, excluding current folder)
  4. `#back-btn` (`↑` Up one folder — active whenever `state.parentPath !== null`)
  5. Main `#table-wrap` blank canvas fallback (**external `Files` only** -> uploads to `state.currentPath`; internal drops on blank canvas are safely ignored).
  - Active drop target receives `.is-drop-target` highlight (crisp `--accent` border/outline + `--accent-soft` fill; `.is-drop-copy` variant with dashed `--ok` accent when copying via `Alt`/`Option`).
- **Strict internal vs external drag separation:**
  - Maintain module state `internalDragState = { paths: [], items: [], copyMode: false, activeTarget: null }` (or `internalDragPaths` / `internalDragEls`).
  - On `dragstart` of a draggable row/card (disabled when `state.info.read_only` or on the browse root):
    - **Batch rule:** if the dragged item is already in `state.selected`, drag all `Array.from(state.selected)`; otherwise drag only `[entry.path]` **without clearing or mutating `state.selected`** (never forces Selection Mode, checks a checkbox, reveals `#bulk-bar`, or destroys an existing multi-selection).
    - **Source Move vs Copy visual feedback:** mark every dragged row/card with `.is-drag-source` (`opacity: 0.35`, subtle dashed outline) so Move visibly "lifts" items out of their original slots instead of looking like a duplicate. While holding `Alt`/`Option` (Copy mode), switch live to `.is-drag-copy-source` (restored solid opacity + subtle green/accent cue) so original items visibly stay in place.
    - Populate `ev.dataTransfer.setData("application/x-tfb-entries", JSON.stringify(paths))` and `ev.dataTransfer.effectAllowed = "copyMove"`.
    - Attach a compact neutral offscreen drag ghost badge (`filename` or `N items`, removed on next animation frame) via `ev.dataTransfer.setDragImage(...)` instead of cloning a full-width row. Because browsers snapshot `setDragImage` once at `dragstart`, live Move↔Copy switching is conveyed by `.is-drag-source`/`.is-drag-copy-source`, `#drop-pill`, `dropEffect`, and drop-target border style.
  - Detect drag origin cleanly: `isInternalDrag(ev)` checks `internalDragPaths.length > 0` or `types.includes("application/x-tfb-entries")`; `hasExternalFiles(ev)` checks `types.includes("Files") && !isInternalDrag(ev)`.
- **Live `Alt` / `Option` Move ↔ Copy switching:**
  - Default internal drop operation is **Move** (`ev.dataTransfer.dropEffect = "move"`, calls `POST /_tfb/api/move`).
  - Holding `Alt` / `Option` switches live to **Copy** (`ev.dataTransfer.dropEffect = "copy"`, calls `POST /_tfb/api/copy`).
  - Track `ev.altKey` on `dragover` plus global `keydown`/`keyup` listeners for `"Alt"` while an internal drag is active so `.is-drag-source`/`.is-drag-copy-source`, `#drop-pill`, and `.is-drop-copy` update immediately.
- **Validation & safety:**
  - Reject dropping a real directory (`kind === "dir"`) into itself or any descendant (`_pickerIsSameOrDescendant`).
  - Reject Move when all sources already reside in the target directory (`parent === targetDir`); allow Copy (creates `name (1)` per existing backend `unique_path()`).
  - Never allow dropping onto `broken` or `escaped` symlinks.
  - Disable all drag/drop initiation and drop targets cleanly when `state.info.read_only === true`.
  - Clear all `.is-drag-source`, `.is-drag-copy-source`, `.is-drop-target`, `.is-drop-copy`, `.dragging`, `#drop-pill`, and internal drag state reliably on `drop`, `dragend`, `dragleave` (`dragDepth === 0`), and `blur`.
  - On backend `409 Conflict` or error, display error toast cleanly without clearing selection.
- **Targeted upload integration (`07-uploads.js`):**
  - Extend [`uploadQueue(files, emptyDirs = [], targetDir = state.currentPath)`](../src/tfb/static/js/07-uploads.js#L173) so dropping local files onto a subfolder/breadcrumb/parent uploads strictly into that directory while recording the target folder name in the upload dock batch toast/tooltip and refreshing the view when `state.currentPath === targetDir` (or recursive search matches).

### 3.4 List Mode, Card Mode & Unified Desktop Interaction Model

#### View Switcher Placement & Active Tint (`#view-toggle`)
- Place a compact segmented `#view-toggle` (`List` / `Card` inline SVG buttons, `aria-pressed`) in **`.header-row` immediately right of `#address-bar` and left of `#download-dir-btn` (`ZIP`)** (`[address-bar] [≡|⊞] [ZIP]`).
- **Day & Dark active/inactive color semantics:** container and **inactive (clickable-to-switch)** button use crisp white/surface background (`var(--surface)`) with muted icon (`var(--muted)`) and subtle hover cue. The **active (current mode)** button uses a soft themed light-blue fill (`color-mix(in srgb, var(--accent) 14%, var(--surface))` in Light mode; `color-mix(in srgb, var(--accent) 22%, var(--surface))` in Dark mode) with `var(--accent)` icon so the active mode is unmistakable in both Day and Dark themes.
- Leveraging `#address-bar`'s existing `ResizeObserver` breadcrumb folding keeps position rock-steady with zero toolbar wrapping across desktop, `680px`, `480px`, `360px` mobile, and `--read-only`.
- Persisted in `localStorage` (`tfb_view_v2`, default `"list"`). Keyboard shortcut `v` toggles List ↔ Card (documented in `#help-dialog`).

#### Two-State Desktop Focus vs Explicit Selection Mode (List + Card Parity)
- **Desktop (`pointerType !== "touch"` / fine pointer):**
  - **Single-click on row (`<tr>`) or card (`.folder-card` / `.file-card`) body (always, whether `selected.size === 0` or `>= 1`):** moves **only** the visual highlight focus (`state.focusedPath`, `.focused` class) and updates the range anchor (`state.lastCheckedIndex = index`) so `Click A (focus) -> Shift+Click C` selects `A..C` across `Folders` + `Files` — **never** toggles checkboxes, enters Selection Mode, or opens `#bulk-bar`.
  - **Lifecycle cleanup for `state.focusedPath`:** cleared on directory navigation (`loadDirectory` when `!preserveScroll`), `recoverDeletedDirectory()`, and whenever the focused item is filtered or searched out of `getVisibleEntries()` so `Enter` never opens a hidden or stale entry.
  - **Explicit ways to enter or modify Selection Mode (`state.selected.size >= 1` -> `#bulk-bar` overlays header with `0px` layout shift, all card checkboxes visible):**
    1. Clicking a row checkbox (`td.check-cell input`), card top-left checkbox (`.card-check`), or Select-All checkbox (`#select-all` / `#card-select-all`).
    2. Right-click or `···` menu **`Select`** (or **`Deselect`** when already selected).
    3. **`Ctrl/Cmd + Click`** (toggles clicked item in/out of `state.selected`) or **`Shift + Click`** (contiguous range across `Folders` + `Files`, `0..N-1`, anchored from the last checked or focused index).
    4. **`Ctrl/Cmd + A`** (select all visible) or Card Mode mouse-only blank-space **Marquee** box drag.
  - **Single-click on empty whitespace** inside `#table-wrap` / `#card-grid-view` clears `state.focusedPath` and exits Selection Mode (`clearSelection()`).
  - **Double-click (`dblclick`)** on a row or card body enters folders (`loadDirectory`) or opens `#preview-dialog` for **any** regular accessible file (**never auto-downloads**); broken/escaped symlinks show an error toast.
  - **Keyboard shortcuts (outside inputs/modals):** `Enter` opens the sole selected item when `state.selected.size === 1`, or opens the focused item (`state.focusedPath`) when `state.selected.size === 0`. The `Enter` handler in `09-boot.js` explicitly intercepts focus resting on `<a class="name-link">` (`ev.preventDefault()` + `openEntry()`) so clicking a filename and pressing `Enter` **always** opens/previews and **never** triggers native `<a href="/_tfb/download/...">` download. `Ctrl+A` / `Cmd+A` selects all visible items; `Esc` closes open menus/dropdowns first, then clears Selection Mode if active, then clears focus highlight.
  - List `.name-link` suppresses default single-click navigation/download so plain clicks focus consistently and double-clicks open consistently. Downloads happen **only** via explicit Download controls (List row `↓`/`ZIP`, menu `Download`/`Download ZIP`, `#preview-dialog` `Download`, header `ZIP`, or `#bulk-bar`).
- **Touch / Mobile (`pointerType === "touch"` or `(hover: none) and (pointer: coarse)`):**
  - Automatically falls back to **single tap** on row/card body to open immediately (folder entry or `#preview-dialog`). Checkboxes stay subtly visible on touch devices for effortless entry into Selection Mode.

#### Smart `#bulk-bar` Single-File Download (`#bulk-zip-btn`)
- When `state.selected.size === 1` and the sole selected entry is a regular accessible file (`!entry.is_dir && !entry.broken && !entry.escaped`), `#bulk-zip-btn` displays **`Download`** and triggers direct raw download (`/_tfb/download<href>`) instead of zipping a single file.
- When selecting a folder, symlink-to-dir, or `>= 2` items, `#bulk-zip-btn` displays **`Download ZIP`** (compact mobile `ZIP`) and streams via `POST /_tfb/api/archive` with smart `build_archive_basename()` naming.

#### Card Mode Header, Sectioned Layout & Minimalist Chrome
- **Zero-shift sticky header (`.card-header-bar`):** rendered sticky at the top of `#table-wrap` when `state.viewMode === "card"` (`height: 39px`, matching List `thead`). Leftmost `38px` cell hosts a select-all checkbox synced identically with `#select-all` (`checked` + `indeterminate`), followed by a **joined `.sort-control-group` capsule** combining `#sort-dropdown` (`Sort: Name ▾`, **zero `<select>`**) and `#sort-dir-btn` (`gap: 0`, shared `8px` outer radius, inner `1px solid var(--line)` divider, `28px` height). `#sort-dir-btn` renders `↑ Asc` / `↓ Desc` on desktop (`.sort-dir-label` hidden at `<= 480px` mobile to compactly show `↑` / `↓`), eliminating the standalone ambiguous `▲` button. `#bulk-bar` overlays flush right of `38px` using `--check-w` / `--thead-h` -> **`0px` layout shift** in both List and Card modes.
- **Google Drive sectioned layout (`#card-grid-view`):**
  - **Folders section:** heading `"Folders"` (hidden when 0 visible folders) followed by compact horizontal `.folder-card` tiles (`grid-template-columns: repeat(auto-fill, minmax(180px, 1fr))`).
  - **Files section:** heading `"Files"` (hidden when 0 visible files) followed by responsive `.file-card` preview grid (`grid-template-columns: repeat(auto-fill, minmax(188px, 1fr))`; single adaptive density with fixed `2` columns at `<= 480px` mobile guaranteeing `0px` horizontal overflow at `360px`).
- **Minimalist card surface:** **Checkbox** (hover/focus reveal when `selected.size === 0`; all visible when `selected.size >= 1`; always visible on touch) + type icon + single-line truncating filename (`#name-tooltip`) + **`···`** toggleable menu button. No extra hover download buttons cluttering card faces. File cards include a `4:3` `.card-preview` well and a compact footer (size + modified / search subpath pill).

#### Smart Card Image Fit & Pure-Stdlib Lazy Previews
- **Smart image fit inside `.card-preview`:**
  - **Opaque raster photos** (`.jpg`, `.jpeg`, `.bmp`, `.avif`, `.tif`, `.tiff`) use `object-fit: cover` to fill the preview frame cleanly.
  - **Alpha / vector / animated images** (`.png`, `.svg`, `.webp`, `.gif`, `.ico`) use `object-fit: contain` over subtle themed alpha checkerboard (`.has-grid`) so logos, UI screenshots, and transparent artwork are never cropped.
- **Backend `extract_jpeg_thumbnail(path)` in [src/tfb/exif.py](../src/tfb/exif.py):**
  - Reads `next_ifd_offset` after IFD0 entries -> parses IFD1 (`visited` cycle guard, `_EXIF_MAX_IFD_ENTRIES` cap) and extracts JPEG thumbnail tags `0x0201`/`0x0202` after validating bounds inside `tiff_bytes`, size `<= 256 KB`, SOI `b"\xff\xd8"`, and EOI `b"\xff\xd9"`.
  - Served via read-only `GET /_tfb/api/thumb?path=/...` behind `_check_auth()` and `resolve_browse_path()` (`--read-only` returns `200`/`204`, missing token `401`, symlink escape `403`, missing file `404`). Returns `200 image/jpeg` with `ETag`, `If-None-Match` -> `304`, `Cache-Control: private, max-age=60`, `X-Content-Type-Options: nosniff`, `CSP: default-src 'none'`; or `204 No Content` when no IFD1 thumbnail exists.
- **Backend snippet mode in [`api_text()`](../src/tfb/http_handler.py#L536-L578):**
  - Optional `?snippet=1`: reads at most `1,024 B`, returns `truncated: total_size > 1024`, detects binary (`b"\x00"` -> `binary: true`, empty content), trims to at most 10 lines (`errors="replace"`). Default `api_text()` remains unchanged.
- **Frontend lazy loader (`IntersectionObserver` + 4-slot concurrency queue):**
  - `cardPreviewGen` increments on directory change, filter/search re-render, or view switch to ignore stale callbacks immediately.
  - **Images:** JPEGs (`> 128 KB`) try `/_tfb/api/thumb?path=...` first; on `204` or non-JPEG image formats with `size <= 5 * 1024 * 1024` (`5 MB`), render `<img loading="lazy" decoding="async" src="/_tfb/raw<href>">`. Larger images without an embedded thumbnail show a framed placeholder + size label to save VPN bandwidth. SVGs inside `<img>` cannot execute scripts.
  - **Text / Code / Markdown / JSON:** fetch `GET /_tfb/api/text?path=...&snippet=1` and render as monospace mini-document with bottom gradient fade mask; binary/error falls back to file icon.
  - **Video / Audio / PDF / Archives / Other / Broken or Escaped Symlinks:** color-coded category SVG icon + uppercase extension badge (`.MP4`, `.PDF`, `.ZIP`, `.BIN`), zero extra HTTP requests.

#### Mouse-Only Card Mode Marquee Box Selection (`#marquee-box`)
- Activates **only** on primary mouse button (`ev.pointerType === "mouse"`, `ev.button === 0`) starting on empty whitespace inside `#card-grid-view` / `#table-wrap`, strictly excluding cards, `.card-header-bar`, interactive controls, and native scrollbar tracks (`clientX < wrapRect.left + wrap.clientWidth && clientY < wrapRect.top + wrap.clientHeight`).
- **Zero conflict with Drag & Drop:** pointerdown on a card uses HTML5 `draggable` (Move / `Alt`-Copy); pointerdown on blank grid whitespace + movement `>= 5px` renders translucent `--accent` `#marquee-box` in `#table-wrap` scroll coordinates.
- Uses `requestAnimationFrame` AABB intersection against `.folder-card` / `.file-card` rects to update selection live (`Ctrl/Cmd` adds/toggles against pre-drag snapshot; plain drag replaces selection), temporarily sets `user-select: none`, and auto-scrolls gently near top/bottom edges of `#table-wrap`. Never activates on touch pointers.

#### Unified Item & Blank-Canvas Right-Click Context Menus (`04-menus.js`)
- **Item right-click (List rows & Card tiles):** shared smart bulk/single logic (`>= 2` selected & right-clicking a selected item -> Bulk Context Menu; otherwise -> Single-Item Context Menu with `.menu-open` highlight and explicit **`Select`** / **`Deselect`** entry; `Shift+Right-Click` native passthrough). If zero menu items are built (e.g., broken/escaped symlink in `--read-only` if ever unselectable), skip opening `#row-menu` rather than showing an empty popover. Bulk menu **`Clear selection`** updates DOM in-place via `syncSelectionDom()` (never calling full `renderTable()`, avoiding Card Mode thumbnail blob teardown/reload).
- **Blank-canvas right-click** (empty space between/below cards in Card Mode OR empty space below rows in List Mode): opens viewport-clamped canvas menu containing:
  - `New folder`, `Upload files`, `Upload folder` (all hidden under `--read-only`), separator,
  - `Refresh`, `Select all`, `Switch to Card view` / `Switch to List view`.
- **Scroll parity:** `#table-shell` top/bottom scroll shadows and `updateTableScrollIndicators()` conditional `Showing X–Y of N items` footer range calculation operate across **both** List rows and Card items (`.folder-card, .file-card`).

### 3.5 Smooth macOS Trackpad & Mouse Wheel Image Zoom

- Replace the fixed `1.15×` sign-only zoom handler in [`mountImagePreview()`](../src/tfb/static/js/06-preview.js#L448-L452) with continuous delta-normalized exponential scaling:
  ```js
  function _normalizeWheelDeltaY(ev) {
      let dy = ev.deltaY;
      if (ev.deltaMode === 1) dy *= 16;       // DOM_DELTA_LINE
      else if (ev.deltaMode === 2) dy *= 400; // DOM_DELTA_PAGE
      return dy;
  }

  stage.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const rawDy = _normalizeWheelDeltaY(ev);
      if (!Number.isFinite(rawDy) || Math.abs(rawDy) < 0.01) return;
      const isPinch = ev.ctrlKey;
      const maxStep = isPinch ? 60 : 120;
      const clamped = Math.max(-maxStep, Math.min(maxStep, rawDy));
      const sensitivity = isPinch ? 0.0085 : 0.0016;
      const factor = Math.exp(-clamped * sensitivity);
      setImageZoomAt(imgState.scale * factor, ev.clientX, ev.clientY, false);
  }, { passive: false });
  ```
- Representative feel check:
  - Traditional mouse wheel notch (`dy = ±100`): `exp(0.16) ≈ 1.17×` (matches current feel).
  - macOS trackpad gentle scroll (`dy = ±2`): `exp(0.0032) ≈ 1.003×` (silky smooth, zero runaway).
  - macOS trackpad pinch (`ctrlKey: true, dy = ±4`): `exp(0.034) ≈ 1.035×` (responsive, precise, cursor-anchored).
- Add non-passive `gesturestart` and `gesturechange` listeners on `.preview-image-stage` calling `ev.preventDefault()` so Safari does not trigger full-page zoom over the image stage.
- Keep zoom clamped strictly to `[0.1, 8.0]`.

### 3.6 Image Gallery Navigation (Current User Order)

- **Dynamic gallery list:** compute on open/step from [`getVisibleEntries()`](../src/tfb/static/js/03-table.js#L184-L206) filtered by `!e.is_dir && !e.broken && !e.escaped && e.preview === "image"`, guaranteeing exact parity with the user's current sort field, sort direction, filter text, recursive search results, and dotfiles toggle.
- **Circular wrap-around:** index `prev = (idx - 1 + list.length) % list.length`, `next = (idx + 1) % list.length`. Hide nav controls and counter when `list.length <= 1`.
- **UI controls (`06-preview.js`, `03-modals-preview.css`):**
  - Floating left/right edge buttons (`#preview-img-prev`, `#preview-img-next`, `z-index: 10`) positioned vertically centered inside `.preview-image-stage`, themed Light/Dark translucent pills with subtle hover states and `aria-label="Previous image"` / `"Next image"`.
  - Compact counter readout (`#preview-img-counter`, e.g., `3 / 12`) inside `.preview-img-toolbar`.
  - Keyboard shortcuts inside `#preview-dialog` when `imgState.active`: `ArrowLeft` / `ArrowRight` (ignored when focus is in `INPUT`/`TEXTAREA`).
  - Touch/pointer swipe: when `imgState.fitMode === true` and a single pointer swipe finishes with `|dx| >= 60px` and `|dx| > 1.8 * |dy|`, trigger `stepGallery(dx < 0 ? 1 : -1)`.
- **Seamless in-place switching (`switchImageInGallery(nextEntry)`):**
  - Preserves **`state.previewFullscreen`** and **`state.previewExifOpen`** (if EXIF drawer is open, automatically calls `loadExifForCurrentImage(nextEntry)` for the new photo).
  - Resets `scale`/`tx`/`ty` to `Fit`, updates `#preview-title`, `#preview-meta`, `#preview-download-link`, alpha checkerboard smart default for the new extension, and clears/hides `#preview-sha-bar`.
  - Guards image `load` / EXIF fetches with monotonic `previewImgReqId` and `previewExifReqId` so rapid arrow-key mashing never shows stale image metadata or flickers.
  - Lightweight preloading: after load settles, preload the immediate adjacent `prev` and `next` images using detached `new Image()` instances **only if** their known file size is `<= 8 * 1024 * 1024` (`8 MB`), avoiding wasted VPN bandwidth on giant RAW/BMP files.

### 3.7 Smart Text vs Binary Detection & Strictly Opt-In Universal File Hex Mode

- **2-layer text vs binary detection (fixes `.pem`/`.crt`/`.key`/`.pub` & unknown text files):**
  1. **Expanded `TEXT_EXTENSIONS` & `TEXT_FILENAMES` (`src/tfb/fs.py`):** add `.pem`, `.crt`, `.cer`, `.csr`, `.key`, `.pub`, `.asc`, `.ovpn`, `.service`, `.timer`, `.socket`, `.target`, `.mount`, `.rules`, `.tf`, `.tfvars`, `.hcl`, `.nix`, `.cmake`, `.mk`, `.properties`, `.gradle`, `.groovy`, `.scala`, `.dart`, `.zig`, `.nim`, `.vue`, `.svelte`, `.astro`, `.diff`, `.patch`, `.lock`, `.tex`, `.bib`, `.org`, `.adoc`, `.srt`, `.vtt`, `.m3u`, `.m3u8`, `.nginx`, `.htaccess`, `.htpasswd`, `.npmrc`, `.yarnrc`, `.nvmrc`, `.dockerignore`, `.eslintignore`, `.prettierignore`, `.mailmap`, `.clang-format`, `.flake8`, `.pylintrc`, `.mod`, `.sum`, and filenames `authorized_keys`, `known_hosts`, `hosts`, `fstab`, `crontab`, `Caddyfile`, `Brewfile`, `Gemfile`, `Rakefile`, `Justfile`, `Taskfile`.
  2. **Shared `is_binary_bytes(sample: bytes)` heuristic (`src/tfb/fs.py`, reused by `api_text()` and `diff.py`):**
     - `0 B` empty buffer returns `False` (empty unknown/text files remain editable text, while `empty.bin` hits frontend `KNOWN_BINARY_EXTS` -> `#preview-binary-card`).
     - Returns `True` if `b"\x00"` appears in the first `8,192 B`.
     - Whitelists `\t` (`0x09`), `\n` (`0x0A`), `\r` (`0x0D`), `\x0c` (`0x0C`), and ANSI ESC (`0x1B`, safe for colored logs); returns `True` if disallowed ASCII control bytes (`0x01–0x08`, `0x0E–0x1A`, `0x1C–0x1F`) exceed `2%`.
     - Safely trims up to 3 trailing incomplete UTF-8 continuation bytes at the `8,192 B` boundary before strict UTF-8 decode (`decode("utf-8", errors="strict")`) so CJK/emoji/UTF-8 text files never false-positive; returns `True` on `UnicodeDecodeError`.
  3. **`openPreview()` routing for `entry.preview === null`:** known binary extensions (`KNOWN_BINARY_EXTS`: `.bin`, `.exe`, `.dll`, `.so`, `.dylib`, `.wasm`, `.zip`, `.tar`, `.gz`, `.tgz`, `.bz2`, `.xz`, `.zst`, `.7z`, `.rar`, `.iso`, `.img`, `.dmg`, `.deb`, `.rpm`, `.apk`, `.whl`, `.jar`, `.pyc`, `.o`, `.a`, `.sqlite`, `.db`, `.parquet`, `.pt`, `.pth`, `.onnx`, `.gguf`, `.safetensors`, `.ttf`, `.otf`, `.woff`, `.woff2`, `.der`, `.p12`, `.pfx`, `.doc`, `.docx`, `.xls`, `.xlsx`, `.ppt`, `.pptx`) render `#preview-binary-card` immediately with **0** network requests. Any other unknown/extensionless file probes bounded `GET /_tfb/api/text` (still **0** `/_tfb/raw/` Range requests): if text, sets `state.previewIsBinary = false` and renders text preview/editor (`#preview-hex-btn` toggles cleanly between `Text` and `Hex`); if `data.binary === true` (e.g., DER-encoded `.crt`/`.key`), falls back to `#preview-binary-card`.
- **Zero automatic Hex loading:** Hex Mode is a specialist inspection tool and is **never** loaded automatically when previewing a binary file. Verified binary files display a clean **Binary Preview Summary Card (`#preview-binary-card`)** inside `#preview-dialog`: file icon, filename, human size, MIME type, `"Binary file — preview disabled until requested"`, primary **`Download`** link, and secondary **`Open Hex Viewer`** button (plus `#preview-hex-btn` in the modal header). **Zero** HTTP `Range` requests are issued until the user explicitly clicks **`Open Hex Viewer`** or **`Hex`**.
- **Zero new backend endpoints:** once opted in, reuses existing [`send_file_response()`](../src/tfb/http_handler.py#L855-L945) HTTP `Range` (`206 Partial Content`) over `GET /_tfb/raw<entry.href>` with `Range: bytes=<offset>-<offset+16383>` and `cache: "no-store"`, supporting multi-GB binaries in milliseconds.
- **Text ↔ Hex toggle:** Text files default to normal text preview and expose `#preview-hex-btn` (`Hex` / `Text` toggle) inside `#preview-dialog` `.modal-actions`. Switching from dirty Edit Mode runs the §3.9 unsaved-changes guard first.
- **Compact `.hex-toolbar`:**
  - `First` (`0x0`), `Prev`, current byte range readout (`0x00000000 – 0x00003FFF / total`), `Next`, `Last`, `Go to offset` input (accepts `0x1a0`, `1A0h`, or decimal `416`), and `Copy Hex` (copies selected byte range, or entire current page if none selected, with `.is-copied` green feedback).
- **Classic `xxd` / `hexdump -C` layout:**
  - Fixed `16` bytes per row (`16 KB` = `1,024` rows per page) rendered in 3 aligned monospace columns: `Offset` (`00000000`) | `Hex` (`8 + 8` space-grouped uppercase/lowercase hex) | `ASCII` (`0x20–0x7E` printable, `.` otherwise).
  - Dimmed `00` bytes for instant visual structure scanning.
  - **Event-delegated synced hover:** hovering either a hex byte cell or its corresponding ASCII cell highlights both simultaneously using `data-off`.
  - **Byte-range selection:** click / `Shift+Click` selects a contiguous byte span within the current page for `Copy Hex`.
  - **Edge cases:** `0 B` empty files render a clean `"Empty file (0 bytes)"` state without issuing an unsatisfiable Range request; `416` responses (file shrunk externally) recover cleanly by jumping back to `offset = 0`; guarded by monotonic `previewHexReqId`.
  - Full mobile responsiveness at `360px` (compact horizontal scroll strictly inside `.hex-view-wrap` so the modal and page never overflow horizontally).

### 3.8 Online File Diff (`src/tfb/diff.py`, `GET /_tfb/api/diff`, `#diff-dialog`)

#### Pure-Stdlib Backend (`src/tfb/diff.py`, `_DIFF_*` prefix) & `GET /_tfb/api/diff`
- **Query parameters:** `a`, `b`, `context` (default `3`, `-1` for full), `ignore_ws` (`0|1`), `tail` (`0|1` for bounded Head/Tail window on oversized text files), and optional gap-expansion slice mode `slice_a=start:end&slice_b=start:end` (capped at `200` lines per request).
- **Security & read-only boundary:** strictly read-only (`--read-only` returns `200`), behind `_check_auth()` (`401`), enforcing `resolve_browse_path()` on **both** `a` and `b` (`403` on escape; `404`/`400` on missing/non-regular files).
- **Smart mode routing:**
  - **`mode: "image"`** when both files have `image/*` MIME types: returns side-by-side metadata (`size`, `width`/`height` via existing `extract_image_exif()`, `href`, `mtime_str`, `preview` so `openHexForEntry(meta)` preserves the true preview kind, streaming `sha256` up to `100 MB`, `identical`) with zero server-side image processing.
  - **`mode: "binary"`** when either file fails the shared `is_binary_bytes()` check (catching NUL bytes, excessive control bytes, and invalid UTF-8 such as NUL-free random/DER binaries): returns size delta, MIME types, `mtime_str`, `preview`, `identical`, and streaming SHA-256 digests (auto-hashed up to `100 MB`; above `100 MB` reports size difference cleanly and exposes on-demand checksum).
  - **`mode: "text"`** otherwise: detects UTF-8 BOM (`bom_a`/`bom_b`, stripped cleanly from display), line endings (`CRLF`/`LF`/`Mixed`/`None`, emitting `line_endings_differ`), and trailing-newline differences.
- **3-tier large-file defense:**
  1. **Collapsed unchanged gaps:** default `context=3` collapses unchanged spans into interactive `gap_before` / `gap_after` metadata (`a_start`, `a_end`, `b_start`, `b_end`, `count`) expandable in-place via `slice_a` / `slice_b` requests.
  2. **Head / Tail `1 MB` bounded diff (`_DIFF_MAX_BYTES = 1_048_576`, `_DIFF_MAX_LINES = 15_000`):** files exceeding `1 MB` or `15,000` lines do **not** fail with a dead-end `413`; the backend compares the bounded Head (default) or Tail (`tail=1`, aligned to the next newline boundary) window, sets `truncated: true`, and computes full-file byte-equality / SHA-256 verification (auto-hashed up to `100 MB`) so the amber banner reports exact full-file identity status alongside the Head/Tail toggle.
  3. **Progressive frontend rendering:** renders in `500`-row DOM batches with bottom `"Show 500 more (N remaining)"` / `"Show all"` controls; jumping to a later hunk or clicking a lower minimap tick auto-expands up to that hunk cleanly.
- **Word/token-level intra-line highlighting:**
  - Splits UTF-8 (`errors="replace"`) text with `splitlines()`; `ignore_ws=1` normalizes whitespace for matching while keeping original text for display.
  - Uses `_diff_opcodes()` (exact-equality fast path, O(N) common prefix/suffix trimming, `autojunk=(len(mid_a) > 200 or len(mid_b) > 200)` on the middle slice) + `_diff_group_opcodes()` (or full span when `context < 0`) emitting structured hunks (`header`, `rows`, `gap_before`/`gap_after`) and stats (`added`, `removed`, `changed_hunks`, `identical`, `truncated`, `lines_a`, `lines_b`, `size_a`, `size_b`).
  - For paired `"rep"` lines (`<= 500` chars each), `_diff_word_marks()` first checks `_DIFF_MIN_SIMILARITY = 0.25` on non-whitespace tokens to avoid visual noise, then tokenizes on word/whitespace/punctuation boundaries (`re.findall(r"\w+|\s+|[^\w\s]", line)`) and runs `difflib.SequenceMatcher`, returning compact `[start, end]` character spans (`marks_a`, `marks_b`).

#### Dual Entry Points (`03-table.js`, `04-menus.js`, `05-picker.js`)
1. **2-file selection:** when `state.selected.size === 2` and both entries are non-dir, non-broken, non-escaped regular files, enable compact `#bulk-diff-btn` (`Diff`) in `#bulk-bar` and `"Compare files (Diff)"` in the bulk right-click context menu.
2. **Single-file menu:** add `"Compare with..."` to `#row-menu` for regular accessible files, invoking `pickFileForDiff(entry)` (§3.1) to pick the second file across any directory inside `--root`.

#### Diff Modal UI (`<dialog id="diff-dialog" class="modal preview-modal diff-modal">`, `08-diff.js`, `03-modals-preview.css`)
- **Sizing & window controls:** `width: min(1180px, 96vw); height: min(86vh, 880px);`, fullscreen (`f`) + 2-stage `Escape` (exit fullscreen -> close), `#diff-fullscreen-btn` + `#diff-close-btn` matching `#preview-dialog`, registered in `MODAL_DIALOGS`, `openModalStack`, `syncToastHost()`, and `hasOpenModal()`. Header displays truncated `A` vs `B` paths with `#name-tooltip`.
- **Summary Bar (`#diff-summary-bar`):**
  - Green `+N` / red `−M` counts, GitHub-style **5-block proportional diffstat bar**, hunk count (or green `✓ Identical` pill), and file size / line count summary (`A: size (lines) → B: size (lines)`).
  - Contextual amber badges for `Line endings differ (CRLF ↔ LF)`, `BOM differs`, and `Truncated (Head / Tail)` with the full-file SHA-256 identity verdict.
- **Toolbar (`.diff-toolbar`):**
  - **`Split` / `Unified`** toggle (single shared vertical scroll container with sticky `File A` / `File B` sub-headers in Split so wrapped rows stay strictly aligned; auto-switches to `Unified` at `<= 680px` mobile).
  - **`Context` / `Full`** toggle (plus **`Head` / `Tail`** buttons when `truncated === true`).
  - **`Wrap: On` / `Wrap: Off`** soft-wrap toggle.
  - **`Ignore spaces`** toggle (`ignore_ws=1`).
  - **`Swap A ↔ B`** button.
  - **`↑ Prev` / `↓ Next` change** jump buttons + `Hunk X / Y` readout (shortcuts `[` and `]`).
  - **`Copy patch`** (synthesizes standard unified `.patch` text from hunks, `.is-copied` green feedback) + **`Download .patch`** (`<nameA>_vs_<nameB>.patch` Blob download).
  - **`↻ Reload`** button.
- **Live WebSocket Stale Banner (`#diff-stale-banner`):**
  - While `#diff-dialog.open`, if a WebSocket `changed` event touches the parent directory of `pathA` or `pathB`, shows a non-disruptive amber strip `"File changed on disk"` with a 1-click **`Reload diff`** button (preserving user scroll until clicked).
- **2-Layer Red/Green Highlighting, Single-Side Copy, Expandable Gaps & `8px` Minimap:**
  - Paired Light/Dark CSS tokens: `--diff-add-bg`, `--diff-add-mark`, `--diff-add-gutter`, `--diff-del-bg`, `--diff-del-mark`, `--diff-del-gutter`, `--diff-empty-bg`, `--diff-hunk-bg`.
  - Line-number gutters set `user-select: none`. In Split mode, `mousedown` inside left or right code cells applies `.select-side-a` / `.select-side-b` so drag-copying code from one side never selects the opposite side or line numbers.
  - Clickable **`8px`-wide vertical `#diff-minimap`** along the right edge of `.diff-body-wrap` (hidden at `<= 680px` mobile and in non-text modes) plotting proportional green/red/amber hunk ticks for instant click-to-jump navigation.
  - Interactive **`.diff-gap-row`** bars (`Expand` / `Expand 20` / `Expand all`) splice unchanged context lines in-place.
- **Non-Text Modes (Aligned Vertical Side-by-Side Attribute Table `.diff-meta-table`):**
  - Both `mode === "binary"` and `mode === "image"` render a horizontally aligned 3-column comparison table (`Property | File A | File B`; in `image` mode placed directly beneath the responsive side-by-side `.diff-img-box` previews with `.has-grid` alpha checkerboard, stacked at `<= 680px` mobile):
    - **Aligned vertical rows:** **Filename**, **Path**, **Size** (human size + exact bytes), **Format / MIME**, **Dimensions** (image mode only), **Modified** (`mtime_str`, added alongside `preview` in `_diff_file_meta()` in `src/tfb/diff.py` so `openHexForEntry(meta)` preserves the true preview kind), **SHA-256** (full 64-char hash + per-side copy button), and bottom **Actions** (`Download` + strictly opt-in `Open in Hex Viewer`, zero automatic Range fetches).
    - **Tasteful low-saturation red mismatch highlight (`.is-diff-mismatch`):** differing **Filename**, **Path**, **Size**, **Format / MIME**, **Dimensions**, and **SHA-256** rows use soft rose background (`var(--diff-del-bg)`), subtle crimson text/accent (`var(--danger)`), and a compact `Differs` badge (Light & Dark parity, never garish neon red). **Modified** stays neutrally styled even when timestamps differ so identical-content copies are not falsely flagged red.
    - Responsive at `<= 680px` down to `360px` mobile with `0px` horizontal overflow.

### 3.9 Text Edit Mode Unsaved-Changes Protection & `Cancel` Ergonomics

- **New header controls ([src/tfb/static/index.html](../src/tfb/static/index.html#L163-L172), `06-preview.js`):**
  - `#preview-dirty-badge` (`<span id="preview-dirty-badge" class="tag-pill warn" hidden>Unsaved</span>`) placed beside `#preview-meta` / title group.
  - `#preview-cancel-edit-btn` (`<button class="button compact-btn" id="preview-cancel-edit-btn" type="button" hidden>Cancel</button>`) paired next to `#preview-save-btn`.
- **Clean Edit Mode toolbar state:**
  - On clicking `Edit`:
    - Hide `#preview-edit-btn`, `#preview-head-btn`, `#preview-tail-btn`, `#preview-wrap-btn`, `#preview-copy-btn` (preventing accidental clobbering via `Head`/`Tail`!).
    - Show `#preview-save-btn` and `#preview-cancel-edit-btn`.
    - Capture `state.previewEditBaseline = state.previewRawText` and listen for `input` on `#preview-editor-textarea` to update `isPreviewDirty()` -> toggle `#preview-dirty-badge`.
  - On saving (`saveTextPreview()` succeeds) or canceling cleanly:
    - Restore read-only toolbar controls (`Head`/`Tail` restored only if `state.previewTruncated`), clear `#preview-dirty-badge`, update `state.previewRawText`.
    - Also allow `Ctrl+S` / `Cmd+S` inside `#preview-dialog` while editing (`ev.preventDefault()` + `saveTextPreview()`).
- **Backwards-compatible 3-way `#confirm-dialog` (`01-core.js`, `index.html`):**
  - Add optional `<button class="button" id="confirm-alt-btn" type="button" hidden></button>` between `#confirm-cancel-btn` and `#confirm-submit-btn`.
  - Extend `#confirm-dialog` via dedicated `openConfirmChoice()` returning `Promise<"confirm" | "alt" | "cancel">` (while existing `openConfirm()` continues returning `Promise<boolean>` unchanged when `altText` is empty).
  - Unsaved changes dialog renders:
    - Title: `"Unsaved changes"`
    - Message: `'You have unsaved changes to "<name>".'`
    - Actions: **`Keep editing`** (Cancel — safe default focus & `Esc`) | **`Discard`** (`altBtn`, `.danger`) | **`Save & close`** or **`Save & exit`** (`submitBtn`, `.primary`).
    - Choosing **`Save & close`** awaits `saveTextPreview()` and proceeds **only if the save succeeded** (staying inside the editor if network/permission save failed).
- **All exit paths guarded when `isPreviewDirty()`:**
  1. `#preview-close-btn` (`×`)
  2. `#preview-dialog` `cancel` event (`Esc`): preserves 2-stage fullscreen rule (1st `Esc` exits fullscreen cleanly without losing edits; next `Esc` when dirty prompts the 3-way dialog).
  3. `#preview-cancel-edit-btn` (`Cancel` editing -> returns to preview view)
  4. `#preview-hex-btn` (switching from dirty Edit Mode to Hex Mode)
  5. `window` `beforeunload` event (`ev.preventDefault(); ev.returnValue = "";`) when editing with unsaved changes.
- Document `Enter` (open selected item), `Ctrl+A`/`Cmd+A` (select all visible), `Ctrl+S` (save editor), `v` (toggle List/Card), `←`/`→` (gallery navigation), and `[`/`]` (diff jump) in `#help-dialog`.

---

## 4. Version-Bump Inventory & Bundle Size Budget (`v2.2.0` -> `v2.2.1`)

### 4.1 Semantic Versioning Note (`v2.2.1`)
Per explicit user choice, this consolidated upgrade ships as **`v2.2.1`** on the permanent `dev` branch -> PR to `main` -> annotated tag `v2.2.1`.

### 4.2 Planned File Inventory

| File | Planned Update |
| :--- | :--- |
| [docs/upgrade-v2.2.1.md](./upgrade-v2.2.1.md) *(new)* | Phase 0 design note & execution plan (this file) |
| [src/tfb/fs.py](../src/tfb/fs.py) | Expand `TEXT_EXTENSIONS`/`TEXT_FILENAMES` (incl. `.pem`, `.crt`, `.key`, `.pub`, `authorized_keys`, `Caddyfile`); add shared `is_binary_bytes()` heuristic (`0 B`, `\x00`, ANSI `\x1b` whitelist, `> 2%` control bytes, `8 KB` UTF-8 trailing-byte trim) reused by `api_text()` and `diff.py` |
| `src/tfb/diff.py` *(new)* | Pure-stdlib `difflib` diff engine (`_DIFF_*` prefix): `_diff_opcodes()` + `_diff_group_opcodes()`, `mode: text/binary/image`, `mtime_str` + `preview` in `_diff_file_meta()` (fixing Hex routing from Image Diff), shared `is_binary_bytes()`, BOM & CRLF/LF detection, Head/Tail `1 MB`/`15,000`-line bounded diff + full-file SHA-256 check (`<= 100 MB`), `slice_a`/`slice_b` gap expansion, `_diff_word_marks()` intra-line marks (`_DIFF_MIN_SIMILARITY = 0.25`) |
| [src/tfb/exif.py](../src/tfb/exif.py) | Add bounded `extract_jpeg_thumbnail()` (`_EXIF_*` prefix) parsing IFD1 tags `0x0201`/`0x0202` |
| [src/tfb/http_handler.py](../src/tfb/http_handler.py) | Docstring `v2.2.1`; routes for `GET /_tfb/api/thumb` and `GET /_tfb/api/diff`; optional `?snippet=1` and shared `is_binary_bytes()` in `api_text()` (all behind `_check_auth()` + `resolve_browse_path()`) |
| [scripts/build.py](../scripts/build.py) | Insert `"diff.py"` after `"exif.py"` in `MODULE_ORDER` |
| [src/tfb/config.py](../src/tfb/config.py#L9), [VERSION](../VERSION) | Bump `2.2.0` -> `2.2.1` |
| [src/tfb/static/index.html](../src/tfb/static/index.html) | `#drop-pill`, `#view-toggle` in `.header-row` beside `ZIP`, `.card-header-bar` (joined `.sort-control-group` + `#sort-dir-btn` `Asc`/`Desc` + `.sort-dir-label`) / `#card-grid-view` / `#marquee-box`, `#bulk-diff-btn`, `.preview-content-shell` around `#preview-sha-bar` + `#preview-body`, `#preview-hex-btn`, `#preview-cancel-edit-btn`, `#preview-dirty-badge`, `#confirm-alt-btn`, `<dialog id="diff-dialog">` (incl. `#diff-summary-bar`, `#diff-stale-banner`, `#diff-minimap`), updated `#help-dialog` (`Enter`, `Ctrl+A`, `Ctrl+S`, `v`, `←`/`→`, `[`/`]`) |
| [src/tfb/static/css/01-tokens-base.css](../src/tfb/static/css/01-tokens-base.css) | Diff semantic Light/Dark tokens (`--diff-add-bg`, `--diff-add-mark`, `--diff-add-gutter`, `--diff-del-bg`, `--diff-del-mark`, `--diff-del-gutter`, `--diff-empty-bg`, `--diff-hunk-bg`), stable copy button widths |
| [src/tfb/static/css/02-layout-table.css](../src/tfb/static/css/02-layout-table.css) | Non-occluding `#drop-zone`, `#drop-pill`, `.is-drag-source`/`.is-drag-copy-source`, `.drag-ghost`, `.is-drop-target`/`.is-drop-copy`, `#view-toggle` (white inactive vs light-blue active tint in Day/Dark), `.card-header-bar`, joined `.sort-control-group` (hide `.sort-dir-label` at `<= 480px`), `.focused` row/card highlight vs `.selected`, `#card-grid-view`, `.folder-card`, `.file-card` (`cover` vs `contain` + `.has-grid`, `360px` 2-col mobile), `#marquee-box` |
| [src/tfb/static/css/03-modals-preview.css](../src/tfb/static/css/03-modals-preview.css) | Fixed-height `.picker-modal` + reserved `.picker-status`, `.preview-content-shell` + floating `.preview-sha-bar`, fixed button `min-width`, Gallery `.preview-img-nav` + counter, `#preview-binary-card`, `.hex-toolbar` / `.hex-view-wrap`, `#diff-dialog` Split/Unified + summary bar + stale banner + single-side copy + `8px` minimap + `.diff-meta-table` / `.is-diff-mismatch` + image diff styles, `prefers-reduced-motion` |
| [src/tfb/static/js/01-core.js](../src/tfb/static/js/01-core.js) | Register `el.diffDialog`, new DOM refs (`#marquee-box`, `#view-toggle`, `#diff-summary-bar`, `#diff-stale-banner`, `#diff-minimap`, etc.), `state.viewMode` / `state.focusedPath` / dirty / hex / gallery fields, `openConfirmChoice()` 3-way `#confirm-dialog` (`"confirm" | "alt" | "cancel"`), `copyText()` `preventScroll: true`, width-stable `flashButtonCopied()` |
| [src/tfb/static/js/03-table.js](../src/tfb/static/js/03-table.js) | Two-state desktop click-focus / explicit Selection Mode + touch single-tap fallback across List & Card, `state.focusedPath` lifecycle cleanup (`loadDirectory` when `!preserveScroll`, `recoverDeletedDirectory()`, filtered/searched-out entries), Card Mode rendering + joined `.sort-control-group` (`↑ Asc`/`↓ Desc`) + `updateTableScrollIndicators()` Card Mode `Showing X–Y of N items` footer parity + `IntersectionObserver` 4-slot lazy preview queue + smart `cover`/`contain` image fit + mouse-only Marquee box selection, unselected single-item drag preserving `state.selected` without popping `#bulk-bar`, drop target hooks on rows/cards/breadcrumbs/`#back-btn`, smart `#bulk-zip-btn`, `#bulk-diff-btn` visibility |
| [src/tfb/static/js/04-menus.js](../src/tfb/static/js/04-menus.js) | Joined sort dropdown wiring, `Select` / `Deselect` item menu entry, empty `#row-menu` guard for `--read-only` broken/escaped symlinks, `syncSelectionDom()` on bulk `Clear selection` (preserving Card Mode thumbnail blob URLs), `"Compare with..."` single-file item, `"Compare files (Diff)"` 2-file bulk context menu item, blank-canvas right-click context menu for Card & List modes |
| [src/tfb/static/js/05-picker.js](../src/tfb/static/js/05-picker.js) | Reserved `.picker-status.is-empty` helper, `mode: "folder" | "file"` (`pickFileForDiff()`) |
| [src/tfb/static/js/06-preview.js](../src/tfb/static/js/06-preview.js) | Delta-normalized trackpad/pinch wheel zoom + Safari `gesture*`, Gallery nav + `ArrowLeft`/`ArrowRight` + swipe + preload, `KNOWN_BINARY_EXTS` zero-request `#preview-binary-card` vs unknown-extension `api/text` probe (`state.previewIsBinary = false` on text success) + strictly opt-in Range-paginated Hex Mode (`openHexForEntry()`, `Go to offset`, `Copy Hex`), Edit Mode `Cancel`/`Unsaved`/`Ctrl+S`/3-way dirty guard + `beforeunload` |
| [src/tfb/static/js/07-uploads.js](../src/tfb/static/js/07-uploads.js) | Optional `targetDir` parameter in `uploadQueue()` |
| `src/tfb/static/js/08-diff.js` *(new)* | `#diff-dialog` controller (Summary bar + 5-block diffstat + CRLF/BOM notices, Split/Unified + single-side copy, Context/Full + expandable gaps, Head/Tail truncated diff, 500-row progressive render, `Wrap`, Ignore-WS, Swap, Jump + `8px` minimap, `Copy`/`Download .patch`, `Reload` + WS stale hook, aligned vertical `.diff-meta-table` with soft rose `.is-diff-mismatch` & neutral `Modified` row + opt-in `openHexForEntry(meta)` using `preview`, Fullscreen, 2-stage `Escape`) |
| `src/tfb/static/js/09-boot.js` *(renamed from `08-boot.js`)* | Unified internal/external Drag & Drop coordinator (`TFB_DRAG_MIME = "application/x-tfb-entries"`, `.is-drag-source` Move dimming vs `.is-drag-copy-source` Copy restore, compact neutral `setDragImage` ghost, `Alt`/`Option` live Copy modifier + `#drop-pill`, `clearDragState()` cleanup), `#view-toggle`, `v`, `Enter` (selected or focused, intercepting focused `<a class="name-link">` so it opens preview instead of native download), `Esc` layered clear, and `Ctrl/Cmd+A` shortcuts, `beforeunload` dirty guard, WebSocket stale-diff notification hook |
| [file_browser.py](../file_browser.py) | Deterministically rebuilt via `python3 scripts/build.py` |
| [tests/__init__.py](../tests/__init__.py#L1), [tests/test_fs_multipart.py](../tests/test_fs_multipart.py#L15) | Version bump to `2.2.1` |
| [tests/test_frontend_build_and_http.py](../tests/test_frontend_build_and_http.py) | Update dev-cache test filename (`08-boot.js` -> `09-boot.js`), update size ceilings per §2.3 (`< 270 KB` / `< 96 KB` / `< 52 KB`), verify `08-diff.js` + `09-boot.js` `node --check` |
| [tests/test_http_api.py](../tests/test_http_api.py) | Tests for `GET /_tfb/api/thumb`, `GET /_tfb/api/text?snippet=1` + `.pem`/`id_ed25519`/DER `.crt` classification, `GET /_tfb/api/diff` (incl. auth `401`, escape `403`, Head/Tail `truncated: true` + full-file SHA-256, `slice_a`/`slice_b` gap expansion, CRLF/LF & BOM, word-level marks, `mode: image`/`binary` with `mtime_str` + `preview` + NUL-free binary routing, `--read-only` `200`) |
| [tests/test_edge_cases_and_cli.py](../tests/test_edge_cases_and_cli.py) | Unit tests for `is_binary_bytes()` full matrix & `preview_kind_for()` expanded extensions; static guards for `#diff-dialog`, `#diff-summary-bar`, `#diff-stale-banner`, `#diff-minimap`, `#card-grid-view`, `#marquee-box`, `#view-toggle`, `.sort-control-group`, `#sort-dir-btn`, `.sort-dir-label`, `#preview-hex-btn`, `#preview-cancel-edit-btn`, `#preview-dirty-badge`, `#confirm-alt-btn`, `#drop-pill`, zero `<select>`, zero native dialogs |
| [tests/test_e2e_browser.py](../tests/test_e2e_browser.py) | Full Playwright E2E coverage for all 10 areas (§6.2) incl. pre-flight audit regressions (`.name-link` `Enter`, unselected drag preserving `state.selected`, bulk `Clear selection` preserving thumbnails, `--read-only` broken symlink menu, `#view-toggle` computed colors, `.sort-control-group` alignment, Card Mode footer range, `.diff-meta-table` soft rose mismatch + neutral `Modified` + `openHexForEntry`) across desktop + `360px` mobile + Light/Dark + `--read-only` + `--token` |
| [CHANGELOG.md](../CHANGELOG.md), [docs/design.md](../docs/design.md), [README.md](../README.md), [docs/upgrade-v2.2.1.md](./upgrade-v2.2.1.md) | Release notes, updated repo tree (`diff.py`, `08-diff.js`, `09-boot.js`), API table, UI section (§6.8 `v2.2.1`), measured bundle stats, acceptance checkboxes |
| `docs/screenshots/*.png` | Mandatory regeneration of all 4 README screenshots (`main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`, `dark-mode.png`) at `1280×800` against rebuilt `v2.2.1` bundle per [AGENTS.md](../AGENTS.md) |

---

## 5. Compatibility, Accessibility, Security & Risk Analysis

| Area | Risk / Consideration | Mitigation |
| :--- | :--- | :--- |
| `--read-only` mode | Drag/drop mutations, Diff/Hex/Card preview broken, or empty `#row-menu` on broken/escaped symlinks when read-only | Disable all drag-source/drop-target mutations, hide `#picker-mkdir-btn` / Edit controls, and guard `#row-menu` against opening empty on broken/escaped symlinks in `--read-only`; Card Mode, `/_tfb/api/thumb`, `?snippet=1`, Hex Mode, Gallery nav, and `GET /_tfb/api/diff` remain 100% usable |
| `--token` auth & confinement | Unauthenticated thumbnail/diff/snippet leaks or symlink escapes | `GET /_tfb/api/thumb`, `GET /_tfb/api/diff`, and `?snippet=1` execute strictly behind `_check_auth()` (`401`) and `resolve_browse_path()` (`403` on both `a` and `b` in diff) |
| Malformed EXIF IFD1 thumbnails | Out-of-bounds offset, huge payload, non-JPEG bytes, infinite IFD chain | Reuse `visited` cycle guard and `_EXIF_MAX_IFD_ENTRIES`; cap at `<= 256 KB`; require exact `b"\xff\xd8"` SOI + `b"\xff\xd9"` EOI; serve with `nosniff` + `CSP: default-src 'none'`; gracefully return `204 No Content` |
| `is_binary_bytes()` heuristic edge cases | Misclassifying empty files, ANSI logs, split multibyte UTF-8 at `8 KB`, or NUL-free DER binaries | Share one tested helper between `api_text()` and `diff.py`: `0 B` -> text, `\x00` -> binary, whitelist `\x1b` ANSI escapes, flag `> 2%` control bytes, and trim incomplete trailing UTF-8 continuation bytes at the `8,192 B` boundary before decoding |
| `difflib` CPU/memory DoS & huge DOMs | Multi-megabyte logs or tens of thousands of diff rows stalling threads/browser | Bounded Head/Tail window (`1 MB` / `15,000` lines, `truncated: true`), `_diff_opcodes()` prefix/suffix trim + `autojunk` above `200` middle lines, auto-SHA-256 capped at `100 MB`, intra-line word marks skipped on lines `> 500` chars or similarity `< 0.25`, `slice_a`/`slice_b` gap expansion capped at `200` lines, `500`-row progressive DOM rendering, and Split single-side copy guard (`.select-side-a`/`.select-side-b`) |
| SVG XSS in Card Mode | Inline SVG executing scripts | Render SVGs strictly inside `<img src="/_tfb/raw/...">` (plus existing server CSP sandbox header) — never inject raw SVG markup into DOM |
| Flat-namespace bundling collisions | Duplicate private helper names inside `file_browser.py` | Prefix all new diff helpers `_DIFF_*`, keep `_EXIF_*` uniform, verify both `src/tfb` and bundled `BUNDLE` in tests |
| Drag event leaks & stuck highlights | Interrupted drags leaving `#drop-pill`, `.is-drag-source`/`.is-drag-copy-source`, or `.is-drop-target` stuck on screen | Single centralized `clearDragState()` wired to `drop`, `dragend`, `dragleave` (`dragDepth === 0`), and `window.blur` |
| Marquee vs Drag vs scrollbars vs touch | Blank-space Marquee colliding with card HTML5 Drag & Drop, native scrollbar drags, or mobile scrolling | Restrict Marquee strictly to `pointerType === "mouse"`, `button === 0`, empty whitespace outside cards/headers, and inside `clientWidth`/`clientHeight` (excluding scrollbar tracks); card drags always use HTML5 `draggable`; touch never triggers Marquee |
| Two-state desktop interaction impact on existing E2E tests | Older assertions expecting single-click to open/select, `Enter` on `<a class="name-link">` triggering native download, or unselected drag wiping `state.selected` | Migrate affected assertions to single-click `.focused` highlight + explicit Selection Mode (`checkbox`, menu `Select`/`Deselect`, `Ctrl/Cmd+Click`, `Shift+Click`, `Ctrl+A`, Marquee), intercept `Enter` on focused `<a class="name-link">` to call `openEntry()`, keep unselected single-item drag independent of `state.selected`, and preserve touch single-tap fallback |
| Single-file `#bulk-zip-btn` smart `Download` | Existing single-item bulk ZIP test expecting ZIP download when 1 file is selected | Single accessible regular file shows `Download` (raw `/_tfb/download<href>`); folders and `>= 2` items keep `Download ZIP` (`POST /_tfb/api/archive`); verify/update the single-item bulk download E2E assertion accordingly |
| Modal stacking & `Escape` ordering | `Escape` closing fullscreen or Diff while `#confirm-dialog` unsaved prompt is open | Register `#diff-dialog` and `#confirm-alt-btn` in `MODAL_DIALOGS` / `openModalStack`; every dialog keydown/cancel checks `getTopOpenDialog() === dlg` |
| Existing E2E hook compatibility | `#picker-status`, `#preview-sha-bar`, `#drop-zone`, `08-boot.js`, `.diff-binary-grid` | Keep `#picker-status` and `#preview-sha-bar` IDs/semantics intact (fixing layout shift via CSS), keep `#drop-zone` class toggling, update `08-boot.js` -> `09-boot.js` and `.diff-binary-grid` -> `.diff-meta-table` test references explicitly |
| Light / Dark & `360px` mobile | Poor diff/hex contrast or grid overflow on narrow phones | Dedicated paired Light/Dark tokens (`--diff-*`, hex dimmed `00`, `.is-drop-target`, `#drop-pill`, `#view-toggle` white/light-blue states); 2-column mobile Card Mode, `.sort-dir-label` hidden at `<= 480px`, auto-Unified Diff at `<= 680px`, scrollable `.hex-view-wrap`, verified in Playwright |
| `prefers-reduced-motion: reduce` | Unwanted transitions on gallery fade, drop highlights, card hover, or fullscreen | Guard all new transitions/animations under `@media (prefers-reduced-motion: reduce)` |
| Large-file VPN bandwidth | Card Mode pulling multi-MB images or Gallery preloading huge BMPs | Card Mode prefers `<= 256 KB` IFD1 thumbs and skips raw fallback `> 5 MB`; Gallery preloads neighbors only when `size <= 8 MB`; Hex Mode is strictly opt-in and pulls fixed `16 KB` Range pages |
| Tight `ShellAsset.gzip` headroom | Cold shell sits at `51,563 B` / `53,248 B` (`1,685 B` remaining) after `22e054a` | Keep post-review polish CSS/JS concise (reuse `--diff-del-bg` / `--danger` tokens and existing helpers); verify `python3 scripts/build.py --stats` fits approved `< 52 KB` ceiling |

---

## 6. Test Plan (Unit + HTTP/API + Coverage + Playwright Real-Browser E2E)

### 6.1 Unit, HTTP/API, Static Guards & Coverage
1. **EXIF IFD1 thumbnails (`tests/test_http_api.py`):**
   - Synthetic JPEG with valid IFD1 thumbnail returns `200 image/jpeg` matching embedded bytes + `ETag` + `304 Not Modified` on `If-None-Match` + `nosniff` + CSP.
   - JPEG without IFD1 or PNG/GIF returns `204 No Content`.
   - Corrupt/truncated/out-of-bounds/cyclic IFD1 returns `204 No Content` safely (no crash/hang).
   - `--token` unauthenticated -> `401`; escaped symlink -> `403`; `--read-only` -> `200`/`204`.
2. **Text snippet mode (`tests/test_http_api.py`):**
   - `?snippet=1` caps payload at `<= 1,024 B` / `<= 10` lines with `truncated: true` on large files; detects binary (`\x00`); respects auth & confinement.
3. **Pure-stdlib Diff engine & API (`tests/test_http_api.py`):**
   - Identical text -> `mode: "text"`, `identical: true, hunks: []`.
   - Modified text -> accurate `added`/`removed`/`rep` hunks, line numbers, word/token-level `marks_a`/`marks_b` (and noise skip when similarity `< 0.25`).
   - `CRLF` vs `LF` and UTF-8 `BOM` differences detected cleanly (`line_endings_differ`, `bom_a`/`bom_b`, stripped from displayed text).
   - `ignore_ws=1` ignores whitespace-only changes; `context=-1` returns full file context; `slice_a`/`slice_b` gap expansion returns sliced unchanged lines (capped at `200`).
   - Oversized file (`> 1 MB` or `> 15,000` lines) -> returns `200` with `truncated: true`, Head (default) and Tail (`tail=1`, newline-aligned) window diff, and full-file SHA-256 identity verdict.
   - Binary files -> `mode: "binary"` (incl. NUL-free random/DER binary routing via `is_binary_bytes()`), accurate SHA-256 digests, `mtime_str`, `preview`, and `identical` boolean; two images -> `mode: "image"` with `width`/`height` dimensions, `mtime_str`, `preview`, and SHA-256 verdict.
   - Smart text vs binary detection (`tests/test_edge_cases_and_cli.py`, `tests/test_http_api.py`):
     - `is_binary_bytes()` full matrix: `\x00` byte -> binary; `> 2%` control bytes -> binary; NUL-free invalid UTF-8 -> binary; `8,192 B` split multibyte CJK/emoji UTF-8 -> text; ANSI `\x1b` log -> text; `0 B` empty -> text.
     - `preview_kind_for()` expanded extensions/filenames: `.pem`, `.crt`, `.key`, `.pub`, `authorized_keys`, `Caddyfile` -> `"text"`; `.bin`, `.der`, `.unknown` -> `None`.
     - `GET /_tfb/api/text` on `.pem` / `id_ed25519` returns text (`binary: false`), while DER binary `.crt` returns `binary: true`.
   - Missing file (`404`), directory (`400`), escaped symlink on either `a` or `b` (`403`), missing token (`401`), `--read-only` (`200`).
4. **Static guards & build checks (`tests/test_edge_cases_and_cli.py`, `tests/test_frontend_build_and_http.py`):**
   - Assert HTML/bundle includes `#diff-dialog`, `#diff-summary-bar`, `#diff-stale-banner`, `#diff-minimap`, `#card-grid-view`, `#marquee-box`, `#view-toggle`, `.sort-control-group`, `#sort-dir-btn`, `.sort-dir-label`, `#preview-hex-btn`, `#preview-cancel-edit-btn`, `#preview-dirty-badge`, `#confirm-alt-btn`, `#drop-pill`.
   - Assert zero `<select>`, zero `"selection.zip"`, zero native `alert`/`confirm`/`prompt`.
   - Run `node --check` on every `src/tfb/static/js/*.js` (incl. `08-diff.js`, `09-boot.js`) + assembled/minified output.
   - Update dev-cache invalidation test (`09-boot.js`) and enforce §2.3 size ceilings (`< 270 KB` / `< 96 KB` / `< 52 KB`).
   - Run stdlib `trace.Trace` coverage audit across `diff.py`, extended `exif.py`, and modified `http_handler.py` branches.

### 6.2 Playwright Real-Browser E2E (`tests/test_e2e_browser.py`)
1. **Cold-start check:** strictly 2 RTTs on initial load with **0** calls to `/_tfb/api/thumb`, `/_tfb/api/text?snippet=1`, `/_tfb/api/diff`, or `/_tfb/api/exif`.
2. **Zero-jump Move Picker:** open Move on item already in current folder -> assert `boundingBox().y` and `height` remain unchanged (`<= 1px` delta) from immediate open through async load, selecting/deselecting subfolders, and entering an empty folder.
3. **Zero-shift `#preview-sha-bar` & button stability:** in both text and Image Viewer previews, click `#preview-sha-btn` -> assert `#preview-body` `boundingBox().y` and `#preview-image` transform scale change by **`0px` / `0`**, `#preview-sha-bar` paints above content, `#preview-sha-btn` and sibling button x-positions do not shift during `Hashing...` -> `✓ Copied` -> `SHA-256`.
4. **Google Drive Drag & Drop:**
   - External synthetic `drop` over subfolder row/card uploads into that subfolder (not `state.currentPath`); drop on breadcrumb/`#back-btn` uploads to ancestor; drop on blank canvas uploads to `state.currentPath`.
   - Internal drag of single unselected item drags **without** entering Selection Mode (`#bulk-bar` stays hidden) and **without** wiping existing `state.selected`; Card Mode drag-to-folder moves cleanly; source row/card shows `.is-drag-source` dimming in Move mode and switches live to `.is-drag-copy-source` when `Alt` is held; compact neutral drag ghost attached; batch drag moves/copies selected items (`(1)` suffix in same parent).
   - Self-nesting drag blocked; `--read-only` disables drag/drop cleanly; zero stuck `.is-drag-source` / `.is-drag-copy-source` / `#drop-pill` / `.is-drop-target`.
5. **List & Card Mode, two-state focus vs Selection Mode, Marquee & smart `#bulk-bar`:**
   - `#view-toggle` sits inside `.header-row` right of `#address-bar` and left of `ZIP` (zero toolbar wrap at `680px`/`480px`/`360px` & `--read-only`); assert via `getComputedStyle()` that Day & Dark themes cleanly swap crisp white inactive fill vs soft light-blue active tint; toggle List <-> Card (`localStorage` persisted, `v` shortcut).
   - Card Mode `.sort-control-group` joins `#sort-dropdown` and `#sort-dir-btn` (`↑ Asc` / `↓ Desc`) seamlessly (`<= 2px` gap) and hides `.sort-dir-label` (`↑` / `↓` only) at `360px` mobile.
   - Verify two-state desktop interaction across **both** List & Card: single-click moves `.focused` highlight only (never checks checkbox or opens `#bulk-bar`, even when already in Selection Mode); checkbox click, right-click/`···` `Select` (`Deselect`), `Ctrl/Cmd+Click`, `Shift+Click` across `Folders` + `Files`, `Ctrl/Cmd+A`, or Marquee enter/modify Selection Mode; bulk `Clear selection` updates in-place via `syncSelectionDom()` with zero Card Mode thumbnail reload; blank click clears selection and focus; `dblclick` opens folder or `#preview-dialog`; focusing `<a class="name-link">` and pressing `Enter` opens preview/folder (no native download); `Enter` opens sole selected item or focused item when unselected; `Esc` clears menus -> Selection Mode -> focus.
   - Verify `--read-only` right-click on a broken/escaped symlink never opens an empty `#row-menu`.
   - Verify touch-emulation (`has_touch=True` / touch pointer) falls back to single tap opening immediately with visible checkboxes.
   - Verify smart `#bulk-bar`: 1 regular accessible file displays `Download` (triggers direct `/_tfb/download/...`); 1 folder or `>= 2` items displays `Download ZIP` (`POST /_tfb/api/archive`).
   - Verify Google Drive `Folders` + `Files` sections, minimalist card chrome (no extra download buttons on card face), JPEG `object-fit: cover` vs PNG/SVG `object-fit: contain` + `.has-grid`, lazy JPEG thumbnail/fallback `<img>` & text snippet loading, Card Mode scroll footer `Showing X–Y of N items` parity, `0px` `#bulk-bar` layout shift in Card Mode, Light/Dark contrast, and `360×640` 2-column zero horizontal overflow.
   - Verify mouse-only Card Mode Marquee box selection: plain drag over blank whitespace selects intersected cards, `Ctrl+drag` toggles against snapshot, dragging on a card starts Drag & Drop (not Marquee), and dragging native scrollbar tracks never triggers Marquee.
   - Verify blank-canvas right-click context menu in both Card & List modes (`New folder`, `Upload`, `Refresh`, `Select all`, view toggle; `--read-only` hides write actions).
6. **Smooth trackpad/pinch zoom:** dispatch series of small `deltaY: -2` wheel events -> assert scale increases gently (`< 1.3×`, not slamming to `8×`); dispatch `ctrlKey: true` pinch deltas -> smooth cursor-anchored zoom; mouse notch `deltaY: -100` -> `~1.17×`.
7. **Image Gallery navigation:** verify order matches active sort + filter; circular wrap-around via `ArrowLeft`/`ArrowRight` and edge `<`/`>` buttons; `#preview-img-counter` updates; fullscreen and EXIF drawer remain open and EXIF reloads for next image; hidden when only 1 image.
8. **Smart text/binary detection & strictly opt-in Hex Mode:** `.pem`/`.crt`/`.key` and unknown text files (`id_ed25519`, `app.conf.bak`) open directly in text preview; known binary `.bin` files open `#preview-binary-card` with **zero** network requests and **zero** browser download; clicking `Open Hex Viewer` then loads `16 KB` Range Hex view showing Offset + 8+8 Hex + ASCII; verify paging `Next`/`Prev`, `Go to offset` (`0x40`), Hex↔ASCII synced hover highlight, `Copy Hex` `.is-copied` feedback, text file `Text ↔ Hex` toggle, and `0 B` empty file clean state.
9. **Online Diff:** select 2 files -> `#bulk-diff-btn` opens `#diff-dialog`; single-file `Compare with...` uses `#picker-dialog` in `mode: "file"` across subfolders; verify `#diff-summary-bar` (`+N −M`, 5-block diffstat, `CRLF ↔ LF` badge), expandable `.diff-gap-row` click, Head/Tail truncated large-file diff + progressive `Load more` rows, Split/Unified (auto-Unified at `360px`), Split single-side copy classes (`.select-side-a`/`.select-side-b`), `#diff-minimap` click-to-jump, Context/Full, `Wrap` toggle, Ignore spaces, Swap A↔B, Prev/Next jump (`[`/`]`), `Copy patch` (`.is-copied`) & `Download .patch`, live WebSocket `#diff-stale-banner` + `Reload diff`, Fullscreen + 2-stage `Escape`, aligned vertical 3-column `.diff-meta-table` for `binary` and mismatched-dimension/format `image` diffs with soft rose `.is-diff-mismatch` (non-neon) on differing Filename/Path/Size/Format/Dimensions/SHA-256 and neutral `Modified` row + per-side SHA-256 copy + `Open in Hex Viewer` returning cleanly on both image & binary modes, Light/Dark & `--read-only`.
10. **Edit Mode `Cancel` & dirty guard:** enter Edit -> assert `Head`/`Tail`/`Wrap`/`Copy` hidden and `Cancel` visible; edit text -> `#preview-dirty-badge` visible; click `Cancel` / `×` / `Esc` / `Hex` -> 3-way modal appears; **`Keep editing`** preserves edits; **`Discard`** exits cleanly; **`Save & close`** saves and closes; `Ctrl+S` saves in place clearing badge; fullscreen 1st `Esc` exits fullscreen without prompting or losing edits.

---

## 7. Acceptance Criteria & Phased Execution Runbook

### 7.1 Acceptance Criteria
- [x] `#picker-dialog` exhibits `0px` vertical jump on open, `"Already in this folder"`, selection toggle, `+ New folder`, and navigation; supports `mode: "file"` for Diff.
- [x] `#preview-sha-bar` floats over `.preview-content-shell` with `0px` push on `#preview-body` and `0` Image Viewer re-fit jumps; copy buttons stay fixed-width; `copyText()` uses `preventScroll: true`.
- [x] Google Drive Drag & Drop supports targeted external uploads and in-UI single/batch Move & `Alt`-Copy across subfolder rows, folder cards, breadcrumbs, and `#back-btn` with non-occluding `#drop-zone` + `#drop-pill`, source Move dimming (`.is-drag-source`) vs Copy restore (`.is-drag-copy-source`), compact neutral `setDragImage` ghost, and unselected drag without entering Selection Mode.
- [x] Two-state desktop interaction model across List & Card modes (single-click `.focused` highlight only; explicit Selection Mode via checkbox, right-click `Select`/`Deselect`, `Ctrl/Cmd+Click`, `Shift+Click`, `Ctrl+A`, or Marquee; blank-click clear; `dblclick` open with zero auto-download; `Enter` opens selected or focused; `Esc` layered clear; touch single-tap fallback) plus smart `#bulk-bar` (`Download` on 1 regular file; `Download ZIP` on folder or `>= 2` items).
- [x] `#view-toggle` sits in `.header-row` beside `ZIP` (`v`, persisted in `localStorage`, white inactive vs soft light-blue active fill in Day/Dark themes) with Google Drive `Folders` + `Files` Card sections, minimalist card chrome, smart `cover`/`contain` + `.has-grid` image fit, `0px`-shift `.card-header-bar` with joined `.sort-control-group` (`↑ Asc` / `↓ Desc`, compact `↑` / `↓` on mobile) + `#bulk-bar`, mouse-only blank-space Marquee box selection (`#marquee-box`), blank-canvas right-click context menu (Card & List), pure-stdlib lazy EXIF IFD1 thumbnails (`GET /_tfb/api/thumb`) + `?snippet=1` text previews, and `360px` 2-column zero overflow.
- [x] Image zoom uses continuous `deltaMode`-normalized exponential scaling (pinch vs scroll) and prevents Safari `gesture*` page zoom.
- [x] Image Gallery supports wrap-around prev/next navigation in exact active user order, keeping fullscreen and EXIF drawer open with race-guarded reloads and `<= 8 MB` neighbor preloading.
- [x] Smart text/binary detection (expanded `TEXT_EXTENSIONS`/`TEXT_FILENAMES` incl. `.pem`/`.crt`/`.key`/`.pub`, shared `is_binary_bytes()`, `KNOWN_BINARY_EXTS` zero-request card vs unknown-extension `api_text` probe) + strictly opt-in Hex Mode (`#preview-binary-card` with `Download` + `Open Hex Viewer`, 0 Range bytes fetched until clicked; `16 KB` HTTP `Range` pages with `Go to offset`, synced Hex↔ASCII hover, and `Copy Hex`).
- [x] Online Diff (`src/tfb/diff.py`, `GET /_tfb/api/diff`, `#diff-dialog`) supports 2-file and cross-folder `Compare with...` entry points, 2-layer red/green + word-level intra-line highlighting, `#diff-summary-bar` (5-block diffstat, CRLF/LF & BOM notices), 3-tier large-file defense (expandable gaps, Head/Tail `1 MB`/`15,000`-line bounded diff + full-file SHA-256 check, `500`-row progressive rendering), Split/Unified with single-side copy guard, `8px` minimap, `Wrap`, Ignore-WS, Swap, Jump, `Copy`/`Download .patch`, `Reload` + live WS stale banner, aligned vertical 3-column `.diff-meta-table` for binary/image modes (soft rose `.is-diff-mismatch` highlight, neutral `Modified` row, opt-in Hex links), and Fullscreen.
- [x] Text Edit Mode adds `Cancel`, hides `Head`/`Tail`/`Wrap`/`Copy`, tracks `Unsaved` dirty state, binds `Ctrl+S`/`Cmd+S`, and guards `×`/`Esc`/`Cancel`/`Hex`/`beforeunload` via 3-way `#confirm-dialog`.
- [x] Strictly 2-RTT cold boot preserved; `python3 scripts/build.py --check`, `--stats` (within `< 270 KB` / `< 96 KB` / `< 52 KB`), per-module `node --check`, stdlib `trace` audit, and `python3 -m unittest -v test_file_browser.py` pass 100% (`89/89`, **`0 skipped`**), zero native dialogs, and zero console errors after post-review UX polish edits.
- [x] Version `2.2.1` and measured metrics synchronized across `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `file_browser.py`, `tests/`, `CHANGELOG.md`, `docs/design.md`, `README.md`, and `docs/upgrade-v2.2.1.md`, with all 4 `docs/screenshots/*.png` regenerated against the final rebuilt `v2.2.1` bundle.
- [ ] Work completed on permanent `dev` branch; dynamic Git identity verified; **explicit user confirmation obtained before `git commit`, `git push`, PR, or tag `v2.2.1`**.

### 7.2 Phased Execution Runbook

| Phase | Actions | Key Files | Verification Gate |
| :--- | :--- | :--- | :--- |
| **Phase 0: Branch & Plan Doc** *(landed on `dev`, `22e054a`)* | Synced permanent `dev` branch and wrote English `docs/upgrade-v2.2.1.md`. | `docs/upgrade-v2.2.1.md` | Completed; plan signed off before coding. |
| **Phase 1: Backend Core & Thin Router** *(landed on `dev`, `22e054a`)* | Implemented `src/tfb/diff.py` (`_DIFF_*`), `extract_jpeg_thumbnail()` in `src/tfb/exif.py`, `GET /_tfb/api/thumb`, `GET /_tfb/api/diff`, `?snippet=1` in `http_handler.py`, and `"diff.py"` in `scripts/build.py` `MODULE_ORDER`. | `src/tfb/diff.py`, `src/tfb/exif.py`, `src/tfb/http_handler.py`, `scripts/build.py` | Completed; unit & API tests passed. |
| **Phase 2: Frontend HTML & CSS** *(landed on `dev`, `22e054a`)* | Updated `index.html` and split CSS (`01-tokens-base.css`, `02-layout-table.css`, `03-modals-preview.css`). | `src/tfb/static/index.html`, `src/tfb/static/css/*.css` | Completed; Light/Dark, `360px`, reduced motion clean. |
| **Phase 3: Frontend Modular JS** *(landed on `dev`, `22e054a`)* | Updated `01-core.js`, `03-table.js`–`07-uploads.js`; added `08-diff.js`; renamed `08-boot.js` -> `09-boot.js`. | `src/tfb/static/js/*.js` | Completed; per-module `node --check` passed. |
| **Phase 4: Build & Size Ceilings** *(landed on `dev`, `22e054a`)* | Rebuilt `file_browser.py` (`253,528 B` disk / `93,973 B` gzip / `51,563 B` shell gzip), updated ceilings & `09-boot.js` dev-cache test. | `file_browser.py`, `tests/test_frontend_build_and_http.py` | Completed; `--check` exited `0`, within §2.3 ceilings. |
| **Phase 5: Full Test, Coverage & E2E Suite** *(landed on `dev`, `22e054a`)* | Implemented §6 tests and stdlib `trace` audit; fixed `diff.py` `_diff_opcodes()` perf and `test_e2e_browser.py` LIFO cleanup. | `tests/*.py` | Completed; `88/88` tests passed (`0 skipped`). |
| **Phase 6: Version, Rebuild, Screenshots & Docs Sync** *(landed on `dev`, `22e054a`)* | Bumped `2.2.1`, rebuilt `file_browser.py`, regenerated 4 `1280×800` screenshots, synced docs, committed `22e054a`, pushed to `origin/dev`. | Versioned files, `file_browser.py`, docs, `docs/screenshots/*.png` | Completed; clean push `80ee169..22e054a` on `dev`. |
| **Phase 6.5: Post-Review UX Polish & Pre-Flight Hardening** *(landed on `dev`, `acaf09d`)* | Implemented all 6 UX revisions + 8 pre-flight audit fixes + `Shift+Click` anchor fix + `[id]` auto-binder in `01-core.js`; rebuilt `file_browser.py` (`256,942 B` disk / `95,241 B` gzip / `52,085 B` shell gzip); expanded tests to `89/89`; regenerated 4 `1280×800` screenshots & synced release docs. | `src/tfb/fs.py`, `src/tfb/diff.py`, `src/tfb/http_handler.py`, `src/tfb/static/**`, `file_browser.py`, `tests/*.py`, docs, screenshots | Completed; pushed `22e054a..acaf09d` on `dev`. |
| **Phase 6.6: Diff Alignment, Selection Toggle, EXIF Pin & Dismiss Fixes** *(implemented on `dev`, uncommitted)* | Merged image Diff `Preview` row into `.diff-meta-table` (`0px` centerline alignment) + `View EXIF`; unified Diff `.modal-header` (inline verdict pills + `Swap`/`Reload`, hiding `#diff-toolbar` on non-text); grouped Split/Unified `[A]`/`[B]` headers with `2px` divider; Selection Mode click-to-toggle + auto-exit at `0`; capture-phase menu dismissal; two-step document-level blank-click clear; EXIF `Pin`/`Pinned` (`tfb_exif_pin_v2`) + immediate `.has-exif-open` auto-widen (`min(1320px, 96vw)`); fixed stale `searchTimer` race on recursive toggle, mobile Split Diff 4th-column hiding, `loadDiff()` error toolbar clearing/safe text, `ev.target.closest` guards & `_appendMenuButton` stopPropagation; compacted `06-preview.js`/`08-diff.js` DOM helpers (`258,196 B` disk / `96,076 B` gzip / `53,018 B` shell gzip). | `src/tfb/static/index.html`, `src/tfb/static/css/*.css`, `src/tfb/static/js/{01-core,03-table,04-menus,06-preview,08-diff,09-boot}.js`, `file_browser.py`, `tests/test_e2e_browser.py`, docs | Completed; awaiting user review before Phase 7 commit/push. |
| **Phase 7: Confirm & Release** *(next)* | Verify dynamic Git identity per [AGENTS.md](../AGENTS.md); summarize diff/stats/tests; **obtain explicit user confirmation before `git commit`, `git push`, PR `dev -> main`, and tag `v2.2.1`** (preserving `dev`). | Git `dev` / PR / `main` / tag `v2.2.1` | Clean branches, PR, release tag, and commit identity. |
