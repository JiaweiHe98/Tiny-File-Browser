# Documentation Index

Master navigation guide for **Tiny File Browser** documentation. Documents are separated strictly into **living architecture specs**, **active upgrade plan**, **machine-readable governance registries**, **UI screenshots**, **independent audit reports**, and the **immutable historical archive**.

---

## 1. Living Architecture Documentation

| Document | Scope |
| :--- | :--- |
| [design.md](design.md) | Stable architecture entry point and release/branching summary |
| [architecture/overview.md](architecture/overview.md) | Product identity, design principles, non-goals, repo layout, and runtime topology |
| [architecture/file-semantics.md](architecture/file-semantics.md) | File operation behavioral contract: hard guarantees, best-effort/escape hatches, and explicit non-goals |
| [architecture/backend-and-api.md](architecture/backend-and-api.md) | 20-module backend inventory, flat namespace rules, HTTP/1.1, `/_tfb/*` contract, WS/watcher |
| [architecture/frontend-ui.md](architecture/frontend-ui.md) | Static asset inventory, SPA subsystems, responsive/theme invariants, z-index contract |
| [architecture/icons.md](architecture/icons.md) | Canonical UI chrome SVGs, file-type icons, color tokens, extension mapping & disambiguation rules |
| [architecture/security-model.md](architecture/security-model.md) | VPN trust boundary, confinement, CSRF, token auth, read-only mode, CSP, atomic writes |
| [architecture/build-and-budget.md](architecture/build-and-budget.md) | `scripts/build.py` pipeline, byte-unit convention, ceilings, and waiver policy |
| [architecture/budgets.json](architecture/budgets.json) | Canonical machine-readable artifact ceilings, context caps, and test-count floors |
| [waivers.json](waivers.json) | Canonical human-approved exception registry (`test-deletion`, `budget-ceiling`, etc.) |
| [architecture/dev-test-workflow.md](architecture/dev-test-workflow.md) | 4-role ownership, permanent `main`/`dev`/`test` workflow, Two-Pass QA, and defense layers |

---

## 2. Task-to-Documentation Routing Guide

| If you are working on... | Start with... |
| :--- | :--- |
| Adding or modifying a backend route or module | [architecture/backend-and-api.md](architecture/backend-and-api.md) + [architecture/security-model.md](architecture/security-model.md) |
| Checking file-operation guarantees, escape hatches, or non-goals | [architecture/file-semantics.md](architecture/file-semantics.md) |
| Modifying UI layout, modals, themes, or mobile responsiveness | [architecture/frontend-ui.md](architecture/frontend-ui.md) + [architecture/build-and-budget.md](architecture/build-and-budget.md) |
| Adding or auditing UI chrome SVGs or file-type icon mappings | [architecture/icons.md](architecture/icons.md) + [architecture/frontend-ui.md](architecture/frontend-ui.md) |
| Rebuilding `file_browser.py` or checking size/context caps | [architecture/build-and-budget.md](architecture/build-and-budget.md) + [architecture/budgets.json](architecture/budgets.json) |
| Running feature dev, independent QA, PRs, or releases | [architecture/dev-test-workflow.md](architecture/dev-test-workflow.md) |
| Requesting a test/budget/security exception | [waivers.json](waivers.json) + [architecture/build-and-budget.md](architecture/build-and-budget.md) |
| Checking `v2.4.0` active upgrade plan | [upgrade-v2.4.0.md](upgrade-v2.4.0.md) |
| Reviewing independent audit findings & evidence | [Independent Audits](#6-independent-audits-docsaudits) |
| Researching why a past version made a specific choice | [Historical Archive](#7-historical-archive-docsarchive) |

---

## 3. Single-Source-of-Truth Information Ownership

| Information Category | Canonical Owner | Rule for Other Files |
| :--- | :--- | :--- |
| Repo constitutional invariants & task routing | Root `AGENTS.md` | Link here; never duplicate the full constitution |
| Directory invariants & module catalogs | `<dir>/AGENTS.md` | `.agents/rules/*.md` inline via `@[label](path)` with zero duplication |
| System architecture, routes & security model | `docs/architecture/{overview,backend-and-api,frontend-ui,security-model}.md` | [design.md](design.md) links here; rules summarize constraints only |
| Numeric ceilings, context caps & test floors | [architecture/budgets.json](architecture/budgets.json) | Companion docs, guardrails, and tests cite/read `budgets.json` |
| Approved exceptions & ceiling waivers | [waivers.json](waivers.json) | Cite `WAIVER-vX.Y.Z-NN` IDs only; no ad-hoc inline waivers |
| 4-role ownership, 3-branch Git & Two-Pass QA | [architecture/dev-test-workflow.md](architecture/dev-test-workflow.md) | Skills reference workflow/templates without duplicating prose |
| Multi-step procedural runbooks | `.agents/skills/<name>/SKILL.md` | Keep concise (`< 500` lines); invoke scripts as black-box CLIs |
| Independent audit reports & handoffs | `docs/audits/*.md` | Immutable verbatim audit records; reference by filename/ID in upgrade plans |
| Historical release notes & past plans | `docs/archive/*.md`, `CHANGELOG.md` | Immutable historical records; excluded from live stale-term checks |

---

## 4. UI Screenshots (`docs/screenshots/`)

All 8 screenshots are `1280×800` PNGs referenced by `README.md` and regenerated deterministically against the rebuilt bundle on every version bump:

| Screenshot | Captures |
| :--- | :--- |
| [screenshots/main-view.png](screenshots/main-view.png) | Clean hero List view with unified address bar, `#view-toggle`, live sync, and disk footer |
| [screenshots/card-view.png](screenshots/card-view.png) | Google Drive-style Card view with EXIF IFD1 thumbnails, transparent PNG grid, and text snippets |
| [screenshots/bulk-and-actions.png](screenshots/bulk-and-actions.png) | Multi-select bulk action bar with `Diff` and settled opaque right-click context menu |
| [screenshots/diff-modal.png](screenshots/diff-modal.png) | Online Split File Diff with word-level highlights, diffstat bar, expandable context, and minimap |
| [screenshots/preview-exif.png](screenshots/preview-exif.png) | Dark-mode Image Viewer Pro with gallery counter and full 5-group EXIF metadata drawer |
| [screenshots/hex-view.png](screenshots/hex-view.png) | Dark-mode revision-pinned 16 KiB Range-paginated Hex viewer with synced byte selection |
| [screenshots/dark-mode.png](screenshots/dark-mode.png) | Dark theme and table scroll-overflow fade cues (`Showing X–Y of N items`) |
| [screenshots/shortcuts-modal.png](screenshots/shortcuts-modal.png) | Keyboard shortcuts modal (`?`) |

---

## 5. Active Upgrade Plan

- [upgrade-v2.4.0.md](upgrade-v2.4.0.md) — `v2.4.0` Reliability, Inspector, Preferences & Dual Distribution (`#55`, `#56`, `#58`, `#43`, `#44`, `#45`, `#57`, `#52`, `#54`) *(active)*

---

## 6. Independent Audits (`docs/audits/`)

Immutable independent audit and handoff reports preserved verbatim for baseline traceability:

- [audits/audit-v2.2.5.md](audits/audit-v2.2.5.md) — `v2.2.5` (`ea1e8d4`) independent data integrity audit & recheck (`10` scenarios `D01`–`D10`: `4 P0`, `4 P1`, `2 P2`; `4` reopened prior IDs; `5` explicit boundary decisions)
- [audits/audit-v2.2.4.md](audits/audit-v2.2.4.md) — `v2.2.4` (`84e4a0c`) independent data integrity audit & handoff (`26` A/C findings: `11 P0`, `11 P1`, `4 P2`; `6` risk boundaries)
- [audits/audit-v2.2.2.md](audits/audit-v2.2.2.md) — `v2.2.2` (`2511f5c`) data integrity requirements audit (`47` findings: `13 P0`, `26 P1`, `8 P2`; `6` risk investigations; baseline for `v2.2.4`)

---

## 7. Historical Archive (`docs/archive/`)

These documents are preserved verbatim as **immutable historical records**. Do not treat their paths, metrics, or checklists as current architecture specifications.

- [archive/upgrade-v2.3.5.md](archive/upgrade-v2.3.5.md) — `v2.3.4 -> v2.3.5` Select All checkbox alignment fix (#48), Card sort-control & inline dropdown polish
- [archive/upgrade-v2.3.4.md](archive/upgrade-v2.3.4.md) — `v2.3.3 -> v2.3.4` UI bug fixes (#39, #40, #48) and unified file-type icons (#49)
- [archive/upgrade-v2.3.3.md](archive/upgrade-v2.3.3.md) — `v2.3.2 -> v2.3.3` UI bug fixes (#23–#26) and friendly integrity UX polish
- [archive/upgrade-v2.3.2.md](archive/upgrade-v2.3.2.md) — `v2.3.1 -> v2.3.2` cross-storage xattr/hard-link escape hatches and non-atomic mount fallback
- [archive/upgrade-v2.3.1.md](archive/upgrade-v2.3.1.md) — `v2.3.0 -> v2.3.1` active-file ergonomics, best-effort defaults, inode-stable selection, and file-semantics contract
- [archive/upgrade-v2.3.0.md](archive/upgrade-v2.3.0.md) — `v2.2.5 -> v2.3.0` File Integrity Engine v2 single-wave holistic refactor (`10` audit scenarios `D01`–`D10` + `5` Section-4 boundaries)
- [archive/upgrade-v2.2.5.md](archive/upgrade-v2.2.5.md) — `v2.2.4 -> v2.2.5` cross-storage data integrity, snapshot consistency, and reliability release (`26` A/C findings + `6` remaining risks across `5` workstreams)
- [archive/upgrade-v2.2.4.md](archive/upgrade-v2.2.4.md) — `v2.2.3 -> v2.2.4` data integrity, concurrency safety, and lossless operations release (`47` findings + `6` risk investigations across `7` workstreams)
- [archive/upgrade-v2.2.3.md](archive/upgrade-v2.2.3.md) — `v2.2.2 -> v2.2.3` functional code modularization (backend `http_*.py`, shared static manifest, JS/CSS split, zero forward refs, and Playwright E2E split)
- [archive/upgrade-v2.2.2.md](archive/upgrade-v2.2.2.md) — `v2.2.1 -> v2.2.2` Agent-First engineering framework, 4-role governance, guardrails, CI, and independent Dev/Test workflow
- [archive/upgrade-v2.2.1.md](archive/upgrade-v2.2.1.md) — `v2.2.0 -> v2.2.1` upgrade plan & design note
- [archive/upgrade-v2.2.0.md](archive/upgrade-v2.2.0.md) — `v2.1.3 -> v2.2.0` upgrade plan & design note
- [archive/upgrade-v2.1.3.md](archive/upgrade-v2.1.3.md) — `v2.1.2 -> v2.1.3` upgrade plan & design note
- [archive/upgrade-v2.1.0.md](archive/upgrade-v2.1.0.md) — `v2.0.0 -> v2.1.0` frontend compilation & shell caching note
- [archive/improvement-plan.md](archive/improvement-plan.md) — `v1.0.0 -> v2.0.0` initial audit & improvement roadmap
