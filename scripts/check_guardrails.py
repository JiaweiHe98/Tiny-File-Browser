#!/usr/bin/env python3
"""Static Agent-First framework, docs, budget, namespace, and source guardrail auditor.

Zero runtime dependencies (100% Python standard library).
Always invoke with safe path mode:
    python3 -BP scripts/check_guardrails.py [--base <ref>] [--allow-unregistered-tests] [--repo-root <path>]
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys


REPO_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES = [
    "AGENTS.md",
    ".gitignore",
    "package.json",
    "docs/README.md",
    "docs/design.md",
    "docs/waivers.json",
    "docs/AGENTS.md",
    "docs/architecture/overview.md",
    "docs/architecture/backend-and-api.md",
    "docs/architecture/frontend-ui.md",
    "docs/architecture/security-model.md",
    "docs/architecture/build-and-budget.md",
    "docs/architecture/dev-test-workflow.md",
    "docs/architecture/budgets.json",
    "src/tfb/AGENTS.md",
    "src/tfb/static/AGENTS.md",
    "tests/AGENTS.md",
    "scripts/AGENTS.md",
    ".agents/hooks.json",
    ".agents/rules/backend-python.md",
    ".agents/rules/frontend-static.md",
    ".agents/rules/tests-governance.md",
    ".agents/rules/scripts-tooling.md",
    ".agents/rules/docs-standards.md",
    ".agents/rules/agent-framework.md",
    ".agents/skills/verify-project/SKILL.md",
    ".agents/skills/dev-feature/SKILL.md",
    ".agents/skills/independent-testing/SKILL.md",
    ".agents/skills/release-version/SKILL.md",
    ".agents/skills/regenerate-screenshots/SKILL.md",
    ".agents/skills/maintain-docs/SKILL.md",
    ".github/workflows/ci.yml",
    ".github/CODEOWNERS",
    ".github/pull_request_template.md",
    "scripts/build.py",
    "scripts/verify.py",
    "scripts/check_guardrails.py",
    "scripts/check_test_integrity.py",
    "scripts/generate_screenshots.py",
    "scripts/guard_hook.py",
    "src/tfb/static/manifest.json",
]

NON_BUNDLED_TFB_FILES = {"__init__.py", "__main__.py", "assets.py"}
ALLOWED_SCRIPT_THIRD_PARTY = {"generate_screenshots.py": {"playwright"}}
ALLOWED_SVG_NAMESPACES = {
    "http://www.w3.org/2000/svg",
    "http://www.w3.org/1999/xlink",
    "http://www.w3.org/1999/xhtml",
}
BANNED_STALE_TERMS = [
    "app.css",
    "app.js",
    "04-menus-actions.js",
    "08-boot.js",
    "~36 KB",
    "50.4 KB",
    "247.6 KB",
    "91.8 KB",
]
BANNED_INSTALL_LIFECYCLE_SCRIPTS = {
    "preinstall",
    "install",
    "postinstall",
    "prepare",
    "preprepare",
    "postprepare",
}
REQUIRED_HOOK_TOOLS = {
    "write_file",
    "edit_file",
    "delete_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
    "run_command",
    "send_command_input",
    "manage_task",
}
VALID_TRIGGERS = {"always_on", "glob", "model_decision", "manual"}
VALID_WAIVER_CATEGORIES = {
    "test-deletion",
    "test-rename",
    "security-assertion-change",
    "budget-ceiling",
}
SHADOW_STEMS = set(sys.stdlib_module_names) | {"sitecustomize", "usercustomize"}
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
URL_RE = re.compile(r"https?://[^\s'\"`)<>\\]+")
NATIVE_DIALOG_RE = re.compile(r"(?:\bwindow\.(?:alert|confirm|prompt)\s*\(|(?<![.\w$])(?:alert|confirm|prompt)\s*\()")
SELECT_TAG_RE = re.compile(r"<select(?:\s|>|/)", re.IGNORECASE)
INCLUDE_RE = re.compile(r"@\[[^\]]+\]\(([^)]+)\)")
MD_LINK_RE = re.compile(r"(?<![@!])\[[^\]]*\]\(([^)]+)\)|!\[[^\]]*\]\(([^)]+)\)")
ALT_AGENT_DIRS = {".agent", "_agents", "_agent"}
BANNED_ALT_CONFIG_NAMES = {"GEMINI.md", "CLAUDE.md"}


def _git_run(repo_root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )


def _strip_markdown_code(md: str) -> str:
    """Remove fenced code blocks and multi-backtick/single-backtick inline code spans."""
    md = re.sub(r"```.*?```", "", md, flags=re.DOTALL)
    md = re.sub(r"~~~.*?~~~", "", md, flags=re.DOTALL)
    # Remove multi-backtick inline spans before single-backtick spans.
    for n in (4, 3, 2):
        ticks = "`" * n
        md = re.sub(rf"{ticks}.*?{ticks}", "", md, flags=re.DOTALL)
    md = re.sub(r"`[^`\n]+`", "", md)
    return md


def _parse_frontmatter(text: str) -> tuple[dict[str, str] | None, str]:
    """Parse minimal YAML frontmatter (key: value lines) using stdlib only."""
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text, flags=re.DOTALL)
    if not m:
        return None, text
    raw_fm, body = m.group(1), m.group(2)
    data: dict[str, str] = {}
    lines = raw_fm.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if ":" not in line:
            return None, text
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val = raw_val.strip()
        if val in (">-", "|", ">", "|-"):
            collected: list[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith("  ") or not lines[i].strip()):
                collected.append(lines[i].strip())
                i += 1
            data[key] = " ".join(part for part in collected if part)
            continue
        data[key] = val
        i += 1
    return data, body


def _unquote_yaml_str(val: str) -> tuple[str, bool]:
    """Return (unquoted_value, was_quoted)."""
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        return val[1:-1], True
    return val, False


def _strip_js_comments(source: str) -> str:
    """Lexically strip JS // and /* */ comments while preserving strings, templates, and regex literals."""
    out: list[str] = []
    i = 0
    n = len(source)
    prev_non_ws = ""
    prev_word = ""
    regex_prev_words = {"return", "throw", "case", "in", "of", "typeof", "void", "delete", "new", "yield", "await"}
    regex_prev_chars = {"", "(", "[", "{", ",", ";", ":", "=", "!", "&", "|", "?", "+", "-", "*", "%", "~", "^", "<", ">"}

    def _can_start_regex() -> bool:
        if prev_word in regex_prev_words:
            return True
        return prev_non_ws in regex_prev_chars

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    out.append(source[i])
                elif c == quote:
                    i += 1
                    break
                i += 1
            prev_non_ws = quote
            prev_word = ""
            continue

        if ch == "`":
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    out.append(source[i])
                elif c == "`":
                    i += 1
                    break
                i += 1
            prev_non_ws = "`"
            prev_word = ""
            continue

        if ch == "/" and nxt == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue

        if ch == "/" and nxt == "*":
            i += 2
            while i < n and not (source[i] == "*" and i + 1 < n and source[i + 1] == "/"):
                if source[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue

        if ch == "/" and _can_start_regex():
            out.append(ch)
            i += 1
            in_class = False
            while i < n:
                c = source[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    out.append(source[i])
                elif c == "[" and not in_class:
                    in_class = True
                elif c == "]" and in_class:
                    in_class = False
                elif c == "/" and not in_class:
                    i += 1
                    while i < n and source[i].isalpha():
                        out.append(source[i])
                        i += 1
                    break
                elif c == "\n":
                    i += 1
                    break
                i += 1
            prev_non_ws = "/"
            prev_word = ""
            continue

        out.append(ch)
        if not ch.isspace():
            if ch.isalnum() or ch in ("_", "$"):
                if prev_word or not (prev_non_ws.isalnum() or prev_non_ws in ("_", "$")):
                    prev_word = (prev_word + ch) if (i > 0 and (source[i - 1].isalnum() or source[i - 1] in ("_", "$"))) else ch
            else:
                prev_word = ""
            prev_non_ws = ch
        i += 1
    return "".join(out)


def _eval_int_expr(node: ast.AST) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
        left = _eval_int_expr(node.left)
        right = _eval_int_expr(node.right)
        if left is not None and right is not None:
            return left * right
    return None


def _validate_waivers_data(data: object, errors: list[str], label: str) -> list[dict[str, object]]:
    if not isinstance(data, dict):
        errors.append(f"{label}: root must be a JSON object")
        return []
    if data.get("schema_version") != 1:
        errors.append(f"{label}: schema_version must be 1")
    waivers = data.get("waivers")
    if not isinstance(waivers, list):
        errors.append(f"{label}: waivers must be a list")
        return []
    required_keys = ("id", "category", "targets", "rationale", "replacement_coverage", "approved_in_pr")
    seen_ids: set[str] = set()
    valid: list[dict[str, object]] = []
    for idx, entry in enumerate(waivers):
        if not isinstance(entry, dict):
            errors.append(f"{label}: waivers[{idx}] must be an object")
            continue
        missing = [k for k in required_keys if k not in entry]
        if missing:
            errors.append(f"{label}: waivers[{idx}] missing keys: {missing}")
            continue
        wid = entry["id"]
        if not isinstance(wid, str) or not wid.strip():
            errors.append(f"{label}: waivers[{idx}].id must be a non-empty string")
        elif wid in seen_ids:
            errors.append(f"{label}: duplicate waiver id {wid!r}")
        else:
            seen_ids.add(wid)
        if entry["category"] not in VALID_WAIVER_CATEGORIES:
            errors.append(f"{label}: waivers[{idx}].category invalid: {entry['category']!r}")
        targets = entry["targets"]
        if not isinstance(targets, list) or not targets or not all(isinstance(t, str) and t.strip() for t in targets):
            errors.append(f"{label}: waivers[{idx}].targets must be a non-empty list of strings")
        for key in ("rationale", "replacement_coverage"):
            if not isinstance(entry[key], str) or not entry[key].strip():
                errors.append(f"{label}: waivers[{idx}].{key} must be a non-empty string")
        if not (isinstance(entry["approved_in_pr"], (str, int)) and str(entry["approved_in_pr"]).strip()):
            errors.append(f"{label}: waivers[{idx}].approved_in_pr must be non-empty")
        for bound_key in ("max_values", "min_values"):
            if bound_key not in entry:
                continue
            if entry["category"] != "budget-ceiling":
                errors.append(f"{label}: waivers[{idx}].{bound_key} is only allowed for budget-ceiling waivers")
                continue
            bounds = entry[bound_key]
            if not isinstance(bounds, dict) or not bounds:
                errors.append(f"{label}: waivers[{idx}].{bound_key} must be a non-empty object")
                continue
            for bk, bv in bounds.items():
                if not isinstance(bk, str) or not bk.strip():
                    errors.append(f"{label}: waivers[{idx}].{bound_key} keys must be non-empty strings")
                if not isinstance(bv, int) or isinstance(bv, bool) or bv <= 0:
                    errors.append(f"{label}: waivers[{idx}].{bound_key}[{bk!r}] must be a positive int")
        valid.append(entry)
    return valid


def _load_build_module_order(repo_root: Path) -> list[str]:
    build_path = repo_root / "scripts" / "build.py"
    if not build_path.is_file():
        return []
    tree = ast.parse(build_path.read_text("utf-8"), filename=str(build_path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "MODULE_ORDER":
                    if isinstance(node.value, (ast.List, ast.Tuple)):
                        return [
                            elt.value
                            for elt in node.value.elts
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                        ]
    return []


def _check_completeness_and_bans(repo_root: Path, errors: list[str]) -> None:
    for rel in REQUIRED_FILES:
        if not (repo_root / rel).is_file():
            errors.append(f"missing required framework file: {rel}")

    skip_dirs = {".git", "node_modules", "__pycache__"}
    for root_dir, dirnames, filenames in os_walk_repo(repo_root, skip_dirs):
        rel_dir = root_dir.relative_to(repo_root)
        rel_dir_posix = rel_dir.as_posix()
        in_ephemeral = rel_dir_posix == ".agents/teamwork" or rel_dir_posix.startswith(".agents/teamwork/") or rel_dir_posix == ".agents/scratch" or rel_dir_posix.startswith(".agents/scratch/")

        for d in list(dirnames):
            child_rel = (rel_dir / d).as_posix()
            if d in ALT_AGENT_DIRS:
                errors.append(f"banned alternate agent directory: {child_rel}")
            elif d == ".agents" and rel_dir != Path("."):
                errors.append(f"banned nested .agents directory: {child_rel}")
            if d.startswith("workflows") and (rel_dir.name in ({".agents"} | ALT_AGENT_DIRS)):
                errors.append(f"banned legacy workflows directory: {child_rel}")

        for fn in filenames:
            child_rel = (rel_dir / fn).as_posix()
            if fn in BANNED_ALT_CONFIG_NAMES:
                errors.append(f"banned alternate agent config file: {child_rel}")
            if fn == "AGENTS.md" and in_ephemeral:
                errors.append(f"banned AGENTS.md inside ephemeral directory: {child_rel}")
            if rel_dir == Path(".agents") and re.match(r"^[^/]+\.local\.json$", fn):
                errors.append(f"banned local .agents config override: {child_rel}")
            if rel_dir.name in ({".agents"} | ALT_AGENT_DIRS) and (fn == "workflows.json" or fn.startswith("workflows")):
                errors.append(f"banned legacy workflow file: {child_rel}")

    # .gitignore hygiene
    gi_path = repo_root / ".gitignore"
    if gi_path.is_file():
        gi_text = gi_path.read_text("utf-8")
        for pat in (".agents/teamwork/", ".agents/scratch/", ".agents/*.local.*"):
            if pat not in gi_text:
                errors.append(f".gitignore missing required hygiene entry: {pat}")

    if (repo_root / ".git").exists():
        res = _git_run(repo_root, ["ls-files", ".agents/teamwork"])
        if res.returncode == 0 and res.stdout.strip():
            errors.append(f"tracked files found under .agents/teamwork/: {res.stdout.strip()}")


def os_walk_repo(repo_root: Path, skip_dirs: set[str]):
    import os

    for cur, dirs, files in os.walk(repo_root):
        dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
        files.sort()
        yield Path(cur), dirs, files


def _check_rules_and_agents(repo_root: Path, budgets: dict[str, object], errors: list[str]) -> None:
    ctx = budgets.get("agent_context", {})
    if not isinstance(ctx, dict):
        ctx = {}
    max_rule_bytes = int(ctx.get("max_rule_bytes", 24000))
    max_root_bytes = int(ctx.get("max_root_agents_bytes", 10000))
    max_root_lines = int(ctx.get("max_root_agents_lines", 160))
    max_scoped_bytes = int(ctx.get("max_scoped_agents_bytes", 6000))

    root_agents = repo_root / "AGENTS.md"
    if root_agents.is_file():
        raw = root_agents.read_bytes()
        text = raw.decode("utf-8")
        if len(raw) > max_root_bytes:
            errors.append(f"AGENTS.md exceeds {max_root_bytes} B ({len(raw)} B)")
        lines = len(text.splitlines())
        if lines > max_root_lines:
            errors.append(f"AGENTS.md exceeds {max_root_lines} lines ({lines})")
        for clause in ("Repository Language Policy", "Zero-Runtime-Dependency", "Git Commit Identity", "3-Branch", "Confirmation", "Verification"):
            if clause not in text:
                errors.append(f"AGENTS.md missing required constitutional section/clause: {clause}")

    for rel in ("src/tfb/AGENTS.md", "src/tfb/static/AGENTS.md", "tests/AGENTS.md", "scripts/AGENTS.md", "docs/AGENTS.md"):
        p = repo_root / rel
        if p.is_file():
            size = len(p.read_bytes())
            if size > max_scoped_bytes:
                errors.append(f"{rel} exceeds {max_scoped_bytes} B ({size} B)")

    rules_dir = repo_root / ".agents" / "rules"
    if not rules_dir.is_dir():
        return
    declared_nested = (repo_root / ".agents" / "rules.json").is_file()
    for entry in sorted(rules_dir.iterdir()):
        if entry.is_dir() and not declared_nested:
            errors.append(f"nested directory forbidden under .agents/rules/ without rules.json: {entry.relative_to(repo_root).as_posix()}")

    for rule_file in sorted(rules_dir.glob("*.md")):
        rel = rule_file.relative_to(repo_root).as_posix()
        txt = rule_file.read_text("utf-8")
        fm, body = _parse_frontmatter(txt)
        if fm is None:
            errors.append(f"{rel}: missing or invalid YAML frontmatter")
            continue
        trigger = _unquote_yaml_str(fm.get("trigger", ""))[0]
        if trigger not in VALID_TRIGGERS:
            errors.append(f"{rel}: invalid trigger {trigger!r}")
        if trigger == "glob":
            raw_globs = fm.get("globs", "")
            globs_val, was_quoted = _unquote_yaml_str(raw_globs)
            if not globs_val.strip():
                errors.append(f"{rel}: glob rule missing non-empty globs")
            if raw_globs.startswith("*") and not was_quoted:
                errors.append(f"{rel}: globs starting with '*' must be quoted in YAML")
        if trigger == "model_decision":
            desc_val, _ = _unquote_yaml_str(fm.get("description", ""))
            if not desc_val.strip():
                errors.append(f"{rel}: model_decision rule missing description")

        expanded = body
        for inc_target in INCLUDE_RE.findall(_strip_markdown_code(body)):
            target_path = (rule_file.parent / inc_target).resolve()
            if not target_path.is_file():
                errors.append(f"{rel}: broken @[label](path) include: {inc_target}")
            else:
                expanded += target_path.read_text("utf-8")
        exp_bytes = len(expanded.encode("utf-8"))
        if exp_bytes > max_rule_bytes:
            errors.append(f"{rel}: expanded size {exp_bytes} B exceeds {max_rule_bytes} B")
        if rule_file.name == "agent-framework.md" and len(rule_file.read_bytes()) > max_scoped_bytes:
            errors.append(f"{rel}: exceeds {max_scoped_bytes} B ({len(rule_file.read_bytes())} B)")


def _check_skills(repo_root: Path, budgets: dict[str, object], errors: list[str]) -> None:
    ctx = budgets.get("agent_context", {})
    if not isinstance(ctx, dict):
        ctx = {}
    max_lines = int(ctx.get("max_skill_lines", 500))
    max_bytes = int(ctx.get("max_skill_bytes", 24000))

    skills_dir = repo_root / ".agents" / "skills"
    if not skills_dir.is_dir():
        return
    for d in sorted(skills_dir.iterdir()):
        if not d.is_dir():
            continue
        skill_md = d / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f".agents/skills/{d.name}: missing SKILL.md")
            continue
        rel = skill_md.relative_to(repo_root).as_posix()
        txt = skill_md.read_text("utf-8")
        fm, body = _parse_frontmatter(txt)
        if fm is None:
            errors.append(f"{rel}: missing or invalid YAML frontmatter")
            continue
        name, _ = _unquote_yaml_str(fm.get("name", ""))
        desc, _ = _unquote_yaml_str(fm.get("description", ""))
        if name != d.name:
            errors.append(f"{rel}: name {name!r} does not match directory {d.name!r}")
        if not SKILL_NAME_RE.match(name) or len(name) > 64:
            errors.append(f"{rel}: invalid skill name {name!r}")
        if not desc.strip() or len(desc) > 1024:
            errors.append(f"{rel}: description must be 1..1024 chars (got {len(desc)})")
        elif desc.lower().startswith("use this skill"):
            errors.append(f"{rel}: description must be written in third person")
        body_lines = len(body.splitlines())
        body_bytes = len(body.encode("utf-8"))
        if body_lines >= max_lines:
            errors.append(f"{rel}: body has {body_lines} lines (must be < {max_lines})")
        if body_bytes > max_bytes:
            errors.append(f"{rel}: body has {body_bytes} B (must be <= {max_bytes})")


def _check_hooks(repo_root: Path, errors: list[str]) -> None:
    hooks_path = repo_root / ".agents" / "hooks.json"
    if not hooks_path.is_file():
        return
    try:
        data = json.loads(hooks_path.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f".agents/hooks.json: invalid JSON: {exc}")
        return
    if not isinstance(data, dict) or not data:
        errors.append(".agents/hooks.json: must be a non-empty top-level named-hook object")
        return
    if "hooks" in data:
        errors.append(".agents/hooks.json: Claude-style top-level 'hooks' key is invalid in Antigravity")
        return

    flat_events = {"SessionStart", "PreInvocation", "PostInvocation", "Stop"}
    grouped_events = {"PreToolUse", "PostToolUse"}
    matched_tools: set[str] = set()
    saw_session_start = False
    saw_pre_tool_use = False
    agents_dir = repo_root / ".agents"

    def _validate_cmd(cmd: str, expected_event: str | None, ctx_label: str) -> None:
        try:
            tokens = shlex.split(cmd)
        except ValueError as exc:
            errors.append(f"{ctx_label}: invalid command syntax: {exc}")
            return
        if len(tokens) < 3 or Path(tokens[0]).name not in ("python3", "python") or tokens[1] != "-BP":
            errors.append(f"{ctx_label}: command must start with 'python3 -BP': {cmd!r}")
            return
        script_token = None
        for tok in tokens[2:]:
            if not tok.startswith("-"):
                script_token = tok
                break
        if not script_token:
            errors.append(f"{ctx_label}: missing script path in command: {cmd!r}")
            return
        script_path = (agents_dir / script_token).resolve()
        if not script_path.is_file():
            errors.append(f"{ctx_label}: hook script not found relative to .agents/: {script_token}")
        if expected_event is not None:
            if "--event" not in tokens:
                errors.append(f"{ctx_label}: missing explicit '--event {expected_event}'")
            else:
                idx = tokens.index("--event")
                ev_val = tokens[idx + 1] if idx + 1 < len(tokens) else ""
                if ev_val != expected_event:
                    errors.append(f"{ctx_label}: expected --event {expected_event}, got {ev_val!r}")

    for hook_name, spec in data.items():
        if not isinstance(spec, dict):
            errors.append(f".agents/hooks.json[{hook_name}]: must be an object")
            continue
        if spec.get("enabled") is False:
            errors.append(f".agents/hooks.json[{hook_name}]: hook must not be disabled")
        for ev in flat_events:
            if ev not in spec:
                continue
            handlers = spec[ev]
            if not isinstance(handlers, list):
                errors.append(f".agents/hooks.json[{hook_name}].{ev}: must be a flat list")
                continue
            for idx, h in enumerate(handlers):
                if not isinstance(h, dict) or not isinstance(h.get("command"), str):
                    errors.append(f".agents/hooks.json[{hook_name}].{ev}[{idx}]: invalid handler object")
                    continue
                if ev == "SessionStart":
                    saw_session_start = True
                    _validate_cmd(h["command"], "session-start", f".agents/hooks.json[{hook_name}].{ev}[{idx}]")
                else:
                    _validate_cmd(h["command"], None, f".agents/hooks.json[{hook_name}].{ev}[{idx}]")
        for ev in grouped_events:
            if ev not in spec:
                continue
            groups = spec[ev]
            if not isinstance(groups, list):
                errors.append(f".agents/hooks.json[{hook_name}].{ev}: must be a list of matcher groups")
                continue
            for gidx, group in enumerate(groups):
                if not isinstance(group, dict) or not isinstance(group.get("matcher"), str) or not isinstance(group.get("hooks"), list):
                    errors.append(f".agents/hooks.json[{hook_name}].{ev}[{gidx}]: must have matcher + hooks")
                    continue
                if ev == "PreToolUse":
                    saw_pre_tool_use = True
                    for part in group["matcher"].split("|"):
                        matched_tools.add(part.strip())
                for hidx, h in enumerate(group["hooks"]):
                    if not isinstance(h, dict) or not isinstance(h.get("command"), str):
                        errors.append(f".agents/hooks.json[{hook_name}].{ev}[{gidx}].hooks[{hidx}]: invalid handler")
                        continue
                    _validate_cmd(
                        h["command"],
                        "pre-tool-use" if ev == "PreToolUse" else None,
                        f".agents/hooks.json[{hook_name}].{ev}[{gidx}].hooks[{hidx}]",
                    )

    if not saw_session_start:
        errors.append(".agents/hooks.json: missing SessionStart hook")
    if not saw_pre_tool_use:
        errors.append(".agents/hooks.json: missing PreToolUse hook")
    missing_tools = sorted(REQUIRED_HOOK_TOOLS - matched_tools)
    if missing_tools:
        errors.append(f".agents/hooks.json: PreToolUse matcher missing tools: {missing_tools}")


def _check_module_catalogs(repo_root: Path, allow_unregistered_tests: bool, errors: list[str]) -> None:
    module_order = _load_build_module_order(repo_root)
    tfb_dir = repo_root / "src" / "tfb"
    tfb_agents = (tfb_dir / "AGENTS.md").read_text("utf-8") if (tfb_dir / "AGENTS.md").is_file() else ""
    if tfb_dir.is_dir():
        for py in sorted(tfb_dir.glob("*.py")):
            if py.name not in tfb_agents:
                errors.append(f"src/tfb/AGENTS.md missing catalog entry for {py.name}")
            if py.name not in module_order and py.name not in NON_BUNDLED_TFB_FILES:
                errors.append(f"src/tfb/{py.name} is neither in scripts/build.py MODULE_ORDER nor NON_BUNDLED_TFB_FILES")

    static_dir = tfb_dir / "static"
    static_agents = (static_dir / "AGENTS.md").read_text("utf-8") if (static_dir / "AGENTS.md").is_file() else ""
    if static_dir.is_dir():
        if (static_dir / "index.html").is_file() and "index.html" not in static_agents:
            errors.append("src/tfb/static/AGENTS.md missing catalog entry for index.html")
        if (static_dir / "manifest.json").is_file() and "manifest.json" not in static_agents:
            errors.append("src/tfb/static/AGENTS.md missing catalog entry for manifest.json")
        for css in sorted((static_dir / "css").glob("*.css")):
            if f"css/{css.name}" not in static_agents:
                errors.append(f"src/tfb/static/AGENTS.md missing catalog entry for css/{css.name}")
        for js in sorted((static_dir / "js").glob("*.js")):
            if f"js/{js.name}" not in static_agents:
                errors.append(f"src/tfb/static/AGENTS.md missing catalog entry for js/{js.name}")

    scripts_dir = repo_root / "scripts"
    scripts_agents = (scripts_dir / "AGENTS.md").read_text("utf-8") if (scripts_dir / "AGENTS.md").is_file() else ""
    if scripts_dir.is_dir():
        for py in sorted(scripts_dir.glob("*.py")):
            if py.name not in scripts_agents:
                errors.append(f"scripts/AGENTS.md missing catalog entry for {py.name}")

    tests_dir = repo_root / "tests"
    tests_agents = (tests_dir / "AGENTS.md").read_text("utf-8") if (tests_dir / "AGENTS.md").is_file() else ""
    if tests_dir.is_dir():
        for py in sorted(tests_dir.glob("test_*.py")):
            tree = ast.parse(py.read_text("utf-8"), filename=str(py))
            if not (ast.get_docstring(tree) or "").strip():
                errors.append(f"tests/{py.name}: missing non-empty module docstring")
            if py.name not in tests_agents:
                msg = f"tests/AGENTS.md missing catalog entry for {py.name}"
                if allow_unregistered_tests:
                    print(f"WARN: {msg} (allowed on test branch)", file=sys.stderr)
                else:
                    errors.append(msg)


def _check_docs_links_and_stale_terms(repo_root: Path, errors: list[str]) -> None:
    targets: list[Path] = []
    for rel in (
        "README.md",
        "AGENTS.md",
        "src/tfb/AGENTS.md",
        "src/tfb/static/AGENTS.md",
        "tests/AGENTS.md",
        "scripts/AGENTS.md",
        "docs/AGENTS.md",
        "docs/README.md",
        "docs/design.md",
    ):
        p = repo_root / rel
        if p.is_file():
            targets.append(p)
    targets.extend(sorted((repo_root / "docs" / "architecture").glob("*.md")))
    targets.extend(sorted((repo_root / ".agents" / "rules").glob("*.md")))
    targets.extend(sorted((repo_root / ".agents" / "skills").glob("*/SKILL.md")))
    targets.extend(sorted((repo_root / ".agents" / "skills").glob("*/references/*.md")))

    stale_exempt_names = {"README.md"}  # README may keep historical changelog context if needed
    for p in targets:
        rel = p.relative_to(repo_root).as_posix()
        raw_text = p.read_text("utf-8")
        if re.findall(r"[\u4e00-\u9fff]", raw_text):
            errors.append(f"{rel}: contains non-English CJK characters")

        if p.name not in stale_exempt_names:
            for term in BANNED_STALE_TERMS:
                if term in raw_text:
                    errors.append(f"{rel}: contains banned stale term {term!r}")

        cleaned = _strip_markdown_code(raw_text)
        for m in MD_LINK_RE.finditer(cleaned):
            href = (m.group(1) or m.group(2) or "").strip()
            if not href or href.startswith(("http://", "https://", "mailto:", "#")):
                continue
            file_part = href.partition("#")[0]
            if not file_part:
                continue
            resolved = (p.parent / file_part).resolve()
            if not resolved.exists():
                errors.append(f"{rel}: broken relative Markdown link {href!r}")


def _check_version_budgets_and_waivers(repo_root: Path, base_ref: str | None, errors: list[str]) -> dict[str, object]:
    version_file = repo_root / "VERSION"
    config_file = repo_root / "src" / "tfb" / "config.py"
    if version_file.is_file() and config_file.is_file():
        ver = version_file.read_text("utf-8").strip()
        cfg = config_file.read_text("utf-8")
        if f'__version__ = "{ver}"' not in cfg:
            errors.append(f"VERSION ({ver}) does not match __version__ in src/tfb/config.py")

    budgets_path = repo_root / "docs" / "architecture" / "budgets.json"
    budgets: dict[str, object] = {}
    if budgets_path.is_file():
        try:
            loaded = json.loads(budgets_path.read_text("utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"docs/architecture/budgets.json: invalid JSON: {exc}")
            loaded = {}
        if isinstance(loaded, dict):
            budgets = loaded
            if budgets.get("schema_version") != 1:
                errors.append("docs/architecture/budgets.json: schema_version must be 1")
            for sec, keys in (
                ("artifacts", ("file_browser_disk_bytes", "file_browser_gzip_bytes", "shell_gzip_bytes")),
                ("agent_context", ("max_rule_bytes", "max_root_agents_bytes", "max_root_agents_lines", "max_scoped_agents_bytes", "max_skill_lines", "max_skill_bytes")),
                ("tests", ("min_e2e_tests", "min_agent_framework_tests")),
            ):
                block = budgets.get(sec)
                if not isinstance(block, dict):
                    errors.append(f"docs/architecture/budgets.json: missing object '{sec}'")
                    continue
                for k in keys:
                    if not isinstance(block.get(k), int) or isinstance(block.get(k), bool) or block[k] <= 0:
                        errors.append(f"docs/architecture/budgets.json: '{sec}.{k}' must be a positive int")

    waivers_path = repo_root / "docs" / "waivers.json"
    waivers: list[dict[str, object]] = []
    if waivers_path.is_file():
        try:
            wdata = json.loads(waivers_path.read_text("utf-8"))
            waivers = _validate_waivers_data(wdata, errors, "docs/waivers.json")
        except json.JSONDecodeError as exc:
            errors.append(f"docs/waivers.json: invalid JSON: {exc}")

    # Verify tests/test_frontend_build_and_http.py matches budgets.json artifacts ceilings
    test_fe = repo_root / "tests" / "test_frontend_build_and_http.py"
    artifacts = budgets.get("artifacts") if isinstance(budgets.get("artifacts"), dict) else None
    if test_fe.is_file() and isinstance(artifacts, dict):
        fe_src = test_fe.read_text("utf-8")
        if "budgets.json" not in fe_src:
            expected_map = {
                "bundle_bytes": int(artifacts.get("file_browser_disk_bytes", 0)),
                "bundle_gz": int(artifacts.get("file_browser_gzip_bytes", 0)),
                "asset.gzip": int(artifacts.get("shell_gzip_bytes", 0)),
            }
            found_map: dict[str, int] = {}
            tree = ast.parse(fe_src, filename=str(test_fe))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "assertLess" and len(node.args) >= 2:
                    lhs = ast.unparse(node.args[0])
                    rhs = _eval_int_expr(node.args[1])
                    if rhs is None:
                        continue
                    for key in expected_map:
                        if f"len({key})" in lhs:
                            found_map[key] = rhs
            for key, exp_val in expected_map.items():
                if found_map.get(key) != exp_val:
                    errors.append(
                        f"tests/test_frontend_build_and_http.py ceiling for {key} ({found_map.get(key)}) != budgets.json ({exp_val})"
                    )

    # Compare budgets.json against --base when present on base
    if base_ref and budgets:
        res = _git_run(repo_root, ["show", f"{base_ref}:docs/architecture/budgets.json"])
        if res.returncode == 0:
            try:
                base_budgets = json.loads(res.stdout)
            except json.JSONDecodeError:
                base_budgets = None
            if isinstance(base_budgets, dict):
                budget_waivers = [w for w in waivers if w.get("category") == "budget-ceiling"]

                def _is_budget_waived(metric: str, short_key: str, cur_v: int, is_increase: bool) -> bool:
                    bound_key = "max_values" if is_increase else "min_values"
                    for w in budget_waivers:
                        raw_targets = w.get("targets", [])
                        if not isinstance(raw_targets, list):
                            continue
                        if metric not in raw_targets and short_key not in raw_targets:
                            continue
                        bounds = w.get(bound_key)
                        if bounds is None:
                            return True
                        if isinstance(bounds, dict):
                            limit = bounds.get(metric)
                            if limit is None:
                                limit = bounds.get(short_key)
                            if isinstance(limit, int) and not isinstance(limit, bool):
                                if (cur_v <= limit) if is_increase else (cur_v >= limit):
                                    return True
                    return False

                for sec in ("artifacts", "agent_context"):
                    cur_blk = budgets.get(sec, {})
                    old_blk = base_budgets.get(sec, {})
                    if isinstance(cur_blk, dict) and isinstance(old_blk, dict):
                        for k, old_v in old_blk.items():
                            cur_v = cur_blk.get(k)
                            if isinstance(old_v, int) and isinstance(cur_v, int) and cur_v > old_v:
                                metric = f"{sec}.{k}"
                                if not _is_budget_waived(metric, k, cur_v, is_increase=True):
                                    errors.append(f"budgets.json ceiling increased without budget-ceiling waiver: {metric} ({old_v} -> {cur_v})")
                cur_tests = budgets.get("tests", {})
                old_tests = base_budgets.get("tests", {})
                if isinstance(cur_tests, dict) and isinstance(old_tests, dict):
                    for k, old_v in old_tests.items():
                        cur_v = cur_tests.get(k)
                        if isinstance(old_v, int) and isinstance(cur_v, int) and cur_v < old_v:
                            metric = f"tests.{k}"
                            if not _is_budget_waived(metric, k, cur_v, is_increase=False):
                                errors.append(f"budgets.json test floor decreased without budget-ceiling waiver: {metric} ({old_v} -> {cur_v})")

    return budgets


def _check_static_manifest(repo_root: Path, errors: list[str]) -> None:
    static_dir = repo_root / "src" / "tfb" / "static"
    manifest_path = static_dir / "manifest.json"
    if not manifest_path.is_file():
        return
    rel_manifest = "src/tfb/static/manifest.json"
    try:
        data = json.loads(manifest_path.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"{rel_manifest}: invalid JSON: {exc}")
        return
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        errors.append(f"{rel_manifest}: root must be an object with schema_version == 1")
        return

    for kind in ("css", "js"):
        entries = data.get(kind)
        if not isinstance(entries, list) or not entries:
            errors.append(f"{rel_manifest}: '{kind}' must be a non-empty list")
            continue
        pat = re.compile(rf"{kind}/[A-Za-z0-9._-]+\.{kind}")
        seen: set[str] = set()
        for item in entries:
            if not isinstance(item, str) or ".." in item or not pat.fullmatch(item):
                errors.append(f"{rel_manifest}: invalid {kind} entry {item!r}")
                continue
            if item in seen:
                errors.append(f"{rel_manifest}: duplicate {kind} entry {item!r}")
                continue
            seen.add(item)
            if not (static_dir / item).is_file():
                errors.append(f"{rel_manifest}: missing {kind} file {item!r}")
        kind_dir = static_dir / kind
        if kind_dir.is_dir():
            for fp in sorted(kind_dir.glob(f"*.{kind}")):
                rel_asset = f"{kind}/{fp.name}"
                if rel_asset not in seen:
                    errors.append(f"{rel_manifest}: orphan {kind} file not listed in manifest: {rel_asset}")

    for loader_rel in ("scripts/build.py", "src/tfb/assets.py"):
        loader_path = repo_root / loader_rel
        if loader_path.is_file() and "manifest.json" not in loader_path.read_text("utf-8"):
            errors.append(f"{loader_rel}: must load static asset order from manifest.json")


def _strip_js_comments_and_strings(src: str) -> str:
    """Strip JS line/block comments and string/template literals for safe identifier scanning."""
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and src[i] != "\n":
                i += 1
        elif ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                if src[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
        elif ch in ('"', "'", "`"):
            quote = ch
            out.append(" ")
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                elif src[i] == quote:
                    i += 1
                    break
                else:
                    if src[i] == "\n":
                        out.append("\n")
                    i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _check_js_forward_refs(repo_root: Path, errors: list[str]) -> None:
    """Enforce zero duplicate top-level JS functions and zero cross-file forward references."""
    static_dir = repo_root / "src" / "tfb" / "static"
    manifest_path = static_dir / "manifest.json"
    if not manifest_path.is_file():
        return
    try:
        data = json.loads(manifest_path.read_text("utf-8"))
    except json.JSONDecodeError:
        return
    entries = data.get("js") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        return

    js_paths: list[tuple[str, Path]] = []
    for item in entries:
        if not isinstance(item, str) or ".." in item or not item.startswith("js/"):
            continue
        fp = static_dir / item
        if fp.is_file():
            js_paths.append((item, fp))

    defs: dict[str, tuple[int, str]] = {}
    fn_decl_re = re.compile(r"^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", re.M)
    for idx, (rel, fp) in enumerate(js_paths):
        src = fp.read_text("utf-8")
        for m in fn_decl_re.finditer(src):
            name = m.group(1)
            if name in defs:
                errors.append(f"duplicate top-level JS function {name}() in {defs[name][1]} and {rel}")
            else:
                defs[name] = (idx, rel)

    for idx, (rel, fp) in enumerate(js_paths):
        clean = _strip_js_comments_and_strings(fp.read_text("utf-8"))
        for name, (def_idx, def_rel) in sorted(defs.items()):
            if def_idx > idx and re.search(rf"(?<![.\w$]){re.escape(name)}\s*\(", clean):
                errors.append(
                    f"src/tfb/static/{rel}: cross-file JS forward reference to {name}() (defined later in src/tfb/static/{def_rel})"
                )


def _check_source_and_package_invariants(repo_root: Path, errors: list[str]) -> None:
    _check_static_manifest(repo_root, errors)
    _check_js_forward_refs(repo_root, errors)
    # 1. Frontend static invariants
    static_dir = repo_root / "src" / "tfb" / "static"
    if static_dir.is_dir():
        fe_files = []
        if (static_dir / "index.html").is_file():
            fe_files.append(static_dir / "index.html")
        fe_files.extend(sorted((static_dir / "css").glob("*.css")))
        fe_files.extend(sorted((static_dir / "js").glob("*.js")))
        for fp in fe_files:
            rel = fp.relative_to(repo_root).as_posix()
            raw = fp.read_text("utf-8")
            for url in URL_RE.findall(raw):
                clean_url = url.rstrip(".,;:)")
                if clean_url not in ALLOWED_SVG_NAMESPACES:
                    errors.append(f"{rel}: disallowed external URL {clean_url!r}")
            if fp.suffix in (".html", ".js") and SELECT_TAG_RE.search(raw if fp.suffix == ".html" else _strip_js_comments(raw)):
                errors.append(f"{rel}: native <select> element is forbidden")
            if fp.suffix == ".js":
                stripped = _strip_js_comments(raw)
                m = NATIVE_DIALOG_RE.search(stripped)
                if m:
                    line_no = stripped[: m.start()].count("\n") + 1
                    errors.append(f"{rel}:{line_no}: forbidden native dialog call {m.group(0)!r}")

    # 2. Shadowing checks across root, scripts/, src/, tests/
    for check_dir in (repo_root, repo_root / "scripts", repo_root / "src", repo_root / "tests"):
        if not check_dir.is_dir():
            continue
        for py in sorted(check_dir.glob("*.py")):
            if py.stem in SHADOW_STEMS:
                errors.append(f"stdlib/startup-hook shadowing filename forbidden: {py.relative_to(repo_root).as_posix()}")

    # Non-tfb entries directly under src/
    src_dir = repo_root / "src"
    if src_dir.is_dir():
        for entry in sorted(src_dir.iterdir()):
            if entry.name in ("tfb", "__pycache__"):
                continue
            errors.append(f"non-tfb entry directly under src/ is forbidden: src/{entry.name}")

    # 3. Runtime Python stdlib-only imports + flat namespace collision & alias check + test sniffing ban
    stdlib_allowed = set(sys.stdlib_module_names) | {"__future__"}
    tfb_dir = repo_root / "src" / "tfb"
    module_order = _load_build_module_order(repo_root)
    top_symbols: dict[str, str] = {}
    import_aliases: dict[str, dict[str, str]] = {}

    if tfb_dir.is_dir():
        for py in sorted(tfb_dir.glob("*.py")):
            rel = py.relative_to(repo_root).as_posix()
            src = py.read_text("utf-8")
            tree = ast.parse(src, filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top not in stdlib_allowed:
                            errors.append(f"{rel}:{node.lineno}: non-stdlib import {alias.name!r}")
                        if top in ("unittest", "pytest"):
                            errors.append(f"{rel}:{node.lineno}: test-harness import {alias.name!r} forbidden in runtime code")
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0 and node.module:
                        top = node.module.split(".")[0]
                        if top not in stdlib_allowed:
                            errors.append(f"{rel}:{node.lineno}: non-stdlib import from {node.module!r}")
                        if top in ("unittest", "pytest"):
                            errors.append(f"{rel}:{node.lineno}: test-harness import {node.module!r} forbidden in runtime code")
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if node.value in ("TESTBOUNDARY", "TFB_TEST"):
                        errors.append(f"{rel}:{node.lineno}: test-harness marker {node.value!r} forbidden in runtime code")
                elif isinstance(node, ast.Compare):
                    dump = ast.dump(node)
                    if "sys" in dump and "modules" in dump and ("unittest" in dump or "pytest" in dump):
                        errors.append(f"{rel}:{node.lineno}: sys.modules test sniffing forbidden in runtime code")

            if py.name in module_order:
                for node in tree.body:
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            eff = alias.asname or alias.name
                            import_aliases.setdefault(alias.name, {})[py.name] = eff
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        if node.name in top_symbols:
                            errors.append(
                                f"flat bundle collision: {node.name!r} defined in both {top_symbols[node.name]} and {py.name}"
                            )
                        else:
                            top_symbols[node.name] = py.name
                    elif isinstance(node, ast.Assign):
                        for tgt in node.targets:
                            if isinstance(tgt, ast.Name):
                                if tgt.id in top_symbols:
                                    errors.append(
                                        f"flat bundle collision: {tgt.id!r} assigned in both {top_symbols[tgt.id]} and {py.name}"
                                    )
                                else:
                                    top_symbols[tgt.id] = py.name
                    elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                        sym = node.target.id
                        if sym in top_symbols:
                            errors.append(
                                f"flat bundle collision: {sym!r} annotated in both {top_symbols[sym]} and {py.name}"
                            )
                        else:
                            top_symbols[sym] = py.name

    for mod_name, per_file in sorted(import_aliases.items()):
        if len(set(per_file.values())) > 1:
            errors.append(f"inconsistent stdlib import alias for {mod_name!r}: {per_file}")

    # 4. scripts/*.py stdlib-only check
    scripts_dir = repo_root / "scripts"
    if scripts_dir.is_dir():
        for py in sorted(scripts_dir.glob("*.py")):
            rel = py.relative_to(repo_root).as_posix()
            extra = ALLOWED_SCRIPT_THIRD_PARTY.get(py.name, set())
            allowed = stdlib_allowed | extra
            tree = ast.parse(py.read_text("utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".")[0] not in allowed:
                            errors.append(f"{rel}:{node.lineno}: disallowed non-stdlib import {alias.name!r}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    if node.module.split(".")[0] not in allowed:
                        errors.append(f"{rel}:{node.lineno}: disallowed non-stdlib import from {node.module!r}")

    # 5. package.json hardening
    pkg_path = repo_root / "package.json"
    if pkg_path.is_file():
        try:
            pkg = json.loads(pkg_path.read_text("utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"package.json: invalid JSON: {exc}")
            return
        if pkg.get("dependencies"):
            errors.append(f"package.json: runtime dependencies are forbidden: {pkg.get('dependencies')}")
        dev_deps = pkg.get("devDependencies")
        if dev_deps != {"esbuild": "0.28.2"}:
            errors.append(f"package.json: devDependencies must be strictly {{'esbuild': '0.28.2'}}, got {dev_deps!r}")
        scripts = pkg.get("scripts", {})
        if not isinstance(scripts, dict):
            errors.append("package.json: scripts must be an object")
        else:
            for sname, scmd in scripts.items():
                if sname in BANNED_INSTALL_LIFECYCLE_SCRIPTS:
                    errors.append(f"package.json: banned npm install lifecycle script {sname!r}")
                if not isinstance(scmd, str) or "python3 -BP " not in scmd:
                    errors.append(f"package.json: script {sname!r} must invoke 'python3 -BP', got {scmd!r}")


def _check_ci_meta_integrity(repo_root: Path, errors: list[str]) -> None:
    ci_path = repo_root / ".github" / "workflows" / "ci.yml"
    if not ci_path.is_file():
        return
    ci_txt = ci_path.read_text("utf-8")
    for token in (
        "python3 -BP",
        "verify.py --full --mode static",
        "check_test_integrity.py",
        "pull_request.head.sha",
        "governance-audit",
        "check_guardrails.py --base",
        "fetch-depth: 0",
    ):
        if token not in ci_txt:
            errors.append(f".github/workflows/ci.yml missing required token: {token!r}")


def run_guardrails(
    repo_root: Path = REPO_ROOT,
    base_ref: str | None = None,
    allow_unregistered_tests: bool = False,
) -> list[str]:
    errors: list[str] = []
    _check_completeness_and_bans(repo_root, errors)
    budgets = _check_version_budgets_and_waivers(repo_root, base_ref, errors)
    _check_rules_and_agents(repo_root, budgets, errors)
    _check_skills(repo_root, budgets, errors)
    _check_hooks(repo_root, errors)
    _check_module_catalogs(repo_root, allow_unregistered_tests, errors)
    _check_docs_links_and_stale_terms(repo_root, errors)
    _check_source_and_package_invariants(repo_root, errors)
    _check_ci_meta_integrity(repo_root, errors)
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit Agent-First framework, docs, budgets, and source invariants.")
    parser.add_argument("--base", default=None, help="Git ref for budgets.json ceiling-increase delta check")
    parser.add_argument(
        "--allow-unregistered-tests",
        action="store_true",
        help="Warn instead of failing for brand-new test_*.py files not yet registered in tests/AGENTS.md",
    )
    parser.add_argument("--repo-root", default=None, help="Repository root override (for tests)")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve() if args.repo_root else REPO_ROOT
    errors = run_guardrails(
        repo_root=repo_root,
        base_ref=args.base,
        allow_unregistered_tests=args.allow_unregistered_tests,
    )
    if errors:
        print(f"FAIL: check_guardrails found {len(errors)} violation(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print("OK: check_guardrails passed (0 violations)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
