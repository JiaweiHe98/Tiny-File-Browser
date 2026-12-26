# Tiny File Browser — v2.1.3 Upgrade Plan & Design Note

> **Status:** Implemented & Verified on `dev` — Pending Commit & PR (Baseline `v2.1.2` @ `172db5e` -> `v2.1.3`)  
> **Branching:** Unified permanent `dev` branch -> PR/merge to `main` -> annotated tag `v2.1.3`  
> **Scope:** Zero-layout-shift table-header contextual selection bar, Google Drive-style bottom-right collapsible upload dock + unified toast stack, honest mixed folder/file selection size & single-line footer statistics, `#select-all` indeterminate sync, upload queue reliability fixes, and unified custom confirmation modal replacing native `window.confirm()` on delete (plus eliminating native `window.prompt()` clipboard fallback).  
> **Runtime Policy:** 100% Python standard library at runtime (zero new backend endpoints, zero runtime dependencies); frontend assets compiled via pinned `esbuild@0.28.2` (`devDependencies` only).

---

## 1. Problem Statement & Empirical Baseline (`v2.1.2`)

### 1.1 Verified Functional & UX Issues

Inspection of `v2.1.2` (`172db5e`) identified six concrete issues:

1. **Abrupt bulk-selection popup visuals & layout shift (`#bulk-bar`)**
   - Locations: [index.html](../src/tfb/static/index.html#L105-L114), [app.css](../src/tfb/static/app.css#L555-L568), [app.js](../src/tfb/static/app.js#L815-L827).
   - `#bulk-bar` sits inside `.toolbar-panel` directly above [`#table-shell`](../src/tfb/static/index.html#L130-L162) and toggles via `hidden` inside [`updateBulkBar()`](../src/tfb/static/app.js#L815-L827).
   - Selecting the first row or clearing selection abruptly shifts the entire file table down/up by **`~52px`** right beneath the user's cursor, causing misclicks during rapid multi-selection.
   - Visually, it renders as a standalone blue-bordered rounded card (`border: 1px solid var(--accent); border-radius: 9px; background: var(--accent-soft)`) with no transition, making it feel like an intrusive popup dialog.

2. **Abrupt upload status panel shift & lifecycle bugs (`#upload-status`)**
   - Locations: [index.html](../src/tfb/static/index.html#L116-L127), [app.css](../src/tfb/static/app.css#L570-L607), [app.js](../src/tfb/static/app.js#L1166-L1316), [app.js](../src/tfb/static/app.js#L1636-L1640).
   - **Severe layout shift:** Because `#upload-status` also lives inside `.toolbar-panel`, starting an upload and expanding the result list pushes the file table down by **`~100-190px`**.
   - **Active-upload close bug:** Clicking `#close-upload-status` (`x`) while uploads are running sets `#upload-status` to `hidden` and clears `#upload-results`, while XHR uploads continue silently in the background with no way to view progress or click `#cancel-upload-btn`.
   - **Empty-folder-only upload & `createEmptyDirs()` bugs** ([app.js](../src/tfb/static/app.js#L1166-L1174), [L1220-L1222](../src/tfb/static/app.js#L1220-L1222), [L1304-L1314](../src/tfb/static/app.js#L1304-L1314)): Uploading only empty folders (`files.length === 0 && emptyDirs.length > 0`) calls `createEmptyDirs()` yet finishes with `"0 uploaded"` and `"0 B/s avg"`. Additionally, `createEmptyDirs()` hardcodes `state.currentPath` (unsafe when navigating away during queued batches), ignores HTTP/JSON failure responses (`catch (_) {}`), and cannot be aborted on Cancel.
   - **Concurrent upload stomping bug** ([app.js](../src/tfb/static/app.js#L1183-L1194)): Triggering another upload while a batch is still in progress resets `state.activeUploads`, wipes `#upload-results`, and corrupts aggregate progress and summary reporting.

3. **Misleading folder + file selection size calculation**
   - Backend [`inspect_entry()`](../src/tfb/fs.py#L290-L357) intentionally sets `size = None` (to avoid expensive recursive disk scans during directory listing) for:
     - directories (L330) and symlinks pointing to directories (L322);
     - escaped symlinks (`escaped: true`, L318) and broken symlinks (`broken: true`, L326);
     - non-regular entries (`kind: "other"`, L337).
   - Frontend [`updateBulkBar()`](../src/tfb/static/app.js#L815-L827) nevertheless sums non-null `item.size` values and appends the total:
     ```js
     if (item && item.size) bytes += item.size;
     el.bulkSummary.textContent = `${count} selected` + (bytes > 0 ? ` (${humanSize(bytes)})` : "");
     ```
   - Resulting inaccuracies:
     - **Mixed selection distortion:** Selecting 1 large folder + 1 `80 B` file displays `2 selected (80 B)`, silently counting the folder as `0 B`.
     - **Unknown-size entries dropped:** Broken/escaped symlinks or non-regular files are silently omitted from the byte total.
     - **Zero-byte file inconsistency:** Checking `bytes > 0` omits `(0 B)` when only empty regular files are selected.
     - **Search-mode metadata loss:** Building `byPath` solely from `state.searchEntries || state.entries` can drop type/size metadata for previously selected paths when toggling filter/search mode.

4. **Unsynchronized `#select-all` checkbox, missing `indeterminate` state & Shift+Click bounds bug**
   - Single-row checkbox clicks ([app.js](../src/tfb/static/app.js#L613-L629)) never update `#select-all` on non-Shift clicks.
   - Unchecking one item after Select All leaves `#select-all` checked; manually checking every visible item leaves `#select-all` unchecked; partial selections never set `indeterminate = true`.
   - Filtering or toggling hidden files after a row click leaves `state.lastCheckedIndex` pointing past `visible.length - 1`, where a subsequent Shift+Click throws `TypeError` on `visible[i].path`.

5. **Ambiguous footer statistics (`renderFooter()`, [app.js](../src/tfb/static/app.js#L800-L813))**
   - Folder-only directories display `5 items (5 folders, 0 files, 0 B)` (misleading `0 B`).
   - Mixed directories display `11 items (5 folders, 6 files, 28.4 KB)`, obscuring whether `28.4 KB` includes folders, and lumping broken/escaped symlinks into the `files` count.
   - Empty directories display verbose `0 items (0 folders, 0 files, 0 B)`.
   - On narrow viewports (`<= 520px` / `360px`), `.app-footer` ([app.css](../src/tfb/static/app.css#L918-L929)) wraps onto 2-3 lines (`48-65px` tall), consuming vertical space and colliding with bottom-anchored floating UI.

6. **Native browser dialog inconsistency on Delete (`window.confirm`) & plain-HTTP copy fallback (`window.prompt`)**
   - Locations: [index.html](../src/tfb/static/index.html#L193-L210), [app.js](../src/tfb/static/app.js#L204-L237), [app.js](../src/tfb/static/app.js#L898-L905), [app.js](../src/tfb/static/app.js#L979-L992), [app.js](../src/tfb/static/app.js#L1694).
   - New Folder, Rename, Move, and Copy already use the themed custom modal `<dialog id="prompt-dialog" class="modal compact-modal">` via `openPrompt()`, whereas `deleteEntries()` ([app.js](../src/tfb/static/app.js#L979-L992)) still invokes OS-native `window.confirm(msg)`, ignoring Light/Dark theme styling and rendering inconsistently across browsers.
   - `#bulk-delete-btn` ([app.js](../src/tfb/static/app.js#L1694)) passes literal `"selected items"` as `label`, displaying `Delete "selected items" permanently?` even when only 1 item is selected.
   - `copyText()` ([app.js](../src/tfb/static/app.js#L898-L905)) falls back directly to native `window.prompt("Copy:", text)` whenever `navigator.clipboard` is unavailable — which happens routinely on plain-HTTP WireGuard/LAN origins (e.g., `http://10.x.x.x:8000`) where Secure Context Clipboard API is disabled.

### 1.2 `v2.1.2` Artifact & Regression Guard Baseline

Per [CHANGELOG.md](../CHANGELOG.md#L27) and [tests/test_frontend_build_and_http.py](../tests/test_frontend_build_and_http.py#L101-L104):

| Metric | `v2.1.2` Measured | Current Test Ceiling | Remaining Headroom |
| :--- | :---: | :---: | :---: |
| `file_browser.py` disk size | `134,114 B` (`131.0 KB`) | `< 135 KB` (`138,240 B`) | `4,126 B` |
| `file_browser.py` `gzip -9` wire | `44,449 B` (`43.4 KB`) | `< 45 KB` (`46,080 B`) | `1,631 B` |
| Cold SPA shell (`ShellAsset.gzip`) | `19,831 B` (`19.4 KB`) | `< 20 KB` (`20,480 B`) | **`649 B`** |

*(Throughout this document, `KB` denotes binary KiB = `1,024 B`, matching all build stats and test assertions. Because cold gzip shell headroom is `649 B` and `file_browser.py` `gzip -9` headroom is `1,631 B`, `v2.1.3` stays concise and adjusts ceilings deliberately as documented in Section 4.3.)*

---

## 2. Three-Zone Zero-Collision Spatial Architecture

### 2.1 Why Upload and Select Should Not Both Sit at the Bottom

If Upload is docked bottom-right (`340-360px` wide, `right: 16px`) like Google Drive and Select is rendered as a centered bottom pill (`~460px` wide):

| Viewport Width | Centered Select Span (`~460px`) | Bottom-Right Upload Span (`340px` / `360px`) | Outcome |
| :---: | :---: | :---: | :--- |
| `1280px` | `[410, 870]` | `[924, 1264]` / `[904, 1264]` | Tight gap of `54px` / `34px` |
| **`1024px`** | **`[282, 742]`** | **`[668, 1008]` / `[648, 1008]`** | **Direct overlap of `74px` / `94px`** |
| `<= 768px` / `360px` | Full/centered | Full/bottom-right | **Total collision**; stacking covers 4-5 file rows |

Separating them vertically — matching Google Drive's own architecture — guarantees zero horizontal or vertical overlap at every viewport size: contextual selection integrates into the table header, while Upload and Toasts share one bottom-right vertical dock.

### 2.2 Viewport Layout Diagram

```text
+-----------------------------------------------------------------------+
| Header + Unified Address Bar                                   [ZIP]  |
+-----------------------------------------------------------------------+
| Toolbar: [Upload v] [On conflict v] [New folder]   [Filter] [Rec][Hid]|
+-----------------------------------------------------------------------+
| #table-shell                                                          |
| +-------------------------------------------------------------------+ |
| | [x] | 3 selected (1 folder, 2 files)  [Download ZIP][Move][Copy]x | | <- Zone 1: #bulk-bar (in-place header, 0px shift)
| +-----+-------------------------------------------------------------+ |
| | [ ] | docs                                           [ZIP] [...]  | |
| | [x] | cli_sample.py                        5.8 KB    [v]   [...]  | |
| | ...                                                               | |
| |                                        +------------------------+ | |
| |                                        | Toast: Copied path     | | | <- Zone 3: #toast-container (stacked above)
| |                                        +------------------------+ | |
| |                                        +------------------------+ | |
| |                                        | o Uploading 42%  v  x  | | | <- Zone 2: #upload-status (collapsible dock)
| |                                        | ======---------------  | | |
| |                                        | note.txt          Done | | |
| |                                        +------------------------+ | |
| +-------------------------------------------------------------------+ |
+-----------------------------------------------------------------------+
| .app-footer: 11 items (5 folders, 6 files: 28.4 KB)  Disk free: ...   |
+-----------------------------------------------------------------------+
```

- **Zone 1 (Top Table Header — `#bulk-bar` inside `#table-shell`):** Replaces the area of `<thead>` to the right of sticky `#select-all`. Top toolbar controls (`Upload`, `Filter`, `Recursive`, `Hidden`) stay fully usable and existing `680px-677px` responsive toolbar monotonicity tests ([test_e2e_browser.py](../tests/test_e2e_browser.py#L291-L344)) remain untouched.
- **Zone 2 (Bottom-Right Collapsible Dock — `#upload-status` inside `#floating-dock`):** Anchored cleanly above single-line `.app-footer` (`right: 16px; bottom: 40px;`, with `right: 12px;` at `<= 480px`) so `Disk free` is never obscured (`~30.4px` footer vs `40px` dock bottom). Toggles smoothly between expanded card and compact collapsed header tray (`border-radius: 12px`).
- **Zone 3 (Unified Bottom-Right Dock Stack — `#toast-container` inside `#floating-dock`):** Placed above `#upload-status` inside a shared flex-column container (`gap: 8px`, `#toast-container:empty { display: none; }`), guaranteeing Toasts always stack `8px` above the upload tray with mathematically zero overlap across `1280px` down to `360px`.

### 2.3 Z-Index Layering Contract

| Layer / Selector | `z-index` | Notes |
| :--- | :---: | :--- |
| `thead th` | `5` | Standard sticky table header ([app.css](../src/tfb/static/app.css#L698-L709)) |
| `.table-shell::before` / `::after` | `6` | Scroll overflow edge shadows ([app.css](../src/tfb/static/app.css#L642-L664)) |
| `#bulk-bar` | `8` | Overlays `<thead>` columns right of `#select-all` |
| `th.check-cell` | `9` | Sticky top-left corner cell (`left: 0; top: 0`), always above `#bulk-bar` |
| `#floating-dock` (`#toast-container` + `#upload-status`) | `35` | Above table & `#bulk-bar`, **below** floating menus so bottom-right `...` row menus are never buried (`#toast-container` moves from `position: fixed; z-index: 60` into this shared dock) |
| `.dropdown-panel` (`#upload-more-panel`, `#conflict-panel`, `#row-menu`, `#crumb-menu`) | `40` | All dropdown and row menus ([app.css](../src/tfb/static/app.css#L512-L524)) |
| `#drop-zone` | `50` | Full-viewport drag-and-drop overlay ([app.css](../src/tfb/static/app.css#L609-L628)) |
| `<dialog class="modal">` | Native top-layer | Preview, prompt, confirm, and shortcuts modals |

---

## 3. Detailed Component Design

### 3.1 Table-Header Contextual Selection Bar (`#bulk-bar`) & `#select-all` Sync

#### DOM (`src/tfb/static/index.html`)
- Move `#bulk-bar` out of `.toolbar-panel` into `#table-shell` as a sibling of `#table-wrap`.
- Preserve all existing IDs and classes: `#bulk-bar`, `#bulk-summary`, `#bulk-zip-btn`, `#bulk-move-btn`, `#bulk-copy-btn`, `#bulk-delete-btn`, `#bulk-clear-btn`, `.write-only` (keeping [test_e2e_browser.py](../tests/test_e2e_browser.py#L561-L568) compatible).
- **ZIP button compaction (single inline flex item):** Place `<span><span class="bulk-zip-prefix">Download </span>ZIP</span>` on a single line inside `#bulk-zip-btn`. Because `.button` uses `display: inline-flex; gap: 5px;` ([app.css](../src/tfb/static/app.css#L406-L410)), wrapping both parts in one outer `<span>` prevents Flexbox from splitting them into two flex items (which would strip the trailing space and inject a `5px` flex gap), preserves natural single-space desktop rendering and `textContent === "Download ZIP"`, avoids trailing whitespace after `ZIP` in `minify_html()`, and cleanly hides `.bulk-zip-prefix` at `<= 680px` with zero extra CSS gap rules.
- **Clear button compaction:** Add `title="Clear selection (Esc)"` and `aria-label="Clear selection"` to `#bulk-clear-btn` with explicit inner markup `<span class="bulk-clear-label">Clear</span><span class="bulk-clear-icon" aria-hidden="true">&times;</span>`. Hide `.bulk-clear-icon` on desktop; at `<= 680px`, hide `.bulk-clear-label` and show `.bulk-clear-icon` (`×`).

#### CSS & Visual Integration (`src/tfb/static/app.css`)
- Overlay positioning inside `#table-shell` (removing legacy `.bulk-bar` card border/radius and `flex-wrap: wrap` at [app.css](../src/tfb/static/app.css#L555-L568)):
  ```css
  #bulk-bar {
      position: absolute;
      top: 0;
      left: var(--check-w, 38px);
      right: var(--vscroll-w, 0px);
      height: var(--thead-h, 39px);
      z-index: 8;
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: nowrap;
      gap: 8px;
      padding: 0 10px;
      background: var(--accent-soft);
      border-bottom: 1px solid var(--line);
      animation: bulkBarIn 0.12s ease-out;
  }
  .bulk-actions {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: nowrap;
      flex: 0 0 auto;
  }
  @keyframes bulkBarIn {
      from { opacity: 0; }
      to { opacity: 1; }
  }
  ```
  Disable `animation` under `@media (prefers-reduced-motion: reduce)`. Also update `.table-shell::before` fallback at [app.css](../src/tfb/static/app.css#L654) from `var(--thead-h, 34px)` to `var(--thead-h, 39px)` (matching empirically measured `39.44px` `thead` height).
- Toggle `.has-selection` on `#table-shell`:
  ```css
  #table-shell.has-selection thead th {
      background: var(--accent-soft);
  }
  #table-shell.has-selection thead th:not(.check-cell) > * {
      visibility: hidden;
  }
  ```
  Coloring all `thead th` eliminates any subpixel border seam between `th.check-cell` and `#bulk-bar` under `border-collapse: collapse`, while `visibility: hidden` on non-check header children removes obscured `.sort-btn` and `.column-resizer` buttons from keyboard Tab order and screen readers with `0px` layout shift.
- Horizontal scroll safety: add `position: sticky; left: 0; top: 0; z-index: 9;` on `th.check-cell` so `#select-all` stays pinned at `(0, 0)` when `.table-wrap` scrolls horizontally (`681px-750px`).
- **Dynamic `--check-w` & synchronous metric sync:** Measure `th.check-cell` width (`--check-w`) alongside `--thead-h`, `--vscroll-w`, and `--hscroll-h` inside `updateTableScrollIndicators()` so saved `localStorage` column resizes or browser zoom never misalign `#bulk-bar`. Call `updateTableScrollIndicators()` **synchronously** inside `updateBulkBar()` when `count > 0` (eliminating any 1-frame mismatch before the next `requestAnimationFrame`).
- **Narrow-screen (`<= 680px` down to `360px`) width budget:**
  - At `<= 680px`: hide `.bulk-zip-prefix` (`ZIP`) and `.bulk-clear-label`, reveal `.bulk-clear-icon` (`×`), set `#bulk-bar { padding: 0 6px; gap: 4px; }`, `#bulk-summary { font-size: 12px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }`, `.bulk-actions { gap: 3px; }`, and `.bulk-actions .compact-btn { padding: 3px 5px; font-size: 11.5px; }`.
  - **Empirical `360px` math:** `360px` viewport - `28px` `.app-main` padding - `2px` `#table-shell` borders = `330px` inner width; subtracting `38px` `.col-check` leaves `292px` (`282px` when a `10px` vertical scrollbar `--vscroll-w` is visible); subtracting `12px` horizontal padding and `4px` gap yields `276px` (`266px` with scrollbar). Whereas `padding: 3px 6px; font-size: 12px; gap: 4px` measured `231.9px` in Chromium (squeezing summary to `44.1px` / `34.1px`), tightening to `gap: 3px; padding: 3px 5px; font-size: 11.5px` brings the five buttons (`ZIP`, `Move`, `Copy`, `Delete`, `×`) down to `~206px`, leaving `~70px` (`~60px` with vertical scrollbar) for `#bulk-summary` with zero wrapping, zero button clipping (`bulkBar.scrollWidth <= bulkBar.clientWidth + 1`), and `docScrollW <= 360`.

#### `#select-all` Sync Helper, Shift+Click Bounds & Dropdown-First `Escape` (`src/tfb/static/app.js`)
- Add `syncSelectAllState(visible)`:
  ```js
  function syncSelectAllState(visible) {
      const items = visible || getVisibleEntries();
      let selectedVisible = 0;
      for (const e of items) {
          if (state.selected.has(e.path)) selectedVisible += 1;
      }
      el.selectAll.checked = items.length > 0 && selectedVisible === items.length;
      el.selectAll.indeterminate = selectedVisible > 0 && selectedVisible < items.length;
  }
  ```
  Invoke from `renderTable()` (including the empty-folder branch), single-row checkbox click handler, Shift+Click range select handler, `#select-all` change handler, `#bulk-clear-btn`, `Escape` clear, and `loadDirectory()`.
- **Shift+Click bounds hardening ([app.js](../src/tfb/static/app.js#L613-L629)):** Clamp `start` and `end` to `[0, visible.length - 1]` so filtering or toggling dotfiles after an earlier click can never index past `visible.length` and throw `TypeError`; reset `state.lastCheckedIndex = -1` on clear, filter input, recursive toggle, hidden toggle, and column sort.
- **Dropdown-first `Escape` consumption ([app.js](../src/tfb/static/app.js#L1477-L1482), [L1807-L1815](../src/tfb/static/app.js#L1807-L1815)):** Return a boolean from `closeAllDropdowns()` indicating whether any menu/dropdown (`#row-menu`, `#crumb-menu`, `#upload-more-panel`, `#conflict-panel`) was actually closed. In the global `Escape` handler, if `closeAllDropdowns()` returns `true`, consume the keypress without simultaneously wiping `state.selected` (a second `Escape` clears selection).

---

### 3.2 Honest Selection Size Calculation (`updateBulkBar()`) & Footer Consistency (`renderFooter()`)

#### Rationale (Pure Frontend)
Keep size calculation purely client-side with zero recursive disk walks and zero new backend endpoints: selecting all entries in `/`, `~`, `node_modules`, or slow network mounts stays instant (`0ms`), and bundle growth stays minimal.

#### Centralized Selection State & Metadata Resilience (`state.selectedMeta`)
- Maintain `state.selectedMeta = new Map()` (`path -> entry`) alongside `state.selected = new Set()`.
- Centralize all 7 selection mutation sites (`loadDirectory`, single-row click, Shift+Click, `#select-all`, `moveOrCopyEntries`, `deleteEntries`, `#bulk-clear-btn`, `Escape`) through three small helpers:
  - `selectEntry(entry)` -> `state.selected.add(entry.path); state.selectedMeta.set(entry.path, entry);`
  - `deselectPath(path)` -> `state.selected.delete(path); state.selectedMeta.delete(path);`
  - `clearSelection()` -> `state.selected.clear(); state.selectedMeta.clear(); state.lastCheckedIndex = -1;`
- On directory navigation (`!preserveScroll`), call `clearSelection()`.
- On `preserveScroll: true` refreshes (WebSocket live sync, manual refresh, inline save, mutations), refresh `state.selectedMeta.set(e.path, e)` for still-present paths (picking up updated file sizes) and prune deleted paths from both `state.selected` and `state.selectedMeta`.
- In `updateBulkBar()`, resolve each selected path from the active listing (`state.searchEntries` / `state.entries`) first, falling back to `state.selectedMeta.get(p)`, and classifying any still-missing entry as `unknownCount`.

#### `#bulk-summary` Classification, Pluralization & Unified Tooltip Matrix
Classify each selected item as:
- `dirCount`: `Boolean(item && item.is_dir)`
- `fileCount` & `fileBytes`: `item && !item.is_dir && typeof item.size === "number" && Number.isFinite(item.size)`
- `unknownCount`: all other entries (broken/escaped symlinks, `kind === "other"`, or missing metadata)

Format pluralization consistently across summary and tooltips:
- `${dirCount} folder${dirCount === 1 ? "" : "s"}`
- `${fileCount} file${fileCount === 1 ? "" : "s"}`
- `${unknownCount} other`

**Core invariants:**
1. **Never display a partial byte sum as if it were the total size of the selection.**
2. **Always include the full summary text inside `#bulk-summary.title`** so narrow-screen (`360px`) ellipsis truncation remains inspectable on hover alongside any uncalculated-size note.

Two clean branches cover every case (consistent with `renderFooter()`):

| Selection Scenario | Condition | `#bulk-summary` Text | Hover Tooltip (`title`) |
| :--- | :--- | :--- | :--- |
| Measurable files only (incl. `0 B` empty files) | `dirCount === 0 && unknownCount === 0` | `3 selected (14.0 KB)`<br>`1 selected (0 B)` | `${summary}` (matches displayed text) |
| Folders only | `dirCount > 0 && fileCount === 0 && unknownCount === 0` | `1 selected (1 folder)`<br>`2 selected (2 folders)` | `${summary} — folder sizes are not calculated` |
| Mixed folders + files | `dirCount > 0 && fileCount > 0 && unknownCount === 0` | `3 selected (1 folder, 2 files)` | `${summary} — folder sizes are not calculated; 2 files: 5.9 KB` |
| Contains unknown-size entry | `unknownCount > 0` | `3 selected (1 folder, 1 file, 1 other)`<br>`2 selected (1 file, 1 other)`<br>`1 selected (1 other)`<br>`2 selected (2 other)` | `${summary} — some selected item sizes are not calculated` *(appending `; ${fileCount} file${fileCount === 1 ? "" : "s"}: ${humanSize(fileBytes)}` when `fileCount > 0`)* |

#### Consistent Single-Line Footer Statistics (`renderFooter()`)
Classify visible entries into `dirs` (`is_dir`), `sizedFiles` (`!is_dir && typeof e.size === "number" && Number.isFinite(e.size)`, summing `totalBytes`), and `otherItems` (`!is_dir` without numeric `size`):
- `dirs > 0` -> `${dirs} folder${dirs === 1 ? "" : "s"}`
- `sizedFiles > 0` -> `${sizedFiles} file${sizedFiles === 1 ? "" : "s"}: ${humanSize(totalBytes)}`
- `otherItems > 0` -> `${otherItems} other`
- Output: `parts.length ? "${visible.length} item${visible.length === 1 ? "" : "s"} (${parts.join(", ")})" : "0 items"`, preserving the existing em-dash `" — search truncated"` ([app.js](../src/tfb/static/app.js#L805)) when `state.searchTruncated` is true and preserving the en-dash `\u2013` (`–`) in `Showing X–Y of ...` ([app.js](../src/tfb/static/app.js#L793)).

| Directory Contents | `v2.1.2` Output | `v2.1.3` Output |
| :--- | :--- | :--- |
| Empty folder | `0 items (0 folders, 0 files, 0 B)` | `0 items` |
| 5 folders only | `5 items (5 folders, 0 files, 0 B)` | `5 items (5 folders)` |
| 30 files (`2.3 KB`) | `30 items (0 folders, 30 files, 2.3 KB)` | `30 items (30 files: 2.3 KB)` |
| 5 folders + 5 files + 1 broken symlink | `11 items (5 folders, 6 files, 28.4 KB)` | `11 items (5 folders, 5 files: 28.4 KB, 1 other)` |

- **Single-line footer lock (`src/tfb/static/app.css`):** Add `white-space: nowrap;` on `.app-footer` ([app.css](../src/tfb/static/app.css#L918-L929)) and `min-width: 0; overflow: hidden; text-overflow: ellipsis;` on `#footer-stats` and `#footer-disk` (with `#footer-disk { flex: 0 1 auto; }` and full text stored in `.title` inside `renderFooter()` and `updateTableScrollIndicators()`). This locks `.app-footer` to a constant `~30.4px` height from `1280px` down to `360px` regardless of OS fonts or long `Showing X–Y of N items (...)` strings, mathematically preventing collisions with `#floating-dock` at `bottom: 40px`.

*(Keeping the `N items (...)` structure and en-dash `\u2013` preserves compatibility with `Showing X–Y of 30 items (...)` and existing E2E assertions.)*

---

### 3.3 Google Drive-Style Bottom-Right Collapsible Upload Dock (`#floating-dock` + `#upload-status`)

#### DOM (`src/tfb/static/index.html`)
Remove `#upload-status` from `.toolbar-panel` and merge `#toast-container` + `#upload-status` into a single `#floating-dock` at the end of `<body>`:

```html
<div id="floating-dock" class="floating-dock">
    <div id="toast-container" class="toast-container" aria-live="polite"></div>
    <section id="upload-status" class="upload-status" data-state="idle" hidden aria-label="Upload status">
        <div class="upload-header" id="upload-header">
            <span class="upload-dot" aria-hidden="true"></span>
            <div class="upload-title-group">
                <span id="upload-label" class="upload-label">Preparing upload</span>
                <span id="upload-speed" class="upload-speed"></span>
            </div>
            <div class="upload-status-actions">
                <button class="button compact-btn danger" id="cancel-upload-btn" type="button" hidden>Cancel</button>
                <button class="icon-button" id="upload-collapse-btn" type="button" aria-expanded="true" aria-controls="upload-body" title="Collapse" aria-label="Collapse upload panel">
                    <svg class="ui-icon upload-chevron" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6l4 4 4-4"/></svg>
                </button>
                <button class="icon-button" id="close-upload-status" type="button" title="Close" aria-label="Close upload status">&times;</button>
            </div>
        </div>
        <progress id="upload-progress" value="0" max="100"></progress>
        <div id="upload-body" class="upload-body">
            <ul id="upload-results" class="upload-results"></ul>
        </div>
    </section>
</div>
```

All legacy IDs (`#upload-status`, `#upload-label`, `#upload-speed`, `#cancel-upload-btn`, `#close-upload-status`, `#upload-progress`, `#upload-results`, `#toast-container`) stay intact. New IDs are `#floating-dock`, `#upload-header`, `#upload-collapse-btn`, and `#upload-body`.

#### Visual States & Cross-Browser Slim `<progress>` Styling (`src/tfb/static/app.css`)
- **Dock container (`#floating-dock`):**
  - `position: fixed; right: 16px; bottom: 40px; z-index: 35; display: flex; flex-direction: column; align-items: flex-end; gap: 8px; max-width: calc(100vw - 24px); pointer-events: none;`
  - At `@media (max-width: 480px)`: set `#floating-dock { right: 12px; }` so `width: min(360px, calc(100vw - 24px))` renders centered with symmetric `12px` left/right margins (`336px` wide at `360px`).
  - Restore `pointer-events: auto;` on `.toast` and `#upload-status` so transparent gaps never intercept table row clicks.
  - `#toast-container` drops `position: fixed; z-index: 60;` and stacks vertically inside `#floating-dock` (`display: flex; flex-direction: column; align-items: flex-end; gap: 8px; max-width: min(360px, calc(100vw - 24px));`). Add `#toast-container:empty { display: none; }` so an empty toast container does not create a phantom `8px` flex gap.
  - Because `.app-footer` is locked to single-line (`~30.4px`), `bottom: 40px` guarantees `#upload-status.bottom <= footer.top` strictly across `1280x800`, `1024x700`, `680x600`, and `360x640`.
- **Expanded card (default on upload start):**
  - `width: min(360px, calc(100vw - 24px))`, `border-radius: 12px`, `border: 1px solid var(--line)`, `background: var(--surface)`, `box-shadow: var(--shadow)`, `overflow: hidden`, with `140ms ease-out` slide-up fade-in (`@keyframes dockIn`, disabled under `@media (prefers-reduced-motion: reduce)`).
  - **Vertical title stack (`.upload-title-group`):** `flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 1px;` (mirroring `.modal-title-group` at [app.css](../src/tfb/static/app.css#L969-L983)), with single-line `overflow: hidden; text-overflow: ellipsis; white-space: nowrap;` on both `#upload-label` and `#upload-speed` so status text fits cleanly alongside `Cancel` + chevron + `×` at `336-360px`.
  - Semantic dot & slim progress bar colors keyed by `data-state` via `--upload-accent`: `"uploading"` (`--accent`), `"done"` (`--ok`), `"warn"` (`--warn`, skipped or canceled), `"error"` (`--danger`, failed items).
  - **Cross-browser slim `<progress>` styling (separate vendor rules):** Native `<progress>` defaults vary across Chromium/WebKit and Firefox, and combining `::-webkit-progress-value, ::-moz-progress-bar` in one selector list invalidates the entire rule in both engines. Reset `#upload-progress` with `appearance: none; -webkit-appearance: none; border: 0; display: block; width: 100%; height: 4px; background: var(--surface-soft);` and define `#upload-progress::-webkit-progress-bar`, `#upload-progress::-webkit-progress-value`, and `#upload-progress::-moz-progress-bar` in **separate** CSS rule blocks mapped to `var(--upload-accent, var(--accent))`.
  - `#upload-body`: `max-height: 180px; overflow: auto;` with thin rounded scrollbars matching `.table-wrap`; filenames truncate cleanly (`min-width: 0; overflow: hidden; text-overflow: ellipsis;`) while status badges stay `flex: 0 0 auto;`.
- **Collapsed tray (`.is-collapsed`):**
  - Hides `#upload-body` and `#upload-speed`, **keeps `border-radius: 12px`** (never `999px`, which with `overflow: hidden` clips `~14px` off both ends of the bottom `4px` `<progress>` bar and hides `0-5%` / `95-100%` progress), keeping a compact `~42-44px` header tray with status dot, `#upload-label`, active `Cancel`, expand chevron (`transform: rotate(180deg)`), and `×` button above the full-width bottom progress bar.
  - Clicking `#upload-collapse-btn` or non-button space inside `#upload-header` toggles `.is-collapsed` and updates `aria-expanded`, `title`, and `aria-label`. **Click-bubbling guard:** `#upload-header`'s click listener MUST start with `if (ev.target.closest("button")) return;` so clicks on `#upload-collapse-btn`, `#close-upload-status`, or `#cancel-upload-btn` never bubble and double-toggle collapse state.

#### Lifecycle, `createEmptyDirs()` & Serialized FIFO Queue State Machine (`src/tfb/static/app.js`)
New state fields:
- `state.uploadInProgress = false`
- `state.uploadCollapsed = false`
- `state.uploadAbortController = null`
- `state.pendingUploadBatches = []` (entries: `{ files, emptyDirs, targetDir, conflict }`)

Rules:
1. **Session lifecycle inside `try / finally`:**
   - When `uploadQueue(files, emptyDirs)` starts from idle (`state.uploadInProgress === false -> true`): set `state.uploadInProgress = true`, `state.uploadCanceled = false`, clear `#upload-results`, reset session accumulators (`savedCount`, `skippedCount`, `failedCount`, `createdDirCount`, `totalFiles`, `completedFiles`, `totalBytes`, `startedAt`), expand the dock (`setUploadCollapsed(false)`), show `#cancel-upload-btn`, set `data-state="uploading"`, and set `#close-upload-status` `title="Minimize while uploading"` + `aria-label="Minimize upload panel"`.
   - When `uploadQueue()` is invoked while `state.uploadInProgress === true`: enqueue `{ files, emptyDirs, targetDir: state.currentPath, conflict: state.conflictPolicy }` into `state.pendingUploadBatches` and toast `Queued ${n} item${n === 1 ? "" : "s"} after current upload` (where `n = files.length + emptyDirs.length`).
   - Drain batches strictly FIFO in a `while (!state.uploadCanceled && queue.length)` loop inside `try / finally`: append each batch's file and empty-folder `<li>` rows to `#upload-results` (never wiping earlier batches in the same session), preserve each batch's captured `targetDir` and `conflict` policy, accumulate session totals, and after each batch refresh the file table (`loadDirectory(state.currentPath, { preserveScroll: true })`) **only** if `state.currentPath === batch.targetDir` (or recursive search is active under `batch.targetDir`) so navigating away never reloads an unrelated directory.
   - In `finally`: always reset `state.uploadInProgress = false`, `state.activeUploads = []`, `state.uploadAbortController = null`, hide `#cancel-upload-btn`, restore `#close-upload-status` `title="Close"` + `aria-label="Close upload status"`, and leave the dock in its current expanded/collapsed state until manually dismissed (no auto-hide timer, keeping failures inspectable and E2E deterministic).
   - **Final `data-state` precedence:** `uploading` (while active) `> error` (`failedCount > 0`) `> warn` (`state.uploadCanceled || skippedCount > 0`) `> done`.
2. **Active-upload close guard:** While `state.uploadInProgress === true`, clicking `#close-upload-status` (`×`) **idempotently collapses** the dock (`setUploadCollapsed(true)`) instead of hiding it, keeping progress and `#cancel-upload-btn` reachable (if already collapsed, show toast `"Upload in progress — click Cancel to stop"` so the control gives clear feedback). Once idle, clicking `×` hides and resets `#upload-status` (`data-state="idle"`, clears `#upload-results`, resets progress to `0`).
3. **`createEmptyDirs(emptyDirs, targetDir, signal)` hardening ([app.js](../src/tfb/static/app.js#L1166-L1174), [L1220-L1222](../src/tfb/static/app.js#L1220-L1222)):**
   - Pass the batch's explicit `targetDir` (never `state.currentPath`) and `AbortSignal` from `state.uploadAbortController`.
   - Render an `<li>` row per empty directory up front (`Queued`), parse the JSON response, verify `resp.ok && data.ok`, and mark each row `Folder created` (`status-ok`, incrementing `createdDirCount`) on success, `Canceled` (`status-skip`) on `AbortError`, or error text (`status-err`, incrementing `failedCount`) on HTTP/network failure.
4. **Empty-folder-only & `0 B` regular file uploads:**
   - When `totalBytes === 0` with regular files (`files.length > 0`), advance `#upload-progress` by completed file count (`Math.round((completedFiles / totalFiles) * 100)`) instead of jumping straight to `100%`, and omit fake `"0 B/s avg"` from `#upload-speed`.
   - Empty-folder-only session (`totalFiles === 0 && createdDirCount > 0 && failedCount === 0`): set progress to `100`, label `${createdDirCount} empty folder${createdDirCount === 1 ? "" : "s"} created` (never `"0 uploaded"`), clear `#upload-speed`, and set `data-state="done"`.
   - Combined files + empty folders: append `${createdDirCount} empty folder${createdDirCount === 1 ? "" : "s"}` to the summary parts (`1 uploaded, 1 empty folder`).
5. **Cancel & keyboard isolation:** Clicking `#cancel-upload-btn` sets `state.uploadCanceled = true`, clears `state.pendingUploadBatches`, aborts `state.uploadAbortController`, and aborts all active XHRs in `state.activeUploads`. `Escape` continues closing dropdowns or clearing table selection without hiding or aborting active uploads.

---

### 3.4 Unified Custom Confirmation Modal (`#confirm-dialog`) & Zero Native Dialogs

#### DOM (`src/tfb/static/index.html`)
Add `<dialog id="confirm-dialog" class="modal compact-modal">` immediately after `#prompt-dialog` ([index.html](../src/tfb/static/index.html#L193-L210)), reusing the exact `.modal-header` / `.modal-body` / `.modal-footer` convention:

```html
<!-- Confirmation Dialog (Delete / Destructive Actions) -->
<dialog id="confirm-dialog" class="modal compact-modal">
    <div class="modal-header">
        <strong id="confirm-title">Confirm</strong>
        <button class="icon-button" id="confirm-cancel-x" type="button" aria-label="Close">&times;</button>
    </div>
    <div class="modal-body">
        <p id="confirm-message" class="confirm-message"></p>
        <p id="confirm-hint" class="muted-meta" hidden></p>
    </div>
    <div class="modal-footer">
        <button class="button" id="confirm-cancel-btn" type="button">Cancel</button>
        <button class="button primary" id="confirm-submit-btn" type="button">Confirm</button>
    </div>
</dialog>
```

#### CSS (`src/tfb/static/app.css`)
Reuse existing `dialog.modal`, `.compact-modal`, `.modal-header`, `.modal-body`, and `.modal-footer` styles, adding only:
- Solid destructive action button matching `.button.primary` (WCAG contrast verified: `6.15:1` light, `8.37:1` dark):
  ```css
  .button.danger-primary {
      background: var(--danger);
      border-color: var(--danger);
      color: #ffffff;
  }
  :root[data-theme="dark"] .button.danger-primary { color: #1b0b0b; }
  .button.danger-primary:hover {
      background: var(--danger-hover);
      border-color: var(--danger-hover);
  }
  ```
- Safe wrapping for long filenames inside the `420px` modal:
  ```css
  .confirm-message { margin: 0; overflow-wrap: anywhere; }
  ```

#### JS (`src/tfb/static/app.js`)
1. **`openConfirm({ title, message, hint = "", confirmText = "Confirm", danger = false }) -> Promise<boolean>` & `openPrompt()` hardening ([app.js](../src/tfb/static/app.js#L204-L237)):**
   - Guard re-entrancy with `if (el.confirmDialog.open) return Promise.resolve(false);` (prevents `InvalidStateError` on rapid double calls).
   - Sets `#confirm-title`, `#confirm-message`, `#confirm-hint` (toggling `hidden` when empty), and `#confirm-submit-btn` label; switches `#confirm-submit-btn` between `.danger-primary` (`danger === true`) and `.primary` (`danger === false`).
   - **Unified `close`-event cleanup:** Use `<dialog>`'s native `close` event as the single authoritative cleanup/resolve hook. Clicking `#confirm-submit-btn` sets `result = true` and calls `el.confirmDialog.close()`; clicking `#confirm-cancel-btn`, `#confirm-cancel-x`, or pressing `Escape` closes the dialog with default `result = false`, removing all listeners and resolving `result` cleanly even if closed programmatically.
   - **Safe default focus:** focuses `#confirm-cancel-btn` when `danger` is `true` (preventing accidental `Enter`-key permanent deletion), and `#confirm-submit-btn` otherwise.
   - Apply the same `if (el.promptDialog.open) return Promise.resolve(null);` guard and `close`-event cleanup to `openPrompt()`, plus a `readOnly = false` option that toggles `el.promptInput.readOnly`, `el.promptInput.required = !readOnly`, and `el.promptCancelBtn.hidden = readOnly`, unconditionally restoring all three inside `cleanup()`.
2. **Unified modal guard `hasOpenModal()`:**
   - Extract `hasOpenModal()` checking `el.previewDialog.open || el.promptDialog.open || el.confirmDialog.open || el.helpDialog.open`.
   - Empirically verified in Chromium: `document` `keydown` (`dialog.open === true`) fires *before* `dialog` `cancel` and `close`. Using `hasOpenModal()` inside the global `keydown` handler ([app.js](../src/tfb/static/app.js#L1800-L1818)) ensures keyboard shortcuts never fire behind `#confirm-dialog` and pressing `Escape` cancels the confirmation modal without clearing `state.selected`.
3. **Context-aware delete confirmation copy in `deleteEntries(paths, entryOrLabel)` ([app.js](../src/tfb/static/app.js#L882), [L979-L992](../src/tfb/static/app.js#L979-L992), [L1694](../src/tfb/static/app.js#L1694)):**
   - Guard `if (!paths.length) return;`.
   - Pass `entry` directly from `openRowMenu()` ([app.js](../src/tfb/static/app.js#L882)), and change `#bulk-delete-btn` ([app.js](../src/tfb/static/app.js#L1694)) to `deleteEntries(Array.from(state.selected))`. Resolve each path's metadata from `entryOrLabel` (when object), active listing, or `state.selectedMeta`.
   - Derive single-item display `<name>` via `(item && item.name) || (typeof entryOrLabel === "string" ? entryOrLabel : "") || paths[0].split("/").pop() || "item"` — eliminating the pre-existing `Delete "selected items" permanently?` bug on 1-item bulk delete.
   - **Symlink-first precedence (matching backend [`_perform_delete()`](../src/tfb/http_handler.py#L814-L817)):** Because a valid symlink pointing to a directory has BOTH `kind === "symlink"` and `is_dir === true` ([fs.py](../src/tfb/fs.py#L308-L323)), while backend `_perform_delete()` checks `entry.is_symlink()` *first* (unlinking only the symlink):
     - Single-item delete **MUST check `item.kind === "symlink"` before `item.is_dir`**.
     - Bulk delete **MUST check `item.kind === "dir"` (not `item.is_dir`)** when deciding whether to show the recursive-folder hint.

   | Delete Target | Condition | Title | Message | Hint |
   | :--- | :--- | :--- | :--- | :--- |
   | Single symlink (incl. symlink-to-dir, broken, escaped) | `paths.length === 1 && item?.kind === "symlink"` | `Delete Symlink` | `Delete symlink "<name>"?` | `Only the symlink is removed; its target is untouched.` |
   | Single real folder | `paths.length === 1 && item?.kind === "dir"` | `Delete Folder` | `Delete folder "<name>" and all of its contents permanently?` | `This action cannot be undone.` |
   | Single regular file | `paths.length === 1 && item?.kind === "file"` | `Delete File` | `Delete "<name>" permanently?` | `This action cannot be undone.` |
   | Single fallback (unknown/missing meta) | `paths.length === 1` (else) | `Delete Item` | `Delete "<name>" permanently?` | `This action cannot be undone.` |
   | Bulk (`paths.length > 1`) | `paths.length > 1` | `Delete N Items` | `Delete N selected items permanently?` | `Folders will be deleted recursively. This action cannot be undone.` when any resolved item has `kind === "dir"`; otherwise `This action cannot be undone.` |

   The confirm button label uses `Delete` with `danger: true`.
4. **Eliminate plain-HTTP `window.prompt()` fallback in `copyText(text, successMsg)` ([app.js](../src/tfb/static/app.js#L898-L905), [L1709](../src/tfb/static/app.js#L1709), [L1715](../src/tfb/static/app.js#L1715)):**
   - **Tier 1 (`execCommand("copy")`):** When `navigator.clipboard.writeText()` is unavailable or rejects (common on plain-HTTP WireGuard/LAN origins), mount a temporary off-screen `<textarea>` inside the **topmost open `<dialog>`** (`[el.confirmDialog, el.promptDialog, el.helpDialog, el.previewDialog].find((d) => d && d.open) || document.body`) rather than unconditionally `document.body` (when `#preview-dialog` is open via `showModal()`, `document.body` is inert so `ta.focus()` fails while `execCommand("copy")` still returns `true` and copies `""`!). Focus/select `ta`, treat Tier 1 as succeeded ONLY when `document.activeElement === ta && document.execCommand("copy")`, then remove `ta` and show `successMsg`.
   - **Tier 2 (custom copy modal):** Only if Tier 1 also fails, open `openPrompt({ title: "Copy Text", label: "Press Ctrl+C (or Cmd+C) to copy:", value: text, confirmText: "Close", readOnly: true })` instead of native `window.prompt()`.
   - Result: **zero** `window.confirm`, `window.prompt`, or `window.alert` calls remain anywhere in `src/tfb/static/app.js`.

---

## 4. Version-Bump Inventory & Bundle Size Budget (`v2.1.2` -> `v2.1.3`)

### 4.1 Semantic Versioning Rationale (Patch `v2.1.3`)
All changes are backwards-compatible bug fixes and UI/UX refinements (no new CLI flags, no backend API changes, no protocol changes, and all existing DOM IDs preserved). Per SemVer, this is a patch release: **`v2.1.3`**.

### 4.2 Files to Update During Implementation

| File | Planned Update |
| :--- | :--- |
| [AGENTS.md](../AGENTS.md) | Already modified on `dev` (mandatory Release Screenshots rule); include in final `v2.1.3` commit |
| [VERSION](../VERSION) | `2.1.2` -> `2.1.3` (single source of truth) |
| [src/tfb/config.py](../src/tfb/config.py#L9) | `__version__ = "2.1.3"` |
| [src/tfb/http_handler.py](../src/tfb/http_handler.py#L108) | Docstring `v2.1.2` -> `v2.1.3` |
| [src/tfb/static/index.html](../src/tfb/static/index.html) | Move `#bulk-bar` into `#table-shell` (with single-span `.bulk-zip-prefix` and `.bulk-clear-label`/`.bulk-clear-icon`); combine `#toast-container` + `#upload-status` into `#floating-dock` (`#upload-header`, `#upload-collapse-btn`, `#upload-body`); add `<dialog id="confirm-dialog">` |
| [src/tfb/static/app.css](../src/tfb/static/app.css) | Header `#bulk-bar` overlay (`--check-w`, `39px` `--thead-h` fallback, `nowrap`, `visibility: hidden` on obscured `thead` children) + sticky `th.check-cell`; single-line `.app-footer`; `#floating-dock` card/collapsed (`12px` radius) + separate vendor `<progress>` rules + `#toast-container:empty`; `.button.danger-primary`; `.confirm-message`; narrow-screen & `prefers-reduced-motion` rules |
| [src/tfb/static/app.js](../src/tfb/static/app.js) | `syncSelectAllState()`, Shift+Click index clamp/reset, dropdown-first `Escape`, `selectEntry()`/`deselectPath()`/`clearSelection()`, `state.selectedMeta`, honest 2-branch `updateBulkBar()` & `renderFooter()`, synchronous `updateTableScrollIndicators()` + `--check-w`, collapsible dock + click guard, active-close idempotency, hardened `createEmptyDirs(emptyDirs, targetDir, signal)`, FIFO session drain in `try/finally`, `0 B` / empty-folder summaries, `openConfirm()`/`openPrompt()` `close`-event cleanup + `readOnly`, `hasOpenModal()`, symlink-safe `deleteEntries()`, modal-aware two-tier `copyText()` |
| [file_browser.py](../file_browser.py) | Deterministically rebuilt via `python3 scripts/build.py` (including final rebuild after Phase 5 version bump) |
| [tests/__init__.py](../tests/__init__.py#L1) | Docstring `v2.1.2` -> `v2.1.3` |
| [tests/test_fs_multipart.py](../tests/test_fs_multipart.py#L15) | Update version assertion to `"2.1.3"` |
| [tests/test_frontend_build_and_http.py](../tests/test_frontend_build_and_http.py#L101-L104) | Adjust regression ceiling(s) based on measured `build.py --stats` and update `L101` comment to `docs/upgrade-v2.1.3.md` |
| [tests/test_edge_cases_and_cli.py](../tests/test_edge_cases_and_cli.py#L23-L54) | Add static assertions verifying zero native `confirm`/`prompt`/`alert` calls in `src/tfb/static/app.js` and presence of `id="confirm-dialog"` and `id="floating-dock"` in `bundle_html` |
| [tests/test_transfers_archive.py](../tests/test_transfers_archive.py#L133-L142) | Add empty-dirs-only multipart `POST /_tfb/api/upload` unit test |
| [tests/test_e2e_browser.py](../tests/test_e2e_browser.py) | Add global native-dialog guard in `_open_page()`; fix upload-close idle wait race ([L505-L522](../tests/test_e2e_browser.py#L505-L522)); migrate delete test ([L548-L555](../tests/test_e2e_browser.py#L548-L555)) to `#confirm-dialog`; add Section 6 Playwright regression tests |
| [CHANGELOG.md](../CHANGELOG.md) | Prepend `## [2.1.3]` section |
| [docs/design.md](../docs/design.md) | Sync version (`L3-L4`, `L30`, `L53`, `L189`), add `upgrade-v2.1.3.md` to repo tree (`L57-L61`), update bundle/shell metrics (`L80`, `L119`), keep §6.3 ([L168-L171](../docs/design.md#L168-L171)) scoped to persistent scroll-overflow cues, and add §6.6 (`v2.1.3`) documenting the three-zone architecture, collapsible upload dock, honest selection/footer stats, and unified `#confirm-dialog` / zero native dialogs |
| [README.md](../README.md) | Update version ([L3](../README.md#L3)), screenshot/feature highlights ([L15](../README.md#L15), [L38](../README.md#L38), [L41](../README.md#L41)), measured bundle/shell sizes ([L33-L34](../README.md#L33-L34)), add `docs/upgrade-v2.1.3.md` doc link next to [L196](../README.md#L196), and append `v2.1.3` to Changelog list ([L198](../README.md#L198)) |
| [docs/upgrade-v2.1.3.md](./upgrade-v2.1.3.md) | Update Status line & check off Section 7.1 Acceptance Criteria with measured final sizes after verification |
| `docs/screenshots/` | Regenerate all 4 README screenshots (`main-view.png`, `bulk-and-actions.png` showcasing header `#bulk-bar`, `shortcuts-modal.png`, `dark-mode.png`) at `1280x800` via Playwright against the rebuilt `v2.1.3` `file_browser.py` (mandatory per `AGENTS.md`), verifying the `v2.1.3` badge renders in every PNG |

### 4.3 Bundle Size Budget

Because `_EMBEDDED_SHELL_GZIP_B85` embeds high-entropy `base85(gzip(shell))` ([scripts/build.py](../scripts/build.py#L346-L351)), wrapped base85 adds `~1.35x` disk bytes and `~1.04-1.10x` outer `gzip -9` wire bytes per byte of `Δ(ShellAsset.gzip)` (outer wire growth is strictly `> 1.0x` of shell gzip growth):

| Metric | `v2.1.2` Baseline | `v2.1.3` Measured | Delta | Approved Guard | Remaining Headroom |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `file_browser.py` disk size | `134,114 B` (`131.0 KB`) | `138,260 B` (`135.0 KB`) | `+4,146 B` | `< 140 KB` (`143,360 B`) | `5,100 B` |
| `file_browser.py` `gzip -9` wire | `44,449 B` (`43.4 KB`) | `47,257 B` (`46.1 KB`) | `+2,808 B` | `< 48 KB` (`49,152 B`) | `1,895 B` |
| `ShellAsset.gzip` (cold shell) | `19,831 B` (`19.4 KB`) | `22,898 B` (`22.4 KB`) | `+3,067 B` | `< 24 KB` (`24,576 B`) | `1,678 B` |

*(Frontend assets compiled by `esbuild@0.28.2`: `index.html` `18,310 B -> 13,916 B (-24.0%)`, `app.css` `31,569 B -> 24,783 B (-21.5%)`, `app.js` `97,540 B -> 49,663 B (-49.1%)`; plain HTML shell `88,331 B`, `base85 raw / wrapped` `28,623 B / 30,922 B`. Guards raised to `140 KB / 48 KB / 24 KB` in [tests/test_frontend_build_and_http.py](../tests/test_frontend_build_and_http.py#L101-L104) with user approval to preserve readable, un-golfed code.)*

*Existing compiler ratio guardrails to preserve:* `len(js_min) < 0.65 * len(js_raw)`, `len(css_min) < 0.85 * len(css_raw)`, `len(bundle_html) < 0.75 * len(dev_html)`, exact `[hidden] { display: none !important; }` in `app.css`, and zero `<select>` elements ([tests/test_frontend_build_and_http.py](../tests/test_frontend_build_and_http.py#L70-L72), [tests/test_edge_cases_and_cli.py](../tests/test_edge_cases_and_cli.py#L36-L37)).

---

## 5. Compatibility, Accessibility & Risk Analysis

| Area | Risk / Consideration | Mitigation |
| :--- | :--- | :--- |
| Read-only mode (`--read-only`) | `.write-only` buttons hidden inside `#bulk-bar` | `justify-content: space-between` keeps `Download ZIP` and `Clear` cleanly balanced; `#upload-status` stays hidden; covered explicitly in E2E |
| Light / Dark themes | Contrast or corner seam on header bar, dock card, progress bar, or confirm modal | Reuse existing semantic CSS variables (`--accent-soft`, `--surface`, `--line`, `--shadow`, `--ok`, `--warn`, `--danger`); color all `thead th` on `.has-selection`; `.button.danger-primary` verified at `6.15:1` / `8.37:1` |
| Horizontal scroll (`681px-750px`) | `#select-all` scrolls away under `#bulk-bar` or column resize shifts `#bulk-bar` | `th.check-cell { position: sticky; left: 0; top: 0; z-index: 9; }` + dynamic `--check-w` measured synchronously in `updateTableScrollIndicators()` |
| Mobile `360px` & footer wrapping | `.app-footer` wrapped to `48-65px` colliding with `bottom: 40px`; `#bulk-bar` buttons clipped or wrapped; asymmetric dock margins | Lock `.app-footer` single-line (`~30.4px`, ellipsis + `title`); set `#floating-dock { right: 12px }` at `<= 480px`; `flex-wrap: nowrap` + tightened mobile buttons (`gap: 3px; padding: 3px 5px; font-size: 11.5px`); assert `bulkBar.scrollWidth <= bulkBar.clientWidth + 1`, `upload.bottom <= footer.top`, and `docScrollW <= 360` |
| Reduced motion | Fade/slide transitions bothering motion-sensitive users | Disable `bulkBarIn` and `dockIn` under `@media (prefers-reduced-motion: reduce)` and assert `animationName === "none"` in E2E |
| Cross-browser `<progress>` & collapsed dock | Combined vendor pseudo-selectors invalidate rule; `999px` capsule clips `4px` progress bar ends | Define `::-webkit-progress-bar`, `::-webkit-progress-value`, and `::-moz-progress-bar` in **separate** CSS rule blocks; keep `border-radius: 12px` on `.is-collapsed` |
| Accessibility | Obscured `thead` sort/resize buttons remain Tab-focusable; collapse/close state unclear | Set `#table-shell.has-selection thead th:not(.check-cell) > * { visibility: hidden; }`; sync `aria-expanded` & `aria-controls="upload-body"` on `#upload-collapse-btn`, `aria-label`/`title` on `#close-upload-status`, and `aria-live="polite"` on `#toast-container` |
| Existing E2E hooks, upload race & modal safety | [test_e2e_browser.py:505-522](../tests/test_e2e_browser.py#L505-L522) clicks `#close-upload-status` before upload idle (`data-state="done"/"warn"`); [L548-L555](../tests/test_e2e_browser.py#L548-L555) expects `page.once("dialog")`; `copyText()` inside `#preview-dialog` hits inert `document.body`; `openPrompt()`/`openConfirm()` listener leaks | Wait for idle upload completion before closing in `L505-L522`; migrate `L548-L555` to `#confirm-dialog`; attach global `page.on("dialog")` guard in `_open_page()`; mount temp `<textarea>` inside topmost open `<dialog>`; use native `close`-event cleanup + `if (dialog.open)` guard; keep `hasOpenModal()`, Cancel default focus, and `overflow-wrap: anywhere` |
| Existing E2E & toolbar tests | Broken selectors or responsive toolbar bounce | Keep every legacy DOM ID and summary token (`"3 selected"`, `"1 uploaded"`, `"Skipped"`, `Showing X–Y of ...` with `\u2013`); moving panels out of `.toolbar-panel` leaves `.toolbar` untouched |

---

## 6. Test Plan (Unit + Playwright Real-Browser E2E)

### 6.1 Existing Test Updates & Static / Backend Guards
- **Global native-dialog guard (`tests/test_e2e_browser.py` `_open_page()`):** Attach `page.on("dialog", lambda d: (native_dialogs.append((d.type, d.message)), d.dismiss()))` and assert `native_dialogs == []` in cleanup so every E2E test catches any native `alert`/`confirm`/`prompt` without hanging. Add an opt-in `allow_console_errors=False` parameter to `_open_page()` so error-state upload tests expecting HTTP `4xx`/`5xx` console entries don't break strict console-error teardown.
- **Fix existing upload-close race ([test_e2e_browser.py](../tests/test_e2e_browser.py#L505-L522)):** Before clicking `#close-upload-status` at `L507` and `L522`, wait for idle upload completion (`#upload-status[data-state="done"]` / `[data-state="warn"]` and `#cancel-upload-btn[hidden]`), then assert `#upload-status` becomes hidden (preventing the new active-upload close guard from collapsing instead of hiding).
- **Migrate delete test ([test_e2e_browser.py](../tests/test_e2e_browser.py#L548-L555)):** Replace `page.once("dialog", lambda d: d.accept())` with asserting `#confirm-dialog[open]` and clicking `#confirm-submit-btn`.
- **Static frontend guard ([tests/test_edge_cases_and_cli.py](../tests/test_edge_cases_and_cli.py#L23-L54)):** Assert `src/tfb/static/app.js` contains zero `window.confirm`/`window.prompt`/`window.alert` (and zero bare `\b(?:confirm|prompt|alert)\s*\(`) calls, and assert `bundle_html` contains `id="confirm-dialog"` and `id="floating-dock"`.
- **Backend empty-dirs-only multipart test ([tests/test_transfers_archive.py](../tests/test_transfers_archive.py#L133-L142)):** Add a unit test verifying `POST /_tfb/api/upload` with only an `empty_dirs` multipart field (zero `files` parts) returns `200`, `ok: True`, populated `created_dirs`, and creates the directory on disk.

### 6.2 New Playwright Real-Browser E2E Tests (`tests/test_e2e_browser.py`)

1. **Zero layout shift (`|deltaY| <= 1px`)**
   - Record `#table-shell` and first data row `tr` bounding-box `y` before selection.
   - Await `document.getAnimations()` settlement before measuring; assert `|deltaY| <= 1px` across: single-row select, Shift+Click multi-select, upload dock expanded, upload dock collapsed, upload completion, dock dismissed, and selection cleared.

2. **Multi-viewport zero-collision, layering, clipping, horizontal scroll, dark mode, read-only & reduced motion**
   - Populate `>= 25` mixed folders/files (exercising worst-case `Showing 1–X of N items (...)` footer + vertical scrollbar `--vscroll-w`).
   - At `1280x800`, `1024x700`, `680x600`, and `360x640`, trigger a fresh toast (`#copy-path-btn`, avoiding `3400ms` expiry across loop iterations) with `#bulk-bar` and expanded `#upload-status` visible, await `document.getAnimations()`, and assert:
     - `toast.bottom <= upload.top`;
     - `upload.bottom <= footer.top`;
     - `bulk.bottom <= firstRow.top + 1`;
     - `document.documentElement.scrollWidth <= viewport.width`;
     - **No `#table-shell { overflow: hidden }` clipping:** `bulkBar.scrollWidth <= bulkBar.clientWidth + 1`, `bulkBar.left >= checkCell.right - 1`, and every visible button inside `#bulk-bar` satisfies `btn.right <= bulkBar.right + 1` and `btn.bottom <= bulkBar.bottom + 1`.
   - **Real `#row-menu` vs `#floating-dock` overlap verification:** Scroll so a row's `···` button opens `#row-menu` overlapping expanded `#upload-status`, assert bounding-box intersection `w > 0 && h > 0`, and assert `rowMenu.contains(document.elementFromPoint(cx, cy))` at the intersection midpoint.
   - **Horizontal scroll sticky `th.check-cell` (`700x500`):** Verify `hscrollH === "10px"`, set `#table-wrap.scrollLeft = 80`, select a row, assert `#select-all` stays pinned at `tableShell.left`, `elementFromPoint` hits `#select-all` (above `#bulk-bar`), and `#bulk-bar` stays flush right of `th.check-cell`.
   - **Concrete dark-mode & contrast checks (`1280x800` and `360x640`):** Assert `#bulk-bar` and `th.check-cell` computed `backgroundColor` both equal `rgb(22, 43, 61)` (zero seam), `#upload-status` equals `rgb(23, 29, 35)`, `#confirm-dialog` matches `#prompt-dialog`, and `#confirm-submit-btn.danger-primary` matches light (`rgb(178, 51, 51)` / `rgb(255, 255, 255)`) and dark (`rgb(255, 137, 137)` / `rgb(27, 11, 11)`).
   - **Read-only `--read-only` `#bulk-bar` check** (extend `test_readonly_and_token_auth_e2e`): Selecting a row shows `#bulk-bar` with `0px` shift, `#bulk-zip-btn` & `#bulk-clear-btn` visible, `.write-only` buttons (`#bulk-move-btn`, `#bulk-copy-btn`, `#bulk-delete-btn`) hidden, `#upload-status` hidden.
   - **Reduced motion (`reduced_motion="reduce"`):** Assert computed `animationName === "none"` on `#bulk-bar` and `#upload-status`.

3. **`#select-all` checked & `indeterminate` sync, Shift+Click clamp & dropdown-first `Escape`**
   - Initial state: `checked === false && indeterminate === false`.
   - Select 1 row: `checked === false && indeterminate === true`.
   - Manually select all visible rows: `checked === true && indeterminate === false`.
   - Uncheck 1 row: `checked === false && indeterminate === true`.
   - Shift+Click full range, filter-after-click Shift+Click (asserting no `TypeError` when `visible` shrinks), `#bulk-clear-btn`, empty-folder view, and dropdown-first `Escape` (opening `#row-menu` while rows are selected: first `Escape` closes `#row-menu` while preserving `state.selected`; second `Escape` clears `state.selected` and resets `#select-all`).

4. **Honest selection size, `state.selectedMeta` & footer statistics matrix**
   - Regular files only -> `N selected (<size>)`, `title` matches summary.
   - `0 B` empty file only -> `1 selected (0 B)`.
   - Folders only -> `N selected (N folder(s))` (no `B`/`KB`), `title` contains summary + `"folder sizes are not calculated"`.
   - Mixed folder + file -> `N selected (1 folder, 1 file)` (no partial byte sum in main text; `title` contains summary + known file subtotal).
   - Broken symlink + file and **escaped symlink** (`escaped: true`) + file -> no partial byte sum, categorized with `other`, no external size leak; single broken symlink -> `1 selected (1 other)`.
   - `state.selectedMeta` retention across `#filter-input` hiding selected rows and `#recursive-toggle`, plus `preserveScroll` refresh pruning externally deleted paths.
   - Footer checks: empty dir `0 items`, folder-only omits `0 B`, mixed dir shows `files: <size>`, broken/escaped symlinks counted under `other`, single-line height `<= 34px` at `360x640`.

5. **Upload dock lifecycle, serialized FIFO batch queue & deterministic Playwright strategies**
   - Starts expanded (`aria-expanded="true"`), toggles cleanly to `.is-collapsed` (`aria-expanded="false"`, `#upload-speed` hidden, `border-radius: 12px`) via both `#upload-collapse-btn` and non-button `#upload-header` click (no double-toggle) and back.
   - **Controlled slow upload (non-blocking Playwright sync-API pattern):** Intercept `**/_tfb/api/upload*` with a non-blocking callback pushing `Route` objects into `held` (`page.route("**/_tfb/api/upload*", lambda r: held.append(r))`, never calling `time.sleep`/`Event.wait` inside the callback) and register `self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))`. While `held` holds Batch 1:
     - Clicking `#close-upload-status` collapses instead of hiding (`#upload-status` stays visible, `.is-collapsed` active, `#cancel-upload-btn` clickable).
     - Pressing `Escape` clears table selection without hiding or aborting the active upload.
     - Navigate to `/dirA`, trigger Batch 2 (with a different conflict policy), verify queued toast (`Queued 1 item after current upload`), navigate to `/dirB`, release Batch 1 (`held.pop(0).continue_()`), release Batch 2, and assert Batch 1 results were NOT wiped, Batch 2 landed on disk in `/dirA` with its captured conflict policy, and cumulative summary matches both batches.
     - Start a new held batch + queued batch and click `#cancel-upload-btn`: verify active XHR aborts, queued batch is cleared, and `data-state="warn"`.
   - **Empty-folder-only & mixed folder upload (zero-hook synthetic `drop`):** Dispatch a synthetic `drop` event directly to `document` with mock `dataTransfer.items[].webkitGetAsEntry()` returning a `FileSystemDirectoryEntry` (empty dir, plus a separate mixed file + empty subdir case). Assert real on-disk directory creation, `Folder created` row, `1 empty folder created` (never `"0 uploaded"`), empty `#upload-speed`, and `data-state="done"`.
   - **`0 B` file & error state:** Verify uploading a `0 B` regular file completes cleanly without `"0 B/s avg"`; in an `allow_console_errors=True` page context, force a `500` upload response and verify `data-state="error"` and `status-err` row.
   - Clicking `#close-upload-status` after completion hides and resets the dock (`data-state="idle"`).

6. **Custom delete confirmation modal & two-tier plain-HTTP copy fallback**
   - Verify contextual copy for: single regular file (`Delete File`), single real folder (`Delete Folder` with recursive warning), **single symlink-to-directory** (`kind: "symlink", is_dir: true` -> `Delete Symlink` with symlink-only note, verifying the target directory survives deletion!), single broken symlink, 1-item bulk delete via `#bulk-delete-btn` (resolves real filename, never `"selected items"`), and multi-item bulk mixed selection (recursive hint only when a real `kind === "dir"` folder is present).
   - Verify clicking `#confirm-cancel-btn`, `#confirm-cancel-x`, pressing `Escape`, and pressing `Enter` (due to safe default focus on `#confirm-cancel-btn`) all abort deletion while preserving `state.selected`.
   - Verify `hasOpenModal()` blocks global shortcuts (`r`, `n`, `?`, `/`, `Ctrl+L`) while `#confirm-dialog` is open, Light/Dark styling matches `#prompt-dialog`, long filenames wrap cleanly with zero horizontal modal overflow, and confirming bulk delete removes items on disk and resets `#select-all`.
   - **Two-tier plain-HTTP copy fallback (zero native `window.prompt`):**
     - **Tier 1 (`execCommand`):** Via `page.add_init_script`, undefine `navigator.clipboard` (and separately mock `navigator.clipboard.writeText` to reject); click both `#copy-path-btn` AND `#preview-copy-btn` while `#preview-dialog` is open -> verify normal success toast, `#prompt-dialog` does NOT open, and `native_dialogs == []`.
     - **Tier 2 (custom copy modal):** Additionally stub `document.execCommand = () => false`; click `#copy-path-btn` -> verify `native_dialogs == []`, `#prompt-dialog[open]` displays the path with `readOnly === true` and `#prompt-cancel-btn` hidden; close it, then immediately click `#new-folder-btn` and verify `#prompt-input.readOnly === false`, `required === true`, `#prompt-cancel-btn` visible, and folder creation still works.

7. **Build determinism, size guards & full verbose suite**
   - `python3 scripts/build.py --check` exits `0`.
   - `python3 scripts/build.py --stats` reports measured sizes within Section 4.3 budget.
   - `python3 -m unittest -v test_file_browser.py` passes 100% with **`0 skipped`** (confirming Playwright E2E actually ran) and zero uncaught page, console, or native-dialog errors.

---

## 7. Acceptance Criteria (Definition of Done) & Execution Runbook

### 7.1 Acceptance Criteria
- [x] Selection, upload expand/collapse, completion, and dismiss cause `<= 1px` layout shift on `#table-shell` and row 1.
- [x] `#bulk-bar` integrates seamlessly into `thead` right of sticky `#select-all` (`--check-w`, `39px` `--thead-h`, `visibility: hidden` on obscured `thead` controls) with zero clipping or overflow in light/dark/read-only modes down to `360px` and during `700px` horizontal scroll.
- [x] `#upload-status` (`border-radius: 12px` expanded & collapsed) and `#toast-container` share `#floating-dock` with zero collisions at `1280x800`, `1024x700`, `680x600`, and `360x640`, staying clear of single-line `.app-footer` and beneath `#row-menu` (`elementFromPoint` verified).
- [x] Mixed folder/file selections and unknown-size entries (broken/escaped symlinks, `other`) never show misleading partial byte sums; measurable files (including `0 B`) show exact totals; `#bulk-summary.title` always includes full summary; footer omits `0 B` on folder-only views and clarifies `files: <size>`.
- [x] `#select-all` accurately syncs `checked` and `indeterminate` across all selection paths; Shift+Click clamps indices safely; `Escape` consumes open dropdowns before clearing selection.
- [x] Active-upload `×` idempotently collapses without losing Cancel; `createEmptyDirs()` honors `targetDir`, checks errors, and supports Cancel abort; empty-folder-only and `0 B` uploads report honest summaries; overlapping uploads queue serially FIFO in `try/finally` without wiping earlier batch rows.
- [x] Delete confirmation uses themed `#confirm-dialog` (symlink-first precedence, real-dir bulk recursive hint, real single-item name on 1-item bulk delete, safe Cancel default focus, `close`-event cleanup, and `hasOpenModal()` `Escape` isolation); two-tier plain-HTTP `copyText()` works inside open modals and never triggers native `window.prompt`; zero `window.confirm` / `window.prompt` / `window.alert` calls remain in `src/tfb/static/app.js`.
- [x] `python3 scripts/build.py --check`, `python3 scripts/build.py --stats`, and `python3 -m unittest -v test_file_browser.py` pass cleanly with **`0 skipped`** (including updated `test_e2e_browser.py:505-522` upload-idle wait and static/multipart guards).
- [x] Version `2.1.3` and measured sizes are synchronized across `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `file_browser.py`, `tests/`, `CHANGELOG.md`, `docs/design.md` (§6.3/§6.6 reconciled), `README.md`, `AGENTS.md`, and `docs/upgrade-v2.1.3.md`.
- [x] All 4 README screenshots (`docs/screenshots/main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`, `dark-mode.png`) are regenerated at `1280x800` against the rebuilt `v2.1.3` `file_browser.py` bundle with the `v2.1.3` badge verified in every PNG.
- [ ] Work completed on permanent `dev` branch; **explicit user confirmation obtained before `git commit` and `git push`**; merged via PR into `main` with tag `v2.1.3` while preserving `dev`.

### 7.2 Phased Execution Runbook (After Doc Sign-Off)

| Phase | Actions | Key Files | Verification Gate |
| :--- | :--- | :--- | :--- |
| **Phase 0: Branch & Doc Review** | Checkout `dev`, finalize `docs/upgrade-v2.1.3.md` in English incorporating pre-work audit findings (no code changes, no commits). | `docs/upgrade-v2.1.3.md`, `AGENTS.md` | Branch is `dev`; `git status -s` shows only `M AGENTS.md` and `?? docs/upgrade-v2.1.3.md`; user approves finalized design doc. |
| **Phase 1: HTML / CSS Architecture** | Move `#bulk-bar` into `#table-shell` (with single-span `.bulk-zip-prefix` and `.bulk-clear-label`/`.bulk-clear-icon`); unify `#toast-container` + `#upload-status` inside `#floating-dock`; add `#confirm-dialog`, `.button.danger-primary`, `.confirm-message`, header integration (`--check-w`, `39px` `--thead-h`, `nowrap`, `visibility: hidden` on obscured `thead` children), sticky corner cell, single-line `.app-footer`, `12px`-radius collapsed tray, vertical `.upload-title-group`, separate vendor `<progress>` blocks, narrow-screen rules, and reduced-motion support. | `src/tfb/static/index.html`, `src/tfb/static/app.css` | Light/dark & responsive CSS review clean; no stale layout rules or combined vendor pseudo-selectors left. |
| **Phase 2: JS State & Fixes** | Implement `syncSelectAllState()`, Shift+Click clamp/reset, dropdown-first `Escape`, `selectEntry()`/`deselectPath()`/`clearSelection()`, `state.selectedMeta`, unified 2-branch `updateBulkBar()` & `renderFooter()`, synchronous `updateTableScrollIndicators()` + `--check-w`, collapsible dock + `#upload-header` button guard, idempotent active-close guard, hardened `createEmptyDirs(emptyDirs, targetDir, signal)`, FIFO session drain in `try/finally`, `0 B` & empty-folder summaries, `openConfirm()`/`openPrompt()` `close`-event cleanup + `readOnly`, `hasOpenModal()`, symlink-safe `deleteEntries()`, and modal-aware two-tier `copyText()`. | `src/tfb/static/app.js` | `node --check src/tfb/static/app.js` passes; zero `confirm`/`prompt`/`alert` calls remain. |
| **Phase 3: Build & Size Budget** | Install/run `esbuild@0.28.2` (`npm ci`), rebuild via `python3 scripts/build.py`, check `--stats` & `--check`, update test size guard(s) and comment if needed. | `file_browser.py`, `tests/test_frontend_build_and_http.py` | `scripts/build.py --check` exits `0`; sizes within Section 4.3 budget. |
| **Phase 4: E2E & Full Regression** | Add `_open_page()` native-dialog guard; fix `test_e2e_browser.py:505-522` upload-idle wait; migrate `L548-L555` to `#confirm-dialog`; implement Section 6 Playwright tests, `test_edge_cases_and_cli.py` static guards, and `test_transfers_archive.py` empty-dirs-only test; run full verbose suite. | `tests/test_e2e_browser.py`, `tests/test_edge_cases_and_cli.py`, `tests/test_transfers_archive.py` | `python3 -m unittest -v test_file_browser.py` passes 100% with **`0 skipped`**, zero native dialogs, and zero uncaught console errors. |
| **Phase 5: Version, Rebuild, Screenshots & Docs Sync** | Bump version to `2.1.3` across `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `tests/__init__.py`, `tests/test_fs_multipart.py`; **rebuild `file_browser.py` via `python3 scripts/build.py`**; capture all 4 `1280x800` screenshots (`docs/screenshots/*.png`) via Playwright against the rebuilt `v2.1.3` bundle (verifying `v2.1.3` badge in every PNG); sync `CHANGELOG.md`, `docs/design.md` (§6.3/§6.6 + tree/metrics), `README.md` (`L3, 15, 33-34, 38, 41, 196, 198`), and `docs/upgrade-v2.1.3.md` status/checkboxes. | `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `file_browser.py`, `tests/`, `CHANGELOG.md`, `docs/design.md`, `README.md`, `docs/upgrade-v2.1.3.md`, `docs/screenshots/` | Re-run `python3 scripts/build.py --check`, `--stats`, and `python3 -m unittest -v test_file_browser.py` (`0 skipped`) after rebuild & version sync. |
| **Phase 6: Confirm & Release** | Report diff summary, stats, and test results; **ask user before `git commit` and `git push`**; open PR `dev -> main`, tag `v2.1.3`, keep `dev` synced. | Git `dev` / PR / `main` / tag `v2.1.3` | Commit identity follows `AGENTS.md`; branches and checks clean. |
