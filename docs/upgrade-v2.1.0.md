# Tiny File Browser — v2.1.0 Upgrade Plan & Design Note

> **Status:** Implemented & Verified on `dev` — Ready for PR Merge to `main` (Baseline `v2.0.0` @ `782f0cb` -> Target `v2.1.0`)  
> **Branching:** Unified permanent `dev` branch -> PR/merge to `main` -> annotated tag `v2.1.0`  
> **Runtime vs. Build Policy:** 100% Python standard library at runtime (both bundled `file_browser.py` and dev execution require zero third-party packages, per [`docs/design.md`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/docs/design.md#L13)); build-time frontend compilation uses pinned `esbuild@0.28.2` (`devDependencies` only).

---

## 1. Problem Statement & Empirical Baseline (`v2.0.0`)

Although `Tiny File Browser` is designed to be lightweight and fast over VPN/SSH tunnels, real-world first loads feel noticeably slower than necessary, and the generated single-file artifact (`file_browser.py`) has grown past 200 KB.

### 1.1 Artifact Composition (`file_browser.py`)

Measured on `v2.0.0` (`210,834 B` / `205.9 KB`):

| Component | Raw Size | Share of Bundle | Notes |
| :--- | :---: | :---: | :--- |
| **Python backend code** | `110,353 B` | `52.3%` | Led by `src/tfb/http_handler.py` (`59,179 B`) and `src/tfb/fs.py` (`17,699 B`) |
| **Embedded frontend assets (`repr()`)** | `100,481 B` | `47.7%` | Raw assets total `97,774 B`; Python `repr()` escaping adds `2,707 B` |
| — `src/tfb/static/app.js` (raw) | `62,834 B` | `29.8%` | Unminified ES6 with full comments and 4-space indentation |
| — `src/tfb/static/app.css` (raw) | `21,470 B` | `10.2%` | Unminified stylesheet with comments and whitespace |
| — `src/tfb/static/index.html` (raw) | `13,470 B` | `6.4%` | Indented HTML shell with inline `<svg>` icons |
| **Total `file_browser.py`** | **`210,834 B` (`205.9 KB`)** | **`100.0%`** | **`curl --compressed` HTTP transfer: `44,656 B` (`43.6 KB`)** |

> **Clarification — Static Attribution, Not Runtime Overhead:**  
> The `110.4 KB` Python backend code does **not** slow down startup or browser first-load speed. One-line remote launches only download `file_browser.py` (never `src/tfb/`), and Python compiles ~110 KB of source in milliseconds. This breakdown is strictly a static artifact-size attribution showing why `file_browser.py` exceeds 200 KB and establishing the disk-size floor when keeping backend Python plaintext.

*(Throughout this document, `KB` denotes binary KiB = `1,024 B`, matching all benchmark outputs.)*

### 1.2 Verified First-Load & Transfer Bottlenecks

Code inspection of `v2.0.0` identified five concrete bottlenecks affecting cold startup and runtime responsiveness:

1. **Uncompressed, uncached monolithic SPA shell** ([`src/tfb/http_handler.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L275-L276), [lines 1314–1326](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L1314-L1326)):  
   Every `GET /` (or folder URL) re-assembles the `97,743 B` (`95.5 KB`) HTML shell via `.replace()` and sends it uncompressed with `Cache-Control: no-store`, no `Content-Encoding: gzip`, and no `ETag` / `304 Not Modified`.
2. **Serialized 3-RTT SPA boot waterfall** ([`src/tfb/static/app.js`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/static/app.js#L1500)):  
   Bootstrap runs `loadInfo().then(() => loadDirectory(...))`, forcing three sequential round trips before directory entries render: `GET /` (`95.5 KB`) -> parse JS -> `GET /_tfb/api/info` -> wait -> `GET /_tfb/api/list?path=...`. It also calls `disk_usage_info(self.root)` twice on every page load ([`http_handler.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L379), [line 412](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L412)).
3. **Uncompressed dynamic JSON API responses** ([`src/tfb/http_handler.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L1295-L1312)):  
   `send_json()` always emits raw UTF-8 JSON. Large directory listings, recursive search results, and text previews transfer uncompressed across VPN links.
4. **TCP Nagle + Delayed ACK stalls** ([`src/tfb/http_handler.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L52)):  
   `BaseHTTPRequestHandler.disable_nagle_algorithm` defaults to `False` in Python's stdlib. On HTTP/1.1 keep-alive connections, writing headers and body separately (`end_headers()` then `wfile.write()`) can trigger 40–200 ms Nagle / Delayed ACK pauses.
5. **Uncompressed CLI bootstrap** ([`README.md`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/README.md#L42-L56)):  
   Quick-start commands use `curl -fsSL` without `--compressed`, pulling the full `205.9 KB` raw file even though `raw.githubusercontent.com` serves HTTP gzip natively (`43.6 KB` over the wire).

### 1.3 Boot Flow Comparison

```mermaid
sequenceDiagram
    participant B as Browser
    participant S as Tiny File Browser

    Note over B,S: v2.0.0 — 3 Sequential RTTs (Uncompressed)
    B->>S: GET /
    S-->>B: 200 OK (95.5 KB raw HTML+CSS+JS, no-store)
    Note right of B: Parse 95.5 KB shell & JS
    B->>S: GET /_tfb/api/info
    S-->>B: 200 OK (info + disk_usage_info #1)
    B->>S: GET /_tfb/api/list?path=/
    S-->>B: 200 OK (entries + disk_usage_info #2, raw JSON)
    Note right of B: Render file table

    Note over B,S: v2.1.0 — 2 Sequential RTTs (esbuild Pre-Gzipped + Boot Coalesced)
    B->>S: GET / (Accept-Encoding: gzip)
    S-->>B: 200 OK (15.9 KB pre-gzipped shell, ETag, no-cache)
    Note right of B: Parse 59.1 KB compiled shell (0 B on warm 304)
    B->>S: GET /_tfb/api/list?path=/&include_info=1
    S-->>B: 200 OK (info + entries + single disk_usage_info, gzip if >= 1 KB)
    Note right of B: Apply info & render file table
```

---

## 2. Git Branching Workflow & Versioning Strategy

### 2.1 Unified Permanent `dev` Branching Model

To prevent branch proliferation (no more one-off `v2.1.0`, `v2.2.0`, ... feature branches), the repository adopts a two-branch permanent model starting with `v2.1.0`:

```mermaid
flowchart LR
    Main1["main (v2.0.0 @ 782f0cb)"] -->|"create once"| Dev1["dev (v2.1.0 work)"]
    Dev1 -->|"PR / merge after acceptance"| Main2["main (v2.1.0 + tag v2.1.0)"]
    Main2 -->|"keep alive & sync"| Dev2["dev (future v2.2.0 work)"]
    Dev2 -->|"PR / merge"| Main3["main (v2.2.0 + tag v2.2.0)"]
```

Operational rules:
1. **`main` is always release-ready:** `curl --compressed .../refs/heads/main/file_browser.py` always serves the latest verified release.
2. **Single permanent `dev` branch:** Created once from `main` (`782f0cb`). All `v2.1.0` work (and subsequent releases) happens on `dev`.
3. **Never delete `dev` after merging:** After merging `dev -> main` via PR/merge, keep `dev` alive and fast-forward/sync it with `main` so future work continues from the exact same branch name.
4. **Release history via tags:** Create annotated SemVer tags (`v2.1.0`, `v2.2.0`, ...) on `main` at each release commit.

### 2.2 Semantic Versioning (`v2.0.0` -> `v2.1.0`)

Under [Semantic Versioning](https://semver.org/spec/v2.0.0.html), this upgrade is a **minor release (`v2.1.0`)**:

- **Why not `v2.0.1`:** It introduces new backwards-compatible capabilities (build-time `esbuild` frontend compilation, HTTP gzip content negotiation, shell `ETag`/`304` caching, optional `?include_info=1` on `/_tfb/api/list`, `TCP_NODELAY`, and `scripts/build.py --stats`), beyond a bug-fix patch.
- **Why not `v3.0.0`:** Existing CLI flags, routes, `/_tfb/api/info`, default `/_tfb/api/list` payloads, and `render_shell_html(app_name, version)` remain fully backwards compatible.

### 2.3 Version-Bump Inventory

| File | Current Reference | Planned Update |
| :--- | :--- | :--- |
| [`VERSION`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/VERSION) | `2.0.0` | `2.1.0` (single source of truth) |
| [`src/tfb/config.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/config.py#L9) | `__version__ = "2.0.0"` | `__version__ = "2.1.0"` |
| [`src/tfb/http_handler.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L53) | Handler docstring `v2.0.0` | Update to `v2.1.0` |
| [`file_browser.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/file_browser.py) | Auto-generated `v2.0.0` bundle | Rebuild via `python3 scripts/build.py` |
| [`README.md`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/README.md) | `v2.0.0` badge, `curl -fsSL`, dev commands, doc links | Update to `v2.1.0`, add `--compressed`, add `npm ci`, link `docs/upgrade-v2.1.0.md` |
| [`CHANGELOG.md`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/CHANGELOG.md) | Latest entry `[2.0.0]` | Prepend `## [2.1.0]` section documenting all changes |
| [`docs/design.md`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/docs/design.md) | `v2.0.0` header, bundler tree/pipeline, branch note | Sync to `v2.1.0`; document `esbuild`, pre-gzipped shell, `ETag`/`304`, and unified `dev` branch |
| [`tests/__init__.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/tests/__init__.py#L1) | Docstring `v2.0.0` | Update to `v2.1.0` |
| [`tests/test_fs_multipart.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/tests/test_fs_multipart.py#L15) | Hardcoded `"2.0.0"` | Read `VERSION` (keep one explicit `VERSION == "2.1.0"` check) |
| [`tests/test_http_api.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/tests/test_http_api.py#L19) | Hardcoded `"v2.0.0"` (L19) and `"2.0.0"` (L26) | Read `VERSION` / `BUNDLE.__version__` |
| [`tests/test_ws_security_cli.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/tests/test_ws_security_cli.py#L27) | Hardcoded `"2.0.0"` (L27, L180, L215) | Read `VERSION` / `BUNDLE.__version__` |
| [`tests/test_edge_cases_and_cli.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/tests/test_edge_cases_and_cli.py#L496) | Hardcoded `"Tiny File Browser v2.0.0"` | Read `VERSION` / `BUNDLE.__version__` |

*(Migrating scattered `"2.0.0"` literals to compare against `VERSION`, with one dedicated `VERSION == "2.1.0"` assertion, keeps future version bumps minimal and safe.)*

---

## 3. Architectural Trade-Offs & Real Benchmark Justification

### 3.1 Rejected: Python Identifier Mangling (`a`, `b`, `c`)

Real upper-bound simulation run on the 8 concatenated Python source modules in `src/tfb/` (`config.py`, `fs.py`, `multipart.py`, `archive.py`, `ws.py`, `http_handler.py`, `server.py`, `cli.py` = `109,988 B`):

| Stage (Python Source Only) | Uncompressed | After `zlib -9` | After `lzma -9` |
| :--- | :---: | :---: | :---: |
| Original Python source | `109,988 B` | `23,876 B` | `21,552 B` |
| Strip comments + collapse indent to 1 space | `89,972 B` | `21,987 B` | `20,056 B` |
| Aggressive mangle (optimistic upper bound) | `61,384 B` | `18,773 B` | `17,540 B` |
| **Extra savings from mangling** | `28,588 B` (`31.8%`) | **`3,214 B` (`14.6%`)** | **`2,516 B` (`12.5%`)** |

*Methodology note:* Measured directly on the real repository files using Python's `tokenize.generate_tokens`, `zlib.compress(..., 9)`, and `lzma.compress(..., preset=9)`. Row 3 replaces **every** non-keyword, non-builtin, non-dunder, non-`self`/`cls` identifier (including attribute names like `headers` and `do_GET` that cannot safely be renamed). A real attribute-safe AST renamer would save strictly **less** than `3,214 B` after `zlib -9` / `2,516 B` after `lzma -9`.

**Decision: Reject.** DEFLATE/LZMA already compresses repeated identifiers into short back-references. Mangling Python risks subtle dynamic-dispatch bugs (`do_GET`/`do_POST`, `argparse`, `@dataclass`, kwargs), breaks `tests/` bundle symbol imports (`BUNDLE.ServerConfig`, etc.), degrades tracebacks, and leaves frontend assets (`47.7%`) untouched.

### 3.2 Chosen: Hybrid Build (Readable Python + Compiled Pre-Gzipped Frontend Shell)

Measured comparison across full single-file bundle strategies:

| Strategy | `file_browser.py` on Disk | `curl --compressed` Wire | Backend Auditable | Git Diff Quality |
| :--- | :---: | :---: | :---: | :---: |
| `v2.0.0` baseline (`repr()` assets) | `205.9 KB` (`210,834 B`) | `43.6 KB` (`44,656 B`) | Yes | Clean |
| **Hybrid: readable Python + `base85(gzip(esbuild_shell))`** | **`129.2 KB` (`~132,325 B`)** | **`41.4 KB` (`~42,379 B`)** | **Yes** | **Clean for backend edits** |
| Whole-file self-extracting stub (`exec(b85...)`) | `46–55 KB` | `~46–55 KB` | Poor (dropper optics) | Poor (rewrites whole blob) |

**Decision: Choose Hybrid.** It shrinks on-disk `file_browser.py` by **`-37.2%`** (`205.9 KB` -> `~129.2 KB`), reduces `curl --compressed` wire size **below `v2.0.0` compressed** (`41.4 KB` vs `43.6 KB`, and **`-79.9%`** vs `v2.0.0`'s raw `curl -fsSL`), eliminates runtime gzip CPU on `GET /`, keeps Python backend code 100% plaintext and auditable (no EDR/AV malware-dropper optics), and keeps Git diffs clean when modifying backend code.

### 3.3 Chosen: Single Inlined Pre-Gzipped Shell + `ETag`/`304` vs. Split Static Routes

Because `Tiny File Browser` runs ephemerally across varying remote IPs and ports, **cold-cache first visit** is the dominant latency path. Split `/_tfb/assets/app.<hash>.{css,js}` routes add an extra sequential RTT on cold load (HTML -> discover tags -> fetch CSS & JS).

**Decision: Keep the single inlined shell.** Pre-gzipped at build time with `esbuild@0.28.2`, it delivers HTML + CSS + JS in **1 RTT (`15.9 KB`)**, while `ETag` / `If-None-Match` yields **`304 Not Modified` (`0 B`)** on warm reloads.

### 3.4 Chosen: Build-Time Pinned `esbuild@0.28.2` (JS + CSS) + Stdlib `minify_html()`

Design Principle #1 in [`docs/design.md`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/docs/design.md#L13) now explicitly limits zero-dependency constraints to **runtime only**. Comparing the unminified `v2.0.0` baseline, an earlier pure-Python lexer prototype, and actual **`esbuild@0.28.2` + stdlib `minify_html()`** on the current repository files:

| Asset | `v2.0.0` Raw | Pure-Python Lexer Prototype | **`esbuild@0.28.2` + Stdlib HTML** | Verification |
| :--- | :---: | :---: | :---: | :--- |
| `src/tfb/static/index.html` | `13,470 B` | `10,016 B` (`-25.6%`) | **`10,016 B` (`-25.6%`)** | Safe stdlib HTML minifier |
| `src/tfb/static/app.css` | `21,470 B` | `16,790 B` (`-21.8%`) | **`16,737 B` (`-22.0%`)** | `[hidden]{display:none!important}` intact |
| `src/tfb/static/app.js` | `62,834 B` | `43,227 B` (`-31.2%`) | **`33,813 B` (`-46.2%`)** | `node --check` exit code `0` |
| Full rendered shell (uncompressed) | `97,743 B` (`95.5 KB`) | `70,002 B` (`68.4 KB`) | **`60,535 B` (`59.1 KB`, `-38.1%`)** | Placeholders replaced cleanly |
| Full rendered shell (`gzip -9, mtime=0`) | `20,292 B` (`19.8 KB`) | `17,781 B` (`17.4 KB`) | **`16,246 B` (`15.9 KB`, `-83.4%` vs raw)** | Ready to stream directly |
| Embedded `base85(gzip)` | `100,481 B` (`repr()`) | `22,227 B` (`21.7 KB`) | **`20,308 B` (`19.8 KB`)** | `21,943 B` wrapped in 100-char lines |

**Why `esbuild@0.28.2` for JS + CSS:**
- Battle-tested AST compiler with safe lexical-scope variable mangling (`app.js` is `9.4 KB` smaller than the custom lexer prototype, `-46.2%` overall), drastically faster browser JS parse time, and zero hand-rolled regex/template-literal/ASI bugs.
- Native CSS minification and ~15 ms build latency.
- Ready for future frontend growth: when `src/tfb/static/` eventually splits into multiple JS/CSS modules, `esbuild --bundle` handles it effortlessly without rewriting build tooling.

**Why stdlib `minify_html()` instead of `html-minifier-terser`:**
- `src/tfb/static/index.html` is a single 222-line shell template. Adding `html-minifier-terser` would pull 50+ transitive npm packages to shave ~200 B beyond what a tiny, rock-solid stdlib helper achieves. Keeping `devDependencies` strictly to one exact package (`"esbuild": "0.28.2"`) keeps `npm ci` minimal, fast, and auditable.

**Reproducibility:**
- `package.json` (`"private": true`, pinned `"devDependencies": { "esbuild": "0.28.2" }`) + committed `package-lock.json`.
- Add `node_modules/` to `.gitignore`.
- `scripts/build.py` resolves `./node_modules/.bin/esbuild` (falling back to `esbuild` on `PATH`), asserts its `--version` equals `0.28.2` (matching `package.json`), and exits non-zero with a clear `"run npm ci"` message if missing or mismatched.

### 3.5 Chosen: `gzip` (`compresslevel=9, mtime=0`) + `base85`

- `gzip`/`zlib` is universally built into Python 3 (unlike optional `liblzma`) and works natively over plain HTTP in all browsers (whereas browsers restrict Brotli `br` to HTTPS).
- `mtime=0` produces byte-for-byte deterministic output for `scripts/build.py --check`.
- `base85` carries `25%` encoding overhead vs `base64`'s `33%` (`20,308 B` raw, `21,943 B` wrapped into 100-char Python byte literal lines).

---

## 4. Detailed Upgrade Design & Original-Logic Modifications

Every modification to existing `v2.0.0` runtime logic is explicitly called out below with its rationale and backwards-compatibility guarantee.

### 4.1 Build-Time Frontend Compiler (`package.json`, `.gitignore`, `scripts/build.py`)

Development assets under `src/tfb/static/` (`index.html`, `app.css`, `app.js`) remain **completely untouched in formatting**—commented, indented, and directly inspectable in browser DevTools during dev mode.

- **New `package.json`:**
  ```json
  {
    "name": "tiny-file-browser-build",
    "private": true,
    "devDependencies": {
      "esbuild": "0.28.2"
    }
  }
  ```
  Commit the generated `package-lock.json`; ignore `node_modules/` in [`.gitignore`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/.gitignore).
- **Updates to [`scripts/build.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/scripts/build.py):**
  - Keep `VERSION` vs `src/tfb/config.py:__version__` parity verification.
  - Locate local `esbuild` binary (`REPO_ROOT / "node_modules" / ".bin" / "esbuild"`, fallback `shutil.which("esbuild")`) and verify `--version` matches the pinned version read from `package.json` (`0.28.2`). Fail fast with instructions (`npm ci`) if missing or mismatched.
  - Compile `app.js` with `esbuild --loader=js --minify --target=es2020` and `app.css` with `esbuild --loader=css --minify` (via stdin -> stdout, zero temp files).
  - Minify `index.html` with a small stdlib `minify_html(src)` helper that strips `<!-- ... -->` comments and collapses inter-tag/line whitespace while strictly preserving raw/whitespace-sensitive blocks (`<pre>`, `<textarea>`, `<script>`, `<style>`, inline `<svg>`, and quoted attributes including `data:` URIs).
  - Inline placeholders (`__APP_TITLE__`, `__APP_VERSION__`, `/*__APP_CSS__*/`, `/*__APP_JS__*/`) using the real `APP_NAME` and `version`, compress with `gzip.compress(..., compresslevel=9, mtime=0)`, encode with `base64.b85encode`, and emit `_EMBEDDED_SHELL_GZIP_B85` wrapped into 100-char ASCII byte-literal lines for readable diffs.
  - Keep `--check` (byte-exact determinism verification) and add `--stats` to print per-module Python bytes, raw vs. compiled frontend bytes, gzip sizes, and total `file_browser.py` size.
  - Run `ast.parse()` on the generated bundle before writing `file_browser.py`.

---

### 4.2 Asset Abstraction & Dual Dev/Bundled Delivery *(Original Logic Modification #1)*

**Changed component:** [`src/tfb/assets.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/assets.py) and its embedded counterpart emitted by [`scripts/build.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/scripts/build.py#L129-L142).

**Why modified:** `v2.0.0` re-reads static files from disk (in dev) and runs string `.replace()` on every `GET /`, returning only a `str` with no pre-compressed bytes or ETags.

**New design:**
- Define an immutable dataclass:
  ```python
  @dataclass(frozen=True)
  class ShellAsset:
      plain: bytes
      gzip: bytes
      etag_plain: str
      etag_gzip: str
  ```
- Export `get_shell_asset(app_name: str, version: str) -> ShellAsset`.
- Retain `render_shell_html(app_name: str, version: str) -> str` returning `get_shell_asset(app_name, version).plain.decode("utf-8")` for full API compatibility.
- **Dev mode (`src/tfb/assets.py`):**
  - Serves **unminified** `src/tfb/static/*` so DevTools line numbers, comments, and formatting remain untouched.
  - Caches `ShellAsset` in memory (guarded by `threading.Lock`) keyed by `(app_name, version, tuple((p.stat().st_mtime_ns, p.stat().st_size) for p in static_files))`. Edits apply immediately without restart, while unchanged reloads skip disk reads and re-compression.
- **Bundled mode (`file_browser.py`):**
  - Lazily decodes `_EMBEDDED_SHELL_GZIP_B85` once into `bytes` under a `threading.Lock` -> serves `gzip` with **zero runtime compression CPU**.
  - Lazily gunzips `plain` only if a non-gzip client or `render_shell_html()` requests it.
  - Computes distinct ETags once via `hashlib.sha256(plain).hexdigest()[:16]` (`"<hex>"` and `"<hex>-gz"`).
  - Supports non-default `(app_name, version)` arguments via fallback substitution on decoded HTML cached per `(app_name, version)` pair.

---

### 4.3 HTTP Shell Caching, Content Negotiation & `TCP_NODELAY` *(Original Logic Modifications #2, #3, #4)*

**Changed component:** [`src/tfb/http_handler.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py).

#### Modification #2 — Enable `TCP_NODELAY`
- Set `disable_nagle_algorithm = True` on [`FileBrowserHandler`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L52).
- **Rationale:** Python's `BaseHTTPRequestHandler` defaults to `False`. On HTTP/1.1 keep-alive connections, separate `end_headers()` and `wfile.write()` calls can stall 40–200 ms waiting for Delayed ACK. Setting `True` applies `TCP_NODELAY` on every client socket.

#### Modification #3 — `send_shell_response()` with Gzip & `ETag`/`304`
- Replace `shell = render_shell_html(APP_NAME, __version__); self.send_html(shell, head_only=head_only)` ([lines 275–276](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L275-L276)) with `self.send_shell_response(head_only=head_only)`.
- Add two small stdlib helpers:
  - `_client_accepts_gzip(header: str) -> bool`: parses `Accept-Encoding` tokens and quality values (`q=`), correctly rejecting `gzip;q=0` (and `*;q=0` unless `gzip` has explicit `q > 0`).
  - `_etag_matches(if_none_match: str, etag: str) -> bool`: handles `*`, comma-separated tags, and weak validator normalization (`W/"..."` per RFC 9110 §13.1.2).
- Behavior:
  - Runs **strictly after** `_check_auth()` so `--token` protection can never be bypassed with a cached or forged `If-None-Match`.
  - Uses distinct representation ETags (`"<sha256[:16]>-gz"` for gzip, `"<sha256[:16]>"` for plain per RFC 9110 §8.8.3.3).
  - Always sends `Cache-Control: no-cache, private` and `Vary: Accept-Encoding` (revalidates on reload so upgrades take effect immediately; prevents shared proxies from serving mismatched encodings).
  - Returns `304 Not Modified` (`Content-Length: 0`, empty body) on match; otherwise `200 OK` with `Content-Type: text/html; charset=utf-8`, exact `Content-Length` (matching `HEAD`), and `Content-Encoding: gzip` when accepted.
  - `send_html()` stays unchanged for small HTML error pages (`send_error_page()`).

#### Modification #4 — Dynamic JSON Gzip in `send_json()`
- Enhance [`send_json()`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L1295-L1312):
  - When `len(encoded) >= 1024` **and** `_client_accepts_gzip(self.headers.get("Accept-Encoding", ""))`:
    - Compress with `gzip.compress(encoded, compresslevel=6, mtime=0)`.
    - Only emit `Content-Encoding: gzip` if `len(compressed) < len(encoded)`.
    - Always send `Vary: Accept-Encoding` on eligible responses (`>= 1,024 B`).
  - Preserve `Cache-Control: no-store`, exact `Content-Length`, `HEAD` parity, and `Connection: close` on `>= 400` `POST` responses.
- **Rationale:** Large directory listings, recursive search results, and text previews (`/_tfb/api/text`, up to 512 KB) shrink ~80–90% over VPN links at negligible CPU cost, while tiny API replies (`< 1 KB`) skip compression overhead.

---

### 4.4 Boot Waterfall Elimination *(Original Logic Modifications #5, #6)*

**Changed components:** [`src/tfb/http_handler.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L367-L415) and [`src/tfb/static/app.js`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/static/app.js#L231-L289), [line 1500](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/static/app.js#L1500).

#### Modification #5 — Optional `?include_info=1` on `GET /_tfb/api/list`
- Extract `_build_info_payload(self, disk: dict[str, object] | None = None) -> dict[str, object]` from [`api_info()`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L367-L382).
- In [`api_list()`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/http_handler.py#L384-L415), compute `disk = disk_usage_info(self.root)` once. When `query.get("include_info", ["0"])[0].lower() in ("1", "true", "yes")`, include `"info": self._build_info_payload(disk=disk)` in the JSON response.
- **Backwards compatibility:**
  - `GET /_tfb/api/info` works identically.
  - `GET /_tfb/api/list?path=/` without `include_info` returns the exact `v2.0.0` schema.

#### Modification #6 — Single-Call Frontend Bootstrap
- In `src/tfb/static/app.js`, extract `applyInfo(info)` from `loadInfo()` ([lines 231–249](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/static/app.js#L231-L249)).
- Extend `loadDirectory(path, { pushHistory = false, preserveScroll = false, includeInfo = false } = {})` to append `&include_info=1` when `includeInfo` is true, apply `data.info` before rendering if present, and return `data`.
- Update bootstrap line [1500](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/src/tfb/static/app.js#L1500):
  ```js
  // Before (v2.0.0):
  loadInfo().then(() => loadDirectory(state.currentPath, { pushHistory: false }));

  // After (v2.1.0):
  loadDirectory(state.currentPath, { pushHistory: false, includeInfo: true }).then((data) => {
      if (!data || !data.info) loadInfo();
  });
  ```
- **Safety:** Falls back cleanly to `loadInfo()` if `data.info` is ever missing; `connectWebSocket()` continues in parallel without blocking initial table rendering.

---

### 4.5 CLI Bootstrap & Developer Docs (`README.md`, `docs/design.md`)

- Update Quick Start `curl` commands in [`README.md`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/README.md#L42-L56) to `curl --compressed -fsSL ... | python3 - ...` (~41.4 KB wire transfer, zero extra tools, zero temp files).
- Update Development section in [`README.md`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/README.md#L94-L110) with `npm ci` (required only when rebuilding `file_browser.py`; running `PYTHONPATH=src python3 -m tfb` remains 100% stdlib).
- Update [`docs/design.md`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/docs/design.md) to reflect `v2.1.0`, the `esbuild@0.28.2` build step, pre-gzipped shell caching, and the unified permanent `dev` branch workflow.

---

## 5. Quantitative Expectations (Before vs. After)

| Metric | `v2.0.0` (Measured) | `v2.1.0` (Expected) | Delta | Basis |
| :--- | :---: | :---: | :---: | :--- |
| `file_browser.py` disk size | `205.9 KB` (`210,834 B`) | `~129.2 KB` (`~132,325 B`) | **`-37.2%`** | Measured prototype |
| `curl` bootstrap wire size | `205.9 KB` (no flag) / `43.6 KB` (`--compressed`) | `~41.4 KB` (`--compressed`) | **`-79.9%` vs v2.0.0 README** | Measured prototype |
| SPA shell uncompressed size | `95.5 KB` (`97,743 B`) | `~59.1 KB` (`60,535 B`) | **`-38.1%`** (`app.js` `-46.2%`) | Measured prototype |
| Cold-load shell wire (`GET /`, browser) | `95.5 KB` | `~15.9 KB` (`16,246 B`) | **`-83.4%`** | Measured prototype |
| Warm-reload shell wire (`If-None-Match`) | `95.5 KB` | `0 B` (`304 Not Modified`) | **`-100%`** | Protocol guarantee |
| Critical boot HTTP requests | `3` sequential RTTs | `2` sequential RTTs | **`-1 full RTT`** | Design guarantee |
| `disk_usage_info()` calls on initial load | `2` | `1` | **`-50%`** | Design guarantee |
| Large JSON listing (1,000 entries) | `~250 KB` raw | `~25–35 KB` (gzip) | **`~-85%`** | Estimated |
| Keep-alive Nagle / Delayed ACK stall | Possible 40–200 ms | Eliminated (`TCP_NODELAY`) | **`0 ms` stall** | Socket option |

---

## 6. Security, Compatibility & Risk Analysis

### 6.1 Security Considerations
- **Auth precedence before `304`:** `send_shell_response()` executes strictly after `_check_auth()`. Missing/invalid `--token` returns `401 Unauthorized` even when `If-None-Match` matches.
- **No secret reflection in compressed responses (BREACH context):** Neither the SPA shell nor `/_tfb/api/list` reflects secrets or CSRF tokens alongside attacker-controlled input; runtime remains plain HTTP inside trusted WireGuard/Tailscale/SSH tunnels.
- **Cache isolation:** `Cache-Control: no-cache, private` + `Vary: Accept-Encoding` prevents stale upgrades and mismatched encodings across shared intermediaries.
- **Backend auditability:** All Python server code stays plaintext in `file_browser.py` for transparent review of path confinement, CSRF checks, and auth guards.

### 6.2 Technical Risks & Mitigations

| Risk | Severity | Mitigation |
| :--- | :---: | :--- |
| `esbuild` version drift causing non-deterministic `--check` diffs across machines | Medium | Exact pin `"esbuild": "0.28.2"` in `package.json`, commit `package-lock.json`, and assert `esbuild --version` in `scripts/build.py` |
| Contributor runs `scripts/build.py` without `node_modules` | Low | Fail fast with clear `"run npm ci"` message; runtime (`file_browser.py` and `python3 -m tfb`) never requires Node.js |
| `minify_html()` collapses whitespace inside `<pre>` or `<textarea>` | Medium | Explicitly bypass whitespace collapsing inside `<pre>`, `<textarea>`, `<script>`, `<style>` blocks; verify with unit tests |
| Dev-vs-bundle parity test expects raw HTML equality (`dev_html == bundle_html`) | Low (Expected) | Deliberately update [`test_dev_package_matches_bundled_file_browser_html_and_version`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/tests/test_edge_cases_and_cli.py#L23-L38) to verify: (1) dev shell is unminified, (2) compiled dev shell **byte-for-byte equals** `BUNDLE.render_shell_html(...)`, and (3) key UI markers survive compilation |
| `Accept-Encoding: gzip;q=0` or weak `W/"..."` `If-None-Match` mishandled | Low | Explicit RFC-compliant parsers covered by unit tests |

---

## 7. Test Plan

Tests run via the existing `unittest` runner (`python3 -m unittest test_file_browser.py`), adding `tests/test_frontend_build_and_http.py` and updating parity/version tests.

### 7.1 Frontend Compiler Tests
- **`minify_html()`:** strips comments and inter-tag whitespace; preserves `<pre>` newlines/spaces, `<textarea>` content, inline `<svg>`, and `data:` URI attributes.
- **`esbuild` integration:** compiles `src/tfb/static/app.js` and `app.css`; asserts `node --check` exits `0` on compiled JS; asserts `[hidden]{display:none!important}` survives CSS compilation; asserts missing/mismatched `esbuild` fails cleanly with actionable error mentioning `npm ci`.

### 7.2 Build Determinism, Parity & Size Regression Tests
- `python3 scripts/build.py --check` exits `0`.
- Two consecutive `build_bundle()` calls produce byte-for-byte identical output (`mtime=0` determinism).
- `python3 scripts/build.py --stats` exits `0` and reports backend, frontend raw/compiled, gzip, and total byte counts.
- Updated parity test in [`tests/test_edge_cases_and_cli.py`](file:///home/antigravity/JiaweiHe98/Tiny-File-Browser/tests/test_edge_cases_and_cli.py#L23-L38):
  - Dev `render_shell_html()` is unminified (comments/indentation present).
  - Compiled dev shell matches `BUNDLE.render_shell_html()` **byte-for-byte**.
  - Key invariants remain intact (`[hidden]{display:none!important}` / unminified equivalent in dev, `Wrap: On`, no `<select`, `conflict-dropdown`, `dropdown-panel`).
- Size-ceiling regression guards: `file_browser.py < 140 KB` (`143,360 B`) and bundled `ShellAsset.gzip < 18 KB` (`18,432 B`).

### 7.3 HTTP Content Negotiation, `ETag`/`304` & Auth Precedence Tests
- `GET /` with `Accept-Encoding: gzip` -> `200`, `Content-Encoding: gzip`, `Vary: Accept-Encoding`, `Cache-Control: no-cache, private`, `Content-Length == len(body)`, `ETag` ends with `-gz"`, gunzipped body matches `BUNDLE.render_shell_html(...)`.
- `GET /` without `Accept-Encoding`, with `identity`, or with `gzip;q=0` -> `200`, no `Content-Encoding`, plain HTML body, plain `ETag` (no `-gz`).
- `HEAD /` with and without `Accept-Encoding: gzip` -> empty body, `Content-Length` equals corresponding `GET` body length exactly.
- `If-None-Match` matching exact tag, weak `W/"..."`, comma-separated list, or `*` -> `304 Not Modified`, empty body, `Content-Length: 0`.
- `If-None-Match` with mismatched encoding tag (plain ETag sent with `Accept-Encoding: gzip`) -> `200 OK` (no cross-encoding false `304`).
- `--token` auth precedence: `GET /` with valid `If-None-Match` but missing/wrong token -> `401 Unauthorized` (never `304`).

### 7.4 Dynamic JSON Gzip & `?include_info=1` Boot API Tests
- Small JSON (`< 1,024 B`, e.g., `/_tfb/api/info`) with `Accept-Encoding: gzip` -> **not** gzipped.
- Large JSON (`>= 1,024 B`, e.g., directory with 50+ files or large `/_tfb/api/text` response) with `Accept-Encoding: gzip` -> `Content-Encoding: gzip`, `Vary: Accept-Encoding`, gunzips to valid JSON identical to plain response.
- Large JSON with `Accept-Encoding: gzip;q=0` -> plain UTF-8 JSON.
- `GET /_tfb/api/list?path=/&include_info=1` -> includes `"info"` matching `/_tfb/api/info` schema in both normal and `--read-only` modes.
- `GET /_tfb/api/list?path=/` (default) -> omits `"info"` key (backwards compatible).
- Mock/counter assertion verifying `disk_usage_info()` is called **once** per `GET /_tfb/api/list?path=/&include_info=1` request.

### 7.5 Socket `TCP_NODELAY`, Dev Mode Live Reload & Stdin Execution Tests
- Assert `BUNDLE.FileBrowserHandler.disable_nagle_algorithm is True` and active request sockets report `TCP_NODELAY == 1`.
- Dev-mode live reload test: monkeypatch `_STATIC_DIR` to a temp directory, mutate `app.js`, and verify `get_shell_asset()` refreshes `plain`, `gzip`, and `etag_*` immediately when `(mtime_ns, size)` changes while returning the cached instance when unchanged.
- Stdin execution test: piping `file_browser.py` into `python3 - --version` exits `0` and prints `Tiny File Browser 2.1.0`.

### 7.6 End-to-End Real Browser Verification
Against live bundled `file_browser.py` (plus spot-check on `PYTHONPATH=src python3 -m tfb`):
1. **Cold load:** confirm `GET /` returns `200`, `Content-Encoding: gzip`, transferred size `~15.9 KB` (`< 17 KB`), and boot sends `GET /_tfb/api/list?path=%2F&include_info=1` with **no** separate `GET /_tfb/api/info`.
2. **Warm reload:** confirm `GET /` returns `304 Not Modified` with `0 B` body.
3. **Interactive parity:** verify sorting, dotfiles toggle, recursive search, custom dropdowns (`Upload`, `On conflict`, row `···`), mkdir, upload, preview modal (`Wrap: On/Off`, `Head`/`Tail`, inline edit), WebSocket live sync indicator, and zero console/JS runtime errors.
4. **Dev mode sanity:** confirm DevTools shows readable, unminified JS/CSS when running `python3 -m tfb`.

---

## 8. Acceptance Criteria (Definition of Done)

- [x] Build uses pinned `esbuild@0.28.2` (`package.json` + committed `package-lock.json`, `node_modules/` gitignored) + stdlib `minify_html()`; runtime remains **100% Python stdlib** and `src/tfb/static/*` stays unminified.
- [x] `file_browser.py` disk size drops from `205.9 KB` (`210,834 B`) to **`<= 135 KB`** (measured **`126.3 KB` / `129,367 B`**, with safe bundle-only docstring and full-line comment stripping preserving all readable identifiers).
- [x] `curl --compressed` wire size for `file_browser.py` is **`<= 43 KB`** (measured **`40.1 KB` / `41,027 B`**, `-8.1%` vs `v2.0.0`'s `43.6 KB` gzip and `-80.5%` vs `v2.0.0`'s raw `curl`).
- [x] Cold-load `GET /` with `Accept-Encoding: gzip` transfers **`<= 17 KB`** (measured **`15.9 KB` / `16,315 B`**) with zero runtime gzip CPU in bundled mode.
- [x] Warm reload `GET /` with matching `If-None-Match` returns **`304 Not Modified` (`0 B`)**.
- [x] `--token` auth always executes before `304` checks (missing/invalid token returns `401`).
- [x] `FileBrowserHandler.disable_nagle_algorithm` is `True` (`TCP_NODELAY` enabled).
- [x] Dynamic JSON responses `>= 1,024 B` are gzipped when accepted and smaller.
- [x] Initial SPA boot completes in **2 sequential RTTs** (`/` -> `/_tfb/api/list?path=...&include_info=1`) with **1** `disk_usage_info()` call, keeping `/_tfb/api/info` and default `/_tfb/api/list` unchanged.
- [x] `python3 scripts/build.py --check` and `python3 -m unittest test_file_browser.py` (53 tests) pass cleanly.
- [x] Real browser verification passes in bundled and dev modes with zero console errors.
- [x] Version `2.1.0` is synchronized across `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py` docstring, `file_browser.py`, `README.md` (with `curl --compressed` and `npm ci`), `CHANGELOG.md`, `docs/design.md`, and `tests/`.
- [ ] Work executed on permanent `dev` branch, merged to `main`, `dev` kept alive and synced, and annotated tag `v2.1.0` created on `main`. *(PR ready on `dev` — awaiting merge approval.)*

---

## 9. Step-by-Step Execution Runbook (Upon Plan Approval)

| Phase | Actions | Key Files | Verification Gate |
| :--- | :--- | :--- | :--- |
| **Phase 0: Branch Setup** | Create permanent `dev` branch from `main` (`782f0cb`), push `dev` with upstream, commit finalized `docs/upgrade-v2.1.0.md` on `dev`. | `docs/upgrade-v2.1.0.md` | `git branch -a` shows `main` and `dev`; clean working tree on `dev`. |
| **Phase 1: Build Toolchain** | Add `node_modules/` to `.gitignore`, create `package.json` (`esbuild@0.28.2`), run `npm install` to produce `package-lock.json`, upgrade `scripts/build.py` (`esbuild` JS/CSS compiler + `minify_html()` + pinned version check + wrapped `_EMBEDDED_SHELL_GZIP_B85` + `--stats`). | `.gitignore`, `package.json`, `package-lock.json`, `scripts/build.py` | `esbuild --version` == `0.28.2`; `build.py --stats` prints expected byte savings; `node --check` passes on compiled JS. |
| **Phase 2: Backend Runtime** | Upgrade `src/tfb/assets.py` (`ShellAsset`, `get_shell_asset()`, mtime/size-keyed dev cache) and `src/tfb/http_handler.py` (`disable_nagle_algorithm = True`, `_client_accepts_gzip()`, `_etag_matches()`, `send_shell_response()`, `send_json()` gzip, `_build_info_payload()`, `?include_info=1`). | `src/tfb/assets.py`, `src/tfb/http_handler.py` | `PYTHONPATH=src python3 -m tfb --version` works without Node.js; manual smoke test returns gzip shell & `304`. |
| **Phase 3: Frontend Boot** | Extract `applyInfo()`, add `includeInfo` option to `loadDirectory()`, update line `1500` bootstrap to single-call `includeInfo: true` with `loadInfo()` fallback. | `src/tfb/static/app.js` | `esbuild` compiles cleanly; `node --check` passes on raw & compiled JS. |
| **Phase 4: Version & Docs** | Bump version to `2.1.0`, rebuild `file_browser.py` via `python3 scripts/build.py`, update `README.md` (`curl --compressed`, `npm ci`, version, doc link), `CHANGELOG.md`, `docs/design.md`. | `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, `file_browser.py`, `README.md`, `CHANGELOG.md`, `docs/design.md` | `python3 scripts/build.py --check` exits `0`; `file_browser.py <= 135 KB`; gzip shell `<= 17 KB`. |
| **Phase 5: Tests & Browser QA** | Update `tests/__init__.py`, parity test, and version assertions; add `tests/test_frontend_build_and_http.py` covering Section 7.1–7.5; run full suite + live browser checks (Section 7.6). | `tests/__init__.py`, `tests/test_edge_cases_and_cli.py`, `tests/test_fs_multipart.py`, `tests/test_http_api.py`, `tests/test_ws_security_cli.py`, `tests/test_frontend_build_and_http.py` | `python3 -m unittest test_file_browser.py` passes 100%; browser cold gzip, warm `304`, single boot request, and interactive UI verified. |
| **Phase 6: Release & Sync** | Commit cleanly on `dev`, push `dev`, open PR/merge `dev -> main` (keeping `dev` alive), create & push annotated tag `v2.1.0` on `main`, fast-forward/sync `dev` with `main`. | GitHub PR / `main` / `dev` / tag `v2.1.0` | `main` and `dev` synced; `origin/dev` preserved; `v2.1.0` tag pushed; CI/checks clean. |
