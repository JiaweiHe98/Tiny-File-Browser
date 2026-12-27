#!/usr/bin/env python3
"""Antigravity native lifecycle hook handler (SessionStart + PreToolUse).

Layer-1 local fast-feedback guardrail ONLY (hard security lives in CI + Rulesets).
ALWAYS exits 0 emitting event-matched camelCase protojson:
    - SessionStart -> {"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}
    - PreToolUse   -> {"decision": "allow" | "deny" | "force_ask", "reason": "..."}

Invoke via .agents/hooks.json using safe path mode:
    python3 -BP ../scripts/guard_hook.py --event <session-start|pre-tool-use>
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


REPO_ROOT = Path(__file__).resolve().parent.parent
ALT_AGENT_DIRS = {".agent", "_agents", "_agent"}
SPECIAL_INSTRUCTION_NAMES = {"AGENTS.md", "GEMINI.md", "CLAUDE.md"}
WRITE_TOOLS = {
    "write_file",
    "edit_file",
    "delete_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
}


def _emit(obj: dict[str, object]) -> int:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()
    return 0


def _detect_branch(repo_root: Path) -> str:
    res = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return "UNKNOWN"
    return res.stdout.strip()


def _has_excluded_agent_marker(rel: str) -> bool:
    parts = PurePosixPath(rel).parts
    if not parts:
        return False
    if parts[-1] in SPECIAL_INSTRUCTION_NAMES:
        return True
    for idx, part in enumerate(parts):
        if part in ALT_AGENT_DIRS:
            return True
        if part == ".agents" and idx > 0:
            return True
    return False


def _is_ephemeral_passthrough(rel: str) -> bool:
    if not (rel == ".agents/teamwork" or rel.startswith(".agents/teamwork/") or rel == ".agents/scratch" or rel.startswith(".agents/scratch/")):
        return False
    if _has_excluded_agent_marker(rel):
        return False
    return True


def _is_banned_config_path(rel: str) -> bool:
    parts = PurePosixPath(rel).parts
    if not parts:
        return False
    if parts[-1] in ("GEMINI.md", "CLAUDE.md"):
        return True
    if parts[-1] == "AGENTS.md" and (
        rel.startswith(".agents/teamwork/") or rel.startswith(".agents/scratch/")
    ):
        return True
    if len(parts) == 2 and parts[0] == ".agents" and re.match(r"^[^/]+\.local\.json$", parts[1]):
        return True
    for idx, part in enumerate(parts):
        if part in ALT_AGENT_DIRS:
            return True
        if part == ".agents" and idx > 0:
            return True
    return False


def _is_test_code_path(rel: str) -> bool:
    if rel == "test_file_browser.py":
        return True
    if rel.startswith("tests/") and not _has_excluded_agent_marker(rel):
        return True
    return False


def _is_dev_path(rel: str) -> bool:
    if _has_excluded_agent_marker(rel):
        return False
    if rel in ("file_browser.py", "README.md", "CHANGELOG.md", "VERSION"):
        return True
    if rel.startswith("src/tfb/"):
        return True
    if rel.startswith("docs/") and rel not in ("docs/architecture/budgets.json", "docs/waivers.json"):
        return True
    return False


def _is_governance_path(rel: str) -> bool:
    if _is_ephemeral_passthrough(rel):
        return False
    return not (_is_test_code_path(rel) or _is_dev_path(rel))


def _resolve_repo_rel(raw_path: str, agent_cwd: Path) -> str | None:
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = agent_cwd / candidate
    resolved = candidate.resolve(strict=False)
    try:
        rel = resolved.relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return None
    return rel


def _check_file_write(rel: str, branch: str) -> dict[str, object]:
    if rel == "file_browser.py":
        return {"decision": "deny", "reason": "Never edit generated file_browser.py directly; edit src/tfb/ and run python3 -BP scripts/build.py."}
    if _is_banned_config_path(rel):
        return {"decision": "deny", "reason": f"Blocked write to banned alternate/nested/local agent config path: {rel}"}
    if _is_ephemeral_passthrough(rel):
        return {"decision": "allow"}
    if branch in ("main", "HEAD", "UNKNOWN"):
        return {"decision": "deny", "reason": f"Direct repository edits are forbidden on branch '{branch}'."}
    if branch == "test":
        if not _is_test_code_path(rel):
            return {"decision": "deny", "reason": f"Branch 'test' allows Test-Code Paths ONLY; blocked write to {rel}."}
        return {"decision": "allow"}
    if branch == "dev":
        if _is_test_code_path(rel):
            return {"decision": "deny", "reason": f"Dev branch forbids editing Test-Code Paths ({rel}); author tests on permanent 'test' branch in a fresh conversation."}
        if _is_governance_path(rel):
            return {"decision": "force_ask", "reason": f"Governance-Protected Path ({rel}): requires explicit Human approval and commit isolation from runtime src/tfb/ edits."}
        return {"decision": "allow"}
    if _is_governance_path(rel):
        return {"decision": "force_ask", "reason": f"Governance-Protected Path ({rel}): requires explicit Human approval."}
    return {"decision": "allow"}


def _check_shell_command(cmd: str, branch: str) -> dict[str, object]:
    low = cmd.strip()
    # Hard-deny destructive Git flags/commands
    if re.search(r"\bgit\s+commit\b.*\s--no-verify\b", low):
        return {"decision": "deny", "reason": "git commit --no-verify is forbidden."}
    if re.search(r"\bgit\s+push\b", low) and re.search(r"(?:\s-f\b|\s--force\b|\s--force-with-lease\b)", low) and re.search(r"\b(?:main|dev|test)\b", low):
        return {"decision": "deny", "reason": "Force-pushing to permanent branch (main/dev/test) is forbidden."}
    if re.search(r"\bgit\s+push\b.*\b(?:origin\s+)?(?:HEAD:)?(?:refs/heads/)?main(?:\s|$)", low):
        return {"decision": "deny", "reason": "Direct git push to main is forbidden; open a Merge Commit PR from dev."}
    if re.search(r"\bgit\s+(?:branch\s+-[dD]|push\s+origin\s+(?:--delete\s+|:))\s*(?:dev|test)\b", low):
        return {"decision": "deny", "reason": "Deleting permanent branch dev or test is forbidden."}

    # Branch-specific script & commit restrictions
    if branch == "main":
        if re.search(r"\bgit\s+commit\b", low):
            return {"decision": "deny", "reason": "Direct git commit on main is forbidden."}
        if re.search(r"\bscripts/generate_screenshots\.py\b", low):
            return {"decision": "deny", "reason": "Running scripts/generate_screenshots.py on main is forbidden."}
        if re.search(r"\bscripts/build\.py\b", low) and not re.search(r"\s--(?:check|stats)\b", low):
            return {"decision": "deny", "reason": "Mutating scripts/build.py run on main is forbidden."}
    if branch == "test":
        if re.search(r"\bscripts/generate_screenshots\.py\b", low):
            return {"decision": "deny", "reason": "Running scripts/generate_screenshots.py on test is forbidden."}
        if re.search(r"\bscripts/build\.py\b", low) and not re.search(r"\s--(?:check|stats)\b", low):
            return {"decision": "deny", "reason": "Mutating scripts/build.py run on test is forbidden."}

    # Obvious shell writes/redirects targeting file_browser.py or banned configs
    write_op_re = re.compile(r"(?:>>?|\btee\b|\bsed\s+-i\b|\bmv\b|\bcp\b|\brm\b|\bgit\s+apply\b|python3?\s+-c\b)")
    if write_op_re.search(low):
        if re.search(r"(?:^|[\s/'\"])file_browser\.py(?:[\s'\"]|$)", low) and re.search(r"(?:>>?|\btee\b|\bsed\s+-i\b|\brm\b|\bmv\b)", low):
            return {"decision": "deny", "reason": "Shell mutation targeting generated file_browser.py is forbidden."}
        if re.search(r"\b(?:GEMINI\.md|CLAUDE\.md|hooks\.local\.json|rules\.local\.json|skills\.local\.json)\b", low):
            return {"decision": "deny", "reason": "Shell mutation targeting banned alternate/local agent config is forbidden."}
        if branch == "test" and re.search(r"\bsrc/tfb\b", low) and re.search(r"(?:>>?|\btee\b|\bsed\s+-i\b|\brm\b|\bmv\b|\bcp\b)", low):
            return {"decision": "deny", "reason": "Branch 'test' forbids shell mutations under src/tfb/."}
        if branch == "dev" and re.search(r"(?:^|[\s/'\"])(?:tests/|test_file_browser\.py)", low) and re.search(r"(?:>>?|\btee\b|\bsed\s+-i\b|\brm\b|\bmv\b|\bcp\b)", low):
            return {"decision": "deny", "reason": "Branch 'dev' forbids shell mutations to Test-Code Paths."}

    # Uncached force_ask for cross-role branch switches and publication commands
    if re.search(r"\bgit\s+(?:checkout|switch)\b.*\b(?:main|dev|test)\b", low):
        return {"decision": "force_ask", "reason": "Switching between main/dev/test crosses role boundaries; confirm explicitly."}
    if re.search(r"\b(?:git\s+(?:commit|push|tag)|gh\s+pr\s+(?:create|merge))\b", low):
        return {"decision": "force_ask", "reason": "Git/GitHub publication commands require explicit Human confirmation per AGENTS.md."}
    return {"decision": "allow"}


def _handle_session_start(repo_root: Path) -> dict[str, object]:
    branch = _detect_branch(repo_root)
    role_summary = {
        "dev": "Role: Dev / isolated Governance (src/tfb/**, docs/**; NO tests/ edits)",
        "test": "Role: Independent Test/QA (tests/** & test_file_browser.py ONLY; NO src/tfb/ edits)",
        "main": "Role: Protected release branch (direct edits & pushes forbidden)",
    }.get(branch, f"Branch '{branch}': verify role boundary before editing")
    msg = f"[tfb-guardrails] active branch={branch} | {role_summary} | hard enforcement: CI + GitHub Rulesets"
    return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}


def _handle_pre_tool_use(payload: dict[str, object]) -> dict[str, object]:
    tool_call = payload.get("toolCall", {})
    if not isinstance(tool_call, dict):
        return {"decision": "allow"}
    tool_name = str(tool_call.get("name", ""))
    args = tool_call.get("args", {})
    if not isinstance(args, dict):
        return {"decision": "allow"}

    agent_cwd = Path(str(payload.get("cwd") or REPO_ROOT))
    branch = _detect_branch(REPO_ROOT)

    if tool_name in WRITE_TOOLS:
        raw_path = args.get("Path") or args.get("TargetFile") or ""
        if not isinstance(raw_path, str) or not raw_path.strip():
            return {"decision": "allow"}
        rel = _resolve_repo_rel(raw_path, agent_cwd)
        if rel is None:
            return {"decision": "allow"}
        return _check_file_write(rel, branch)

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine", ""))
        if not cmd.strip():
            return {"decision": "allow"}
        return _check_shell_command(cmd, branch)

    if tool_name == "send_command_input":
        inp = str(args.get("Input", ""))
        res = _check_shell_command(inp, branch)
        if res.get("decision") == "deny":
            return res
        return {"decision": "force_ask", "reason": "Sending input to an interactive shell requires explicit confirmation."}

    if tool_name == "manage_task" and str(args.get("Action", "")) == "send_input":
        inp = str(args.get("Input", ""))
        res = _check_shell_command(inp, branch)
        if res.get("decision") == "deny":
            return res
        return {"decision": "force_ask", "reason": "Sending input to a running task requires explicit confirmation."}

    return {"decision": "allow"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--event", choices=("session-start", "pre-tool-use"), default=None)
    args, _unknown = parser.parse_known_args(argv)
    event = args.event

    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        if event is None:
            ev_name = str(payload.get("hookEventName", ""))
            if ev_name == "SessionStart":
                event = "session-start"
            else:
                event = "pre-tool-use"

        if event == "session-start":
            return _emit(_handle_session_start(REPO_ROOT))
        return _emit(_handle_pre_tool_use(payload))
    except Exception as exc:
        if event == "session-start":
            return _emit({"injectSteps": [{"systemMessage": {"systemMessage": f"guard_hook SessionStart warning: {exc}"}}]})
        return _emit({"decision": "deny", "reason": f"guard_hook internal error: {exc}"})


if __name__ == "__main__":
    raise SystemExit(main())
