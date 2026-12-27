# Dev/Test Workflow, 4-Role Governance & Security Boundaries

> **Status:** Canonical governance specification introduced in `v2.2.2`  
> **See Also:** [../archive/upgrade-v2.2.2.md](../archive/upgrade-v2.2.2.md) (full rollout plan) · [budgets.json](budgets.json) · [../waivers.json](../waivers.json)

---

## 1. 4-Role Disjoint Path-Ownership Matrix

Write authority is partitioned across **4 mutually exclusive roles** (zero overlap, exact-complement default-deny for uncatalogued paths):

| Role | Branch / Context | Writable Paths | Forbidden | Primary Handoff / Gate |
| :--- | :--- | :--- | :--- | :--- |
| **1. Dev Agent** | `dev` (Dev Conversation) | `src/tfb/**` *(excl. `**/AGENTS.md`, `**/GEMINI.md`, `**/CLAUDE.md`, nested agent dirs)*, `file_browser.py` *(via `scripts/build.py` only)*, `docs/**` *(excl. Governance docs/rules)*, `README.md`, `CHANGELOG.md`, `VERSION` | Test-Code Paths; Governance-Protected Paths during feature/bugfix work; direct commits/pushes to `main` or `test` | **Factual Dev Handoff Manifest** |
| **2. Independent Test / QA Agent** | `test` (Fresh Test Conversation, zero Dev history) | **Test-Code Paths ONLY:** `tests/**` *(excl. `**/AGENTS.md`, `**/GEMINI.md`, `**/CLAUDE.md`, nested agent dirs)* and root `test_file_browser.py` | Everything else (`src/tfb/**`, non-`tfb` paths under `src/`, `file_browser.py`, `scripts/**`, `package*.json`, `.agents/**`, `.github/**`, `**/AGENTS.md`, `docs/**`, root metadata, `.gitignore`) | **Structured Defect Report** OR **SHA-Bound Test Evidence Report** |
| **3. Governance / Framework Change Mode** | Dedicated isolated commit/PR on `dev` (Human-authorized) | **Governance-Protected Paths ONLY** (exact complement `U \ (Dev ∪ Test)` excl. gitignored `.agents/teamwork/**` & `.agents/scratch/**`): `.agents/**`, `.agents/*.local.json`, nested `**/.agents/**`, `**/.agent/**`, `**/_agents/**`, `**/_agent/**`, `.github/**`, `**/AGENTS.md`, `**/GEMINI.md`, `**/CLAUDE.md`, ALL of `scripts/**`, `package.json`, `package-lock.json`, `docs/architecture/budgets.json`, `docs/waivers.json`, `.gitignore`, plus any uncatalogued root files/dirs or non-`tfb` paths under `src/` | Mixing Governance-Protected edits with runtime source edits in the same commit; editing Test-Code Paths | Governance rationale + CI `governance-audit` + `CODEOWNERS` review |
| **4. Human Maintainer** | PR review & GitHub Rulesets | Final approval authority over `.github/CODEOWNERS`, `docs/waivers.json`, `docs/architecture/budgets.json`, GitHub Rulesets, and all `git commit`, `git push`, branch merges, PRs, and tags | N/A (final trust anchor) | Explicit confirmation / PR approval / Rulesets |

*(Note: `**/GEMINI.md`, `**/CLAUDE.md`, nested `**/.agents/**` below repo root, `**/.agent/**`, `**/_agents/**`, `**/_agent/**`, `.agents/*.local.json`, and non-`tfb` entries under `src/` are banned repo-wide by automated guardrails.)*

---

## 2. Permanent 3-Branch Git Topology (`main`, `dev`, `test`)

Never delete `dev` or `test`:

| Branch | Lifespan | Primary Owner | Sync & Merge Policy |
| :--- | :--- | :--- | :--- |
| `main` | Permanent (protected) | Human Maintainer | Accepts **Merge Commit PRs from `dev` only**; tagged with annotated SemVer tags `vX.Y.Z` |
| `dev` | Permanent (never deleted) | Dev Agent (+ isolated Governance commits) | Cycle start: `git merge --ff-only origin/main`; integrates `test -> dev` strictly via **Merge Commit (`--no-ff`) PR**; opens PR into `main` |
| `test` | Permanent (never deleted) | Independent Test / QA Agent | Cycle start: `git merge --ff-only origin/main`; mid-cycle resync: `git merge --no-edit dev` (never force-rebase); merges into `dev` strictly via **Merge Commit (`--no-ff`) PR** |

### Key Git Topology Rules
1. **Multi-branch fetch refspec:** Configure `.git/config` with `git config remote.origin.fetch '+refs/heads/*:refs/remotes/origin/*'` so `origin/main`, `origin/dev`, and `origin/test` always resolve accurately.
2. **Merge-Commit-only (`--no-ff`):** Repository-level `allow_squash_merge: false`, `allow_rebase_merge: false`, and `allow_merge_commit: true` preserve 2-parent merge commits so first-parent Git DAG provenance (`dev-provenance`) can verify that Test-Code edits arrived cleanly from `origin/test` with no evil merges.
3. **Push ordering (`origin/dev` BEFORE `test`):** Always push `dev` to `origin/dev` before pushing a resynced/fast-forwarded `test` branch so CI's `test-diff --base origin/dev` never flags unpushed `dev` files as unauthorized `test` edits.
4. **Post-release sync:** After merging `dev -> main` and tagging `vX.Y.Z`, fast-forward and push `dev` to `origin/main` first, then fast-forward `test` to `origin/main`.

---

## 3. Two-Pass Separated Dev/Test Protocol

```mermaid
flowchart TD
    Main["main (Release Branch)"] -->|"Cycle start: --ff-only"| Dev["dev (Dev Conversation)"]
    Main -->|"Cycle start: --ff-only"| Test["test (Fresh Test Conversation)"]
    Dev -->|"Clean tree + committed dev_sha + Factual Manifest"| Pass1["Pass 1: Spec-First Opaque-Box Plan"]
    Test -->|"Sync to dev_sha"| Pass1
    Pass1 --> Pass2["Pass 2: White-Box Diff Audit & 5-Layer Tests"]
    Pass2 --> Verify{"verify.py --full --mode test-diff"}
    Verify -->|"Defect: test_repro_sha + Defect Report"| Repro["Dev runs --run-from-ref test (read-only), fixes on dev"]
    Repro -->|"Push dev first; test merges --no-edit dev"| Pass2
    Verify -->|"100% green, 0 skipped: Test Evidence Report"| MergeTest["Merge Commit (--no-ff) PR: test -> dev"]
    MergeTest -->|"Release sync + final sign-off"| PRMain["Merge Commit PR: dev -> main + tag vX.Y.Z"]
    PRMain --> Main
```

1. **Clean tree & SHA lock:** Before handing off, Dev commits on `dev` (user-confirmed) and leaves `git status --porcelain` empty. Use a sibling `git worktree` when running Dev and Test conversations concurrently.
2. **Pass 1 (Spec-First Opaque-Box):** In a fresh conversation with zero Dev history, read only the spec, living docs, `AGENTS.md`, and the **Factual Dev Handoff Manifest** to draft a Requirements-to-Test Traceability Plan before viewing the implementation diff.
3. **Pass 2 (White-Box Adversarial Diff Audit):** Inspect `git diff <base_sha>..<target_sha>` to add adversarial tests for uncovered branches, verify security guard ordering, detect fixture hardcoding or test sniffing, and confirm zero out-of-scope edits.
4. **Defect round-trip (zero `tests/` edits on `dev`):** Test commits a failing regression test on `test` (`test_repro_sha`) and files a **Structured Defect Report**. Dev reproduces it read-only on `dev` via `python3 -BP scripts/verify.py --run-from-ref test --test <dotted_path>` (ephemeral symlink-overlay workspace in `$SCRATCH`), fixes `src/tfb/`, pushes `dev`, and Test resyncs via `git merge --no-edit dev`.
5. **SHA-Binding Invalidation Rule:** Any commit on `dev` modifying runtime code (`src/tfb/**` excl. `AGENTS.md`), `file_browser.py`, `VERSION`, `scripts/**`, `package*.json`, `docs/architecture/budgets.json`, `docs/waivers.json`, `.agents/**`, or `.github/**` invalidates prior Test Evidence Reports (only strictly prose-only doc commits are exempt).

---

## 4. 5-Layer Mandatory Test Coverage Matrix

| Layer | Mandatory Scope |
| :--- | :--- |
| **1. Unit & Boundary** | Pure helpers, empty/zero-byte inputs, boundary limits, Unicode/special chars, malformed/corrupt payloads, state transitions |
| **2. HTTP/API & Security** | Happy paths + `400`/`401`/`403`/`404`/`409`/`413`/`416`, `--token` precedence, CSRF, `--read-only`, symlink confinement, and the canonical `/_tfb/*` Endpoint Security Matrix (incl. `POST /_tfb/api/archive` read-only-safe exception) |
| **3. Bundle Parity & CLI** | `file_browser.py` vs. `src/tfb/` parity, `python3 -` stdin launch, CLI flags/exit codes, deterministic build (`--check`), [budgets.json](budgets.json) ceilings, unconditional `node --check` |
| **4. Playwright Real-Browser E2E** | Desktop + `360px` mobile zero horizontal overflow + Light/Dark parity + `--read-only` + `prefers-reduced-motion` + keyboard/focus + `.in-modal` top-layer geometry + zero console/page errors + zero unexpected native dialogs + zero non-loopback outbound requests |
| **5. Adversarial & Regression** | Race conditions, stale WS events, partial-failure cleanup, broken/escaped symlinks, and negative tests verifying guardrails, integrity checks, hooks, and `verify.py` reject every shortcut vector |

---

## 5. Soft Local Controls vs. Hard Server-Side Enforcement

| Tier | Layer | Scope & Honesty Note |
| :--- | :--- | :--- |
| **Soft Local Fast-Feedback** | **1. Runtime Hooks** (`.agents/hooks.json` + `scripts/guard_hook.py`) | Antigravity-only local UX guardrail (fail-open on crash/timeout/disable; blocked in Restricted Mode until trusted). Uses `deny` on banned/cross-role edits and uncached `force_ask` on Governance paths, branch switches, and git publish actions. |
| **Soft Local Fast-Feedback** | **2. Static & Diff Auditors** (`scripts/check_guardrails.py`, `scripts/check_test_integrity.py`) | Deterministic zero-dependency AST, link, budget, waiver, `package.json`, stdlib-shadowing, and Git DAG provenance checks before push. |
| **Soft Local Fast-Feedback** | **3. Strict Runner** (`scripts/verify.py`) | In-process custom `unittest.TestResult` requiring `0 skipped`, zero duplicate AST test IDs, exact AST test-ID set inclusion, [budgets.json](budgets.json) floors, `TFB_REQUIRE_E2E=1`, `TFB_REQUIRE_NODE=1`, and JSON receipt output. |
| **Hard Unbypassable Gate** | **4. Independent Cloud CI** (`.github/workflows/ci.yml`) | Runs `verify-full`, `integrity-audit` (PR source-branch gate + `test-diff` / `dev-provenance` / `static`), and per-commit `governance-audit` + `check_guardrails.py --base` on clean Linux runners. |
| **Hard Unbypassable Gate** | **5. GitHub Rulesets, Merge Settings, `CODEOWNERS` & Human Gate** | `main` Ruleset (`#30475395`, `bypass_actors: []` or split `require_code_owner_review` ruleset): `deletion`, `non_fast_forward`, `pull_request` (`allowed_merge_methods: ["merge"]`), and `required_status_checks`. `dev` & `test` Rulesets: `deletion` + `non_fast_forward` **only** (NO `required_status_checks` or `pull_request`, preventing `GH013` direct-push deadlocks). Mandatory repo-level `allow_squash_merge: false`, `allow_rebase_merge: false`, `allow_merge_commit: true` enforces Merge-Commit-only on all PRs. |

---

## 6. Standardized Artifact Templates (Concise Contract)

- **Factual Dev Handoff Manifest (non-editorial):** `base_sha`, `target_sha`, `git diff --name-only` list, exact modified public contracts (or `"None"`), and Waiver IDs from [../waivers.json](../waivers.json) (or `"None"`). No coaching on "what to test."
- **Structured Defect Report:** `test_repro_sha`, exact dotted test path, read-only reproduction command (`python3 -BP scripts/verify.py --run-from-ref test --test <dotted_path>`), expected vs. actual behavior, and severity.
- **Requirements-to-Test Traceability Matrix:** Maps each spec requirement and `/_tfb/*` route to concrete `file::Class.test_method` IDs.
- **SHA-Bound Test Evidence Report:** Tested `dev_sha`, resulting `test_sha`, before/after test counts, `0 skipped` + Playwright E2E confirmation, JSON receipt from `verify.py --full`, Traceability Matrix, and defects found/resolved.
