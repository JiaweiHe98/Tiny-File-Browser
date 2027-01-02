# Tiny File Browser — Design Document

> **Baseline Version:** `v2.3.5` (single source of truth: `VERSION`)  
> **Status:** Stable Entry Point — Detailed living specifications live under `docs/architecture/`.

This document serves as the permanent top-level entry point to Tiny File Browser's architecture so external bookmarks remain stable while each subsystem evolves in its own living document.

---

## Living Architecture Specifications

Browse the full index in [docs/README.md](README.md) or jump directly to the relevant specification:

- **[Architecture Overview](architecture/overview.md)** — product identity, zero-runtime-dependency design principles, non-goals, repository layout, and runtime topology
- **[Backend Modules & HTTP/WS API](architecture/backend-and-api.md)** — 20-module `src/tfb/` inventory, flat bundled namespace rules, HTTP/1.1 caching, complete `/_tfb/*` contract (including read-only-safe `POST /_tfb/api/archive`), and WebSocket / `DirectoryWatcher` lifecycle
- **[Frontend UI & Responsive Architecture](architecture/frontend-ui.md)** — current SPA subsystems, two-state interaction model, Card/List modes, Preview/Image/EXIF/Hex/Diff suites, Light/Dark & `360px` invariants, and z-index / `.in-modal` top-layer contract
- **[Icon System & File-Type Mapping](architecture/icons.md)** — canonical UI chrome SVGs, file-type glyphs, Light/Dark color tokens, resolution precedence, and extension/special-name mappings
- **[Security Model & Trust Boundary](architecture/security-model.md)** — plain-HTTP over VPN trust boundary, `--bind`, two-tier symlink confinement, CSRF, `--token` precedence, `--read-only`, CSP sandboxing, atomic writes, and zero-outbound-network guarantees
- **[Build Pipeline & Budgets](architecture/build-and-budget.md)** — deterministic `scripts/build.py` + pinned `esbuild@0.28.2` pipeline, byte-unit conventions, ceilings in [budgets.json](architecture/budgets.json), and exception policy in [waivers.json](waivers.json)
- **[Dev/Test Workflow & Governance](architecture/dev-test-workflow.md)** — 4-role disjoint path ownership, permanent 3-branch Git topology (`main`, `dev`, `test`), Two-Pass independent QA protocol, and soft-vs-hard enforcement layers

---

## Active Plan & Historical Archive

- **File Semantics & Non-Goals:** [architecture/file-semantics.md](architecture/file-semantics.md) — hard guarantees, best-effort defaults, escape hatches, and explicit non-goals
- **Active Upgrade Plan:** [upgrade-v2.4.0.md](upgrade-v2.4.0.md) (`v2.4.0` Reliability, Inspector, Preferences & Dual Distribution)
- **Independent Audits:** [docs/audits/](README.md#6-independent-audits-docsaudits) — verbatim independent audit reports (`v2.2.2`, `v2.2.4`, `v2.2.5`)
- **Historical Archive:** [docs/archive/](README.md#7-historical-archive-docsarchive) — immutable past upgrade notes (`v1.0.0 -> v2.3.5`)
- **Release History:** `CHANGELOG.md`

---

## Versioning & Branching Policy

- Follows [Semantic Versioning](https://semver.org/). `VERSION` is the single source of truth; `scripts/build.py` enforces parity with `src/tfb/config.py:__version__` and the rebuilt `file_browser.py`.
- Annotated SemVer tags are created on `main` at release time (`v1.0.0`, `v2.2.2`, `v2.2.3`, `v2.2.4`, `v2.2.5`, `v2.3.0`, `v2.3.1`, `v2.3.2`, `v2.3.3`, `v2.3.4`; `v2.3.5` tagged on `main` after explicit Human confirmation).
- Uses a **permanent 3-branch workflow** (`main`, `dev`, `test` — never delete `dev` or `test`):
  - Development and isolated Governance changes happen on `dev` (synced from `main`).
  - Independent QA verification runs in a fresh conversation on `test` and merges into `dev` via Merge Commit (`--no-ff`) PR.
  - Verified releases merge from `dev` into `main` via Merge Commit PR with CI and Ruleset checks. See [architecture/dev-test-workflow.md](architecture/dev-test-workflow.md) for the complete protocol.
