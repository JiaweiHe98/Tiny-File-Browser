# Icon System & File-Type Mapping Specification

> **Baseline:** `v2.4.0` Wave 2 (implemented on `dev` atop `v2.3.5`)  
> **Scope:** Single source of truth for all UI chrome SVGs, file-type glyphs, semantic color tokens, resolution precedence, extension/special-name mappings, and visual distinctiveness invariants across List View, Card View, Folder Picker, and Header/Modal controls.

---

## 0. Goals & Explicit Non-Goals

### Goals
- **Instant visual scannability:** Give every common file category and UI action a crisp, unambiguous `16×16` inline SVG with accessible Light/Dark color tokens.
- **Single-surface parity:** Resolve every entry through one shared function (`resolveFileType()` / `createEntryIcon()`) so List View, Card View, Card icon wells, and Folder Picker never disagree.
- **Zero visual collisions:** Guarantee that look-alike silhouettes (Theme Sun vs Preferences Gear vs Config Sliders) remain unmistakably distinct at `1×` DPR.

### Explicit Non-Goals
- **Per-language or brand-logo icon packs:** Tiny File Browser will not bundle 200+ framework/language brand logos (such as separate Python/Rust/React/Docker brand marks) or depend on external icon fonts/CDNs.
- **Content-sniffing during directory listing:** Icon classification relies strictly on entry metadata, filename, extension, and already-computed `preview`/`mime` fields — never reading file headers during `GET /_tfb/api/list`.

---

## 1. Visual Design & Uniqueness Invariants

1. **Zero external icon fonts or CDNs:** Every icon is an inline, hand-crafted SVG rendered on a crisp `16×16` (`viewBox="0 0 16 16"`) or `12×12` (`viewBox="0 0 12 12"` for chevrons/separators) grid with `fill="none"`, `stroke="currentColor"`, `stroke-linecap="round"`, and `stroke-linejoin="round"`.
2. **Stroke-width hierarchy:**
   - File-type icons in List View / Picker (`.entry-icon-svg`): `stroke-width="1.35"`
   - File-type icons in Card View well (`.card-type-icon`): `stroke-width="1.2"` (scaled up)
   - UI chrome buttons (`.ui-icon`): `stroke-width="1.5"` to `"1.65"` (`"2"` for small checkmark feedback)
3. **Mandatory visual disambiguation (no look-alike silhouettes):**
   - **Theme Sun (`#theme-btn .icon-sun`)** = circle + 8 detached radial rays.
   - **Preferences Gear (`#prefs-btn`)** = closed toothed cog silhouette + inner center hole (NEVER detached rays).
   - **Config File (`FILE_TYPE_ICONS.config`)** = 3 horizontal slider tracks with offset knobs (NEVER a sun or detached rays).
   - These three icons MUST remain unmistakably distinct at `16×16` in both Light and Dark themes.
4. **Pixel legibility at `16×16`:** Avoid dense multi-loop Bézier paths (such as intricate trefoils inside a folded page) that blur at `1×` DPR. Every file-type icon must remain crisp and recognizable at `16×16` (`List View`) and `36×36` (`Card View`).
5. **Accessibility:** All decorative icons inside labeled buttons/links set `aria-hidden="true"`. Parent buttons/controls own `aria-label` and `title`.

---

## 2. File-Type Icon Catalog & Color Tokens

All file-type icons are resolved by `resolveFileType(entry)` and rendered via `createFileTypeSvg(type, ...)` / `createEntryIcon(entry)` in `src/tfb/static/js/state-selection.js`, styled by `src/tfb/static/css/tokens-base.css` and `src/tfb/static/css/view-table.css`.

| Type ID | CSS Class / Token | Light Color | Dark Color | Canonical `16×16` Glyph Semantics | `v2.4.0` Audit Action |
| :--- | :--- | :---: | :---: | :--- | :--- |
| `dir` | `.icon-dir` / `--folder-icon` | `#d18a00` | `#f2b84b` | Folder with top tab + `fill-opacity="0.18"` | Keep (remove dead `--folder-icon-tab` token) |
| `symlink` | `.icon-symlink` / `--symlink-icon` | `#7e57c2` | `#b39ddb` | 45° interlocking chain link | Keep |
| `pdf` | `.is-pdf` / `--icon-pdf` | `#c53030` | `#fc8181` | Folded page + crisp horizontal red badge/ribbon band | **Refine:** replace blurry Bézier trefoil with clean folded-page + ribbon/band glyph |
| `doc` | `.is-doc` / `--icon-doc` | `#2563eb` | `#60a5fa` | Folded page + 3 text lines | Keep |
| `sheet` | `.is-sheet` / `--icon-sheet` | `#16803c` | `#4ade80` | Rounded table grid (header + columns/rows) | Keep |
| `slide` | `.is-slide` / `--icon-slide` | `#c2410c` | `#fb923c` | Presentation screen + stand + trend line | Keep |
| `image` | `.is-image` / `--icon-image` | `#0284c7` | `#38bdf8` | Rounded photo frame + mountains + small sun dot | Keep |
| `video` | `.is-video` / `--icon-video` | `#be185d` | `#f472b6` | Video camera body + right-side lens triangle | Keep |
| `audio` | `.is-audio` / `--icon-audio` | `#7c3aed` | `#a78bfa` | Beamed eighth notes (double musical note) | Keep |
| `archive` | `.is-archive` / `--icon-archive` | `#b45309` | `#fbbf24` | Archive box (lid + body + handle slot) | Keep |
| `code` | `.is-code` / `--icon-code` | `#0d9488` | `#2dd4bf` | Angle brackets + slash (`</>`) | Keep |
| `config` | `.is-config` / `--icon-config` | `#4f46e5` | `#818cf8` | **3 horizontal sliders with staggered knobs** | **Fix:** currently drawn as a sun (circle + 8 detached rays), colliding with `#theme-btn .icon-sun` |
| `db` | `.is-db` / `--icon-db` | `#0e7490` | `#22d3ee` | 3-tier stacked cylinder | Keep |
| `font` | `.is-font` / `--icon-font` | `#6d28d9` | `#c4b5fd` | Stylized serif/geometric letter `A` with baseline serifs | **Add:** separate font files (`.ttf`, `.otf`, `.woff`, `.woff2`) from `binary` microchip icon |
| `binary` | `.is-binary` / `--icon-binary` | `#52606d` | `#9aa5b1` | Microchip square + 8 perimeter pins | Keep (after moving fonts to `font`) |
| `file` | `.icon-file` / `--file-icon` | `#3974d8` | `#7da9ff` | Blank folded page (generic fallback) | Keep (remove dead `--file-icon-fold` token) |

> **Shared rendering sites:** `createEntryIcon()` is used identically by List View (`table-render.js`), Card View title row (`card-render.js`), and Move/Copy Folder Picker (`picker.js`). Card View placeholder wells call `createFileTypeSvg()` with the same type ID so List and Card views never disagree.

---

## 3. File-Type Resolution Precedence & Disambiguation Rules

`resolveFileType(entry)` evaluates rules strictly in this order:

1. **Directory (`dir`):** `entry.is_dir || entry.kind === "dir"` -> `"dir"`.
   - *Design note:* Checked before `symlink` so browsable symlinked directories (under `--follow-symlinks`) render as navigable folders.
2. **Symlink (`symlink`):** `entry.kind === "symlink"` -> `"symlink"` (non-directory, unfollowed, or broken symlinks).
3. **Exact special filenames (`FILE_SPECIAL_NAMES`):** Lowercased exact match (`dockerfile`, `makefile`, `readme`, `.gitignore`, `.env`, etc.).
4. **Prefix special rules:**
   - `lower.startsWith(".env.")` -> `"config"` (badge `ENV`)
   - `lower.startsWith("dockerfile.") || lower.startsWith("containerfile.")` -> `"code"` (badge `DOCKER`)
5. **Compound suffixes (`FILE_COMPOUND_EXTS`):** Checked before single extension so `.tar.gz`, `.d.ts`, `.d.cts`, `.spec.ts`, `.min.js` classify and badge accurately.
6. **Ambiguous extension disambiguation:**
   - **`.ts` / `.mts`:** `entry.preview === "video" ? "video" : "code"` (distinguishes MPEG Transport Stream video from TypeScript source).
   - **`.key` vs `.keynote`:** `.key` maps to `"config"` (TLS/SSH private keys are far more common in server/VPN file management); `.keynote` maps to `"slide"`.
7. **Single extension (`FILE_EXT_TYPES`):** Lowercased `entryExt(lower)` lookup.
8. **Preview / MIME fallback:** `entry.preview` (`pdf`, `image`, `video`, `audio`), then `entry.mime` (`application/pdf`, `image/*`, `video/*`, `audio/*`).
9. **Generic fallback:** `"file"`.

---

## 4. Complete Extension, Compound Suffix & Special Filename Mapping

### 4.1 Extension Map (`FILE_EXT_TYPES`)

| Type ID | Extensions (including `v2.4.0` additions in **bold**) |
| :--- | :--- |
| `pdf` | `.pdf` |
| `doc` | `.doc`, `.docx`, `.odt`, `.rtf`, **`.pages`**, **`.epub`**, `.txt`, `.md`, `.markdown`, `.rst`, `.adoc`, `.org`, `.tex`, `.bib`, `.log`, `.srt`, `.vtt` |
| `sheet` | `.xls`, `.xlsx`, `.ods`, **`.numbers`**, `.csv`, `.tsv` |
| `slide` | `.ppt`, `.pptx`, `.odp`, `.keynote` |
| `image` | `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.svg`, `.bmp`, `.ico`, `.avif`, **`.jxl`**, `.tif`, `.tiff`, `.heic`, `.heif`, `.raw`, **`.dng`**, **`.arw`**, `.cr2`, `.nef`, `.psd`, `.ai`, `.eps` |
| `video` | `.mp4`, `.mkv`, `.mov`, `.avi`, `.webm`, `.flv`, `.wmv`, `.m4v`, `.mpg`, `.mpeg`, **`.m2ts`**, `.3gp`, `.ogv` *(plus video-preview `.ts`/`.mts`)* |
| `audio` | `.mp3`, `.wav`, `.flac`, `.ogg`, `.oga`, `.opus`, `.m4a`, `.aac`, `.wma`, `.aiff`, `.aif`, `.mid`, `.midi`, `.m3u`, `.m3u8` |
| `archive` | `.zip`, `.rar`, `.7z`, `.tar`, `.gz`, `.tgz`, `.bz2`, `.tbz2`, `.xz`, `.txz`, `.zst`, `.tzst`, `.lz`, `.lz4`, `.cab`, `.arj` |
| `code` | `.py`, `.pyi`, `.pyw`, `.js`, `.mjs`, `.cjs`, **`.cts`**, `.jsx`, `.tsx`, `.html`, `.htm`, `.css`, `.scss`, `.sass`, `.less`, `.vue`, `.svelte`, `.astro`, `.sh`, `.bash`, `.zsh`, `.fish`, `.ps1`, `.bat`, `.cmd`, `.c`, `.h`, `.cc`, `.cpp`, `.cxx`, `.hpp`, `.hh`, `.rs`, `.go`, `.java`, `.kt`, `.kts`, `.swift`, `.rb`, `.php`, `.pl`, `.pm`, `.lua`, `.r`, `.graphql`, `.gql`, `.proto`, `.cs`, `.fs`, `.vb`, `.scala`, `.groovy`, `.gradle`, `.dart`, `.zig`, `.nim`, `.ex`, `.exs`, `.erl`, `.hrl`, `.clj`, `.cljs`, `.hs`, `.ml`, `.mli`, `.cmake`, `.mk`, `.diff`, `.patch`, `.jl`, `.m`, `.mm`, `.asm`, `.s`, `.sol`, `.dockerfile`, **`.ipynb`** *(plus non-video `.ts`/`.mts`)* |
| `config` | `.json`, `.jsonl`, `.jsonc`, `.yaml`, `.yml`, `.toml`, `.ini`, `.cfg`, `.conf`, `.xml`, `.env`, `.properties`, `.tf`, `.tfvars`, `.hcl`, `.nix`, `.service`, `.timer`, `.socket`, `.target`, `.mount`, `.rules`, `.nginx`, `.pem`, `.crt`, `.cer`, `.csr`, `.key`, `.pub`, `.asc`, `.ovpn`, `.lock`, `.mod`, `.sum`, `.editorconfig`, `.gitignore`, `.gitattributes`, `.dockerignore`, `.npmrc`, `.yarnrc`, `.nvmrc`, `.htaccess`, `.htpasswd` |
| `db` | `.sql`, `.sqlite`, `.sqlite3`, `.db`, `.db3`, `.mdb`, `.accdb`, `.duckdb`, `.rdb`, `.bson`, `.parquet` |
| `font` | `.ttf`, `.otf`, `.woff`, `.woff2` *(moved from `binary` in `v2.4.0`)* |
| `binary` | `.bin`, `.exe`, `.dll`, `.so`, `.dylib`, `.wasm`, `.iso`, `.img`, `.dmg`, `.deb`, `.rpm`, `.apk`, `.msi`, `.pkg`, `.appimage`, `.whl`, `.jar`, `.war`, `.ear`, `.pyc`, `.pyo`, `.class`, `.o`, `.a`, `.lib`, `.pt`, `.pth`, `.onnx`, `.gguf`, `.safetensors`, `.der`, `.p12`, `.pfx` |

### 4.2 Compound Suffixes (`FILE_COMPOUND_EXTS`)

| Type ID | Suffixes & Card Badges |
| :--- | :--- |
| `archive` | `.tar.gz` (`TAR.GZ`), `.tar.bz2` (`TAR.BZ2`), `.tar.xz` (`TAR.XZ`), `.tar.zst` (`TAR.ZST`), `.tar.lz` (`TAR.LZ`), `.tar.lz4` (`TAR.LZ4`) |
| `code` | `.d.ts` (`D.TS`), `.d.mts` (`D.MTS`), `.d.cts` (`D.CTS`), `.min.js` (`MIN.JS`), `.min.css` (`MIN.CSS`), `.spec.ts` (`SPEC.TS`), `.test.ts` (`TEST.TS`), `.spec.js` (`SPEC.JS`), `.test.js` (`TEST.JS`), `.spec.tsx` (`TSX`), `.test.tsx` (`TSX`), `.spec.jsx` (`JSX`), `.test.jsx` (`JSX`) |

### 4.3 Special Extensionless & Dotfile Names (`FILE_SPECIAL_NAMES`)

| Type ID | Exact Lowercased Names |
| :--- | :--- |
| `code` | `dockerfile`, `containerfile`, `makefile`, `gnumakefile`, `justfile`, `cmakelists.txt`, `jenkinsfile`, `vagrantfile`, `procfile`, `rakefile`, `gemfile`, `taskfile`, `brewfile`, `caddyfile` |
| `doc` | `readme`, `license`, `licence`, `changelog`, `authors`, `notice`, `copying`, `contributing` |
| `config` | `.gitignore`, `.gitattributes`, `.gitmodules`, `.gitconfig`, `.dockerignore`, `.editorconfig`, `.npmrc`, `.yarnrc`, `.nvmrc`, `.eslintrc`, `.eslintignore`, `.prettierrc`, `.prettierignore`, `.babelrc`, `.bashrc`, `.zshrc`, `.profile`, `.bash_profile`, `.zprofile`, `.htaccess`, `.htpasswd`, `.env`, `.clang-format`, `.flake8`, `.pylintrc`, `.mailmap`, `.vimrc`, `.browserslistrc`, `.stylelintrc` |

---

## 5. UI Chrome & Control Icon Inventory

Every non-file UI icon across `src/tfb/static/index.html`, `src/tfb/static/js/core.js`, and `src/tfb/static/js/breadcrumbs.js`, including the `v2.4.0` header refactor (keeping `.title-row` minimal for future `v3.0` windowed mode):

| Region | Element ID / Symbol | `viewBox` / Stroke | Canonical Glyph | Placement (`v2.4.0` Target) |
| :--- | :--- | :---: | :--- | :--- |
| Top Bar (`.title-row`) | `#theme-btn` (`.icon-moon` / `.icon-sun`) | `0 0 16 16` / `1.6` | Crescent Moon (Light mode) / Sun with 8 detached rays (Dark mode) | **Stays in `.title-row`** (global control) |
| Top Bar (`.title-row`) | `#sync-status` (`.sync-light`) | CSS `8px` dot | Colored status indicator dot + `Live`/`Offline` | **Stays in `.title-row`** (global status) |
| Address / Action Row (`.header-row`) | `#back-btn` | `0 0 16 16` / `1.65` | Up arrow (`↑`) | `.header-row` (inside `#address-bar`) |
| Address / Action Row (`.header-row`) | `createCrumbSep()` (`breadcrumbs.js`) | `0 0 12 12` / `1.5` | Right chevron (`›`) | `.header-row` (breadcrumb separator) |
| Address / Action Row (`.header-row`) | `#copy-path-btn` | `0 0 16 16` / `1.5` | Overlapping dual rectangles (Copy) | `.header-row` (inside `#address-bar`) |
| Address / Action Row (`.header-row`) | `#refresh-btn` | `0 0 16 16` / `1.65` | Circular single-arrow refresh | **Moved to `.header-row`** from `.title-row` |
| Address / Action Row (`.header-row`) | `#view-list-btn` / `#view-card-btn` | `0 0 16 16` / `1.65` & `1.5` | 3 horizontal bars (List) / 2×2 rounded squares (Card) | `.header-row` (`#view-toggle`) |
| Address / Action Row (`.header-row`) | `#download-dir-btn` + `#download-dir-more-btn` | `0 0 16 16` / `1.6` | Down arrow (`↓`) + archive format chevron (`ZIP`/`TAR.GZ`/`TAR`) | `.header-row` (neutral `.download-split-group`) |
| Address / Action Row (`.header-row`) | `#prefs-btn` *(new in `v2.4.0`)* | `0 0 16 16` / `1.5` | **Closed toothed gear/cog with center hole** (distinct from Sun) | **Added to `.header-row`** |
| Address / Action Row (`.header-row`) | `#help-btn` | `0 0 16 16` / `1.6` | Circle-question mark SVG (or crisp `?` glyph) | **Moved to `.header-row`** from `.title-row` |
| Toolbar & Dropdowns | `.dropdown-chevron` | `0 0 12 12` / `1.6` | Down chevron (`⌄`) | Upload split, Download format splits, Conflict, Sort, Preferences, `#preview-sha-algo-dropdown` |
| Modals (Preview / Get Info) | `#preview-wrap-btn`, `#preview-copy-btn`, `#preview-edit-btn`, `#preview-hex-btn`, `#preview-sha-btn`, `#preview-download-link` (+ `#preview-download-more-btn`), `#preview-delete-btn` | `0 0 16 16` / `1.5`–`1.6` | Wrap arrow / Copy rectangles / Pencil / Hex grid / Hash (`#`) / Neutral down arrow / Trash | `#preview-dialog .modal-actions` (`.icon-button.preview-action-icon`; `#preview-sha-btn` & `#preview-delete-btn` shared across both tabs) |
| Modals (Preview / Get Info) | `#preview-sha-copy-btn`, `#info-refresh-btn`, `.info-copy-btn` | `0 0 16 16` / `1.5`–`1.65` | Copy rectangles / Circular refresh arrow | Floating `#preview-sha-bar` & Get Info metadata rows |
| Modals (Preview / Diff) | `.icon-expand` / `.icon-collapse` | `0 0 16 16` / `1.6` | 4 outward corners / 4 inward corners | `#preview-fullscreen-btn`, `#diff-fullscreen-btn` |
| Folder Picker Modal | `#picker-up-btn` / `#picker-edit-path-btn` | `0 0 16 16` / `1.65` & `1.5` | Up arrow (`↑`) / Pencil edit icon | Folder Picker path bar |
| Upload Dock | `.upload-chevron` | `0 0 16 16` / `1.65` | Down chevron (`⌄`, rotates on collapse) | `#upload-collapse-btn` |
| Inline Copy Feedback | `CHECK_ICON_SVG` (`core.js`) | `0 0 16 16` / `2` | Crisp checkmark (`✓`) | Copy button transient confirmation |
