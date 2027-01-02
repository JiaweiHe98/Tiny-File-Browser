# Tiny File Browser v2.3.5 — Select All Alignment Fix (#48) & Dropdown/Sort Polish

> **Current Step:** `Release-A` (complete, ready for `Release-B`) | **Progress:** `Prep-A ✓` · `Wave 1a ✓` · `Wave 1b ✓` · `Release-A ✓` · `Release-B ▶` · `Release-C ○`  
> **Baseline:** `v2.3.4` (`ff10c43`) | **Delivery:** Single-pass (`1 Dev` → `1 Test` → `Release`; no `Prep-B`)  
> **Canonical Contracts:** [architecture/frontend-ui.md](architecture/frontend-ui.md) · [architecture/dev-test-workflow.md](architecture/dev-test-workflow.md)

---

## 1. Goal

`v2.3.5` is a focused patch release resolving:
1. The remaining root causes of **Issue `#48`** (Select All checkbox shifts position when switching between List and Card views).
2. **Card Mode sort-control layout & typography polish:** right-aligning `.sort-control-group` flush with the card grid right edge, unifying `#sort-trigger` (`12px`, `padding: 0 9px`) with `.sort-dir-btn`, and right-anchoring `#sort-panel` so it stays inside the viewport on desktop and `360px` mobile.
3. **Inline dropdown panel width matching:** removing the bloated `160px` floor on inline `.tfb-dropdown > .dropdown-panel` menus so `#upload-more-panel`, `#conflict-panel`, and `#sort-panel` match their trigger widths closely (`0.0px` diff on desktop) while leaving fixed `.menu-popover` menus (`#row-menu`, `#crumb-menu`) unchanged at `min-width: 164px`.

No other features, backend runtime edits, API/WS/CLI changes, security-contract changes, or Governance-Protected edits are included in this release.

---

## 2. Root Causes Discovered After `v2.3.4`

Post-release inspection across wide desktop viewports, persisted column resizing, and rendered PNG pixels identified three remaining causes missed by the `v2.3.4` fix:

1. **Wide desktop viewports (`> ~1575px`, e.g. `1728px`, `1920×1080`, `2560×1440`):**
   - `#file-table` defined explicit widths on all 5 `<col>` elements (`38px + 54% + 14% + 22% + 112px = 150px + 90%`) with no `auto` column on desktop. Above `1500px` table width, `table-layout: fixed; width: 100%` distributed surplus width proportionally across every column including `col.col-check`, widening `th.check-cell` (`41.9px`–`63.0px+`) while `.card-check-slot` remained fixed at `38px` (`dx = -1.95px` to `-12.48px+`).
2. **Column-resizer persistence (`localStorage: tfb_col_widths_v2`):**
   - `initResizableColumns()` wrote fixed pixel widths to all 5 columns (including `col-check` and `col-name`) with no `auto` column, stretching `col-check` whenever the viewport widened or restoring previously stretched widths (`dx = -4.50px` to `-10.97px`).
3. **Collapsed-border vertical subpixel offset (`dy = -0.25px` / `1px` rendered jump even at `1280×800`):**
   - `table { border-collapse: collapse; }` split `th`'s `1px` `border-bottom` across the border box, placing `#select-all` `0.25px` lower than `#card-select-all` (rounding to `y=149` vs `y=148` in rendered `1280×800` PNGs).

Additional Card Mode header and inline dropdown polish spotted during review:
- `.sort-control-group` sat next to the left-side checkbox leaving the entire right half of `.card-header-bar` empty, and `#sort-trigger` inherited `.dropdown-trigger` (`13px`, `padding: 6px 10px`) instead of matching `.sort-dir-btn` (`12px`, `padding: 0 9px`).
- `.dropdown-panel` enforced `min-width: max(100%, 160px);`, causing wide overhangs on `#upload-more-panel` (`106.3px` button vs `160.0px` panel, `+53.7px`), `#conflict-panel` (`Skip` `+7.8px` desktop, `+47.3px` to `+88.2px` mobile), and `#sort-panel` (`+30.8px` to `+61.5px` desktop, `+65.5px` to `+96.1px` mobile).

---

## 3. In Scope — Exact Fix Contract (`#48` + Card Sort & Dropdown Polish)

| File | Change |
| :--- | :--- |
| `src/tfb/static/index.html` | Remove `style="width: 54%"` from `<col class="col-name">` so `Name` always defaults to `width: auto` and absorbs surplus width on every viewport (`360px` to `3840px+`), leaving `col-check` (`38px`) and `col-actions` (`112px`) exact. |
| `src/tfb/static/css/tokens-base.css` | Remove `min-width: max(100%, 160px);` from `.dropdown-panel` and scope `min-width: 100%; width: max-content; max-width: calc(100vw - 24px);` plus `white-space: nowrap;` items strictly to `.tfb-dropdown > .dropdown-panel`, preserving `.menu-popover { min-width: 164px; }` for `#row-menu` and `#crumb-menu`. |
| `src/tfb/static/css/layout-header.css` | Set `.button.upload-main-button { padding: 6px 16px; }` (`114.3px` split button), add `#upload-more-panel .menu-item { padding: 6px 8px; justify-content: center; }` (inheriting `13px`, matching `#conflict-panel` at `30.8px` item height and `114.3px` width), and replace redundant `#conflict-panel` `max-width` with `#conflict-panel .menu-item { padding: 6px 8px; gap: 6px; }`. |
| `src/tfb/static/css/view-table.css` | Set `.file-table { border-collapse: separate; border-spacing: 0; }` (scoped strictly to `.file-table`, leaving `.diff-table`/`.diff-meta-table` untouched) to eliminate the `0.25px` / `1px` vertical offset, and paint the `3px` left focus accent bar on `tbody tr.focused > td:first-child` / `tbody tr.selected.focused > td:first-child` for reliable cross-browser rendering under separate borders. |
| `src/tfb/static/css/view-card.css` | Set `.card-header-bar { padding-right: 14px; }` (flush with `.card-grid-view`), right-align `.sort-control-group` with `margin-left: auto;`, unify `.sort-control-group .dropdown-trigger` with `.sort-dir-btn` (`padding: 0 9px; font-size: 12px;`), right-anchor `#sort-panel { left: auto; right: 0; }`, and add `#sort-panel .menu-item { padding: 6px 8px; font-size: 12px; gap: 6px; }`. |
| `src/tfb/static/css/diff-modal.css` | Inside `@media (max-width: 680px)`, add `#file-table .col-size { width: 14% !important; }` so desktop-resized pixel widths on `.col-size` cannot cause horizontal overflow on narrow/mobile viewports. Inside `@media (max-width: 480px)`, add `.toolbar-left { gap: 6px; }` (preserving single-row mobile toolbar controls with the `114.3px` Upload button) and `.card-header-bar { padding-right: 10px; }` to stay flush with the `10px`-padded mobile card grid. |
| `src/tfb/static/js/marquee-scroll.js` | Update `initResizableColumns()` to keep `cols[0]` (`col-check`) locked at `"38px"`, `cols[1]` (`col-name`) permanently `"auto"`, and `cols[4]` (`col-actions`) locked at `"112px"`. Ignore legacy `saved[0]`, `saved[1]`, and `saved[4]` entries (self-healing poisoned `tfb_col_widths_v2` values), retain desired `Size` + `Modified` pixel widths separately from displayed clamped widths, unconditionally clamp against `Math.max(680, wrapW) - 38 - 112 - mins[1]` (with exact integer excess partition for dual columns and default `14%`/`22%` reservation for single-column restores), persist `[38, null, desiredS2, desiredS3, 112]` on `mouseup`, expose `syncResizableColumns()` (guarded during active drags), and call `scheduleScrollIndicatorUpdate()`. |
| `src/tfb/static/js/events-boot.js` | Invoke `syncResizableColumns()` before `scheduleScrollIndicatorUpdate()` in both `#table-wrap`'s `ResizeObserver` and `window.resize` so shrinking or widening never collapses `col-name`. |
| `docs/architecture/frontend-ui.md` | Sync living frontend contract for `.file-table` border model, `auto`-width `.col-name`, fixed `38px`/`112px` outer columns, self-healing unconditionally clamped column-resizer persistence with live resize re-clamping, `<= 680px` `.col-size` reset, right-aligned Card Mode `.sort-control-group` / `#sort-panel`, and trigger-matched inline `.tfb-dropdown > .dropdown-panel` sizing. |

**Acceptance targets:**
- Exact `dx = 0.00px`, `dy = 0.00px`, and row-checkbox center `row_dx = 0.00px` between `#select-all` and `#card-select-all` across narrow, desktop, DPR 2, and ultrawide viewports (`360px` to `3440px+`), empty and populated folders, unchecked/indeterminate/checked states, both drag-resized columns and legacy poisoned `tfb_col_widths_v2` values, and Light/Dark themes.
- `.sort-control-group` right edge aligns flush (`<= 0.5px`) with `.card-grid-view` content right edge (`14px` desktop / `10px` `<= 480px` mobile), `#sort-trigger` and `#sort-dir-btn` share `12px` font size and `padding: 0 9px` (`<= 2px` seam gap), and `#sort-panel` stays strictly inside `#table-wrap` on desktop and `360px` mobile with `0px` horizontal overflow.
- Inline `.tfb-dropdown` panels match their trigger widths on desktop (`|diff| <= 0.5px` for `#upload-more-panel`, `#conflict-panel`, and `#sort-panel` across all states), remain compact single-line panels inside the viewport on `480px` and `360px` mobile with `0px` overflow, and leave `.menu-popover` (`#row-menu`, `#crumb-menu`) behavior untouched.
- Zero horizontal overflow at `<= 680px` and `360px` mobile even after desktop column resizing.

---

## 4. Explicitly Out of Scope — What Does NOT Change

- **Zero backend runtime / HTTP / WS / CLI / security changes:** No edits to `src/tfb/*.py`.
- **Zero unrelated UI/feature changes:** Strictly `#48`, Card Mode sort-control alignment/typography polish, and trigger-matched inline dropdown panel widths; no `#41`, `#43`–`#47`, `#50`, `#52`–`#58`, or screenshot-fixture changes.
- **Zero Governance-Protected or manifest changes:** No edits to `scripts/**`, `package*.json`, `.agents/**`, `.github/**`, `**/AGENTS.md`, `docs/architecture/budgets.json`, `docs/waivers.json`, or `src/tfb/static/manifest.json`.
- **Zero `tests/` edits on `dev`:** Expanded `#48`, Card sort-control, and inline dropdown width regression assertions belong in `Wave 1b` inside a fresh Independent Test Conversation on `test`.
- **`VERSION` stays `2.3.4` during `Wave 1a`:** Version bump, screenshot regeneration, and `CHANGELOG.md` occur in `Release-A` after `Wave 1b` merges.

---

## 5. Verification & Release Handoff

- **Dev (`Wave 1a`):** `node --check src/tfb/static/js/marquee-scroll.js`, rebuild `file_browser.py` (`python3 -BP scripts/build.py`), `python3 -BP scripts/build.py --check --stats`, live Playwright alignment probe (`360px`–`3440px`, DPR 1 & 2, drags, legacy/oversized `tfb_col_widths_v2`), and `python3 -BP scripts/verify.py --full --mode dev-provenance --base origin/main` (`0 skipped`).
- **Independent QA (`Wave 1b`):** Two-Pass adversarial QA on `test` covering wide viewports, DPR 1 & 2, column-resizer drags, legacy/poisoned `tfb_col_widths_v2`, empty/populated/bulk states, `360px` mobile overflow, Light/Dark, and `--read-only` → `--no-ff` PR `test -> dev`.
- **Release (`Release-A/B/C`):** Bump to `v2.3.5`, rebuild `file_browser.py`, regenerate all 8 `1280×800` screenshots, update `CHANGELOG.md` and release docs, complete final Test sign-off, merge `--no-ff` PR `dev -> main` (`Closes #48`), tag `v2.3.5`, and fast-forward sync `dev` then `test`.
