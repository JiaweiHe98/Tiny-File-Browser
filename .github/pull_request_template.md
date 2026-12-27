## Role & Branch

- [ ] **Dev PR (`dev -> main`):** Runtime code (`src/tfb/**`), rebuilt `file_browser.py`, ordinary docs, and release sync only
- [ ] **Independent Test PR (`test -> dev`):** Test-Code Paths ONLY (`tests/**` excl. `**/AGENTS.md`, plus `test_file_browser.py`), authored in a fresh conversation
- [ ] **Governance Commit/PR (isolated on `dev`):** Governance-Protected Paths ONLY (never mixed with runtime `src/tfb/` edits in the same commit)

## Summary & Scope

<!-- Describe what changed and reference the active plan under docs/upgrade-vX.Y.Z.md. -->

## Verification Receipt & Handoff Evidence

- **Command executed:** `python3 -BP scripts/verify.py --full --mode <mode> --base <ref>`
- **Result:** `<PASS / FAIL>` — `<N> executed`, **`0 skipped`**, `0 failures`, `0 errors`
- **Target SHA tested:** `<sha>`
- **Handoff / Evidence Report:** <!-- Paste Factual Dev Handoff Manifest or SHA-Bound Test Evidence Report summary -->

## Waivers (`docs/waivers.json`)

- [ ] None required
- [ ] Waiver ID(s): `<!-- WAIVER-vX.Y.Z-NN -->` (registered in `docs/waivers.json` and Human-approved)

## Pre-Merge Checklist

- [ ] Merge strategy is **Merge Commit (`--no-ff`)** — never squash or rebase
- [ ] Dynamic Git commit identity verified (`git log -1 --format="%an <%ae> | %cn <%ce>"`; no `Antigravity <noreply@github.com>`)
- [ ] `python3 -BP scripts/build.py --check --stats` fits `docs/architecture/budgets.json` ceilings
- [ ] All required CI checks (`verify-full`, `integrity-audit`, `governance-audit`) are green
- [ ] Explicit Human approval obtained before merging
