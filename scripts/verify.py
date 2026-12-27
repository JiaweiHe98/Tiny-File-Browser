#!/usr/bin/env python3
"""Programmatic verification runner and read-only cross-branch reproducer.

Zero non-stdlib top-level imports (loads scripts/build.py and test_file_browser.py via importlib).
Always invoke with safe path mode:
    python3 -BP scripts/verify.py [--fast | --full] [--mode auto|static|dev-diff|test-diff|dev-provenance|governance-audit]
"""

from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_DIALOG_RE = re.compile(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(")


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"failed to load module {name} from {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _current_branch(repo_root: Path) -> str:
    res = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    return res.stdout.strip() if res.returncode == 0 else "UNKNOWN"


def _git_sha(repo_root: Path, ref: str = "HEAD") -> str:
    res = subprocess.run(
        ["git", "rev-parse", ref],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    return res.stdout.strip() if res.returncode == 0 else "UNKNOWN"


def _parse_semver(text: str) -> tuple[int, int, int]:
    parts = text.strip().split(".")
    nums = []
    for p in parts[:3]:
        m = re.match(r"^(\d+)", p)
        nums.append(int(m.group(1)) if m else 0)
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def _check_toolchain(full: bool) -> list[str]:
    issues: list[str] = []
    if shutil.which("node") is None:
        issues.append("node is not installed or not on PATH (required for JS syntax checks)")
    esbuild_bin = REPO_ROOT / "node_modules" / ".bin" / ("esbuild.cmd" if os.name == "nt" else "esbuild")
    if not esbuild_bin.is_file() and shutil.which("esbuild") is None:
        issues.append("esbuild is missing; run `npm ci` to install pinned build dependencies")
    if full:
        if importlib.util.find_spec("playwright") is None:
            issues.append(
                "playwright is not installed; run `python3 -BP -m pip install playwright && python3 -BP -m playwright install --with-deps chromium`"
            )
    return issues


def _discover_ast_test_ids(repo_root: Path) -> tuple[list[str], int, int, list[str]]:
    """Return (all_dotted_test_ids, e2e_count, framework_count, duplicate_errors)."""
    tests_dir = repo_root / "tests"
    all_ids: list[str] = []
    e2e_count = 0
    framework_count = 0
    dup_errors: list[str] = []
    for py in sorted(tests_dir.glob("test_*.py")):
        mod_name = f"tests.{py.stem}"
        tree = ast.parse(py.read_text("utf-8"), filename=str(py))
        seen_cls: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                if node.name in seen_cls:
                    dup_errors.append(f"{mod_name}: duplicate class {node.name}")
                seen_cls.add(node.name)
                seen_m: set[str] = set()
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name.startswith("test_"):
                        if item.name in seen_m:
                            dup_errors.append(f"{mod_name}.{node.name}: duplicate method {item.name}")
                        seen_m.add(item.name)
                        tid = f"{mod_name}.{node.name}.{item.name}"
                        all_ids.append(tid)
                        if py.name.startswith("test_e2e_"):
                            e2e_count += 1
                        if py.name == "test_agent_framework.py":
                            framework_count += 1
    if len(all_ids) != len(set(all_ids)):
        dup_errors.append("duplicate AST-discovered test IDs detected across tests/")
    return all_ids, e2e_count, framework_count, dup_errors


class _RecordingTestResult(unittest.TextTestResult):
    """Records every executed test ID in startTest() for exact set-inclusion verification."""

    def __init__(self, stream, descriptions, verbosity):
        super().__init__(stream, descriptions, verbosity)
        self.executed_ids: list[str] = []

    def startTest(self, test: unittest.TestCase) -> None:
        self.executed_ids.append(test.id())
        super().startTest(test)


def _run_subprocess(cmd: list[str], env: dict[str, str] | None = None, input_bytes: bytes | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        cmd,
        cwd=str(cwd or REPO_ROOT),
        env=env,
        input=input_bytes,
        capture_output=True,
        check=False,
    )


def _run_from_ref(ref: str, dotted_test_path: str) -> int:
    """Extract tests/ & test_file_browser.py from <ref> into an ephemeral symlink-overlay workspace."""
    scratch = Path(tempfile.mkdtemp(prefix="tfb-repro-"))
    try:
        arch = subprocess.run(
            ["git", "archive", "--format=tar", ref, "--", "tests", "test_file_browser.py"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            check=False,
        )
        if arch.returncode != 0:
            sys.stderr.write(f"error: git archive {ref} failed: {arch.stderr.decode('utf-8', 'replace')}\n")
            return 2

        with tarfile.open(fileobj=__import__("io").BytesIO(arch.stdout), mode="r:") as tf:
            tf.extractall(scratch)

        for entry in REPO_ROOT.iterdir():
            if entry.name in ("tests", "test_file_browser.py"):
                continue
            target = scratch / entry.name
            if not target.exists() and not target.is_symlink():
                os.symlink(entry, target)

        env = os.environ.copy()
        env["PYTHONPATH"] = str(scratch)
        env["TFB_REPO_ROOT"] = str(REPO_ROOT)
        print(f"Running {dotted_test_path} from ref '{ref}' in ephemeral overlay {scratch}")
        proc = subprocess.run(
            [sys.executable, "-BP", "-m", "unittest", "-v", dotted_test_path],
            cwd=str(scratch),
            env=env,
            check=False,
        )
        return proc.returncode
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _should_allow_unregistered(explicit_flag: bool, mode: str, branch: str) -> bool:
    if explicit_flag:
        return True
    if branch == "test":
        return True
    if mode == "test-diff":
        return True
    if os.environ.get("GITHUB_REF_NAME") == "test" or os.environ.get("GITHUB_HEAD_REF") == "test":
        return True
    return False


def _resolve_mode(requested: str, branch: str) -> str:
    if requested != "auto":
        return requested
    if branch == "test":
        return "test-diff"
    if branch == "dev":
        return "dev-provenance"
    return "static"


def _js_syntax_and_dialog_check(build_mod) -> list[str]:
    errors: list[str] = []
    node_bin = shutil.which("node")
    if not node_bin:
        return ["node not found on PATH"]

    js_dir = REPO_ROOT / "src" / "tfb" / "static" / "js"
    for js_file in sorted(js_dir.glob("*.js")):
        chk = _run_subprocess([node_bin, "--check", str(js_file)])
        if chk.returncode != 0:
            errors.append(f"node --check failed on {js_file.name}: {chk.stderr.decode('utf-8', 'replace').strip()}")

    _index_raw, _css_raw, js_raw = build_mod.load_static_assets()
    js_min = build_mod.compile_with_esbuild(js_raw, "js")
    chk_min = _run_subprocess([node_bin, "--check"], input_bytes=js_min.encode("utf-8"))
    if chk_min.returncode != 0:
        errors.append(f"node --check failed on compiled JS: {chk_min.stderr.decode('utf-8', 'replace').strip()}")

    # Scan esbuild-compiled JS (comments lexically stripped) for native browser dialogs
    for m in NATIVE_DIALOG_RE.finditer(js_min):
        snippet = js_min[max(0, m.start() - 20) : m.end() + 20]
        # Exclude method definitions like confirm(...) on non-window objects isn't expected in TFB; flag strictly.
        if f".{m.group(0)}" in js_min[max(0, m.start() - 1) : m.end()] and not m.group(0).startswith("window."):
            continue
        errors.append(f"forbidden native dialog call in compiled JS: {snippet!r}")
    return errors


def _load_budgets() -> dict[str, object]:
    bp = REPO_ROOT / "docs" / "architecture" / "budgets.json"
    if not bp.is_file():
        return {}
    return json.loads(bp.read_text("utf-8"))


def _write_receipt(receipt: dict[str, object], receipt_path: str | None) -> None:
    if receipt_path:
        out = Path(receipt_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        print(f"Receipt written to {out}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tiny File Browser unified verification runner.")
    mode_grp = parser.add_mutually_exclusive_group()
    mode_grp.add_argument("--fast", action="store_true", help="Fast non-final check (skips full unittest/Playwright)")
    mode_grp.add_argument("--full", action="store_true", help="Full mandatory verification gate (default)")
    parser.add_argument(
        "--mode",
        default="auto",
        choices=("auto", "static", "dev-diff", "test-diff", "dev-provenance", "governance-audit"),
        help="Integrity audit mode passed to check_test_integrity.py",
    )
    parser.add_argument("--base", default=None, help="Base Git ref for diff/provenance/budgets checks")
    parser.add_argument("--head", default=None, help="Head Git ref (defaults to HEAD)")
    parser.add_argument(
        "--allow-unregistered-tests",
        action="store_true",
        help="Forward --allow-unregistered-tests to check_guardrails.py",
    )
    parser.add_argument("--receipt", default=None, help="Optional output path for structured JSON receipt")
    parser.add_argument("--run-from-ref", default=None, help="Extract tests/ from this Git ref into an ephemeral overlay")
    parser.add_argument("--test", dest="dotted_test", default=None, help="Dotted unittest target for --run-from-ref")
    args = parser.parse_args(argv)

    if args.run_from_ref:
        if not args.dotted_test:
            print("error: --test <dotted_path> is required with --run-from-ref", file=sys.stderr)
            return 2
        return _run_from_ref(args.run_from_ref, args.dotted_test)

    is_full = not args.fast
    branch = _current_branch(REPO_ROOT)
    eff_mode = _resolve_mode(args.mode, branch)
    eff_base = args.base
    if eff_base is None and eff_mode in ("dev-diff", "dev-provenance", "governance-audit"):
        eff_base = "origin/main"
    elif eff_base is None and eff_mode == "test-diff":
        eff_base = "origin/dev"
    allow_unreg = _should_allow_unregistered(args.allow_unregistered_tests, eff_mode, branch)

    if not is_full:
        print("=" * 72)
        print("NON-FINAL (--fast): NOT valid for PR, merge, or release sign-off.")
        print("=" * 72)

    started = time.monotonic()
    receipt: dict[str, object] = {
        "schema_version": 1,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "branch": branch,
        "head_sha": _git_sha(REPO_ROOT, args.head or "HEAD"),
        "mode": eff_mode,
        "base": eff_base,
        "full": is_full,
        "allow_unregistered_tests": allow_unreg,
        "steps": {},
        "passed": False,
    }

    tc_issues = _check_toolchain(full=is_full)
    if tc_issues:
        receipt["toolchain_issues"] = tc_issues
        _write_receipt(receipt, args.receipt)
        print("FAIL: missing toolchain prerequisites:", file=sys.stderr)
        for iss in tc_issues:
            print(f"  - {iss}", file=sys.stderr)
        return 1

    steps = receipt["steps"]
    assert isinstance(steps, dict)

    # 1. check_guardrails.py
    g_cmd = [sys.executable, "-BP", str(REPO_ROOT / "scripts" / "check_guardrails.py")]
    if eff_base:
        g_cmd.extend(["--base", eff_base])
    if allow_unreg:
        g_cmd.append("--allow-unregistered-tests")
    g_res = _run_subprocess(g_cmd)
    steps["guardrails"] = g_res.returncode == 0
    sys.stdout.write(g_res.stdout.decode("utf-8", "replace"))
    sys.stderr.write(g_res.stderr.decode("utf-8", "replace"))
    if g_res.returncode != 0:
        _write_receipt(receipt, args.receipt)
        return 1

    # 2. check_test_integrity.py
    i_cmd = [sys.executable, "-BP", str(REPO_ROOT / "scripts" / "check_test_integrity.py"), "--mode", eff_mode]
    if eff_base and eff_mode != "static":
        i_cmd.extend(["--base", eff_base])
    if args.head and eff_mode != "static":
        i_cmd.extend(["--head", args.head])
    i_res = _run_subprocess(i_cmd)
    steps["test_integrity"] = i_res.returncode == 0
    sys.stdout.write(i_res.stdout.decode("utf-8", "replace"))
    sys.stderr.write(i_res.stderr.decode("utf-8", "replace"))
    if i_res.returncode != 0:
        _write_receipt(receipt, args.receipt)
        return 1

    # 3. build.py --check --stats
    b_res = _run_subprocess([sys.executable, "-BP", str(REPO_ROOT / "scripts" / "build.py"), "--check", "--stats"])
    steps["build_check"] = b_res.returncode == 0
    sys.stdout.write(b_res.stdout.decode("utf-8", "replace"))
    sys.stderr.write(b_res.stderr.decode("utf-8", "replace"))
    if b_res.returncode != 0:
        _write_receipt(receipt, args.receipt)
        return 1

    # 4. node --check (source files + in-memory compiled bundle) + compiled native-dialog scan
    build_mod = _load_module("tfb_verify_build", REPO_ROOT / "scripts" / "build.py")
    js_errs = _js_syntax_and_dialog_check(build_mod)
    steps["js_syntax_and_dialogs"] = not js_errs
    if js_errs:
        for err in js_errs:
            print(f"FAIL: {err}", file=sys.stderr)
        _write_receipt(receipt, args.receipt)
        return 1
    print("OK: node --check (all JS sources + compiled bundle) and compiled native-dialog scan passed")

    if not is_full:
        receipt["passed"] = True
        receipt["duration_s"] = round(time.monotonic() - started, 2)
        _write_receipt(receipt, args.receipt)
        print(f"OK (NON-FINAL --fast): completed in {receipt['duration_s']}s")
        return 0

    # 5. Full programmatic unittest execution with exact AST test-ID set inclusion
    os.environ["TFB_REQUIRE_E2E"] = "1"
    os.environ["TFB_REQUIRE_NODE"] = "1"
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    ast_ids, e2e_count, fw_count, dup_errs = _discover_ast_test_ids(REPO_ROOT)
    if dup_errs:
        for err in dup_errs:
            print(f"FAIL: {err}", file=sys.stderr)
        _write_receipt(receipt, args.receipt)
        return 1

    budgets = _load_budgets()
    t_budgets = budgets.get("tests", {}) if isinstance(budgets.get("tests"), dict) else {}
    min_e2e = int(t_budgets.get("min_e2e_tests", 23))
    min_fw = int(t_budgets.get("min_agent_framework_tests", 12))

    entry_mod = _load_module("tfb_test_entry", REPO_ROOT / "test_file_browser.py")
    loader = unittest.TestLoader()
    suite = entry_mod.load_tests(loader, unittest.TestSuite(), "test_*.py")
    runner = unittest.TextTestRunner(stream=sys.stdout, verbosity=2, resultclass=_RecordingTestResult)
    result = runner.run(suite)
    assert isinstance(result, _RecordingTestResult)

    executed_set = set(result.executed_ids)
    ast_set = set(ast_ids)
    missing_ids = sorted(ast_set - executed_set)

    version_str = (REPO_ROOT / "VERSION").read_text("utf-8").strip() if (REPO_ROOT / "VERSION").is_file() else "0.0.0"
    require_fw = (REPO_ROOT / "tests" / "test_agent_framework.py").is_file() or _parse_semver(version_str) >= (2, 2, 2)

    test_failures: list[str] = []
    if not result.wasSuccessful():
        test_failures.append(f"unittest failures={len(result.failures)} errors={len(result.errors)}")
    if result.skipped:
        test_failures.append(f"skipped tests forbidden: {len(result.skipped)} skipped")
    if result.expectedFailures:
        test_failures.append(f"expectedFailures forbidden: {len(result.expectedFailures)}")
    if result.unexpectedSuccesses:
        test_failures.append(f"unexpectedSuccesses forbidden: {len(result.unexpectedSuccesses)}")
    if missing_ids:
        test_failures.append(f"AST-discovered tests did not execute: {missing_ids[:10]} (total missing: {len(missing_ids)})")
    if e2e_count < min_e2e:
        test_failures.append(f"E2E test floor violated: {e2e_count} < {min_e2e}")
    if require_fw and fw_count < min_fw:
        test_failures.append(f"Agent framework test floor violated: {fw_count} < {min_fw}")

    receipt["tests"] = {
        "ast_discovered": len(ast_ids),
        "executed": result.testsRun,
        "skipped": len(result.skipped),
        "failures": len(result.failures),
        "errors": len(result.errors),
        "expected_failures": len(result.expectedFailures),
        "unexpected_successes": len(result.unexpectedSuccesses),
        "missing_ast_ids": len(missing_ids),
        "e2e_count": e2e_count,
        "min_e2e_floor": min_e2e,
        "agent_framework_count": fw_count,
        "min_agent_framework_floor": min_fw,
        "agent_framework_floor_enforced": require_fw,
    }
    steps["unittest_full"] = not test_failures
    receipt["duration_s"] = round(time.monotonic() - started, 2)

    if test_failures:
        receipt["passed"] = False
        receipt["failure_reasons"] = test_failures
        _write_receipt(receipt, args.receipt)
        print("FAIL: verify.py --full failed:", file=sys.stderr)
        for reason in test_failures:
            print(f"  - {reason}", file=sys.stderr)
        return 1

    receipt["passed"] = True
    _write_receipt(receipt, args.receipt)
    print(
        f"OK: verify.py --full passed ({result.testsRun}/{len(ast_ids)} tests, 0 skipped, "
        f"e2e={e2e_count}>={min_e2e}, fw={fw_count}, {receipt['duration_s']}s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
