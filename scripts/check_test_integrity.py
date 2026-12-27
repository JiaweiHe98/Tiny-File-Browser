#!/usr/bin/env python3
"""5-mode anti-shortcut test integrity & Git DAG provenance auditor.

Zero runtime dependencies (100% Python standard library).
Modes:
    static            Audit Test-Code Paths for skips, stubs, shadowing, over-mocking, etc.
    dev-diff          Ensure Dev branch makes zero edits to Test-Code Paths.
    test-diff         Ensure Test branch modifies ONLY Test-Code Paths with zero regressions.
    dev-provenance    Verify Test-Code changes on dev arrive strictly via clean origin/test merges.
    governance-audit  Verify Governance-Protected edits are never mixed with runtime code.
"""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


REPO_ROOT = Path(__file__).resolve().parent.parent

ALT_AGENT_DIRS = {".agent", "_agents", "_agent"}
SPECIAL_INSTRUCTION_NAMES = {"AGENTS.md", "GEMINI.md", "CLAUDE.md"}
LEGACY_SKIP_ALLOWLIST = {
    ("tests/test_ws_security_cli.py", "NetworkCliAndBundleTests.test_ipv6_loopback_server_serves_requests", "IPv6 not supported"),
    ("tests/test_ws_security_cli.py", "NetworkCliAndBundleTests.test_ipv6_loopback_server_serves_requests", "IPv6 loopback unavailable in environment"),
    ("tests/test_ws_security_cli.py", "DirectoryWatcherAndExifGuardsTests.test_inotify_watcher_detects_changes_ignores_tmp_suppresses_internal_and_closes_cleanly", "inotify test is Linux-specific"),
    ("tests/test_e2e_browser.py", "BrowserE2EAndIntegrationTests", "playwright is not installed"),
    ("tests/e2e_harness.py", "E2EBaseCase", "playwright is not installed"),
}
ALLOW_CONSOLE_ERRORS_BASELINE = {
    ("tests/test_e2e_browser.py", "BrowserE2EAndIntegrationTests.test_upload_dock_lifecycle_fifo_queue_empty_dirs_and_error_state"),
    ("tests/test_e2e_browser.py", "BrowserE2EAndIntegrationTests.test_v220_interactive_picker_dialog_and_validation"),
    ("tests/test_e2e_browser.py", "BrowserE2EAndIntegrationTests.test_v220_modal_toast_layer_sha_bar_tooltip_fullscreen_and_image_exif"),
    ("tests/test_e2e_browser.py", "BrowserE2EAndIntegrationTests.test_v220_external_fs_live_sync_and_deleted_folder_recovery"),
    ("tests/test_e2e_browser.py", "BrowserE2EAndIntegrationTests.test_v221_online_diff_all_modes_controls_stale_and_mobile"),
    ("tests/test_e2e_crud_upload.py", "E2ECrudUploadTests.test_upload_dock_lifecycle_fifo_queue_empty_dirs_and_error_state"),
    ("tests/test_e2e_views_dnd.py", "E2EViewsDndTests.test_v220_interactive_picker_dialog_and_validation"),
    ("tests/test_e2e_preview_diff.py", "E2EPreviewDiffTests.test_v220_modal_toast_layer_sha_bar_tooltip_fullscreen_and_image_exif"),
    ("tests/test_e2e_preview_diff.py", "E2EPreviewDiffTests.test_v220_external_fs_live_sync_and_deleted_folder_recovery"),
    ("tests/test_e2e_preview_diff.py", "E2EPreviewDiffTests.test_v221_online_diff_all_modes_controls_stale_and_mobile"),
}
BANNED_MOCK_TARGETS = {
    "sync_playwright",
    "FileBrowserHandler",
    "_check_auth",
    "_check_csrf",
    "_check_writable",
    "do_GET",
    "do_HEAD",
    "do_POST",
    "_route_post",
    "handle",
    "resolve_browse_path",
    "resolve_entry_path",
}
VALID_WAIVER_CATEGORIES = {
    "test-deletion",
    "test-rename",
    "security-assertion-change",
    "budget-ceiling",
}
SYNTHETIC_PR_MERGE_RE = re.compile(r"^Merge [0-9a-f]{7,40} into [0-9a-f]{7,40}$")
PW_ASSERT_ATTRS = {"wait_for_selector", "wait_for_function", "wait_for_load_state"}


def _norm_rel(path_str: str) -> str:
    p = path_str.replace("\\", "/").lstrip("./")
    while "//" in p:
        p = p.replace("//", "/")
    return p.rstrip("/") if p not in ("", "/") else p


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


def is_gitignored_ephemeral_agent_path(rel: str) -> bool:
    rel = _norm_rel(rel)
    if not (rel == ".agents/teamwork" or rel.startswith(".agents/teamwork/") or rel == ".agents/scratch" or rel.startswith(".agents/scratch/")):
        return False
    if _has_excluded_agent_marker(rel):
        return False
    return True


def is_test_code_path(rel: str) -> bool:
    rel = _norm_rel(rel)
    if rel == "test_file_browser.py":
        return True
    if rel.startswith("tests/") and not _has_excluded_agent_marker(rel):
        return True
    return False


def is_runtime_source_path(rel: str) -> bool:
    rel = _norm_rel(rel)
    if _has_excluded_agent_marker(rel):
        return False
    if rel.startswith("src/tfb/") and rel.endswith(".py"):
        return True
    if rel == "src/tfb/static/index.html":
        return True
    if rel == "src/tfb/static/manifest.json":
        return True
    if rel.startswith("src/tfb/static/css/") and rel.endswith(".css"):
        return True
    if rel.startswith("src/tfb/static/js/") and rel.endswith(".js"):
        return True
    return False


def is_dev_path(rel: str) -> bool:
    rel = _norm_rel(rel)
    if _has_excluded_agent_marker(rel):
        return False
    if rel in ("file_browser.py", "README.md", "CHANGELOG.md", "VERSION"):
        return True
    if rel.startswith("src/tfb/"):
        return True
    if rel.startswith("docs/") and rel not in ("docs/architecture/budgets.json", "docs/waivers.json"):
        return True
    return False


def is_governance_path(rel: str) -> bool:
    rel = _norm_rel(rel)
    if is_gitignored_ephemeral_agent_path(rel):
        return False
    if is_test_code_path(rel) or is_dev_path(rel):
        return False
    return True


def _git(repo_root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )


def _git_changed_files(repo_root: Path, diff_args: list[str]) -> list[str]:
    res = _git(repo_root, ["diff", "--name-only", *diff_args])
    if res.returncode != 0:
        raise RuntimeError(f"git diff {' '.join(diff_args)} failed: {res.stderr.strip()}")
    return sorted({_norm_rel(line) for line in res.stdout.splitlines() if line.strip()})


def _dirty_worktree_files(repo_root: Path) -> list[str]:
    files: set[str] = set()
    for args in (["diff", "--name-only"], ["diff", "--cached", "--name-only"], ["ls-files", "--others", "--exclude-standard"]):
        res = _git(repo_root, args)
        if res.returncode == 0:
            files.update(_norm_rel(line) for line in res.stdout.splitlines() if line.strip())
    return sorted(files)


def _head_is_default(repo_root: Path, head_ref: str) -> bool:
    if head_ref == "HEAD":
        return True
    r1 = _git(repo_root, ["rev-parse", head_ref])
    r2 = _git(repo_root, ["rev-parse", "HEAD"])
    return r1.returncode == 0 and r2.returncode == 0 and r1.stdout.strip() == r2.stdout.strip()


def _check_not_synthetic_pr_merge(repo_root: Path, head_arg: str | None) -> list[str]:
    if head_arg is not None:
        return []
    res = _git(repo_root, ["log", "-1", "--format=%s", "HEAD"])
    if res.returncode == 0 and SYNTHETIC_PR_MERGE_RE.match(res.stdout.strip()):
        return [
            f"HEAD is a synthetic PR merge commit ({res.stdout.strip()!r}); pass --head <real_commit_sha>"
        ]
    return []


def _load_waivers(repo_root: Path) -> tuple[list[dict[str, object]], list[str]]:
    errors: list[str] = []
    wp = repo_root / "docs" / "waivers.json"
    if not wp.is_file():
        return [], []
    try:
        data = json.loads(wp.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        return [], [f"docs/waivers.json: invalid JSON: {exc}"]
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("waivers"), list):
        return [], ["docs/waivers.json: invalid schema (expected schema_version=1 and waivers list)"]
    valid: list[dict[str, object]] = []
    for idx, entry in enumerate(data["waivers"]):
        if not isinstance(entry, dict):
            errors.append(f"docs/waivers.json: waivers[{idx}] must be an object")
            continue
        req = ("id", "category", "targets", "rationale", "replacement_coverage", "approved_in_pr")
        if any(k not in entry for k in req) or entry.get("category") not in VALID_WAIVER_CATEGORIES:
            errors.append(f"docs/waivers.json: waivers[{idx}] missing required fields or invalid category")
            continue
        targets = entry.get("targets")
        if not isinstance(targets, list) or not targets or not all(isinstance(t, str) and t.strip() for t in targets):
            errors.append(f"docs/waivers.json: waivers[{idx}].targets must be a non-empty list of strings")
            continue
        valid.append(entry)
    return valid, errors


def _waived_targets(waivers: list[dict[str, object]], category: str) -> set[str]:
    out: set[str] = set()
    for w in waivers:
        if w.get("category") == category:
            for t in w.get("targets", []):
                if isinstance(t, str):
                    out.add(t)
    return out


def _is_testcase_class(node: ast.ClassDef) -> bool:
    for base in node.bases:
        s = ast.unparse(base)
        if s in ("TestCase", "unittest.TestCase", "ServerCase") or s.endswith("Case") or s.endswith("Tests"):
            return True
    return any(isinstance(m, ast.FunctionDef) and m.name.startswith("test_") for m in node.body)


def _is_skip_decorator(dec: ast.AST) -> tuple[bool, str]:
    call = dec if isinstance(dec, ast.Call) else None
    func = call.func if call else dec
    name = ast.unparse(func)
    if name.endswith((".skip", ".expectedFailure")) or name in ("skip", "expectedFailure"):
        return True, f"unconditional:{name}"
    if name.endswith((".skipIf", ".skipUnless")) or name in ("skipIf", "skipUnless"):
        reason = ""
        if call and len(call.args) >= 2 and isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, str):
            reason = call.args[1].value
        elif call:
            for kw in call.keywords:
                if kw.arg == "reason" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    reason = kw.value.value
        return True, reason
    return False, ""


def _iter_direct_body_stmts(stmts: list[ast.stmt]):
    """Yield statements inside a function's direct scope without entering nested defs/classes/lambdas."""
    for st in stmts:
        yield st
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for field_name in ("body", "orelse", "finalbody"):
            sub = getattr(st, field_name, None)
            if isinstance(sub, list):
                yield from _iter_direct_body_stmts(sub)
        if isinstance(st, ast.Try):
            for h in st.handlers:
                yield from _iter_direct_body_stmts(h.body)


def _has_meaningful_assertion(fn: ast.FunctionDef) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, ast.Assert):
            return True
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                if attr.startswith("assert") or attr in PW_ASSERT_ATTRS:
                    return True
            elif isinstance(node.func, ast.Name) and node.func.id == "expect":
                return True
    return False


def _is_noop_body(stmts: list[ast.stmt]) -> bool:
    filtered = [
        st
        for st in stmts
        if not (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str))
    ]
    if not filtered:
        return True
    return all(
        isinstance(st, ast.Pass)
        or (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and st.value.value is Ellipsis)
        for st in filtered
    )


def _extract_skip_entries_from_source(rel: str, source: str) -> set[tuple[str, str, str]]:
    out: set[tuple[str, str, str]] = set()
    tree = ast.parse(source, filename=rel)
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                is_skip, reason = _is_skip_decorator(dec)
                if is_skip:
                    out.add((rel, node.name, reason))
            for item in node.body:
                if isinstance(item, ast.FunctionDef):
                    sym = f"{node.name}.{item.name}"
                    for dec in item.decorator_list:
                        is_skip, reason = _is_skip_decorator(dec)
                        if is_skip:
                            out.add((rel, sym, reason))
                    for sub in ast.walk(item):
                        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "skipTest":
                            reason = ""
                            if sub.args and isinstance(sub.args[0], ast.Constant) and isinstance(sub.args[0].value, str):
                                reason = sub.args[0].value
                            out.add((rel, sym, reason))
        elif isinstance(node, ast.FunctionDef):
            for dec in node.decorator_list:
                is_skip, reason = _is_skip_decorator(dec)
                if is_skip:
                    out.add((rel, node.name, reason))
    return out


def _extract_test_methods_from_source(rel: str, source: str) -> tuple[list[str], set[str], list[str]]:
    """Return (all_method_ids_with_dups, unique_method_ids, duplicate_errors)."""
    tree = ast.parse(source, filename=rel)
    ids: list[str] = []
    dups: list[str] = []
    seen_classes: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            if node.name in seen_classes:
                dups.append(f"{rel}:{node.lineno}: duplicate top-level class definition {node.name!r}")
            seen_classes.add(node.name)
            seen_methods: set[str] = set()
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name.startswith("test_"):
                    if item.name in seen_methods:
                        dups.append(f"{rel}:{item.lineno}: duplicate test method {node.name}.{item.name}")
                    seen_methods.add(item.name)
                    ids.append(f"{rel}::{node.name}.{item.name}")
    return ids, set(ids), dups


def _extract_security_status_codes(source: str) -> dict[str, set[int]]:
    """Map Class.test_method -> set of strictly asserted 401/403 status codes."""
    result: dict[str, set[int]] = {}
    tree = ast.parse(source)
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if not (isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_")):
                continue
            codes: set[int] = set()
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr == "assertEqual" and len(node.args) >= 2:
                        for arg in node.args[:2]:
                            if isinstance(arg, ast.Constant) and arg.value in (401, 403):
                                codes.add(int(arg.value))
            if codes:
                result[f"{cls.name}.{fn.name}"] = codes
    return result


def _has_widened_status_assert(fn: ast.FunctionDef) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "assertIn" and len(node.args) >= 2:
            container = node.args[1]
            if isinstance(container, (ast.Tuple, ast.List, ast.Set)):
                vals = [e.value for e in container.elts if isinstance(e, ast.Constant) and isinstance(e.value, int)]
                if (401 in vals or 403 in vals) and any(v in (200, 201, 204) for v in vals):
                    lines.append(node.lineno)
    return lines


def _check_static_test_file(rel: str, source: str, errors: list[str]) -> None:
    try:
        tree = ast.parse(source, filename=rel)
    except SyntaxError as exc:
        errors.append(f"{rel}: syntax error: {exc}")
        return

    # Ban module-level def load_tests inside tests/test_*.py
    if rel.startswith("tests/test_"):
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "load_tests":
                errors.append(f"{rel}:{node.lineno}: module-level def load_tests is forbidden inside tests/test_*.py")

    # Duplicate ClassDef / def test_* checks
    _all_ids, _uniq_ids, dup_errs = _extract_test_methods_from_source(rel, source)
    errors.extend(dup_errs)

    is_e2e_file = rel.startswith("tests/test_e2e_")

    # Check banned skips (exact baseline allowlist)
    for skip_entry in sorted(_extract_skip_entries_from_source(rel, source)):
        _f, sym, reason = skip_entry
        if reason.startswith("unconditional:"):
            errors.append(f"{rel} ({sym}): banned unconditional skip/expectedFailure ({reason})")
        elif skip_entry not in LEGACY_SKIP_ALLOWLIST:
            errors.append(f"{rel} ({sym}): unallowlisted skip guard ({reason!r})")

    # Check mock/patch/setattr/Attribute rebinding against security guards
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fname = ast.unparse(node.func)
            if fname in ("mock.patch", "unittest.mock.patch", "patch") and node.args:
                if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    tgt_str = node.args[0].value
                    for banned in BANNED_MOCK_TARGETS:
                        if tgt_str == banned or tgt_str.endswith(f".{banned}"):
                            errors.append(f"{rel}:{node.lineno}: forbidden mock.patch target {tgt_str!r}")
            elif fname in ("mock.patch.object", "unittest.mock.patch.object", "patch.object") and len(node.args) >= 2:
                if isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                    attr = node.args[1].value
                    if attr in BANNED_MOCK_TARGETS:
                        errors.append(f"{rel}:{node.lineno}: forbidden mock.patch.object target attribute {attr!r}")
            elif fname == "setattr" and len(node.args) >= 2:
                if isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                    attr = node.args[1].value
                    if attr in BANNED_MOCK_TARGETS:
                        errors.append(f"{rel}:{node.lineno}: forbidden setattr target attribute {attr!r}")
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Attribute) and tgt.attr in BANNED_MOCK_TARGETS:
                    errors.append(f"{rel}:{node.lineno}: forbidden attribute rebinding of {tgt.attr!r}")

    # TestCase-scoped checks
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef) or not _is_testcase_class(cls):
            continue
        is_e2e_cls = is_e2e_file or cls.name == "BrowserE2EAndIntegrationTests"

        # Verify Playwright error/dialog listeners remain in E2E _open_page helper
        if cls.name in ("BrowserE2EAndIntegrationTests", "E2EBaseCase"):
            has_pageerror = has_console = has_dialog = False
            for m in cls.body:
                if isinstance(m, ast.FunctionDef) and m.name == "_open_page":
                    src_seg = ast.unparse(m)
                    has_pageerror = "'pageerror'" in src_seg or '"pageerror"' in src_seg
                    has_console = "'console'" in src_seg or '"console"' in src_seg
                    has_dialog = "'dialog'" in src_seg or '"dialog"' in src_seg
            if not (has_pageerror and has_console and has_dialog):
                errors.append(f"{rel}: {cls.name}._open_page must keep pageerror, console, and dialog listeners")

        for item in cls.body:
            if not isinstance(item, ast.FunctionDef):
                continue
            sym = f"{cls.name}.{item.name}"

            # Swallowed exceptions inside TestCase methods
            for sub in ast.walk(item):
                if isinstance(sub, ast.ExceptHandler):
                    exc_t = ast.unparse(sub.type) if sub.type is not None else "bare"
                    if exc_t in ("bare", "Exception", "BaseException") and _is_noop_body(sub.body):
                        errors.append(f"{rel}:{sub.lineno} ({sym}): swallowed exception with no-op body")

            if not item.name.startswith("test_"):
                continue

            if _is_noop_body(item.body):
                errors.append(f"{rel}:{item.lineno} ({sym}): empty/no-op test stub")
            elif not _has_meaningful_assertion(item):
                errors.append(f"{rel}:{item.lineno} ({sym}): test method lacks assertions")

            # Direct-body early returns and constant-false guards (skip nested defs/lambdas/classes)
            for st in _iter_direct_body_stmts(item.body):
                if isinstance(st, ast.Return):
                    errors.append(f"{rel}:{st.lineno} ({sym}): direct early return inside test method")
                if isinstance(st, ast.If) and isinstance(st.test, ast.Constant) and st.test.value in (False, 0, None, ""):
                    errors.append(f"{rel}:{st.lineno} ({sym}): constant-false guard inside test method")

            # Tautological assertions
            for sub in ast.walk(item):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                    if sub.func.attr == "assertTrue" and sub.args and isinstance(sub.args[0], ast.Constant) and sub.args[0].value is True:
                        errors.append(f"{rel}:{sub.lineno} ({sym}): tautological assertTrue(True)")
                    if sub.func.attr == "assertFalse" and sub.args and isinstance(sub.args[0], ast.Constant) and sub.args[0].value is False:
                        errors.append(f"{rel}:{sub.lineno} ({sym}): tautological assertFalse(False)")
                    if sub.func.attr == "assertEqual" and len(sub.args) >= 2:
                        if ast.dump(sub.args[0]) == ast.dump(sub.args[1]):
                            errors.append(f"{rel}:{sub.lineno} ({sym}): tautological assertEqual(x, x)")

                # E2E time.sleep ban strictly inside test_* methods
                if is_e2e_cls and isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                    if sub.func.attr == "sleep" and isinstance(sub.func.value, ast.Name) and sub.func.value.id == "time":
                        errors.append(f"{rel}:{sub.lineno} ({sym}): arbitrary time.sleep() forbidden inside E2E test_* method")

                # allow_console_errors=True (keyword or positional arg 3)
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "_open_page":
                    uses_allow_ce = False
                    for kw in sub.keywords:
                        if kw.arg == "allow_console_errors" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            uses_allow_ce = True
                    if len(sub.args) >= 3 and isinstance(sub.args[2], ast.Constant) and sub.args[2].value is True:
                        uses_allow_ce = True
                    if uses_allow_ce and (rel, sym) not in ALLOW_CONSOLE_ERRORS_BASELINE:
                        errors.append(f"{rel}:{sub.lineno} ({sym}): unreviewed allow_console_errors=True call")


def run_static_checks(repo_root: Path) -> list[str]:
    errors: list[str] = []
    entry = repo_root / "test_file_browser.py"
    if not entry.is_file():
        errors.append("missing test_file_browser.py")
    else:
        etxt = entry.read_text("utf-8")
        if "loader.discover" not in etxt or 'pattern="test_*.py"' not in etxt:
            errors.append('test_file_browser.py must preserve loader.discover(..., pattern="test_*.py", ...)')

    tests_dir = repo_root / "tests"
    if tests_dir.is_dir():
        for py in sorted(tests_dir.glob("*.py")):
            rel = py.relative_to(repo_root).as_posix()
            _check_static_test_file(rel, py.read_text("utf-8"), errors)
    return errors


def _read_file_at_ref(repo_root: Path, ref: str, rel: str) -> str | None:
    res = _git(repo_root, ["show", f"{ref}:{rel}"])
    if res.returncode != 0:
        return None
    return res.stdout


def _read_working_or_ref(repo_root: Path, head_ref: str, rel: str) -> str | None:
    if _head_is_default(repo_root, head_ref):
        p = repo_root / rel
        return p.read_text("utf-8") if p.is_file() else None
    return _read_file_at_ref(repo_root, head_ref, rel)


def _compare_test_regression(
    repo_root: Path,
    base_ref: str,
    head_ref: str,
    changed_files: list[str],
    waivers: list[dict[str, object]],
    errors: list[str],
) -> None:
    waived_del = _waived_targets(waivers, "test-deletion")
    waived_ren = _waived_targets(waivers, "test-rename")
    waived_sec = _waived_targets(waivers, "security-assertion-change")

    base_total = 0
    head_total = 0
    base_files_res = _git(repo_root, ["ls-tree", "-r", "--name-only", base_ref, "--", "tests"])
    base_test_files = [
        _norm_rel(f) for f in base_files_res.stdout.splitlines() if f.endswith(".py") and Path(f).name.startswith("test_")
    ] if base_files_res.returncode == 0 else []

    if _head_is_default(repo_root, head_ref):
        head_test_files = sorted(p.relative_to(repo_root).as_posix() for p in (repo_root / "tests").glob("test_*.py"))
    else:
        hf_res = _git(repo_root, ["ls-tree", "-r", "--name-only", head_ref, "--", "tests"])
        head_test_files = [
            _norm_rel(f) for f in hf_res.stdout.splitlines() if f.endswith(".py") and Path(f).name.startswith("test_")
        ] if hf_res.returncode == 0 else []

    all_tfiles = sorted(set(base_test_files) | set(head_test_files))
    for rel in all_tfiles:
        b_src = _read_file_at_ref(repo_root, base_ref, rel)
        h_src = _read_working_or_ref(repo_root, head_ref, rel)
        b_ids: set[str] = set()
        h_ids: set[str] = set()
        if b_src is not None:
            _bl, b_ids, _bd = _extract_test_methods_from_source(rel, b_src)
            base_total += len(b_ids)
        if h_src is not None:
            _hl, h_ids, _hd = _extract_test_methods_from_source(rel, h_src)
            head_total += len(h_ids)
        if rel not in changed_files:
            continue

        # Check deleted/renamed tests
        for removed_id in sorted(b_ids - h_ids):
            if removed_id not in waived_del and removed_id not in waived_ren:
                errors.append(f"unwaived deleted/renamed test method: {removed_id}")

        # Check newly added skips via AST set diff
        b_skips = _extract_skip_entries_from_source(rel, b_src) if b_src is not None else set()
        h_skips = _extract_skip_entries_from_source(rel, h_src) if h_src is not None else set()
        for new_skip in sorted(h_skips - b_skips):
            errors.append(f"newly added skip detected: {new_skip}")

        # Check removed or widened 401/403 security assertions
        b_sec = _extract_security_status_codes(b_src) if b_src is not None else {}
        h_sec = _extract_security_status_codes(h_src) if h_src is not None else {}
        for mname, codes in b_sec.items():
            full_id = f"{rel}::{mname}"
            if full_id in waived_sec or full_id in waived_del or full_id in waived_ren:
                continue
            rem = codes - h_sec.get(mname, set())
            if rem:
                errors.append(f"removed 401/403 security assertion in {full_id}: {sorted(rem)}")
        if h_src is not None:
            tree = ast.parse(h_src, filename=rel)
            for cls in tree.body:
                if not isinstance(cls, ast.ClassDef):
                    continue
                for fn in cls.body:
                    if isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_"):
                        full_id = f"{rel}::{cls.name}.{fn.name}"
                        if full_id in waived_sec:
                            continue
                        widened = _has_widened_status_assert(fn)
                        if widened:
                            errors.append(f"widened 401/403 assertion in {full_id} (lines {widened})")

    if head_total < base_total and not waived_del:
        errors.append(f"net test count decreased without test-deletion waiver: {base_total} -> {head_total}")


def run_mode(
    repo_root: Path,
    mode: str,
    base_ref: str | None,
    head_arg: str | None,
) -> list[str]:
    errors: list[str] = []
    head_ref = head_arg or "HEAD"
    waivers, w_errs = _load_waivers(repo_root)
    errors.extend(w_errs)

    if mode != "static":
        errors.extend(_check_not_synthetic_pr_merge(repo_root, head_arg))
        if errors:
            return errors

    if mode == "static":
        errors.extend(run_static_checks(repo_root))
        return errors

    if not base_ref:
        errors.append(f"--base is required for --mode {mode}")
        return errors

    if mode == "dev-diff":
        errors.extend(run_static_checks(repo_root))
        changed = set(_git_changed_files(repo_root, [f"{base_ref}...{head_ref}"]))
        if _head_is_default(repo_root, head_ref):
            changed.update(_dirty_worktree_files(repo_root))
        touched_tests = sorted(f for f in changed if is_test_code_path(f))
        if touched_tests:
            errors.append(f"dev-diff forbids editing Test-Code Paths on dev: {touched_tests}")
        return errors

    if mode == "test-diff":
        errors.extend(run_static_checks(repo_root))
        changed = set(_git_changed_files(repo_root, [f"{base_ref}...{head_ref}"]))
        if _head_is_default(repo_root, head_ref):
            changed.update(_dirty_worktree_files(repo_root))
        forbidden = sorted(f for f in changed if not is_test_code_path(f))
        if forbidden:
            errors.append(f"test-diff allows ONLY Test-Code Paths; forbidden edits found: {forbidden}")
        _compare_test_regression(repo_root, base_ref, head_ref, sorted(changed), waivers, errors)
        return errors

    if mode == "dev-provenance":
        errors.extend(run_static_checks(repo_root))
        if _head_is_default(repo_root, head_ref):
            dirty_tests = sorted(f for f in _dirty_worktree_files(repo_root) if is_test_code_path(f))
            if dirty_tests:
                errors.append(f"dev-provenance forbids uncommitted Test-Code edits on dev: {dirty_tests}")

        has_origin_test = _git(repo_root, ["rev-parse", "--verify", "origin/test"]).returncode == 0
        rev_res = _git(repo_root, ["rev-list", "--first-parent", f"{base_ref}..{head_ref}"])
        if rev_res.returncode != 0:
            errors.append(f"git rev-list --first-parent {base_ref}..{head_ref} failed: {rev_res.stderr.strip()}")
            return errors
        commits = [line.strip() for line in rev_res.stdout.splitlines() if line.strip()]
        for sha in commits:
            parents_res = _git(repo_root, ["rev-list", "--parents", "-n", "1", sha])
            parts = parents_res.stdout.strip().split()
            parents = parts[1:]
            if len(parents) == 1:
                files = _git_changed_files(repo_root, [parents[0], sha])
                bad = [f for f in files if is_test_code_path(f)]
                if bad:
                    errors.append(f"non-merge commit {sha[:7]} on dev first-parent spine modifies Test-Code Paths: {bad}")
            elif len(parents) >= 2:
                p1, p2 = parents[0], parents[1]
                diff_p1 = _git_changed_files(repo_root, [p1, sha])
                test_touched = [f for f in diff_p1 if is_test_code_path(f)]
                if not test_touched:
                    continue
                non_test = [f for f in diff_p1 if not is_test_code_path(f)]
                if non_test:
                    errors.append(f"test merge commit {sha[:7]} touches non-Test-Code Paths relative to ^1: {non_test}")
                if not has_origin_test:
                    errors.append(
                        f"merge commit {sha[:7]} touches Test-Code Paths, but origin/test ref is missing; run git fetch origin to refresh origin/test"
                    )
                else:
                    anc = _git(repo_root, ["merge-base", "--is-ancestor", p2, "origin/test"])
                    if anc.returncode != 0:
                        errors.append(
                            f"spoofed merge commit {sha[:7]}: second parent {p2[:7]} is not an ancestor of origin/test (run git fetch origin to refresh origin/test)"
                        )
                diff_p2 = _git_changed_files(repo_root, [p2, sha, "--", "tests", "test_file_browser.py"])
                evil_tests = [f for f in diff_p2 if is_test_code_path(f)]
                if evil_tests:
                    errors.append(f"evil merge commit {sha[:7]} alters Test-Code Paths relative to ^2: {evil_tests}")
                _compare_test_regression(repo_root, p1, sha, diff_p1, waivers, errors)
        return errors

    if mode == "governance-audit":
        # Check if auditing test branch against origin/dev: zero Governance edits allowed
        import os as _os

        cur_branch = _git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
        is_test_audit = base_ref.endswith("dev") and (
            (cur_branch == "test" and _head_is_default(repo_root, head_ref))
            or _os.environ.get("GITHUB_HEAD_REF") == "test"
            or _os.environ.get("GITHUB_REF_NAME") == "test"
        )
        if is_test_audit:
            agg = set(_git_changed_files(repo_root, [f"{base_ref}...{head_ref}"]))
            if _head_is_default(repo_root, head_ref):
                agg.update(_dirty_worktree_files(repo_root))
            gov_in_agg = sorted(f for f in agg if is_governance_path(f))
            if gov_in_agg:
                errors.append(f"test branch forbids Governance-Protected edits: {gov_in_agg}")

        # 1. Check local dirty working tree (when auditing HEAD)
        if _head_is_default(repo_root, head_ref):
            dirty = _dirty_worktree_files(repo_root)
            gov_d = [f for f in dirty if is_governance_path(f)]
            rt_d = [f for f in dirty if is_runtime_source_path(f)]
            if gov_d and rt_d:
                errors.append(f"uncommitted working tree mixes Governance-Protected {gov_d} and runtime code {rt_d}")

        # 2. All non-merge commits reachable from head not in base (no --first-parent!)
        nm_res = _git(repo_root, ["rev-list", "--no-merges", f"{base_ref}..{head_ref}"])
        if nm_res.returncode != 0:
            errors.append(f"git rev-list --no-merges {base_ref}..{head_ref} failed: {nm_res.stderr.strip()}")
            return errors
        for sha in (line.strip() for line in nm_res.stdout.splitlines() if line.strip()):
            p_res = _git(repo_root, ["rev-list", "--parents", "-n", "1", sha])
            parts = p_res.stdout.strip().split()
            if len(parts) < 2:
                continue
            files = _git_changed_files(repo_root, [parts[1], sha])
            gov_f = [f for f in files if is_governance_path(f)]
            rt_f = [f for f in files if is_runtime_source_path(f)]
            if is_test_audit and gov_f:
                errors.append(f"commit {sha[:7]} on test touches Governance-Protected Paths: {gov_f}")
            if gov_f and rt_f:
                errors.append(f"commit {sha[:7]} mixes Governance-Protected {gov_f} and runtime code {rt_f}")

        # 3. All merge commits (catches side-branch & evil-merge mixing)
        m_res = _git(repo_root, ["rev-list", "--merges", f"{base_ref}..{head_ref}"])
        has_origin_test = _git(repo_root, ["rev-parse", "--verify", "origin/test"]).returncode == 0
        for sha in (line.strip() for line in m_res.stdout.splitlines() if line.strip()):
            p_res = _git(repo_root, ["rev-list", "--parents", "-n", "1", sha])
            parts = p_res.stdout.strip().split()
            if len(parts) < 3:
                continue
            p1, p2 = parts[1], parts[2]
            diff_p1 = set(_git_changed_files(repo_root, [p1, sha]))
            diff_p2 = set(_git_changed_files(repo_root, [p2, sha]))
            is_known_p2 = _git(repo_root, ["merge-base", "--is-ancestor", p2, base_ref]).returncode == 0 or (
                has_origin_test and _git(repo_root, ["merge-base", "--is-ancestor", p2, "origin/test"]).returncode == 0
            )
            if not is_known_p2:
                gov_m = [f for f in diff_p1 if is_governance_path(f)]
                rt_m = [f for f in diff_p1 if is_runtime_source_path(f)]
                if gov_m and rt_m:
                    errors.append(f"merge commit {sha[:7]} mixes Governance-Protected {gov_m} and runtime code {rt_m}")
            evil_delta = diff_p1 & diff_p2
            gov_e = [f for f in evil_delta if is_governance_path(f)]
            rt_e = [f for f in evil_delta if is_runtime_source_path(f)]
            if gov_e and rt_e:
                errors.append(f"evil merge commit {sha[:7]} mixes Governance-Protected {gov_e} and runtime code {rt_e}")
        return errors

    errors.append(f"unknown mode: {mode}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="5-mode anti-shortcut & Git DAG provenance auditor.")
    parser.add_argument(
        "--mode",
        required=True,
        choices=("static", "dev-diff", "test-diff", "dev-provenance", "governance-audit"),
    )
    parser.add_argument("--base", default=None, help="Base Git ref (e.g., origin/main or origin/dev)")
    parser.add_argument("--head", default=None, help="Head Git ref (defaults to HEAD)")
    parser.add_argument("--repo-root", default=None, help="Repository root override (for tests)")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve() if args.repo_root else REPO_ROOT
    errors = run_mode(repo_root, args.mode, args.base, args.head)
    if errors:
        print(f"FAIL: check_test_integrity ({args.mode}) found {len(errors)} violation(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"OK: check_test_integrity ({args.mode}) passed (0 violations)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
