---
trigger: glob
globs: ".agents/rules/**/*.md, .agents/skills/**/*, .agents/hooks.json, .agents/*.json"
description: "Schema, size budget, and hygiene rules for maintaining Antigravity rules, skills, and hooks."
---
# Agent Framework Maintenance Rules (`.agents/`)

> **Governance:** All files under `.agents/` (excluding gitignored `.agents/teamwork/` and `.agents/scratch/`) are **Governance-Protected**. Isolate framework edits from runtime `src/tfb/` commits.

## Rules (`.agents/rules/*.md`)
- Keep `.agents/rules/` **flat** (zero nested subdirectories; nested `.md` files are ignored without `.agents/rules.json`).
- Require YAML frontmatter with snake_case `trigger` in `{"always_on", "glob", "model_decision", "manual"}`.
- Quote `globs` whenever a pattern starts with `*` so YAML never treats `*` as an alias.
- Validate every `@[label](path)` target resolves relative to `.agents/rules/`.
- Keep expanded rule size (after `@[label](path)` inlining) strictly `<= 24,000` decimal bytes (`budgets.json`).
- Keep `agent-framework.md <= 6,000` decimal bytes.

## Skills (`.agents/skills/<name>/SKILL.md`)
- `name`: lowercase hyphenated `^[a-z0-9]+(-[a-z0-9]+)*$`, `<= 64` chars, matching the folder name verbatim.
- `description`: third-person, `<= 1,024` chars, stating what it does, when to use it, and negative triggers.
- Body: `< 500` lines and `<= 24,000` decimal bytes; offload verbose templates into `references/`.
- Invoke scripts under `scripts/` as black-box CLIs rather than duplicating script logic in prose.

## Hooks (`.agents/hooks.json`)
- Use Antigravity's native top-level named-hook object (never a Claude-style top-level `"hooks"` key).
- Use flat arrays for `SessionStart`/`PreInvocation`/`PostInvocation`/`Stop` and grouped `{matcher, hooks}` objects for `PreToolUse`/`PostToolUse`.
- Invoke `python3 -BP ../scripts/guard_hook.py --event <session-start|pre-tool-use>` (relative to `.agents/`).
- Match both active (`write_file`, `edit_file`, `delete_file`) and legacy (`write_to_file`, `replace_file_content`, `multi_replace_file_content`) file tools plus `run_command`, `send_command_input`, and `manage_task`.

## Strictly Banned Paths & Hygiene
- **Legacy workflow prefixes banned:** Never create `{.agents,_agents,.agent,_agent}/workflows*` or `workflows.json`.
- **Alternate/nested agent configs banned:** Never create `**/GEMINI.md`, `**/CLAUDE.md`, nested `**/.agents/**` below repo root, `**/.agent/**`, `**/_agents/**`, `**/_agent/**`, or `.agents/*.local.json` overrides (`hooks.local.json`, `rules.local.json`, `skills.local.json`).
- **Ephemeral hygiene:** Keep `.agents/teamwork/`, `.agents/scratch/`, and `.agents/*.local.*` in `.gitignore`. Never place `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, or nested config dirs inside `.agents/teamwork/` or `.agents/scratch/`.
