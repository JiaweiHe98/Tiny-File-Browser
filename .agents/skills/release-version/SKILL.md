---
name: release-version
description: "Orchestrates the three-stage release process: Release-A dev release sync (version bump, bundle rebuild, screenshots, docs, zero tests/ edits), Release-B independent test final sign-off, and Release-C Human release gate (Rulesets, merge settings, push ordering, Merge Commit PR to main, tag, and post-release branch sync). Use when preparing a versioned release. Not for feature development, mid-cycle QA testing, or standalone screenshot updates."
---

# Release Version Workflow

Structured release checklist enforcing zero `tests/` edits on `dev`, SHA-bound final verification on `test`, and explicit Human confirmation before every Git/GitHub publication step. From `v2.2.5` onward, `Release-A/B/C` replaces legacy `Phase 6a/6b/6c` naming per [dev-test-workflow.md](../../../docs/architecture/dev-test-workflow.md). See [AGENTS.md](../../../AGENTS.md) for repository invariants.

## Release-A — Dev Release Sync (`dev`, Zero `tests/` or Governance Edits)

1. Ensure the multi-branch fetch refspec is configured (`+refs/heads/*:refs/remotes/origin/*`) and fast-forward `dev` to pick up merged `test -> dev` commits:
   ```bash
   git fetch origin && git merge --ff-only origin/dev
   ```
2. Synchronize version strings ONLY (`VERSION`, `src/tfb/config.py:__version__`, and `src/tfb/http_handler.py` version docstring). Do **not** touch `tests/` or Governance-Protected Paths (`scripts/**`, `package*.json`, `.agents/**`, `.github/**`, `**/AGENTS.md`, `budgets.json`, `waivers.json`).
3. Rebuild `file_browser.py` and confirm deterministic output within [budgets.json](../../../docs/architecture/budgets.json):
   ```bash
   python3 -BP scripts/build.py
   python3 -BP scripts/build.py --check --stats
   ```
4. Regenerate all 4 `1280×800` screenshots against the rebuilt bundle (without editing `scripts/`):
   ```bash
   python3 -BP scripts/generate_screenshots.py
   ```
5. Update `CHANGELOG.md`, `README.md`, `docs/design.md`, and the active `docs/upgrade-vX.Y.Z.md` plan.
6. Run `python3 -BP scripts/verify.py --full --mode dev-provenance --base origin/main` (`0 skipped`).
7. Verify dynamic Git commit identity per [AGENTS.md](../../../AGENTS.md) and obtain **explicit user confirmation** before committing `dev_sha_rc` on `dev`.

## Release-B — Final Release Verification Sign-Off (`test`, Local Pre-Push)

*(Run inside a fresh Independent Test Conversation. Do **not** push `test` before `origin/dev` holds `dev_sha_rc`.)*

1. Fast-forward local `test` to `dev_sha_rc`:
   ```bash
   git merge --ff-only dev
   ```
2. Audit `git diff <prev_release_sha>..HEAD -- src/tfb/ file_browser.py` to confirm only intended changes are present.
3. Run `python3 -BP scripts/verify.py --full --mode static` against the exact shipped `file_browser.py` bundle (`0 skipped`, `0 failures`, `0 errors`).
4. Issue the final SHA-Bound Release Verification Receipt. Any subsequent non-prose edit on `dev` invalidates this receipt.

## Release-C — Human Release Gate

With **explicit user confirmation before every command/action**:

1. Verify mandatory repository-level Merge-Commit-only settings (`allow_merge_commit: true`, `allow_squash_merge: false`, `allow_rebase_merge: false`) via `gh api repos/JiaweiHe98/Tiny-File-Browser`.
2. Verify GitHub Repository Rulesets:
   - `main` (`#30475395`, `bypass_actors: []` or split `require_code_owner_review` ruleset): `deletion`, `non_fast_forward`, `pull_request` (`allowed_merge_methods: ["merge"]`), and `required_status_checks` (`verify-full`, `integrity-audit`, `governance-audit`).
   - `dev` & `test`: `deletion` and `non_fast_forward` **only** (never `required_status_checks` or `pull_request`, avoiding `GH013` direct-push deadlocks).
3. Verify dynamic Git commit identity (`git log -1 --format="%an <%ae> | %cn <%ce>"`).
4. Push `dev` (`dev_sha_rc`) to `origin/dev` **before** pushing any resynced `test` branch.
5. Open and merge the **Merge Commit PR `dev -> main`** (wait for all required CI checks to pass).
6. Create and push annotated SemVer tag `vX.Y.Z` on `main`.
7. Fast-forward `dev` to `origin/main` (and push `origin/dev`) **before** fast-forwarding `test` to `origin/main`. Never delete `dev` or `test`.
