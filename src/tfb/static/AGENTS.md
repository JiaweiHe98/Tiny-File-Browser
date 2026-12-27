# Frontend Static Guidelines (`src/tfb/static/`)

> **Scope:** Applies to `index.html`, `css/*.css`, and `js/*.js` under `src/tfb/static/`.  
> **Canonical Docs:** [Root AGENTS.md](../../../AGENTS.md) · [Frontend UI Spec](../../../docs/architecture/frontend-ui.md) · [Budgets SSOT](../../../docs/architecture/budgets.json)  
> **Governance:** This file (`src/tfb/static/AGENTS.md`) is Governance-Protected. Dev edits static sources on `dev` only and rebuilds `file_browser.py`.

---

## Asset Catalog (1 HTML, 3 CSS, 9 JS)

- `index.html` — unminified SPA shell (pre-paint theme bootstrap, address bar, List/Card views, `#floating-dock`, 6 `<dialog>` modals)

### Stylesheets (`css/`, concatenated in sorted order)
- `css/01-tokens-base.css` — Light/Dark theme tokens, base resets, focus styles
- `css/02-layout-table.css` — header, address bar, toolbar, List table, Card Mode, Marquee, Drag & Drop, bulk bar, footer, dock, breakpoints
- `css/03-modals-preview.css` — shared modals, `#picker-dialog`, preview modal, Image Viewer Pro, EXIF drawer, Hex viewer, Diff modal

### Scripts (`js/`, wrapped in one `"use strict"` IIFE in sorted order)
- `js/01-core.js` — storage keys, shared `state`/`el`, `MODAL_DIALOGS`, `syncToastHost()`, API helpers, themed `<dialog>` helpers, clipboard copy
- `js/02-tooltip.js` — singleton `#name-tooltip` popover (`.in-modal` reparenting)
- `js/03-table.js` — directory fetch, search, breadcrumbs, selection, List/Card rendering, lazy thumb/snippet queue, Marquee, scroll cues, column resize
- `js/04-menus.js` — toggleable `···` `#row-menu`, single/bulk/canvas context menus, `.tfb-dropdown` controller
- `js/05-picker.js` — fixed-height `#picker-dialog` (`mode: "folder" | "file"`), live validation, `+ New folder`
- `js/06-preview.js` — preview modal, fullscreen, floating `#preview-sha-bar`, Image Viewer Pro/Gallery, EXIF drawer + `Pin`, binary card, opt-in Hex viewer, dirty-guarded Edit Mode
- `js/07-uploads.js` — `mkdir`/`rename`/`delete`, smart `Content-Disposition` archive download, `copyCurlCommand()`, FIFO upload queue, empty dirs, drop traversal
- `js/08-diff.js` — `#diff-dialog`, Split/Unified, 3-tier large-file defense, expandable gaps, minimap, `.patch` export, binary/image `.diff-meta-table`, live WS stale banner
- `js/09-boot.js` — WebSocket sync, global event/shortcut wiring, capture-phase menu dismissal, Drag & Drop coordinator, theme toggle, 2-RTT boot

**Single-IIFE coupling caveat:** All 9 JS files share one closure and currently contain **18 cross-file forward references** (earlier files calling later files). Avoid adding new forward references; modularization is deferred to `v2.2.3`.

---

## Frontend Invariants

- **Zero native dialogs & zero `<select>`:** Never call `window.alert()`, `window.confirm()`, or `window.prompt()`; never render `<select>`. Use themed `<dialog>` modals (registered in `MODAL_DIALOGS`) and `.tfb-dropdown`.
- **Zero external CDN / outbound calls:** Never load external scripts, fonts, styles, or APIs. Only W3C XML/SVG namespace URIs (`http://www.w3.org/2000/svg`, `http://www.w3.org/1999/xlink`, `http://www.w3.org/1999/xhtml`) are allowed.
- **Top-layer `.in-modal` invariant:** Floating UI triggered while a `<dialog>` is open (`#toast-container`, `#name-tooltip`) MUST reparent into the topmost open `<dialog>` (`.in-modal`) so it paints above `::backdrop`. Follow the z-index contract in [frontend-ui.md](../../../docs/architecture/frontend-ui.md).
- **2-RTT cold boot & shell budget:** Never add startup HTTP round trips before the table renders; keep `/checksum`, `/exif`, `/thumb`, `/diff`, and `?snippet=1` lazy on-demand. Respect `artifacts.shell_gzip_bytes` in [budgets.json](../../../docs/architecture/budgets.json) (`< 52 KiB`; `v2.2.1` has only `230 B` headroom).
- **Cross-environment parity:** Preserve Light/Dark themes, `360px` mobile zero horizontal overflow, `prefers-reduced-motion: reduce`, and `--read-only` compatibility.
- **Syntax & rebuild:** Validate every edited JS file with `node --check`, rebuild via `python3 -BP scripts/build.py`, and check `python3 -BP scripts/build.py --check --stats`.
