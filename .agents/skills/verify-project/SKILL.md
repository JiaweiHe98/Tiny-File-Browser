---
name: verify-project
description: "Runs fast local self-checks or the full mandatory verification gate (guardrails, test integrity, bundle check, JS syntax, and Playwright E2E with 0 skipped) and interprets JSON receipts. Use when validating changes before handoff, PR, or release. Not for editing runtime code, authoring new tests, or executing version releases."
---

# Verify Project

Unified verification workflow for **Tiny File Browser**. Treat `scripts/verify.py` and its companion checks as black-box CLIs (`--help` first) rather than re-implementing checks manually.

## 1. Prerequisites

Ensure the verification toolchain is present before running full checks:

- **Build-time esbuild:** `node_modules/` installed via `npm ci` (pinned `esbuild@0.28.2` only).
- **Node.js:** `node` available on `PATH` for `node --check`.
- **Playwright + Chromium:** `python3 -BP -m pip install playwright && python3 -BP -m playwright install --with-deps chromium`.

## 2. Inspect CLI Options

```bash
python3 -BP scripts/verify.py --help
```

*(Before `scripts/verify.py` is installed or when debugging a single layer, run `python3 -BP scripts/build.py --check --stats`, `node --check src/tfb/static/js/*.js`, and `python3 -BP -m unittest -v test_file_browser.py`.)*

## 3. Execute Verification

- **Fast local self-check (NON-FINAL — never valid for handoff, PR, or release):**
  ```bash
  python3 -BP scripts/verify.py --fast
  ```
- **Full mandatory gate (save receipt for handoffs/PRs/releases):**
  ```bash
  python3 -BP scripts/verify.py --full --mode <auto|static|dev-diff|test-diff|dev-provenance|governance-audit> [--base <ref>] [--receipt <path>]
  ```
  Common modes:
  - On `dev` before handing off to Test: `--mode dev-provenance --base origin/main`
  - On `test` before opening `test -> dev` PR: `--mode test-diff --base origin/dev`
  - Release sign-off on exact shipped bundle: `--mode static`
  - Governance commit isolation check: `--mode governance-audit --base origin/main`

## 4. Pass Criteria & Receipt Checklist

Confirm every item before reporting pass:

- Process exits `0`.
- `0 skipped`, `0 failures`, `0 errors` across the full discovered suite.
- Exact AST test-ID set inclusion passed with zero duplicate definitions.
- Artifact ceilings and test floors match [budgets.json](../../../docs/architecture/budgets.json).
- `node --check` passed on every `src/tfb/static/js/*.js` file and on the compiled JS output.
- Playwright E2E ran cleanly (`TFB_REQUIRE_E2E=1`, `TFB_REQUIRE_NODE=1`) with zero console/page errors, zero unexpected native dialogs, and zero non-loopback outbound requests.
- JSON receipt attached when issuing a Test Evidence Report or Release Verification Receipt.

## 5. References

- [Build Pipeline & Budgets](../../../docs/architecture/build-and-budget.md)
- [Dev/Test Workflow & Enforcement](../../../docs/architecture/dev-test-workflow.md)
- [Root AGENTS.md](../../../AGENTS.md)
