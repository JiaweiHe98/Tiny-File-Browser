# Frontend Static Guidelines (`src/tfb/static/`)

> **Scope:** `index.html`, `manifest.json`, `css/*.css`, `js/*.js` under `src/tfb/static/`.  
> **Docs:** [Root AGENTS.md](../../../AGENTS.md) · [Frontend Spec](../../../docs/architecture/frontend-ui.md) · [Budgets](../../../docs/architecture/budgets.json)  
> **Governance:** Governance-Protected. Dev edits static sources on `dev` only and rebuilds `file_browser.py`.

---

## Asset Catalog (1 HTML, 1 Manifest, 9 CSS, 20 JS)

- `index.html` — SPA shell (pre-paint theme, address bar, List/Card views, `#floating-dock`, 6 `<dialog>` modals)
- `manifest.json` — single source of truth for ordered `css`/`js` arrays shared by `assets.py` & `scripts/build.py`

### Stylesheets (`css/`, exact cascade order via `manifest.json`)
- `css/tokens-base.css` — Light/Dark theme tokens, resets, focus states
- `css/layout-header.css` — header, address bar, breadcrumbs, toolbar, dropdowns
- `css/view-table.css` — table shell, List table, sticky check cell, scroll cues, column resizers
- `css/view-card.css` — Card Mode grid, section headers, joined `.sort-control-group`, touch rules
- `css/dnd-marquee-dock.css` — Marquee, Drag & Drop overlay/pill, bulk bar, footer, upload/toast dock
- `css/modals-base.css` — shared `<dialog>` chrome, `#picker-dialog`, `#confirm-dialog`
- `css/preview-image-exif.css` — preview shell, fullscreen, SHA bar, Image Viewer Pro, Gallery, EXIF, top-layer tooltips/toasts
- `css/preview-hex.css` — binary summary card and opt-in `16 KB` Range Hex viewer
- `css/diff-modal.css` — `#diff-dialog`, Split/Unified panes, minimap, `.diff-meta-table`, responsive & reduced-motion media rules

### Scripts (`js/`, single `"use strict"` IIFE, 0 cross-file forward refs)
- Core/transport: `js/core.js` (state, `el`, `lsGet`/`lsSet`, API, dialogs, callback slots), `js/tooltip.js`, `js/theme.js`, `js/ws.js`
- State/layout: `js/state-selection.js`, `js/breadcrumbs.js`, `js/marquee-scroll.js`
- Uploads/picker: `js/uploads-core.js`, `js/uploads-queue.js`, `js/picker.js`
- Preview/diff: `js/preview-image.js`, `js/preview-hex.js`, `js/preview-modal.js`, `js/diff-render.js`, `js/diff-modal.js`
- DnD/menus/views/boot: `js/dnd.js`, `js/menus.js`, `js/card-render.js`, `js/table-render.js`, `js/events-boot.js`

---

## Frontend Invariants

- **Zero native dialogs & zero `<select>`:** Never call `window.alert()`, `window.confirm()`, or `window.prompt()`; never render `<select>`. Use themed `<dialog>` modals (`MODAL_DIALOGS`) and `.tfb-dropdown`.
- **Zero external CDN / outbound calls:** Only W3C XML/SVG namespace URIs (`http://www.w3.org/2000/svg`, `http://www.w3.org/1999/xlink`, `http://www.w3.org/1999/xhtml`) are allowed.
- **Top-layer `.in-modal` invariant:** Floating UI while a `<dialog>` is open (`#toast-container`, `#name-tooltip`) MUST reparent into the topmost open `<dialog>` (`.in-modal`). Follow [frontend-ui.md](../../../docs/architecture/frontend-ui.md).
- **Manifest & zero forward refs:** Register every `css/*.css` and `js/*.js` in `manifest.json` (no orphans). Never add cross-file JS forward references (enforced unconditionally by `scripts/check_guardrails.py`).
- **2-RTT boot & shell budget:** Keep `/checksum`, `/exif`, `/thumb`, `/diff`, `?snippet=1` lazy. Stay within `artifacts.shell_gzip_bytes` in [budgets.json](../../../docs/architecture/budgets.json) (`< 52 KiB`).
- **Cross-env parity:** Preserve Light/Dark themes, `360px` mobile zero horizontal overflow, `prefers-reduced-motion: reduce`, and `--read-only`.
- **Syntax & rebuild:** Run `node --check` on edited JS, rebuild via `python3 -BP scripts/build.py`, and verify with `--check --stats`.
