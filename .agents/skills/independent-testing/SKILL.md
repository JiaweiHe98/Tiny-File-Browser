---
name: independent-testing
description: "Executes the Two-Pass adversarial QA protocol in a fresh conversation on the permanent test branch, producing traceability matrices, failing repro tests, defect reports, and SHA-bound test evidence reports. Use when verifying a committed dev SHA handed off for testing. Never edits src/tfb/, file_browser.py, or Governance-Protected files; not for feature development or release bookkeeping."
---

# Independent Testing & QA Workflow

Procedure for **Role 2 (Independent Test / QA Agent)** operating on permanent branch `test` inside a **fresh conversation with zero Dev-session history**. Follow [tests/AGENTS.md](../../../tests/AGENTS.md) and [dev-test-workflow.md](../../../docs/architecture/dev-test-workflow.md).

## 1. Confirm Isolation & Sync `test`

1. Verify this is a fresh conversation with no Dev implementation history. Prefer a sibling `git worktree` when running concurrently with Dev.
2. Confirm `origin/dev` already holds the handoff `dev_sha`, then sync permanent `test`:
   - Start of cycle: `git fetch origin && git merge --ff-only origin/main` (then merge/sync to `dev_sha`).
   - Mid-cycle resync after Dev fixes: `git merge --no-edit dev` (never force-rebase a pushed permanent `test` branch).

## 2. Hard Write Boundary

- **Writable paths ONLY:** `tests/**` (excluding `**/AGENTS.md`, `**/GEMINI.md`, `**/CLAUDE.md`, nested agent dirs) and root `test_file_browser.py`.
- **Forbidden:** Never edit `src/tfb/`, non-`tfb` paths under `src/`, `file_browser.py`, `scripts/`, `package*.json`, `.agents/`, `.github/`, `**/AGENTS.md`, `docs/`, or root metadata.

## 3. Pass 1 — Spec-First Opaque-Box Planning

Read **only** the approved upgrade plan, living docs under `docs/architecture/`, [AGENTS.md](../../../AGENTS.md), any referenced audit report under `docs/audits/` (`audit-vX.Y.Z.md`) **verbatim** (never rely only on summary tables in `docs/upgrade-vX.Y.Z.md`), and the Factual Dev Handoff Manifest *before* inspecting Dev's diff. Draft the [Traceability Matrix](./references/traceability-matrix.md) across all 5 coverage layers, recording the exact concrete harness and target storage/platform for every referenced audit ID.

## 4. Pass 2 — White-Box Adversarial Diff Audit & Test Authoring

1. Inspect `git diff <base_sha>..<target_sha>` to identify missed branches, security guard ordering gaps, error paths, or fixture-hardcoding risks.
2. Implement tests strictly within Test-Code Paths covering all applicable layers:
   - Unit & Boundary
   - HTTP/API & Security (including canonical `/_tfb/*` Endpoint Security Matrix and `POST /_tfb/api/archive` read-only-safe exception)
   - Bundle Parity & CLI
   - Playwright E2E (desktop, `360px` mobile, Light/Dark, `--read-only`, `prefers-reduced-motion`, `.in-modal` geometry, zero console/page errors, zero dialogs, zero non-loopback requests)
   - Adversarial & Regression
3. **Anti-mock-only adversarial rule:** `mock.patch` alone does **not** satisfy Layer 5 acceptance whenever the spec or audit report calls for unmodified-server external concurrent writers, forwarding proxies (latency or dropped ACK), real external CLI consumers (`curl`, `git apply`), or real multi-filesystem fixtures (`TFB_TEST_APFS_DIR`, `TFB_TEST_HFSX_DIR`, `TFB_TEST_FAT32_DIR` on macOS CI). Retain real end-to-end harnesses alongside deterministic barrier tests.
4. Obey anti-shortcut rules (`0 skipped`, zero arbitrary `time.sleep()` in E2E `test_*`, zero unreviewed `allow_console_errors=True`, zero security-guard mocking, zero duplicate `ClassDef`/`def test_*`, zero module-level `load_tests` inside `tests/test_*.py`). Reference [waivers.json](../../../docs/waivers.json) for any Human-approved deletion/relaxation.

## 5. Defect Round-Trip (When Bugs Are Found)

1. Do **not** patch `src/tfb/` or `file_browser.py`.
2. Verify dynamic Git identity, obtain explicit user confirmation, commit the failing regression test on `test` (`test_repro_sha`), and send a [Structured Defect Report](./references/defect-report.md).
3. Wait for Dev to reproduce read-only, fix on `dev`, and push `origin/dev`, then resync `test` with `git merge --no-edit dev` and re-verify.

## 6. Full Verification & Delivery

1. Run:
   ```bash
   python3 -BP scripts/verify.py --full --mode test-diff --base origin/dev
   ```
   Confirm exit `0`, `0 skipped`, `0 failures`, `0 errors`, and JSON receipt generated.
2. Issue the [SHA-Bound Test Evidence Report](./references/evidence-report.md), including a completed **Per-ID Audit Disposition Table** (one row per audit ID when an audit report is referenced) and a mandatory **Untested Environments & Remaining Boundaries** section (never count an unavailable OS, storage, or hardware environment as a pass).
3. Verify dynamic Git identity and obtain **explicit user confirmation** before `git commit`, `git push origin test` (only after `origin/dev` holds `dev_sha`), and opening/merging the **Merge Commit (`--no-ff`) PR `test -> dev`** (never squash; never delete `test`).
