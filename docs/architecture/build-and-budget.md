# Build Pipeline, Artifact Budgets & Waiver Policy

> **Baseline:** `v2.2.5` (`VERSION`; `v2.3.0` Wave 1a File Integrity Engine v2 on `dev`)  
> **Single Machine-Readable Source of Truth:** [budgets.json](budgets.json) and [../waivers.json](../waivers.json)

---

## 1. Deterministic Single-File Bundling Pipeline (`scripts/build.py`)

`scripts/build.py` compiles `src/tfb/` into the standalone zero-runtime-dependency executable `file_browser.py`:

1. **Parity & tool-pin checks:** Verifies `VERSION` matches `src/tfb/config.py:__version__`, and verifies the installed `esbuild --version` matches the exact pin in `package.json` (`0.28.2`, `devDependencies` only).
2. **AST Python extraction:** Parses each of the 17 modules in `MODULE_ORDER` (`config.py`, `integrity.py`, `fs.py`, `exif.py`, `diff.py`, `multipart.py`, `archive.py`, `ws.py`, `watcher.py`, `http_base.py`, `http_api_read.py`, `http_api_write.py`, `http_transfer.py`, `http_upload.py`, `http_handler.py`, `server.py`, `cli.py`), strips module docstrings, relative imports, multi-statement function/class docstrings, and full-line comments (via `tokenize`, safe against `#` inside multiline strings), keeps identifiers unmangled, and hoists deduplicated stdlib imports to the top.
3. **Static asset compilation:** Reads the mandatory `src/tfb/static/manifest.json` (`schema_version: 1`, shared identically with `src/tfb/assets.py`) to concatenate the 9 ordered CSS stylesheets and wrap the 20 ordered JS scripts inside a single `"use strict"` IIFE, compiles CSS (`--loader=css --minify`) and JS (`--loader=js --minify --target=es2020`) via pinned `esbuild` over stdin/stdout (zero temp files), and minifies `index.html` via stdlib `minify_html()`.
4. **Pre-gzipped embedded shell:** Compresses the compiled shell with `gzip.compress(..., compresslevel=9, mtime=0)`, normalizes RFC 1952 header OS byte offset 9 to `0x03` (`A17`) for byte-identical Linux/macOS builds, wraps `base85` bytes into 100-char ASCII literal lines (`_EMBEDDED_SHELL_GZIP_B85`), and emits the thread-safe `ShellAsset` cache (`get_shell_asset()` + `render_shell_html()`) after `ws.py` (replacing dev-only `src/tfb/assets.py`).
5. **Validation & modes:** Syntax-checks the generated bundle via `ast.parse()` before writing `file_browser.py`. Supports `--check` (byte-exact determinism) and `--stats` (module and compression breakdown).

Never edit `file_browser.py` directly. Always modify `src/tfb/` and regenerate via `python3 -BP scripts/build.py`, then verify with `python3 -BP scripts/build.py --check --stats`.

In dev mode (`PYTHONPATH=src python3 -m tfb`), `src/tfb/assets.py` reads the same `src/tfb/static/manifest.json` and serves unminified assets with a multi-file `(rel_path, mtime_ns, size)` cache for instant reload.

---

## 2. Byte-Unit Convention & Budgets

To prevent unit confusion across build stats, tests, and Antigravity context limits, this repository strictly separates **binary `KiB` (`1,024 B`) / `MiB` (`1,048,576 B`)** from **decimal bytes**:

- **Binary `KiB` (`1,024 B`) / `MiB` (`1,048,576 B`):** Used for bundle/artifact metrics and test ceilings (note that legacy `scripts/build.py --stats` output labels `1,024 B` units as `"KB"`).
- **Decimal bytes (`24,000 B`):** Antigravity's hard per-file truncation cap for standalone `AGENTS.md`, expanded `.agents/rules/*.md` (after `@[label](path)` inlining), and preloaded `SKILL.md` bodies. Antigravity also applies a separate `20,000`-token aggregate rules budget (`defaultRulesBudget`) and a `20,000`-token aggregate customization budget.

All numeric limits below mirror the canonical values in [budgets.json](budgets.json):

### 2.1 Artifact Size Ceilings & Measured Baseline (`v2.3.0` Wave 1a)

*(Ceilings reflect Human-approved `WAIVER-v2.2.4-01`, `WAIVER-v2.2.4-02`, `WAIVER-v2.2.5-01`, and `WAIVER-v2.3.0-01` in [../waivers.json](../waivers.json); prior `v2.2.5` release measured `429,989 B` disk / `132,502 B` gzip / `62,000 B` shell gzip.)*

| Metric | `budgets.json` Key | Enforced Ceiling | Wave 1a Measured | Headroom |
| :--- | :--- | :---: | :---: | :---: |
| `file_browser.py` disk size | `artifacts.file_browser_disk_bytes` | `< 2,097,152 B` (`2 MiB`) | `509,663 B` (`497.7 KiB`, `11,258 lines`) | `1,587,489 B` |
| `file_browser.py` `gzip -9` wire | `artifacts.file_browser_gzip_bytes` | `< 524,288 B` (`512 KiB`) | `149,230 B` (`145.7 KiB`) | `375,058 B` |
| Cold SPA shell (`ShellAsset.gzip`) | `artifacts.shell_gzip_bytes` | `< 163,840 B` (`160 KiB`) | `65,524 B` (`64.0 KiB`) | `98,316 B` |
| Plain SPA shell (`ShellAsset.plain`) | — (informational) | — | `248,354 B` (`242.5 KiB`) | — |

### 2.2 Agent Context Caps & Test-Count Floors

| Category | `budgets.json` Key | Limit / Floor |
| :--- | :--- | :---: |
| Expanded `.agents/rules/*.md` | `agent_context.max_rule_bytes` | `<= 24,000 B` (decimal) |
| Root `AGENTS.md` | `agent_context.max_root_agents_bytes` / `max_root_agents_lines` | `<= 10,000 B` / `<= 160` lines |
| Scoped `<dir>/AGENTS.md` | `agent_context.max_scoped_agents_bytes` | `<= 6,000 B` (decimal) |
| Skill `SKILL.md` body | `agent_context.max_skill_lines` / `max_skill_bytes` | `< 500` lines / `<= 24,000 B` |
| Aggregate rules / customization token caps | `agent_context.default_rules_token_budget` / `default_customization_token_budget` | `20,000` tokens each |
| E2E test-count floor (`tests/test_e2e_*.py`) | `tests.min_e2e_tests` | `>= 23` tests |
| Agent framework self-test floor | `tests.min_agent_framework_tests` | `>= 12` tests *(enforced once `tests/test_agent_framework.py` exists)* |

---

## 3. Waiver Policy (`docs/waivers.json`)

Any numeric ceiling increase, test-count floor decrease, intentional test deletion/rename, or security-assertion relaxation MUST be registered in [../waivers.json](../waivers.json) (Governance-Protected, Human-approved) with the exact schema:

- `id` — unique waiver identifier (for example, `"WAIVER-v2.2.3-01"`)
- `category` — `"test-deletion"` | `"test-rename"` | `"security-assertion-change"` | `"budget-ceiling"`
- `targets` — non-empty array of exact `file::symbol` or `budgets.json` metric keys
- `rationale` — concrete engineering justification
- `replacement_coverage` — specific tests or controls replacing or bounding the change
- `approved_in_pr` — PR number or explicit Human Maintainer approval reference

Ad-hoc inline waivers inside code comments or PR descriptions are not recognized by automated guardrails.
