# Documentation Guidelines (`docs/`, `README.md`, `CHANGELOG.md`)

> **Scope:** Applies to `docs/**`, `README.md`, and `CHANGELOG.md`.  
> **Canonical Docs:** [Root AGENTS.md](../AGENTS.md) · [Docs Index](README.md) · [Budgets SSOT](architecture/budgets.json) · [Waivers](waivers.json)  
> **Governance:** **`docs/AGENTS.md`, `docs/architecture/budgets.json`, and `docs/waivers.json` are Governance-Protected.**

---

## Directory Boundaries

- **`docs/README.md`:** Master index, task-routing table, Information Ownership Table, and `docs/screenshots/` catalog.
- **`docs/design.md`:** Stable permanent entry point linking to `docs/architecture/*`. Keep concise; never accumulate a version diary here.
- **`docs/architecture/*.md`:** Living subsystem specs describing **current** behavior only (`overview.md`, `backend-and-api.md`, `frontend-ui.md`, `security-model.md`, `build-and-budget.md`, `dev-test-workflow.md`).
- **`docs/architecture/budgets.json`:** Single machine-readable source of truth for artifact ceilings, Antigravity context caps, and test-count floors.
- **`docs/waivers.json`:** Canonical Human-approved exception registry (`test-deletion`, `test-rename`, `security-assertion-change`, `budget-ceiling`).
- **`docs/upgrade-vX.Y.Z.md`:** Active upgrade plan for the in-progress release only. Move verbatim to `docs/archive/` when the next version starts. From `v2.2.5` onward, active upgrade plans MUST use the canonical `Prep-A/B` -> `Wave Na/Nb` -> `Release-A/B/C` lifecycle naming (no `Phase` numbering) and include a standardized single-line progress bar header (`Current Step` + `Progress` using `✓`, `▶`, `○`, `–`) as defined in [dev-test-workflow.md](architecture/dev-test-workflow.md).
- **`docs/audits/*.md`:** Immutable independent audit and handoff reports preserved verbatim for baseline traceability (named `audit-vX.Y.Z.md`). Never rewrite historical audit records.
- **`docs/archive/*.md`:** Immutable historical records. Never rewrite history; excluded from living-doc stale-term scans.
- **`docs/screenshots/*.png`:** All 4 `1280×800` screenshots referenced by `README.md` and indexed in `docs/README.md`; regenerate on every version bump.

---

## Documentation Invariants

- **English-only repository artifacts:** Every doc, comment, changelog entry, and PR description MUST be in English (zero CJK characters).
- **Single Source of Truth:** Never duplicate competing ceiling numbers across docs or invent ad-hoc inline waivers. Link/reference `budgets.json` and `waivers.json`; record any budget ceiling increase or test waiver strictly in `waivers.json` with Human approval.
- **Zero broken links & zero stale references:** Every relative Markdown link in living docs must resolve to an existing file (wrap planned-not-yet-created paths in inline code spans). Never reintroduce superseded filenames or outdated metrics into living docs.
- **Keep module catalogs current:** Whenever backend, frontend, script, or test modules are added, renamed, or removed, update the corresponding `<dir>/AGENTS.md` (via isolated Governance commit) and living doc under `docs/architecture/`.
- **Byte discipline:** Keep `docs/AGENTS.md <= 6,000 B` and root `AGENTS.md <= 10,000 B`.
