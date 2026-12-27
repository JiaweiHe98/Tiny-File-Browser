# Frontend Static Guidelines (`src/tfb/static/`)

> **Scope:** `index.html`, `manifest.json`, `css/*.css`, `js/*.js` under `src/tfb/static/`.  
> **Docs:** [Root AGENTS.md](../../../AGENTS.md) · [Frontend Spec](../../../docs/architecture/frontend-ui.md) · [Budgets](../../../docs/architecture/budgets.json)  
> **Governance:** Governance-Protected. Dev edits static sources on `dev` only and rebuilds `file_browser.py`.

---

## Asset Catalog

- `index.html` — SPA shell (pre-paint theme, address bar, List/Card views, `#floating-dock`, 6 `<dialog>` modals)
- `manifest.json` — *(Phase 2)* single source of truth for ordered `css`/`js` arrays shared by `assets.py` & `scripts/build.py`

### Active (`v2.2.2`, pruned in Phase 3b)
- **CSS:** `css/01-tokens-base.css` (tokens/resets), `css/02-layout-table.css` (layout/List/Card/DnD/dock/breakpoints), `css/03-modals-preview.css` (modals/picker/preview/EXIF/Hex/Diff)
- **JS (single `"use strict"` IIFE):** `js/01-core.js`, `js/02-tooltip.js`, `js/03-table.js`, `js/04-menus.js`, `js/05-picker.js`, `js/06-preview.js`, `js/07-uploads.js`, `js/08-diff.js`, `js/09-boot.js`

### Planned Semantic Modules (`v2.2.3` Phase 3, ordered via `manifest.json`)
- **CSS (cascade order):** `css/tokens-base.css`, `css/layout-header.css`, `css/view-table.css`, `css/view-card.css`, `css/dnd-marquee-dock.css`, `css/modals-base.css`, `css/preview-image-exif.css`, `css/preview-hex.css`, `css/diff-modal.css`
- **JS (0 cross-file forward refs):**
  - Core/transport: `js/core.js` (state, API, dialogs, `hooks`), `js/tooltip.js`, `js/ws.js`, `js/theme.js`
  - Actions/picker: `js/uploads-core.js`, `js/uploads-queue.js`, `js/picker.js`
  - Preview/diff: `js/preview-image.js`, `js/preview-hex.js`, `js/preview-modal.js`, `js/diff-render.js`, `js/diff-modal.js`
  - UI/views/boot: `js/dnd.js`, `js/menus.js`, `js/state-selection.js`, `js/breadcrumbs.js`, `js/table-render.js`, `js/card-render.js`, `js/marquee-scroll.js`, `js/events-boot.js`

---

## Frontend Invariants

- **Zero native dialogs & zero `<select>`:** Never call `window.alert()`, `window.confirm()`, or `window.prompt()`; never render `<select>`. Use themed `<dialog>` modals (`MODAL_DIALOGS`) and `.tfb-dropdown`.
- **Zero external CDN / outbound calls:** Only W3C XML/SVG namespace URIs (`http://www.w3.org/2000/svg`, `http://www.w3.org/1999/xlink`, `http://www.w3.org/1999/xhtml`) are allowed.
- **Top-layer `.in-modal` invariant:** Floating UI while a `<dialog>` is open (`#toast-container`, `#name-tooltip`) MUST reparent into the topmost open `<dialog>` (`.in-modal`). Follow [frontend-ui.md](../../../docs/architecture/frontend-ui.md).
- **Manifest & zero forward refs:** Register every `css/*.css` and `js/*.js` in `manifest.json` (no orphans). Never add cross-file JS forward references (enforced in Phase 3b).
- **2-RTT boot & shell budget:** Keep `/checksum`, `/exif`, `/thumb`, `/diff`, `?snippet=1` lazy. Stay within `artifacts.shell_gzip_bytes` in [budgets.json](../../../docs/architecture/budgets.json) (`< 52 KiB`).
- **Cross-env parity:** Preserve Light/Dark themes, `360px` mobile zero horizontal overflow, `prefers-reduced-motion: reduce`, and `--read-only`.
- **Syntax & rebuild:** Run `node --check` on edited JS, rebuild via `python3 -BP scripts/build.py`, and verify with `--check --stats`.
