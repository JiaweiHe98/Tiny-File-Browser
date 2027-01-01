# Scripts & Tooling Guidelines (`scripts/`)

> **Scope:** Applies to ALL files under `scripts/` (plus `package.json`, `package-lock.json`, and `.github/`).  
> **Canonical Docs:** [Root AGENTS.md](../AGENTS.md) · [Build & Budgets](../docs/architecture/build-and-budget.md) · [Dev/Test Workflow](../docs/architecture/dev-test-workflow.md)  
> **Governance:** **ALL of `scripts/**` (including `build.py` and `scripts/AGENTS.md`), `package.json`, and `package-lock.json` are Governance-Protected.** Changes require explicit Human authorization and per-commit isolation from runtime `src/tfb/` edits.

---

## Script Catalog (6 Scripts)

| Script | Status | Purpose |
| :--- | :--- | :--- |
| `build.py` | Active | Deterministic AST + pinned `esbuild@0.28.2` bundler generating `file_browser.py` (`--check`, `--stats`); supports flat `http_*.py` `MODULE_ORDER` and `src/tfb/static/manifest.json` |
| `verify.py` | Active | Programmatic verification CLI (`--fast` / `--full` / `--run-from-ref`), custom `unittest.TestResult`, JSON receipt |
| `check_guardrails.py` | Active | Static auditor for framework files, rules/skills/hooks schemas, links, budgets, waivers, manifest schema/orphan coverage, namespace, `package.json`, and source invariants |
| `check_test_integrity.py` | Active | 5-mode anti-shortcut & Git DAG provenance auditor (`static`, `dev-diff`, `test-diff`, `dev-provenance`, `governance-audit`); enforces `manifest.json` runtime classification and `E2EBaseCase` / `BrowserE2EAndIntegrationTests` listener guards |
| `generate_screenshots.py` | Active | Deterministic Playwright generator for all 8 `1280×800` `docs/screenshots/*.png` assets asserting `.version-badge == v<VERSION>` |
| `guard_hook.py` | Active | Antigravity `SessionStart` / `PreToolUse` protojson hook enforcing branch, path, and destructive-command guardrails |

---

## Tooling Contracts

- **Always invoke with `python3 -BP`:** Disables `sys.path[0]` script-dir/CWD imports and bytecode writes, preventing stdlib-shadowing attacks.
- **100% Python stdlib imports:** Every script under `scripts/` must import only Python stdlib modules (`playwright` is allowlisted **exclusively** in `generate_screenshots.py`). Load sibling scripts (`build.py`, `test_file_browser.py`) via `importlib.util.spec_from_file_location`.
- **No stdlib / startup-hook shadowing:** Never name any file under repo root, `scripts/`, `src/`, or `tests/` after a stdlib module, `sitecustomize`, or `usercustomize`.
- **Deterministic outputs & strict exit codes:** Non-zero exit on any guardrail, integrity, build, or verification failure, with clear remediation hints. Exception: `guard_hook.py` ALWAYS exits `0` and emits event-valid camelCase protojson (`PreToolUse` crashes fail closed to `{"decision": "deny", ...}`; `SessionStart` emits `{"injectSteps": [...]}`).
- **Build dependency pin:** `package.json` `devDependencies` stays strictly limited to pinned `esbuild@0.28.2`, zero `dependencies`, zero npm install lifecycle scripts (`preinstall`/`install`/`postinstall`/`prepare`/`preprepare`/`postprepare`), and all npm scripts use `python3 -BP`.
- **Isolation:** Never mix Governance-Protected script edits with runtime `src/tfb/` edits in the same commit. Never run `generate_screenshots.py` on `main` or `test`, or mutating `build.py` on `main` or `test`.
