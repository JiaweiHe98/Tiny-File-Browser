---
name: regenerate-screenshots
description: "Regenerates all eight 1280x800 README screenshots under docs/screenshots/ deterministically against the rebuilt file_browser.py bundle and verifies visual quality, settled animations, and version badges. Use when UI visuals or VERSION change on dev. Not for CSS/UI feature development, editing scripts/generate_screenshots.py, or cutting a full release."
---

# Regenerate Screenshots

Deterministic procedure to refresh all 8 UI screenshots referenced by `README.md` and indexed in [docs/README.md](../../../docs/README.md):

- `docs/screenshots/main-view.png`
- `docs/screenshots/card-view.png`
- `docs/screenshots/bulk-and-actions.png`
- `docs/screenshots/diff-modal.png`
- `docs/screenshots/preview-exif.png`
- `docs/screenshots/hex-view.png`
- `docs/screenshots/dark-mode.png`
- `docs/screenshots/shortcuts-modal.png`

## Steps

1. **Check branch & bundle parity:** Confirm the active branch is `dev` (never run `scripts/generate_screenshots.py` on `main` or `test`) and `file_browser.py` matches `src/tfb/` and `VERSION`:
   ```bash
   python3 -BP scripts/build.py --check
   ```
2. **Inspect CLI options and run generator** (treat the script as a black-box CLI; never modify `scripts/generate_screenshots.py` during routine refreshes):
   ```bash
   python3 -BP scripts/generate_screenshots.py --help
   python3 -BP scripts/generate_screenshots.py
   ```
   The script seeds a clean temporary fixture directory (including synthetic EXIF JPEGs with IFD1 thumbnails, a transparent architecture PNG, dev/prod JSON configs, and a 24 KiB binary fixture), spawns `./file_browser.py`, asserts `.version-badge` equals `v<VERSION>`, waits for CSS animations/transitions to settle, and writes all 8 `1280×800` PNGs.
3. **Visual sanity check:** Open all 8 PNGs and confirm:
   - Version badge matches `VERSION`.
   - Zero mid-animation translucency or background bleed-through on dropdowns, context menus, drawers, or modals.
   - Light and Dark theme contrast, alignment, and spacing look clean.
   - Zero clipped text, broken icons, overlapping bars, unloaded thumbnails/snippets, or stray scrollbars.
4. **Confirm minimal diff:** Run `git status --short` and verify only expected PNGs under `docs/screenshots/` changed.
