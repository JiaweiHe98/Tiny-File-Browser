---
name: maintain-docs
description: "Updates living architecture specs under docs/architecture/, module catalogs in AGENTS.md, docs/README.md, and docs/archive/ while preserving single-source-of-truth ownership, English-only prose, byte caps, and valid relative links. Use when structural or behavioral changes require documentation updates. Not for editing runtime code under src/tfb/, authoring tests under tests/, or executing version releases."
---

# Maintain Documentation

Procedure for keeping documentation accurate, concise, and drift-free. Follow [docs/AGENTS.md](../../../docs/AGENTS.md) and the Information Ownership Table in [docs/README.md](../../../docs/README.md).

## 1. Edit Only the Canonical Owner

Check [docs/README.md](../../../docs/README.md) before editing so facts live in exactly one place:

- Constitutional rules & routing -> root [AGENTS.md](../../../AGENTS.md)
- Directory invariants & module catalogs -> `<dir>/AGENTS.md` (`.agents/rules/*.md` inline them via `@[label](path)`)
- Current subsystem architecture -> `docs/architecture/{overview,backend-and-api,frontend-ui,security-model}.md`
- Numeric ceilings, context caps & test floors -> [budgets.json](../../../docs/architecture/budgets.json)
- Approved exceptions/waivers -> [waivers.json](../../../docs/waivers.json)
- Historical plans & notes -> `docs/archive/*.md` (immutable)

## 2. Respect Governance Commit Isolation

- **Ordinary docs** (`docs/architecture/*.md`, `docs/README.md`, `docs/design.md`, `docs/upgrade-vX.Y.Z.md`, `README.md`, `CHANGELOG.md`) are Dev paths.
- **Governance-Protected docs/configs** (`**/AGENTS.md`, `.agents/rules/*.md`, `docs/architecture/budgets.json`, `docs/waivers.json`) require Human authorization and a dedicated commit strictly isolated from runtime `src/tfb/` edits.

## 3. Archiving & Link Hygiene

- When starting a new release cycle, move the superseded `docs/upgrade-vX.Y.Z.md` verbatim to `docs/archive/` and immediately update links in `README.md` and [docs/README.md](../../../docs/README.md).
- Keep all repository prose strictly in English (zero CJK characters).
- Distinguish binary `KiB` (`1,024 B`, bundle metrics) from decimal bytes (`24,000 B`, Antigravity caps).
- Ensure every relative Markdown link resolves to an existing file (wrap planned future paths in inline code spans) and never reintroduce superseded filenames or outdated metrics into living docs.
- Stay within byte/line limits in [budgets.json](../../../docs/architecture/budgets.json).

## 4. Verify

Run the static guardrail check (once installed in Phase 4):

```bash
python3 -BP scripts/check_guardrails.py
```

Confirm exit `0` with zero broken links, zero stale references, zero catalog omissions, and zero byte-cap violations.
