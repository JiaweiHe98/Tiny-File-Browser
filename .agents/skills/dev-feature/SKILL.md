---
name: dev-feature
description: "Guides scoped feature implementation, bug fixes, living doc sync, bundle rebuilds, read-only test reproduction, and factual handoff manifest generation on the dev branch. Use when developing runtime changes in src/tfb/ on dev. Not for independent QA on the test branch, Governance-Protected framework edits, or cutting version releases."
---

# Dev Feature & Bugfix Workflow

End-to-end procedure for **Role 1 (Dev Agent)** working on permanent branch `dev`. Follow [AGENTS.md](../../../AGENTS.md) and [dev-test-workflow.md](../../../docs/architecture/dev-test-workflow.md).

## 1. Sync & Load Scoped Context

1. Sync permanent `dev` branch from `origin/main`:
   ```bash
   git fetch origin && git merge --ff-only origin/main
   ```
2. Read the matching scoped `<dir>/AGENTS.md` and living spec in `docs/architecture/` from the routing table in [AGENTS.md](../../../AGENTS.md) before editing any file.

## 2. Implement Within Dev-Only Boundaries

- **Writable paths:** `src/tfb/**` (excluding `**/AGENTS.md`), rebuilt `file_browser.py`, ordinary docs (`docs/**` excl. `budgets.json`, `waivers.json`, `**/AGENTS.md`), `README.md`, `CHANGELOG.md`, `VERSION`.
- **Hard prohibitions:**
  - **Never** edit, weaken, skip, or delete Test-Code Paths (`tests/**`, `test_file_browser.py`) on `dev`.
  - **Never** mix Governance-Protected Paths (`scripts/**`, `package*.json`, `.agents/**`, `.github/**`, `**/AGENTS.md`, `docs/architecture/budgets.json`, `docs/waivers.json`) into a runtime feature/fix commit.
  - **Never** hand-edit `file_browser.py`.

## 3. Reproducing Defects Reported from `test`

When fixing a defect reported by the Independent Test Conversation (`test_repro_sha`), reproduce it **read-only on `dev`** without switching branches or modifying `tests/`:

```bash
python3 -BP scripts/verify.py --run-from-ref test --test <dotted_test_path>
```

## 4. Rebuild & Verify

1. Regenerate `file_browser.py` and confirm deterministic output within [budgets.json](../../../docs/architecture/budgets.json):
   ```bash
   python3 -BP scripts/build.py
   python3 -BP scripts/build.py --check --stats
   ```
2. Run the full verification gate:
   ```bash
   python3 -BP scripts/verify.py --full --mode dev-provenance --base origin/main
   ```
   Confirm `0 skipped`, `0 failures`, `0 errors`.

## 5. Commit, Push & Emit Handoff Manifest

1. Verify dynamic Git commit identity per [AGENTS.md](../../../AGENTS.md).
2. Obtain **explicit user confirmation** before `git commit` and `git push origin dev` (always push `origin/dev` **before** any `test` branch push).
3. Confirm `git status --porcelain` is empty.
4. Emit the completed non-editorial [Factual Dev Handoff Manifest](./references/handoff-manifest.md) for a fresh Independent Test Conversation on `test`.
