# Agent Guidelines

> **Governance:** This file (`AGENTS.md`) is Governance-Protected. Detailed subsystem specs live under [docs/architecture/](docs/README.md).

## Repository Language Policy

- All repository artifacts — source code, comments, UI strings, docs, `README.md`, `CHANGELOG.md`, commit messages, and PR descriptions — MUST be written in English.
- Match the user's language in chat conversation only.

## Architecture & Zero-Runtime-Dependency Invariants

- **100% Python standard library at runtime:** Both bundled `file_browser.py` and dev execution (`PYTHONPATH=src python3 -m tfb`) require zero third-party runtime dependencies. Build-time tooling is strictly limited to pinned `esbuild@0.28.2` in `package.json` (`devDependencies` only).
- **Never edit `file_browser.py` directly:** Make changes under `src/tfb/` and regenerate via `python3 -BP scripts/build.py`. Always verify determinism with `python3 -BP scripts/build.py --check`.
- **Flat bundled Python namespace:** `scripts/build.py` concatenates `MODULE_ORDER` into one standalone module. Prefix module-private helpers/constants uniquely (`_ARCHIVE_*`, `_EXIF_*`, `_DIFF_*`, `_WATCH_*`, `_IN_*`, `_FS_*`, `_DEV_*`) and keep stdlib import aliases consistent.
- **Plain-HTTP / VPN security boundary:** Read endpoints enforce `_check_auth()` and `resolve_browse_path()`; mutating endpoints enforce `_check_auth()`, `_check_csrf()`, `_check_writable()`, and `resolve_entry_path()` (symlink-safe). Exception: `POST /_tfb/api/archive` (`src/tfb/http_handler.py:357-360`) requires auth + CSRF and runs read-only-safe before `_check_writable()`. Never add external CDN dependencies or non-loopback outbound calls in the frontend.

## Cold-Start Performance & Frontend Consistency Invariants

- **2-RTT boot & single pre-gzipped shell:** Never add startup HTTP round trips before the file table renders. Auxiliary endpoints (`/checksum`, `/exif`, `/thumb`, `/diff`, `?snippet=1`) stay lazy on-demand; background watchers hold 0 watches and consume 0 CPU when no client is connected.
- **Artifact & context budgets (Single Source of Truth):** Follow [docs/architecture/build-and-budget.md](docs/architecture/build-and-budget.md) and [docs/architecture/budgets.json](docs/architecture/budgets.json) for all bundle/shell ceilings, Antigravity byte caps, and test-count floors. Inspect `python3 -BP scripts/build.py --stats` after every change.
- **Zero native dialogs & zero `<select>`:** Never call `window.alert()`, `window.confirm()`, `window.prompt()`, or render `<select>`; use themed `<dialog>` modals and `.tfb-dropdown`.
- **Top-layer & cross-environment UI invariants:** Any floating UI triggered while a `<dialog>` is open (`#toast-container`, `#name-tooltip`) MUST reparent into the topmost open `<dialog>` (`.in-modal`). Preserve Light/Dark parity, `360px` mobile zero horizontal overflow, `prefers-reduced-motion: reduce`, and `--read-only` compatibility.

## Task-to-Directory Routing Table (Mandatory Context Lookup)

Because directory-based `AGENTS.md` discovery walks upward only, **read the matching scoped guide below before editing any file in that directory** (even when working from repository root, Codex CLI, or Remote Agents):

| Working On... | Read Scoped Guide | Canonical Architecture Doc |
| :--- | :--- | :--- |
| Backend Python (`src/tfb/**/*.py`, `file_browser.py`) | [src/tfb/AGENTS.md](src/tfb/AGENTS.md) | [backend-and-api.md](docs/architecture/backend-and-api.md), [security-model.md](docs/architecture/security-model.md) |
| Frontend static assets (`src/tfb/static/**`) | [src/tfb/static/AGENTS.md](src/tfb/static/AGENTS.md) | [frontend-ui.md](docs/architecture/frontend-ui.md) |
| Tests & E2E (`tests/**/*.py`, `test_file_browser.py`) | [tests/AGENTS.md](tests/AGENTS.md) | [dev-test-workflow.md](docs/architecture/dev-test-workflow.md) |
| Build, checks, hooks, CI (`scripts/**`, `package*.json`, `.github/**`) | [scripts/AGENTS.md](scripts/AGENTS.md) | [build-and-budget.md](docs/architecture/build-and-budget.md) |
| Docs & registries (`docs/**`, `README.md`, `CHANGELOG.md`) | [docs/AGENTS.md](docs/AGENTS.md) | [docs/README.md](docs/README.md) |
| Agent rules, skills, hooks (`.agents/**`) | `.agents/rules/agent-framework.md` | [dev-test-workflow.md](docs/architecture/dev-test-workflow.md) |

## Git Commit Identity (Mandatory)

Never create commits using a container or system default identity such as `Antigravity <noreply@github.com>` or generic `noreply@github.com`. Do **not** hardcode any person's name or email in repository config or scripts; resolve dynamically from the active environment or signed-in GitHub account.

Before running `git commit` in a fresh environment or session:

1. If `gh` is available, run `gh auth status` first so GitHub integration syncs the signed-in identity.
2. Check effective Git identity and source:
   ```bash
   git config --show-origin user.name
   git config --show-origin user.email
   ```
3. If `user.email` is already a real developer address (not unset, not `noreply@github.com`, and `user.name` is not `Antigravity`), keep it as-is.
4. Otherwise, derive dynamically from GitHub and set repo-locally:
   ```bash
   git config user.name "$(gh api user --jq 'if (.name // "") != "" then .name else .login end')"
   git config user.email "$(gh api user --jq '"\(.id)+\(.login)@users.noreply.github.com"')"
   ```
   If `gh` is unauthenticated or cannot resolve the account, stop and ask the user before committing.
5. Verify the latest commit identity before pushing:
   ```bash
   git log -1 --format="%an <%ae> | %cn <%ce>"
   ```

## 3-Branch Governance, Confirmation & Release Workflow

- **Permanent 3-branch topology (`main`, `dev`, `test` — never delete `dev` or `test`):** See [docs/architecture/dev-test-workflow.md](docs/architecture/dev-test-workflow.md) for the complete 4-role disjoint path-ownership matrix and Two-Pass protocol.
  - **Dev Agent (`dev`):** Runtime code (`src/tfb/**` excl. `AGENTS.md`), rebuilt `file_browser.py`, and ordinary docs. Never weaken or edit `tests/` on `dev`.
  - **Independent Test/QA Agent (`test`, fresh conversation):** Test-Code Paths ONLY (`tests/**` excl. `AGENTS.md`, plus `test_file_browser.py`). Never edit `src/tfb/` or `file_browser.py` on `test`.
  - **Governance Mode (`dev`, isolated commit):** `scripts/**`, `package*.json`, `.gitignore`, `.agents/**`, `.github/**`, `**/AGENTS.md`, `budgets.json`, `waivers.json`, and uncatalogued paths — never mix with runtime `src/tfb/` edits in one commit.
- **Merge-Commit-only (`--no-ff`) PRs** for `test -> dev` and `dev -> main`. Always push `origin/dev` **before** pushing `test`.
- **Mandatory user confirmation:** Obtain explicit user approval before every `git commit`, `git push`, branch merge, PR creation/merge, or release tag.
- **Version release sync:** On every release, synchronize `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py` version docstring, rebuilt `file_browser.py`, all 4 `docs/screenshots/*.png` (regenerated via `scripts/generate_screenshots.py` against the rebuilt bundle), `CHANGELOG.md`, `README.md`, `docs/design.md`, and the active upgrade plan — zero `tests/` edits on `dev` once version-decoupled.
- **Canonical lifecycle naming (`v2.2.5+`):** Use `Prep-A/B` -> `Wave 1a/1b...` -> `Release-A/B/C` (retiring legacy `Phase` numbering) per [docs/architecture/dev-test-workflow.md](docs/architecture/dev-test-workflow.md).

## Verification & Testing Gate (Mandatory)

- Before finishing any code or framework task, verify:
  - `python3 -BP scripts/build.py --check --stats` exits `0` within [budgets.json](docs/architecture/budgets.json) ceilings.
  - `node --check` passes on frontend JS sources.
  - `python3 -BP -m unittest -v test_file_browser.py` passes 100% with **`0 skipped`** (Playwright real-browser E2E MUST run, zero console/page errors, zero unexpected native dialogs, zero non-loopback requests).
  - Run `python3 -BP scripts/verify.py --full` as the single mandatory verification gate.
- Every new feature/fix ships with 5-layer coverage (Unit/Boundary, HTTP/API & Security, Bundle Parity/CLI, Playwright E2E desktop + `360px` + Light/Dark + `--read-only`, Adversarial/Regression) authored in an Independent Test Conversation on `test`.
