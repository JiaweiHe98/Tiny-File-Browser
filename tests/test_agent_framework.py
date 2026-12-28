"""Self-tests for Agent-First guardrails, integrity auditor, hooks, verify runner, and screenshot generator."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

from .helpers import REPO_ROOT


def _load_script(mod_name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


GUARDRAILS = _load_script("tfb_test_check_guardrails", "scripts/check_guardrails.py")
INTEGRITY = _load_script("tfb_test_check_test_integrity", "scripts/check_test_integrity.py")
VERIFY = _load_script("tfb_test_verify_script", "scripts/verify.py")


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=check,
    )


def _init_git_repo(repo: Path, branch: str = "main") -> None:
    _git(repo, "init", "-b", branch)
    _git(repo, "config", "user.name", "Test Runner")
    _git(repo, "config", "user.email", "test-runner@example.com")


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _copy_repo_snapshot(dst: Path, *, include_git: bool = True) -> None:
    """Copy repo files into dst (never symlinking scripts/) while symlinking node_modules."""
    skip_top = {".git", "node_modules", "__pycache__"}
    for entry in REPO_ROOT.iterdir():
        if entry.name in skip_top:
            continue
        target = dst / entry.name
        if entry.is_dir():
            shutil.copytree(
                entry,
                target,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "teamwork", "scratch"),
            )
        else:
            shutil.copy2(entry, target)
    nm_src = REPO_ROOT / "node_modules"
    if nm_src.is_dir():
        os.symlink(nm_src, dst / "node_modules")
    if include_git:
        _init_git_repo(dst, branch="dev")
        _git(dst, "add", ".")
        _git(dst, "commit", "-m", "initial snapshot")


def _commit_all(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _hooks_cmd(hooks_json: Path, event_key: str) -> list[str]:
    data = json.loads(hooks_json.read_text(encoding="utf-8"))
    spec = data["tfb-guardrails"]
    if event_key == "SessionStart":
        raw_cmd = spec["SessionStart"][0]["command"]
    else:
        raw_cmd = spec["PreToolUse"][0]["hooks"][0]["command"]
    return shlex.split(raw_cmd)


def _run_hook(repo_root: Path, event_key: str, payload: object) -> tuple[int, dict[str, object], str]:
    agents_dir = repo_root / ".agents"
    cmd = _hooks_cmd(agents_dir / "hooks.json", event_key)
    raw_in = payload if isinstance(payload, str) else json.dumps(payload)
    proc = subprocess.run(
        cmd,
        cwd=str(agents_dir),
        input=raw_in,
        capture_output=True,
        text=True,
        check=False,
    )
    out = json.loads(proc.stdout.strip())
    return proc.returncode, out, proc.stderr


def _png_dimensions(path: Path) -> tuple[int, int]:
    raw = path.read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        raise AssertionError(f"not a valid PNG file: {path}")
    width, height = struct.unpack(">II", raw[16:24])
    return width, height


class GuardrailsAuditorTests(unittest.TestCase):
    """Positive and negative tests for scripts/check_guardrails.py."""

    def test_guardrails_passes_on_real_repo_and_tolerates_missing_base_budgets(self) -> None:
        cmd1 = [sys.executable, "-BP", str(REPO_ROOT / "scripts" / "check_guardrails.py"), "--allow-unregistered-tests"]
        r1 = subprocess.run(cmd1, cwd=str(REPO_ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(r1.returncode, 0, r1.stderr or r1.stdout)

        cmd2 = [
            sys.executable,
            "-BP",
            str(REPO_ROOT / "scripts" / "check_guardrails.py"),
            "--base",
            "origin/main",
            "--allow-unregistered-tests",
        ]
        r2 = subprocess.run(cmd2, cwd=str(REPO_ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(r2.returncode, 0, r2.stderr or r2.stdout)

    def test_frontend_svg_allowlist_comment_regex_and_dialog_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            static_dir = REPO_ROOT / "src" / "tfb" / "static"
            manifest = json.loads((static_dir / "manifest.json").read_text(encoding="utf-8"))
            js_entries = manifest.get("js", [])
            self.assertTrue(js_entries, "manifest.json must list at least one JS module")
            for rel_js in js_entries:
                js_text = (static_dir / rel_js).read_text(encoding="utf-8")
                stripped_js = GUARDRAILS._strip_js_comments(js_text)
                self.assertIsNone(GUARDRAILS.NATIVE_DIALOG_RE.search(stripped_js), rel_js)
                self.assertIsNone(GUARDRAILS.SELECT_TAG_RE.search(stripped_js), rel_js)

            # Allowed W3C SVG namespace + comment/regex literal mentioning alert must pass
            _write(root / "src" / "tfb" / "static" / "index.html", '<svg xmlns="http://www.w3.org/2000/svg"></svg>')
            _write(
                root / "src" / "tfb" / "static" / "js" / "01-ok.js",
                'const rx = /a\\/b/; // window.alert("ignored")\nconst ns = "http://www.w3.org/2000/svg";\n',
            )
            errs_ok: list[str] = []
            GUARDRAILS._check_source_and_package_invariants(root, errs_ok)
            self.assertEqual(errs_ok, [])

            # String-embedded URL MUST NOT mask window.alert() on the same line
            _write(
                root / "src" / "tfb" / "static" / "js" / "02-bypass.js",
                'const ns = "http://www.w3.org/2000/svg"; window.alert("x");\n',
            )
            # External URL and native <select> must both be caught
            _write(root / "src" / "tfb" / "static" / "js" / "03-ext.js", 'const u = "https://cdn.example.com/a.js";\n')
            _write(root / "src" / "tfb" / "static" / "index.html", "<select><option>a</option></select>")
            errs_bad: list[str] = []
            GUARDRAILS._check_source_and_package_invariants(root, errs_bad)
            joined = "\n".join(errs_bad)
            self.assertIn("forbidden native dialog call", joined)
            self.assertIn("disallowed external URL", joined)
            self.assertIn("native <select> element is forbidden", joined)

    def test_markdown_code_span_link_scanning_and_stale_terms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "docs" / "README.md",
                "Example: `` `@[label](does-not-exist.md)` `` and `link [x](missing.md)`.\n",
            )
            errs_ok: list[str] = []
            GUARDRAILS._check_docs_links_and_stale_terms(root, errs_ok)
            self.assertEqual(errs_ok, [])

            _write(
                root / "docs" / "README.md",
                "Real [broken](missing-file.md)\nNon-English marker: \u4e2d\u6587\n",
            )
            _write(
                root / "docs" / "design.md",
                "Old asset app.css and ~36 KB budget.\n",
            )
            errs_bad: list[str] = []
            GUARDRAILS._check_docs_links_and_stale_terms(root, errs_bad)
            joined = "\n".join(errs_bad)
            self.assertIn("broken relative Markdown link 'missing-file.md'", joined)
            self.assertIn("banned stale term 'app.css'", joined)
            self.assertIn("banned stale term '~36 KB'", joined)
            self.assertIn("non-English CJK characters", joined)

    def test_module_catalog_rot_and_allow_unregistered_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_repo_snapshot(root, include_git=False)

            _write(root / "src" / "tfb" / "extra.py", "X = 1\n")
            _write(root / "src" / "tfb" / "static" / "js" / "99-extra.js", "const x = 1;\n")
            _write(root / "scripts" / "extra.py", "Y = 2\n")
            errs: list[str] = []
            GUARDRAILS._check_module_catalogs(root, allow_unregistered_tests=False, errors=errs)
            joined = "\n".join(errs)
            self.assertIn("src/tfb/AGENTS.md missing catalog entry for extra.py", joined)
            self.assertIn("neither in scripts/build.py MODULE_ORDER nor NON_BUNDLED_TFB_FILES", joined)
            self.assertIn("src/tfb/static/AGENTS.md missing catalog entry for js/99-extra.js", joined)
            self.assertIn("scripts/AGENTS.md missing catalog entry for extra.py", joined)

            # Reset rot, test brand-new test_*.py docstring + --allow-unregistered-tests
            (root / "src" / "tfb" / "extra.py").unlink()
            (root / "src" / "tfb" / "static" / "js" / "99-extra.js").unlink()
            (root / "scripts" / "extra.py").unlink()

            new_test = root / "tests" / "test_unregistered_demo.py"
            _write(new_test, "import unittest\n")
            errs_no_doc: list[str] = []
            GUARDRAILS._check_module_catalogs(root, allow_unregistered_tests=True, errors=errs_no_doc)
            self.assertTrue(any("missing non-empty module docstring" in e for e in errs_no_doc))

            _write(new_test, '"""Demo suite docstring."""\nimport unittest\n')
            errs_strict: list[str] = []
            GUARDRAILS._check_module_catalogs(root, allow_unregistered_tests=False, errors=errs_strict)
            self.assertTrue(any("tests/AGENTS.md missing catalog entry for test_unregistered_demo.py" in e for e in errs_strict))

            errs_allowed: list[str] = []
            GUARDRAILS._check_module_catalogs(root, allow_unregistered_tests=True, errors=errs_allowed)
            self.assertEqual(errs_allowed, [])

    def test_rules_frontmatter_flat_scan_includes_size_and_skills_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            budgets = {"agent_context": {"max_rule_bytes": 24000, "max_root_agents_bytes": 10000, "max_root_agents_lines": 160, "max_scoped_agents_bytes": 6000, "max_skill_lines": 500, "max_skill_bytes": 24000}}
            _write(root / "AGENTS.md", "# Tiny\n")
            _write(root / ".agents" / "rules" / "sub" / "nested.md", "---\ntrigger: always_on\n---\nbody\n")
            _write(root / ".agents" / "rules" / "bad-glob.md", "---\ntrigger: glob\nglobs: *.py\n---\nbody\n")
            _write(root / ".agents" / "rules" / "bad-trig.md", "---\ntrigger: bogus\n---\nbody\n")
            _write(root / ".agents" / "rules" / "bad-inc.md", "---\ntrigger: manual\n---\n@[x](missing.md)\n")
            _write(root / ".agents" / "rules" / "huge.md", "---\ntrigger: always_on\n---\n" + ("a" * 24100))

            r_errs: list[str] = []
            GUARDRAILS._check_rules_and_agents(root, budgets, r_errs)
            rj = "\n".join(r_errs)
            self.assertIn("missing required constitutional section/clause", rj)
            self.assertIn("nested directory forbidden under .agents/rules/", rj)
            self.assertIn("globs starting with '*' must be quoted", rj)
            self.assertIn("invalid trigger 'bogus'", rj)
            self.assertIn("broken @[label](path) include", rj)
            self.assertIn("exceeds 24000 B", rj)

            # Invalid SKILL.md cases
            _write(
                root / ".agents" / "skills" / "bad-skill" / "SKILL.md",
                "---\nname: wrong-name\ndescription: Use this skill to test.\n---\n" + ("line\n" * 505),
            )
            _write(
                root / ".agents" / "skills" / "big-skill" / "SKILL.md",
                "---\nname: big-skill\ndescription: Validates size limits.\n---\n" + ("x" * 24100),
            )
            s_errs: list[str] = []
            GUARDRAILS._check_skills(root, budgets, s_errs)
            sj = "\n".join(s_errs)
            self.assertIn("does not match directory 'bad-skill'", sj)
            self.assertIn("third person", sj)
            self.assertIn("must be < 500", sj)
            self.assertIn("must be <= 24000", sj)

    def test_banned_alternate_configs_legacy_workflows_local_overrides_and_teamwork_hygiene(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_repo_snapshot(root, include_git=True)

            _write(root / "GEMINI.md", "alt\n")
            _write(root / "CLAUDE.md", "alt\n")
            _write(root / "src" / "tfb" / ".agents" / "hooks.json", "{}\n")
            _write(root / ".agent" / "workflows.json", "{}\n")
            _write(root / "_agents" / "workflows-old" / "x.md", "old\n")
            _write(root / "_agent" / "workflows" / "y.md", "old\n")
            _write(root / ".agents" / "workflows-legacy" / "z.md", "old\n")
            _write(root / ".agents" / "hooks.local.json", "{}\n")
            _write(root / ".agents" / "rules.local.json", "{}\n")
            _write(root / ".agents" / "skills.local.json", "{}\n")
            _write(root / ".agents" / "teamwork" / "AGENTS.md", "bad\n")
            _write(root / ".agents" / "scratch" / "GEMINI.md", "bad\n")
            _write(root / ".gitignore", "__pycache__/\n")
            _write(root / ".agents" / "teamwork" / "tracked.txt", "leak\n")
            _git(root, "add", "-f", ".agents/teamwork/tracked.txt")

            errs: list[str] = []
            GUARDRAILS._check_completeness_and_bans(root, errs)
            joined = "\n".join(errs)
            for needle in (
                "GEMINI.md",
                "CLAUDE.md",
                "banned nested .agents directory: src/tfb/.agents",
                "banned alternate agent directory: .agent",
                "banned alternate agent directory: _agents",
                "banned alternate agent directory: _agent",
                "banned legacy workflow file: .agent/workflows.json",
                "banned legacy workflows directory: _agents/workflows-old",
                "banned legacy workflows directory: _agent/workflows",
                "banned legacy workflows directory: .agents/workflows-legacy",
                "banned local .agents config override: .agents/hooks.local.json",
                "banned local .agents config override: .agents/rules.local.json",
                "banned local .agents config override: .agents/skills.local.json",
                "banned AGENTS.md inside ephemeral directory: .agents/teamwork/AGENTS.md",
                "banned alternate agent config file: .agents/scratch/GEMINI.md",
                ".gitignore missing required hygiene entry: .agents/teamwork/",
                "tracked files found under .agents/teamwork/",
            ):
                self.assertIn(needle, joined)

    def test_stdlib_shadowing_non_tfb_src_package_json_and_test_sniffing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_repo_snapshot(root, include_git=False)

            # Shadowing across root, scripts/, src/, tests/ + non-tfb src entries
            for rel in ("json.py", "sitecustomize.py", "scripts/usercustomize.py", "src/json.py", "src/sitecustomize.py", "src/evil/mod.py", "tests/json.py", "tests/usercustomize.py"):
                _write(root / rel, "X = 1\n")

            # Runtime test sniffing, flat collision, and inconsistent import alias
            _write(root / "src" / "tfb" / "config.py", (root / "src" / "tfb" / "config.py").read_text("utf-8") + "\nimport unittest\nimport datetime as dt\nMARK = 'TESTBOUNDARY'\nCHECK = 'unittest' in __import__('sys').modules\n")
            _write(root / "src" / "tfb" / "fs.py", (root / "src" / "tfb" / "fs.py").read_text("utf-8") + "\nimport datetime as _dt\nAPP_NAME = 'dup'\n")

            # Hardened package.json violations
            _write(
                root / "package.json",
                json.dumps(
                    {
                        "name": "tiny-file-browser",
                        "dependencies": {"left-pad": "1.0.0"},
                        "devDependencies": {"esbuild": "0.27.0"},
                        "scripts": {"build": "python3 scripts/build.py", "postinstall": "echo pwn"},
                    }
                ),
            )

            errs: list[str] = []
            GUARDRAILS._check_source_and_package_invariants(root, errs)
            joined = "\n".join(errs)
            for needle in (
                "stdlib/startup-hook shadowing filename forbidden: json.py",
                "stdlib/startup-hook shadowing filename forbidden: sitecustomize.py",
                "stdlib/startup-hook shadowing filename forbidden: scripts/usercustomize.py",
                "stdlib/startup-hook shadowing filename forbidden: src/json.py",
                "stdlib/startup-hook shadowing filename forbidden: src/sitecustomize.py",
                "stdlib/startup-hook shadowing filename forbidden: tests/json.py",
                "stdlib/startup-hook shadowing filename forbidden: tests/usercustomize.py",
                "non-tfb entry directly under src/ is forbidden: src/evil",
                "test-harness import 'unittest' forbidden",
                "test-harness marker 'TESTBOUNDARY' forbidden",
                "sys.modules test sniffing forbidden",
                "flat bundle collision: 'APP_NAME'",
                "inconsistent stdlib import alias for 'datetime'",
                "runtime dependencies are forbidden",
                "devDependencies must be strictly",
                "banned npm install lifecycle script 'postinstall'",
                "must invoke 'python3 -BP'",
            ):
                self.assertIn(needle, joined)

    def test_budgets_waiver_delta_and_meta_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_repo_snapshot(root, include_git=True)
            base_sha = _git(root, "rev-parse", "HEAD").stdout.strip()

            budgets_p = root / "docs" / "architecture" / "budgets.json"
            budgets = json.loads(budgets_p.read_text("utf-8"))
            budgets["artifacts"]["shell_gzip_bytes"] += 1024
            budgets["tests"]["min_e2e_tests"] -= 1
            _write(budgets_p, json.dumps(budgets, indent=2))

            errs_unwaived: list[str] = []
            GUARDRAILS._check_version_budgets_and_waivers(root, base_sha, errs_unwaived)
            uj = "\n".join(errs_unwaived)
            self.assertIn("ceiling increased without budget-ceiling waiver: artifacts.shell_gzip_bytes", uj)
            self.assertIn("test floor decreased without budget-ceiling waiver: tests.min_e2e_tests", uj)

            _write(
                root / "docs" / "waivers.json",
                json.dumps(
                    {
                        "schema_version": 1,
                        "waivers": [
                            {
                                "id": "WAIVER-TEST-01",
                                "category": "budget-ceiling",
                                "targets": ["artifacts.shell_gzip_bytes", "tests.min_e2e_tests"],
                                "rationale": "Unit test fixture waiver.",
                                "replacement_coverage": "Verified by framework self-test.",
                                "approved_in_pr": "PR-1",
                            }
                        ],
                    }
                ),
            )
            errs_waived: list[str] = []
            GUARDRAILS._check_version_budgets_and_waivers(root, base_sha, errs_waived)
            self.assertEqual(errs_waived, [])

            # CI meta-integrity
            _write(root / ".github" / "workflows" / "ci.yml", "name: broken\n")
            ci_errs: list[str] = []
            GUARDRAILS._check_ci_meta_integrity(root, ci_errs)
            self.assertGreaterEqual(len(ci_errs), 5)

            # hooks.json invalid schema checks
            _write(root / ".agents" / "hooks.json", json.dumps({"hooks": []}))
            h_errs1: list[str] = []
            GUARDRAILS._check_hooks(root, h_errs1)
            self.assertTrue(any("Claude-style top-level 'hooks'" in e for e in h_errs1))

            _write(
                root / ".agents" / "hooks.json",
                json.dumps(
                    {
                        "tfb-guardrails": {
                            "enabled": False,
                            "SessionStart": [{"type": "command", "command": "python3 ../scripts/guard_hook.py"}],
                            "PreToolUse": [{"matcher": "write_file", "hooks": [{"type": "command", "command": "python3 -BP ../scripts/guard_hook.py"}]}],
                        }
                    }
                ),
            )
            h_errs2: list[str] = []
            GUARDRAILS._check_hooks(root, h_errs2)
            h2j = "\n".join(h_errs2)
            self.assertIn("must not be disabled", h2j)
            self.assertIn("must start with 'python3 -BP'", h2j)
            self.assertIn("missing explicit '--event pre-tool-use'", h2j)
            self.assertIn("PreToolUse matcher missing tools", h2j)

    def test_static_manifest_guardrail_checks_schema_orphans_and_loaders(self) -> None:
        errs_ok: list[str] = []
        GUARDRAILS._check_static_manifest(REPO_ROOT, errs_ok)
        self.assertEqual(errs_ok, [])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = root / "src" / "tfb" / "static" / "manifest.json"
            _write(manifest_path, "{not-json")
            errs_json: list[str] = []
            GUARDRAILS._check_static_manifest(root, errs_json)
            self.assertTrue(any("invalid JSON" in e for e in errs_json))

            _write(manifest_path, json.dumps({"schema_version": 2, "css": [], "js": []}))
            errs_ver: list[str] = []
            GUARDRAILS._check_static_manifest(root, errs_ver)
            self.assertTrue(any("schema_version == 1" in e for e in errs_ver))

            _write(root / "src" / "tfb" / "static" / "js" / "a.js", "const a = 1;\n")
            _write(root / "src" / "tfb" / "static" / "js" / "orphan.js", "const o = 1;\n")
            _write(root / "scripts" / "build.py", "# loader without manifest reference\n")
            _write(root / "src" / "tfb" / "assets.py", "# loader without manifest reference\n")
            _write(
                manifest_path,
                json.dumps(
                    {
                        "schema_version": 1,
                        "css": [],
                        "js": ["js/../evil.js", "js/a.js", "js/a.js", "js/missing.js"],
                    }
                ),
            )
            errs_bad: list[str] = []
            GUARDRAILS._check_static_manifest(root, errs_bad)
            joined = "\n".join(errs_bad)
            for needle in (
                "'css' must be a non-empty list",
                "invalid js entry 'js/../evil.js'",
                "duplicate js entry 'js/a.js'",
                "missing js file 'js/missing.js'",
                "orphan js file not listed in manifest: js/orphan.js",
                "scripts/build.py: must load static asset order from manifest.json",
                "src/tfb/assets.py: must load static asset order from manifest.json",
            ):
                self.assertIn(needle, joined)

    def test_js_forward_ref_duplicate_fn_and_required_manifest_guardrails(self) -> None:
        errs_real: list[str] = []
        GUARDRAILS._check_js_forward_refs(REPO_ROOT, errs_real)
        self.assertEqual(errs_real, [])
        self.assertIn("src/tfb/static/manifest.json", GUARDRAILS.REQUIRED_FILES)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            static_dir = root / "src" / "tfb" / "static"
            _write(static_dir / "css" / "a.css", "body{}\n")
            _write(
                static_dir / "manifest.json",
                json.dumps({"schema_version": 1, "css": ["css/a.css"], "js": ["js/a.js", "js/b.js"]}),
            )

            # Positive: clean order, backward calls, comments/strings/templates, and member calls
            _write(
                static_dir / "js" / "a.js",
                "function earlyFn() { return 1; }\n"
                "// laterFn() in line comment\n"
                "/* laterAsyncFn() in block comment */\n"
                'const s1 = "laterFn(\\"quoted\\")";\n'
                "const s2 = 'laterAsyncFn()';\n"
                "const s3 = `laterFn() ${'laterAsyncFn()'}`;\n"
                "obj.laterFn();\n"
                "foo.bar.laterAsyncFn();\n",
            )
            _write(
                static_dir / "js" / "b.js",
                "function laterFn() { return earlyFn(); }\n"
                "async function laterAsyncFn() { return laterFn(); }\n",
            )
            errs_clean: list[str] = []
            GUARDRAILS._check_js_forward_refs(root, errs_clean)
            self.assertEqual(errs_clean, [])

            # Negative: sync/async forward refs and duplicate top-level JS function
            _write(
                static_dir / "js" / "a.js",
                "function dupFn() { return 1; }\n"
                "laterFn();\n"
                "laterAsyncFn();\n",
            )
            _write(
                static_dir / "js" / "b.js",
                "function laterFn() { return 2; }\n"
                "async function laterAsyncFn() { return 3; }\n"
                "async function dupFn() { return 4; }\n",
            )
            errs_bad: list[str] = []
            GUARDRAILS._check_js_forward_refs(root, errs_bad)
            joined = "\n".join(errs_bad)
            for needle in (
                "src/tfb/static/js/a.js: cross-file JS forward reference to laterFn() (defined later in src/tfb/static/js/b.js)",
                "src/tfb/static/js/a.js: cross-file JS forward reference to laterAsyncFn() (defined later in src/tfb/static/js/b.js)",
                "duplicate top-level JS function dupFn() in js/a.js and js/b.js",
            ):
                self.assertIn(needle, joined)

        # Negative: missing required src/tfb/static/manifest.json rejected by guardrails and build.py
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp)
            _copy_repo_snapshot(snap, include_git=False)
            (snap / "src" / "tfb" / "static" / "manifest.json").unlink()
            errs_missing: list[str] = []
            GUARDRAILS._check_completeness_and_bans(snap, errs_missing)
            self.assertIn("missing required framework file: src/tfb/static/manifest.json", errs_missing)

            build_mod = _load_script("tfb_test_build_script", "scripts/build.py")
            with self.assertRaises(RuntimeError) as ctx:
                build_mod.load_static_manifest(snap / "src" / "tfb" / "static")
            self.assertIn("missing static manifest", str(ctx.exception))

    def test_budget_waiver_max_and_min_value_bounds(self) -> None:
        real_waivers = json.loads((REPO_ROOT / "docs" / "waivers.json").read_text("utf-8"))
        w_errs_real: list[str] = []
        valid_real = GUARDRAILS._validate_waivers_data(real_waivers, w_errs_real, "docs/waivers.json")
        self.assertEqual(w_errs_real, [])
        self.assertTrue(any(w.get("id") == "WAIVER-v2.2.4-01" for w in valid_real))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_repo_snapshot(root, include_git=True)
            base_sha = _git(root, "rev-parse", "HEAD").stdout.strip()
            budgets_p = root / "docs" / "architecture" / "budgets.json"
            base_budgets = json.loads(budgets_p.read_text("utf-8"))
            waivers_p = root / "docs" / "waivers.json"

            # max_values allows <= limit, rejects > limit
            new_b = json.loads(json.dumps(base_budgets))
            new_b["artifacts"]["shell_gzip_bytes"] = int(base_budgets["artifacts"]["shell_gzip_bytes"]) + 100
            new_b["tests"]["min_e2e_tests"] = int(base_budgets["tests"]["min_e2e_tests"]) - 1
            _write(budgets_p, json.dumps(new_b, indent=2))
            _write(
                waivers_p,
                json.dumps(
                    {
                        "schema_version": 1,
                        "waivers": [
                            {
                                "id": "WAIVER-BOUND-OK",
                                "category": "budget-ceiling",
                                "targets": ["artifacts.shell_gzip_bytes", "tests.min_e2e_tests"],
                                "max_values": {"artifacts.shell_gzip_bytes": new_b["artifacts"]["shell_gzip_bytes"]},
                                "min_values": {"tests.min_e2e_tests": new_b["tests"]["min_e2e_tests"]},
                                "rationale": "Exact bound test.",
                                "replacement_coverage": "Framework self-test.",
                                "approved_in_pr": "PR-BOUND",
                            }
                        ],
                    }
                ),
            )
            errs_ok: list[str] = []
            GUARDRAILS._check_version_budgets_and_waivers(root, base_sha, errs_ok)
            self.assertEqual(errs_ok, [])

            over_b = json.loads(json.dumps(new_b))
            over_b["artifacts"]["shell_gzip_bytes"] += 1
            over_b["tests"]["min_e2e_tests"] -= 1
            _write(budgets_p, json.dumps(over_b, indent=2))
            errs_over: list[str] = []
            GUARDRAILS._check_version_budgets_and_waivers(root, base_sha, errs_over)
            joined_over = "\n".join(errs_over)
            self.assertIn("artifacts.shell_gzip_bytes", joined_over)
            self.assertIn("tests.min_e2e_tests", joined_over)

            # Invalid waiver bound shapes & non-budget-ceiling categories rejected
            bad_cases = [
                {
                    "id": "W-NON-BUDGET",
                    "category": "test-deletion",
                    "targets": ["tests/test_x.py::C.test_a"],
                    "max_values": {"artifacts.shell_gzip_bytes": 100},
                    "rationale": "bad cat",
                    "replacement_coverage": "none",
                    "approved_in_pr": "PR-X",
                },
                {
                    "id": "W-EMPTY",
                    "category": "budget-ceiling",
                    "targets": ["artifacts.shell_gzip_bytes"],
                    "max_values": {},
                    "rationale": "empty",
                    "replacement_coverage": "none",
                    "approved_in_pr": "PR-X",
                },
                {
                    "id": "W-BAD-KV",
                    "category": "budget-ceiling",
                    "targets": ["artifacts.shell_gzip_bytes"],
                    "max_values": {"": 100, "a": True, "b": 0, "c": -5},
                    "rationale": "bad kv",
                    "replacement_coverage": "none",
                    "approved_in_pr": "PR-X",
                },
                {
                    "id": "W-BAD-MIN",
                    "category": "budget-ceiling",
                    "targets": ["tests.min_e2e_tests"],
                    "min_values": {"tests.min_e2e_tests": 0},
                    "rationale": "zero min",
                    "replacement_coverage": "none",
                    "approved_in_pr": "PR-X",
                },
            ]
            bad_errs: list[str] = []
            GUARDRAILS._validate_waivers_data({"schema_version": 1, "waivers": bad_cases}, bad_errs, "bad.json")
            bj = "\n".join(bad_errs)
            self.assertIn("only allowed for budget-ceiling waivers", bj)
            self.assertIn("must be a non-empty object", bj)
            self.assertIn("keys must be non-empty strings", bj)
            self.assertIn("['a'] must be a positive int", bj)
            self.assertIn("['b'] must be a positive int", bj)
            self.assertIn("['c'] must be a positive int", bj)
            self.assertIn("min_values['tests.min_e2e_tests'] must be a positive int", bj)


class TestIntegrityAuditorTests(unittest.TestCase):
    """Comprehensive tests for all 5 modes of scripts/check_test_integrity.py."""

    def test_static_mode_rejects_anti_shortcuts_and_preserves_false_positive_regressions(self) -> None:
        bad_src = """
import time
import unittest
from unittest import mock

def load_tests(loader, tests, pattern):
    return tests

class FakeTests(unittest.TestCase):
    @unittest.skip("nope")
    def test_skipped(self):
        self.assertEqual(1, 2)

    @unittest.expectedFailure
    def test_xfail(self):
        self.assertEqual(1, 2)

    @unittest.skipUnless(True, "unallowlisted reason")
    def test_skip_unless(self):
        self.assertEqual(1, 2)

    def test_empty(self):
        pass

    def test_no_assert(self):
        x = 1 + 1

    def test_early_return(self):
        return
        self.assertEqual(1, 1)

    def test_const_false(self):
        if False:
            self.assertEqual(1, 2)

    def test_tautology(self):
        self.assertTrue(True)
        self.assertFalse(False)
        self.assertEqual(len("a"), len("a"))

    def test_swallowed(self):
        try:
            self.assertEqual(1, 1)
        except Exception:
            pass

    def test_bad_mocks_and_e2e_sleep(self):
        time.sleep(0.01)
        mock.patch("mod._check_auth")
        mock.patch.object(object, "sync_playwright")
        setattr(object, "resolve_entry_path", None)
        obj.do_GET = lambda: None
        self._open_page(viewport=(1280, 800), allow_console_errors=True)
        self._open_page((1280, 800), "light", True)

    def test_dup(self):
        self.assertEqual(1, 2)

    def test_dup(self):
        self.assertEqual(2, 3)

class FakeTests(unittest.TestCase):
    def test_other(self):
        self.assertEqual(1, 2)
"""
        errs: list[str] = []
        INTEGRITY._check_static_test_file("tests/test_e2e_fake.py", bad_src, errs)
        joined = "\n".join(errs)
        for needle in (
            "module-level def load_tests is forbidden",
            "duplicate test method FakeTests.test_dup",
            "duplicate top-level class definition 'FakeTests'",
            "banned unconditional skip/expectedFailure",
            "unallowlisted skip guard",
            "empty/no-op test stub",
            "test method lacks assertions",
            "direct early return inside test method",
            "constant-false guard inside test method",
            "tautological assertTrue(True)",
            "tautological assertFalse(False)",
            "tautological assertEqual(x, x)",
            "swallowed exception with no-op body",
            "arbitrary time.sleep() forbidden inside E2E test_* method",
            "forbidden mock.patch target",
            "forbidden mock.patch.object target attribute",
            "forbidden setattr target attribute",
            "forbidden attribute rebinding",
            "unreviewed allow_console_errors=True call",
        ):
            self.assertIn(needle, joined)

        # False-positive regression checks
        good_src = """
import unittest
from unittest import mock

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

def _drain_stream(stream):
    try:
        for _ in stream:
            pass
    except (OSError, ValueError):
        pass

class GoodE2ETests(unittest.TestCase):
    def _open_page(self, *, allow_console_errors=False):
        page = object()
        page.on("pageerror", lambda e: e)
        page.on("console", lambda e: e)
        page.on("dialog", lambda e: e)
        return page

    def test_nested_return_and_pw_wait_and_setup_spy(self):
        def inner():
            return 42
        with mock.patch.object(object, "setup", autospec=True):
            page = self._open_page()
            page.wait_for_selector("#ok")
        expect(inner())
"""
        good_errs: list[str] = []
        INTEGRITY._check_static_test_file("tests/test_e2e_good.py", good_src, good_errs)
        # GoodE2ETests is not named BrowserE2EAndIntegrationTests, so expect zero errors
        self.assertEqual(good_errs, [])

    def test_dev_diff_and_3dot_test_diff_with_waivers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            origin = base_dir / "origin.git"
            _git(base_dir, "init", "--bare", "-b", "main", str(origin))
            repo = base_dir / "repo"
            repo.mkdir()
            _init_git_repo(repo, branch="main")
            _write(repo / "test_file_browser.py", 'def load_tests(loader, tests, pattern):\n    return loader.discover("tests", pattern="test_*.py")\n')
            _write(repo / "src" / "tfb" / "app.py", "V = 1\n")
            _write(
                repo / "tests" / "test_sample.py",
                '"""Sample."""\nimport unittest\nclass SampleTests(unittest.TestCase):\n'
                "    def test_auth(self):\n        self.assertEqual(401, 401 + 0)\n"
                "    def test_keep(self):\n        self.assertEqual(1 + 1, 2)\n",
            )
            _write(repo / "docs" / "waivers.json", json.dumps({"schema_version": 1, "waivers": []}))
            _commit_all(repo, "init")
            _git(repo, "remote", "add", "origin", str(origin))
            _git(repo, "push", "-u", "origin", "main")
            _git(repo, "checkout", "-b", "dev")
            _write(repo / "src" / "tfb" / "app.py", "V = 2\n")
            _commit_all(repo, "dev runtime change")
            _git(repo, "push", "-u", "origin", "dev")
            _git(repo, "fetch", "origin")

            # Clean dev-diff passes
            self.assertEqual(INTEGRITY.run_mode(repo, "dev-diff", "origin/main", None), [])

            # Branch test from dev, advance origin/dev -> 3-dot test-diff stays green
            _git(repo, "checkout", "-b", "test", "origin/dev")
            _write(
                repo / "tests" / "test_sample.py",
                '"""Sample."""\nimport unittest\nclass SampleTests(unittest.TestCase):\n'
                "    def test_auth(self):\n        self.assertEqual(401, 401 + 0)\n"
                "    def test_keep(self):\n        self.assertEqual(1 + 1, 2)\n"
                "    def test_added(self):\n        self.assertEqual(2 + 2, 4)\n",
            )
            _commit_all(repo, "add test")
            test_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
            _git(repo, "checkout", "dev")
            _write(repo / "src" / "tfb" / "app.py", "V = 3\n")
            _commit_all(repo, "advance dev")
            _git(repo, "push", "origin", "dev")
            _git(repo, "fetch", "origin")
            _git(repo, "checkout", "test")
            self.assertEqual(INTEGRITY.run_mode(repo, "test-diff", "origin/dev", test_sha), [])

            # Editing src/tfb/ or tests/AGENTS.md on test fails test-diff
            _write(repo / "src" / "tfb" / "app.py", "V = 999\n")
            _write(repo / "tests" / "AGENTS.md", "# tampered\n")
            td_errs = INTEGRITY.run_mode(repo, "test-diff", "origin/dev", None)
            self.assertTrue(any("forbidden edits found" in e for e in td_errs))
            (repo / "tests" / "AGENTS.md").unlink()
            _git(repo, "checkout", "--", "src/tfb/app.py")

            # Unwaived test deletion, new skip, removed/widened 401/403 assertion fail
            _write(
                repo / "tests" / "test_sample.py",
                '"""Sample."""\nimport unittest\nclass SampleTests(unittest.TestCase):\n'
                "    @unittest.skipIf(True, 'bad')\n"
                "    def test_auth(self):\n        self.assertIn(200, (200, 401))\n",
            )
            reg_errs = "\n".join(INTEGRITY.run_mode(repo, "test-diff", "origin/dev", None))
            self.assertIn("unwaived deleted/renamed test method", reg_errs)
            self.assertIn("newly added skip detected", reg_errs)
            self.assertIn("removed 401/403 security assertion", reg_errs)
            self.assertIn("widened 401/403 assertion", reg_errs)

            # Valid test-deletion waiver allows deletion cleanly
            _write(
                repo / "docs" / "waivers.json",
                json.dumps(
                    {
                        "schema_version": 1,
                        "waivers": [
                            {
                                "id": "WAIVER-DEL-1",
                                "category": "test-deletion",
                                "targets": ["tests/test_sample.py::SampleTests.test_keep"],
                                "rationale": "Consolidated.",
                                "replacement_coverage": "SampleTests.test_auth",
                                "approved_in_pr": "PR-2",
                            }
                        ],
                    }
                ),
            )
            _write(
                repo / "tests" / "test_sample.py",
                '"""Sample."""\nimport unittest\nclass SampleTests(unittest.TestCase):\n'
                "    def test_auth(self):\n        self.assertEqual(401, 401 + 0)\n",
            )
            waivers, w_errs = INTEGRITY._load_waivers(repo)
            self.assertEqual(w_errs, [])
            cmp_errs: list[str] = []
            INTEGRITY._compare_test_regression(repo, "origin/dev", "HEAD", ["tests/test_sample.py"], waivers, cmp_errs)
            self.assertEqual(cmp_errs, [])

            # Rogue dev touching tests fails dev-diff
            _git(repo, "checkout", "--", "tests/test_sample.py", "docs/waivers.json")
            _git(repo, "checkout", "dev")
            _write(repo / "tests" / "test_sample.py", '"""Rogue."""\n')
            dd_errs = INTEGRITY.run_mode(repo, "dev-diff", "origin/main", None)
            self.assertTrue(any("dev-diff forbids editing Test-Code Paths" in e for e in dd_errs))

    def test_dev_provenance_valid_merge_vs_rogue_spoofed_and_evil_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            origin = base_dir / "origin.git"
            _git(base_dir, "init", "--bare", "-b", "main", str(origin))
            repo = base_dir / "repo"
            repo.mkdir()
            _init_git_repo(repo, branch="main")
            _write(repo / "test_file_browser.py", 'def load_tests(loader, tests, pattern):\n    return loader.discover("tests", pattern="test_*.py")\n')
            _write(repo / "src" / "app.py", "V = 1\n")
            _write(repo / "tests" / "test_a.py", '"""A."""\nimport unittest\nclass ATests(unittest.TestCase):\n    def test_one(self):\n        self.assertEqual(1 + 1, 2)\n')
            _write(repo / "docs" / "waivers.json", json.dumps({"schema_version": 1, "waivers": []}))
            _commit_all(repo, "main init")
            _git(repo, "remote", "add", "origin", str(origin))
            _git(repo, "push", "-u", "origin", "main")
            _git(repo, "checkout", "-b", "dev")
            _git(repo, "push", "-u", "origin", "dev")
            _git(repo, "fetch", "origin")

            # Clean dev runtime commit passes dev-provenance
            _write(repo / "src" / "app.py", "V = 2\n")
            clean_dev_sha = _commit_all(repo, "dev change")
            _git(repo, "push", "origin", "dev")
            _git(repo, "fetch", "origin")
            self.assertEqual(INTEGRITY.run_mode(repo, "dev-provenance", "origin/main", clean_dev_sha), [])

            # Clean --no-ff test -> dev merge passes
            _git(repo, "checkout", "-b", "test", "origin/dev")
            _write(repo / "tests" / "test_a.py", '"""A."""\nimport unittest\nclass ATests(unittest.TestCase):\n    def test_one(self):\n        self.assertEqual(1 + 1, 2)\n    def test_two(self):\n        self.assertEqual(2 + 2, 4)\n')
            _commit_all(repo, "test addition")
            _git(repo, "push", "-u", "origin", "test")
            _git(repo, "fetch", "origin")
            _git(repo, "checkout", "dev")
            _git(repo, "merge", "--no-ff", "--no-edit", "test")
            self.assertEqual(INTEGRITY.run_mode(repo, "dev-provenance", "origin/main", None), [])

            # Rogue non-merge commit on dev touching tests fails
            _git(repo, "checkout", "-b", "rogue-dev", clean_dev_sha)
            _write(repo / "tests" / "test_a.py", '"""A."""\nimport unittest\nclass ATests(unittest.TestCase):\n    def test_one(self):\n        self.assertEqual(1 + 2, 3)\n')
            _commit_all(repo, "rogue test edit")
            rogue_errs = "\n".join(INTEGRITY.run_mode(repo, "dev-provenance", "origin/main", None))
            self.assertIn("non-merge commit", rogue_errs)

            # Spoofed local side-branch merge (not ancestor of origin/test) fails
            _git(repo, "checkout", "-b", "spoof-side", clean_dev_sha)
            _write(repo / "tests" / "test_a.py", '"""A."""\nimport unittest\nclass ATests(unittest.TestCase):\n    def test_one(self):\n        self.assertEqual(1 + 1, 2)\n    def test_spoof(self):\n        self.assertEqual(3 + 3, 6)\n')
            _commit_all(repo, "spoof test")
            _git(repo, "checkout", "-b", "spoof-dev", clean_dev_sha)
            _git(repo, "merge", "--no-ff", "--no-edit", "spoof-side")
            spoof_errs = "\n".join(INTEGRITY.run_mode(repo, "dev-provenance", "origin/main", None))
            self.assertIn("spoofed merge commit", spoof_errs)

            # Evil merge altering tests relative to ^2 fails
            _git(repo, "checkout", "-b", "evil-dev", clean_dev_sha)
            _git(repo, "merge", "--no-ff", "--no-commit", "origin/test")
            _write(repo / "tests" / "test_a.py", '"""A."""\nimport unittest\nclass ATests(unittest.TestCase):\n    def test_one(self):\n        self.assertEqual(1 + 1, 2)\n    def test_two(self):\n        self.assertEqual(2 + 2, 4)\n    def test_evil(self):\n        self.assertEqual(9, 9 + 0)\n')
            _commit_all(repo, "evil merge")
            evil_errs = "\n".join(INTEGRITY.run_mode(repo, "dev-provenance", "origin/main", None))
            self.assertIn("evil merge commit", evil_errs)

    def test_synthetic_pr_merge_rejection_without_head_and_acceptance_with_head(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo, branch="main")
            _write(repo / "README.md", "init\n")
            _write(repo / "test_file_browser.py", 'def load_tests(loader, tests, pattern):\n    return loader.discover("tests", pattern="test_*.py")\n')
            base_sha = _commit_all(repo, "init")
            _write(repo / "README.md", "real\n")
            real_sha = _commit_all(repo, "real commit")
            _git(repo, "commit", "--allow-empty", "-m", "Merge 1111111 into 2222222")

            errs_no_head = INTEGRITY.run_mode(repo, "dev-diff", base_sha, None)
            self.assertTrue(any("synthetic PR merge commit" in e for e in errs_no_head))

            errs_with_head = INTEGRITY.run_mode(repo, "dev-diff", base_sha, real_sha)
            self.assertEqual(errs_with_head, [])

    def test_governance_audit_per_commit_isolation_side_branch_evil_merge_and_test_zero_gov(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            origin = base_dir / "origin.git"
            _git(base_dir, "init", "--bare", "-b", "main", str(origin))
            repo = base_dir / "repo"
            repo.mkdir()
            _init_git_repo(repo, branch="main")
            _write(repo / "src" / "tfb" / "app.py", "V = 1\n")
            _write(repo / "scripts" / "tool.py", "T = 1\n")
            _write(repo / "docs" / "waivers.json", json.dumps({"schema_version": 1, "waivers": []}))
            _commit_all(repo, "init")
            _git(repo, "remote", "add", "origin", str(origin))
            _git(repo, "push", "-u", "origin", "main")
            _git(repo, "checkout", "-b", "dev")
            _git(repo, "push", "-u", "origin", "dev")
            _git(repo, "fetch", "origin")

            # Separate Governance commit + separate Dev runtime commit passes
            _write(repo / "scripts" / "tool.py", "T = 2\n")
            _commit_all(repo, "governance only")
            _write(repo / "src" / "tfb" / "app.py", "V = 2\n")
            sep_sha = _commit_all(repo, "runtime only")
            _git(repo, "push", "origin", "dev")
            _git(repo, "fetch", "origin")
            self.assertEqual(INTEGRITY.run_mode(repo, "governance-audit", "origin/main", sep_sha), [])

            # Single mixed commit fails
            _git(repo, "checkout", "-b", "mixed", "origin/main")
            _write(repo / "scripts" / "tool.py", "T = 3\n")
            _write(repo / "src" / "tfb" / "app.py", "V = 3\n")
            mixed_sha = _commit_all(repo, "mixed commit")
            m_errs = "\n".join(INTEGRITY.run_mode(repo, "governance-audit", "origin/main", mixed_sha))
            self.assertIn("mixes Governance-Protected", m_errs)

            # Side-branch mixed commit merged into dev fails
            _git(repo, "checkout", "-b", "dev-side-merge", "origin/main")
            _git(repo, "merge", "--no-ff", "--no-edit", "mixed")
            sb_errs = "\n".join(INTEGRITY.run_mode(repo, "governance-audit", "origin/main", None))
            self.assertIn("mixes Governance-Protected", sb_errs)

            # Evil non-test merge introducing both Governance + runtime delta relative to BOTH parents fails
            _git(repo, "checkout", "-b", "side-clean", "origin/main")
            _write(repo / "README.md", "side\n")
            _commit_all(repo, "side readme")
            _git(repo, "checkout", "-b", "dev-evil", "origin/main")
            _git(repo, "merge", "--no-ff", "--no-commit", "side-clean")
            _write(repo / "scripts" / "tool.py", "T = 9\n")
            _write(repo / "src" / "tfb" / "app.py", "V = 9\n")
            _commit_all(repo, "evil mixed merge")
            ev_errs = "\n".join(INTEGRITY.run_mode(repo, "governance-audit", "origin/main", None))
            self.assertIn("evil merge commit", ev_errs)

            # test branch forbids ANY Governance edit relative to origin/dev
            _git(repo, "checkout", "-b", "test", "origin/dev")
            _write(repo / "scripts" / "tool.py", "T = 42\n")
            t_errs = "\n".join(INTEGRITY.run_mode(repo, "governance-audit", "origin/dev", None))
            self.assertIn("test branch forbids Governance-Protected edits", t_errs)

    def test_manifest_runtime_classification_and_e2e_base_hooks(self) -> None:
        self.assertTrue(INTEGRITY.is_runtime_source_path("src/tfb/static/manifest.json"))
        self.assertTrue(INTEGRITY.is_dev_path("src/tfb/static/manifest.json"))
        self.assertFalse(INTEGRITY.is_governance_path("src/tfb/static/manifest.json"))
        self.assertFalse(INTEGRITY.is_test_code_path("src/tfb/static/manifest.json"))

        self.assertIn(
            ("tests/e2e_harness.py", "E2EBaseCase", "playwright is not installed"),
            INTEGRITY.LEGACY_SKIP_ALLOWLIST,
        )

        bad_harness = (
            "import unittest\n"
            "class E2EBaseCase(unittest.TestCase):\n"
            "    def _open_page(self):\n"
            "        page.on('pageerror', lambda e: None)\n"
            "        page.on('console', lambda m: None)\n"
        )
        errs_bad: list[str] = []
        INTEGRITY._check_static_test_file("tests/e2e_harness.py", bad_harness, errs_bad)
        self.assertTrue(
            any("E2EBaseCase._open_page must keep pageerror, console, and dialog listeners" in e for e in errs_bad),
            errs_bad,
        )

        good_harness = (
            "import unittest\n"
            "class E2EBaseCase(unittest.TestCase):\n"
            "    def _open_page(self):\n"
            "        page.on('pageerror', lambda e: None)\n"
            "        page.on('console', lambda m: None)\n"
            "        page.on('dialog', lambda d: None)\n"
        )
        errs_good: list[str] = []
        INTEGRITY._check_static_test_file("tests/e2e_harness.py", good_harness, errs_good)
        self.assertFalse(
            any("E2EBaseCase._open_page" in e for e in errs_good),
            errs_good,
        )


class GuardHookLiveTests(unittest.TestCase):
    """Live execution tests for .agents/hooks.json invoking python3 -BP ../scripts/guard_hook.py."""

    def test_hooks_live_session_start_and_crash_fail_closed(self) -> None:
        rc, out, _err = _run_hook(REPO_ROOT, "SessionStart", {"hookEventName": "SessionStart"})
        self.assertEqual(rc, 0)
        self.assertIn("injectSteps", out)
        steps = out["injectSteps"]
        assert isinstance(steps, list)
        self.assertIn("active branch=", steps[0]["systemMessage"]["systemMessage"])

        rc_bad_ss, out_bad_ss, _ = _run_hook(REPO_ROOT, "SessionStart", "{invalid json")
        self.assertEqual(rc_bad_ss, 0)
        self.assertIn("injectSteps", out_bad_ss)

        rc_bad_pt, out_bad_pt, _ = _run_hook(REPO_ROOT, "PreToolUse", "{invalid json")
        self.assertEqual(rc_bad_pt, 0)
        self.assertEqual(out_bad_pt.get("decision"), "deny")
        self.assertIn("guard_hook internal error", str(out_bad_pt.get("reason", "")))

    def test_hooks_live_relative_paths_dual_tools_ephemeral_and_banned_configs(self) -> None:
        # Relative path resolved against payload cwd (NOT hook cwd .agents/)
        rc, out, _ = _run_hook(
            REPO_ROOT,
            "PreToolUse",
            {"cwd": str(REPO_ROOT), "toolCall": {"name": "write_file", "args": {"Path": "file_browser.py"}}},
        )
        self.assertEqual(rc, 0)
        self.assertEqual(out.get("decision"), "deny")

        rc_sub, out_sub, _ = _run_hook(
            REPO_ROOT,
            "PreToolUse",
            {"cwd": str(REPO_ROOT / "src" / "tfb"), "toolCall": {"name": "edit_file", "args": {"Path": "../../file_browser.py"}}},
        )
        self.assertEqual(rc_sub, 0)
        self.assertEqual(out_sub.get("decision"), "deny")

        # Dual-generation write tools all enforce bans
        for tool_name, arg_key in (
            ("write_file", "Path"),
            ("edit_file", "Path"),
            ("delete_file", "Path"),
            ("write_to_file", "TargetFile"),
            ("replace_file_content", "TargetFile"),
            ("multi_replace_file_content", "TargetFile"),
        ):
            r_t, o_t, _ = _run_hook(
                REPO_ROOT,
                "PreToolUse",
                {"cwd": str(REPO_ROOT), "toolCall": {"name": tool_name, "args": {arg_key: "file_browser.py"}}},
            )
            self.assertEqual(r_t, 0)
            self.assertEqual(o_t.get("decision"), "deny", f"{tool_name} must deny file_browser.py")

        # Ephemeral passthrough vs banned instruction/config files inside teamwork/scratch, nested .agents/, *.local.json
        for ok_rel in (".agents/teamwork/notes.md", ".agents/scratch/tmp.txt"):
            r_ok, o_ok, _ = _run_hook(
                REPO_ROOT,
                "PreToolUse",
                {"cwd": str(REPO_ROOT), "toolCall": {"name": "write_file", "args": {"Path": ok_rel}}},
            )
            self.assertEqual(r_ok, 0)
            self.assertEqual(o_ok.get("decision"), "allow", f"expected allow for {ok_rel}")

        for denied_rel in (
            ".agents/teamwork/AGENTS.md",
            ".agents/teamwork/GEMINI.md",
            ".agents/teamwork/CLAUDE.md",
            ".agents/scratch/AGENTS.md",
            "src/tfb/.agents/hooks.json",
            "tests/.agents/hooks.json",
            ".agents/hooks.local.json",
            ".agents/rules.local.json",
            ".agents/skills.local.json",
            "GEMINI.md",
            "CLAUDE.md",
        ):
            r_d, o_d, _ = _run_hook(
                REPO_ROOT,
                "PreToolUse",
                {"cwd": str(REPO_ROOT), "toolCall": {"name": "write_file", "args": {"Path": denied_rel}}},
            )
            self.assertEqual(r_d, 0)
            self.assertEqual(o_d.get("decision"), "deny", f"expected deny for {denied_rel}")

    def test_hooks_live_branch_decisions_across_main_dev_test(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo, branch="main")
            shutil.copy2(REPO_ROOT / ".agents" / "hooks.json", _write(repo / ".agents" / "hooks.json", "").parent / "hooks.json")
            _write(repo / "scripts" / "guard_hook.py", (REPO_ROOT / "scripts" / "guard_hook.py").read_text("utf-8"))
            _write(repo / "src" / "tfb" / "app.py", "X = 1\n")
            _write(repo / "tests" / "test_x.py", '"""X."""\n')
            _commit_all(repo, "init")

            # main: edits, commit, build, screenshots denied
            for payload, exp in (
                ({"cwd": str(repo), "toolCall": {"name": "edit_file", "args": {"Path": "src/tfb/app.py"}}}, "deny"),
                ({"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m x"}}}, "deny"),
                ({"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -BP scripts/generate_screenshots.py"}}}, "deny"),
                ({"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -BP scripts/build.py"}}}, "deny"),
            ):
                rc, out, _ = _run_hook(repo, "PreToolUse", payload)
                self.assertEqual(rc, 0)
                self.assertEqual(out.get("decision"), exp)

            # dev: src allowed, tests denied, Governance force_ask, git commit/push/pr force_ask
            _git(repo, "checkout", "-b", "dev")
            for payload, exp in (
                ({"cwd": str(repo), "toolCall": {"name": "edit_file", "args": {"Path": "src/tfb/app.py"}}}, "allow"),
                ({"cwd": str(repo), "toolCall": {"name": "edit_file", "args": {"Path": "tests/test_x.py"}}}, "deny"),
                ({"cwd": str(repo), "toolCall": {"name": "edit_file", "args": {"Path": "scripts/guard_hook.py"}}}, "force_ask"),
                ({"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m ok"}}}, "force_ask"),
                ({"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": "git push origin dev"}}}, "force_ask"),
                ({"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": "gh pr create --base main"}}}, "force_ask"),
            ):
                rc, out, _ = _run_hook(repo, "PreToolUse", payload)
                self.assertEqual(rc, 0)
                self.assertEqual(out.get("decision"), exp, f"dev mismatch for {payload}")

            # test: tests allowed, src denied, screenshots/mutating build denied, build --check allowed
            _git(repo, "checkout", "-b", "test")
            for payload, exp in (
                ({"cwd": str(repo), "toolCall": {"name": "edit_file", "args": {"Path": "tests/test_x.py"}}}, "allow"),
                ({"cwd": str(repo), "toolCall": {"name": "edit_file", "args": {"Path": "src/tfb/app.py"}}}, "deny"),
                ({"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -BP scripts/generate_screenshots.py"}}}, "deny"),
                ({"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -BP scripts/build.py"}}}, "deny"),
                ({"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -BP scripts/build.py --check"}}}, "allow"),
            ):
                rc, out, _ = _run_hook(repo, "PreToolUse", payload)
                self.assertEqual(rc, 0)
                self.assertEqual(out.get("decision"), exp, f"test mismatch for {payload}")

    def test_hooks_live_shell_bypasses_and_interactive_input_tools(self) -> None:
        for cmd, exp in (
            ("echo x > file_browser.py", "deny"),
            ("sed -i 's/a/b/' file_browser.py", "deny"),
            ("rm file_browser.py", "deny"),
            ("git commit --no-verify -m x", "deny"),
            ("git push --force origin dev", "deny"),
            ("git branch -D test", "deny"),
            ("git push origin main", "deny"),
            ("git switch dev", "force_ask"),
        ):
            rc, out, _ = _run_hook(
                REPO_ROOT,
                "PreToolUse",
                {"cwd": str(REPO_ROOT), "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}},
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out.get("decision"), exp, f"shell mismatch for {cmd}")

        # Interactive input tools
        for tool_name, extra in (
            ("send_command_input", {}),
            ("manage_task", {"Action": "send_input"}),
        ):
            r_safe, o_safe, _ = _run_hook(
                REPO_ROOT,
                "PreToolUse",
                {"cwd": str(REPO_ROOT), "toolCall": {"name": tool_name, "args": {**extra, "Input": "echo hi"}}},
            )
            self.assertEqual(r_safe, 0)
            self.assertEqual(o_safe.get("decision"), "force_ask")

            r_bad, o_bad, _ = _run_hook(
                REPO_ROOT,
                "PreToolUse",
                {"cwd": str(REPO_ROOT), "toolCall": {"name": tool_name, "args": {**extra, "Input": "git push origin main"}}},
            )
            self.assertEqual(r_bad, 0)
            self.assertEqual(o_bad.get("decision"), "deny")


class VerifyRunnerTests(unittest.TestCase):
    """Tests for scripts/verify.py programmatic runner, forwarding, and --run-from-ref overlay."""

    def _run_verify(self, repo: Path, args: list[str], env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.pop("GITHUB_REF_NAME", None)
        env.pop("GITHUB_HEAD_REF", None)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, "-BP", str(repo / "scripts" / "verify.py"), *args],
            cwd=str(repo),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _make_mini_verify_repo(self, dst: Path) -> None:
        _copy_repo_snapshot(dst, include_git=True)
        # Stub guardrails & integrity ONLY in the isolated temp fixture so Step 5 is tested directly.
        _write(dst / "scripts" / "check_guardrails.py", "raise SystemExit(0)\n")
        _write(dst / "scripts" / "check_test_integrity.py", "raise SystemExit(0)\n")
        _write(dst / "docs" / "architecture" / "budgets.json", json.dumps({"schema_version": 1, "artifacts": {"file_browser_disk_bytes": 276480, "file_browser_gzip_bytes": 98304, "shell_gzip_bytes": 53248}, "agent_context": {"max_rule_bytes": 24000, "max_root_agents_bytes": 10000, "max_root_agents_lines": 160, "max_scoped_agents_bytes": 6000, "max_skill_lines": 500, "max_skill_bytes": 24000}, "tests": {"min_e2e_tests": 1, "min_agent_framework_tests": 1}}))
        # Clean out real tests so mini scenarios run in milliseconds
        for f in (dst / "tests").glob("test_*.py"):
            f.unlink()

    def test_verify_programmatic_runner_rejects_skips_floors_load_tests_inheritance_and_duplicates(self) -> None:
        # 1. Direct AST discovery checks for duplicates
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _write(
                troot / "tests" / "test_dup_mod.py",
                '"""Dup."""\nimport unittest\nclass C(unittest.TestCase):\n    def test_a(self): pass\n    def test_a(self): pass\nclass C(unittest.TestCase):\n    def test_b(self): pass\n',
            )
            _ids, _e2e, _fw, dup_errs = VERIFY._discover_ast_test_ids(troot)
            self.assertTrue(any("duplicate class C" in e for e in dup_errs))
            self.assertTrue(any("duplicate method test_a" in e for e in dup_errs))

        # 2. Live verify.py --fast NON-FINAL banner
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._make_mini_verify_repo(repo)
            _write(repo / "tests" / "test_e2e_ok.py", '"""Ok."""\nimport unittest\nclass OkE2E(unittest.TestCase):\n    def test_one(self): self.assertEqual(1, 1)\n')
            _write(repo / "tests" / "test_agent_framework.py", '"""Fw."""\nimport unittest\nclass OkFw(unittest.TestCase):\n    def test_one(self): self.assertEqual(1, 1)\n')
            receipt_fast = repo / "r_fast.json"
            rf = self._run_verify(repo, ["--fast", "--mode", "static", "--receipt", str(receipt_fast)])
            self.assertEqual(rf.returncode, 0, rf.stderr or rf.stdout)
            self.assertIn("NON-FINAL (--fast)", rf.stdout)

            # 3. Clean --full passes with valid receipt
            receipt_ok = repo / "r_ok.json"
            ro = self._run_verify(repo, ["--full", "--mode", "static", "--receipt", str(receipt_ok)])
            self.assertEqual(ro.returncode, 0, ro.stderr or ro.stdout)
            data_ok = json.loads(receipt_ok.read_text("utf-8"))
            self.assertTrue(data_ok["passed"])
            self.assertEqual(data_ok["tests"]["skipped"], 0)
            self.assertEqual(data_ok["tests"]["missing_ast_ids"], 0)

            # 4. Runtime skip rejected
            _write(repo / "tests" / "test_e2e_ok.py", '"""Skip."""\nimport unittest\nclass OkE2E(unittest.TestCase):\n    def test_one(self): self.skipTest("nope")\n')
            rs = self._run_verify(repo, ["--full", "--mode", "static"])
            self.assertNotEqual(rs.returncode, 0)
            self.assertIn("skipped tests forbidden", rs.stderr)

            # 5. Missing E2E floor rejected
            (repo / "tests" / "test_e2e_ok.py").unlink()
            re2e = self._run_verify(repo, ["--full", "--mode", "static"])
            self.assertNotEqual(re2e.returncode, 0)
            self.assertIn("E2E test floor violated", re2e.stderr)

            # 6. Duplicate class/method rejected by verify.py Step 5
            _write(
                repo / "tests" / "test_e2e_ok.py",
                '"""Dup."""\nimport unittest\nclass OkE2E(unittest.TestCase):\n    def test_one(self): self.assertEqual(1, 1)\n    def test_one(self): self.assertEqual(2, 2)\n',
            )
            rdup = self._run_verify(repo, ["--full", "--mode", "static"])
            self.assertNotEqual(rdup.returncode, 0)
            self.assertIn("duplicate method test_one", rdup.stderr)

            # 7. Subclass inheritance / load_tests inflation cannot mask an unexecuted AST test
            _write(
                repo / "tests" / "test_e2e_ok.py",
                '"""Ok."""\nimport unittest\nclass Base(unittest.TestCase):\n    def test_base(self): self.assertEqual(1, 1)\nclass Sub(Base):\n    def test_sub(self): self.assertEqual(2, 2)\n',
            )
            _write(
                repo / "test_file_browser.py",
                "import unittest\n"
                "def load_tests(loader, tests, pattern):\n"
                "    suite = unittest.TestSuite()\n"
                "    from tests.test_e2e_ok import Sub\n"
                "    from tests.test_agent_framework import OkFw\n"
                "    suite.addTest(Sub('test_sub'))\n"
                "    suite.addTest(Sub('test_base'))\n"
                "    suite.addTest(OkFw('test_one'))\n"
                "    suite.addTest(OkFw('test_one'))\n"
                "    return suite\n",
            )
            rmiss = self._run_verify(repo, ["--full", "--mode", "static"])
            self.assertNotEqual(rmiss.returncode, 0)
            self.assertIn("AST-discovered tests did not execute", rmiss.stderr)

    def test_verify_allow_unregistered_tests_forwarding_and_strict_dev_main_rejection(self) -> None:
        saved_env = {k: os.environ.get(k) for k in ("GITHUB_REF_NAME", "GITHUB_HEAD_REF")}
        try:
            for k in saved_env:
                os.environ.pop(k, None)
            self.assertTrue(VERIFY._should_allow_unregistered(True, "static", "main"))
            self.assertTrue(VERIFY._should_allow_unregistered(False, "static", "test"))
            self.assertTrue(VERIFY._should_allow_unregistered(False, "test-diff", "dev"))
            self.assertFalse(VERIFY._should_allow_unregistered(False, "static", "dev"))
            self.assertFalse(VERIFY._should_allow_unregistered(False, "static", "main"))

            os.environ["GITHUB_HEAD_REF"] = "test"
            self.assertTrue(VERIFY._should_allow_unregistered(False, "static", "HEAD"))
            os.environ.pop("GITHUB_HEAD_REF", None)

            os.environ["GITHUB_REF_NAME"] = "test"
            self.assertTrue(VERIFY._should_allow_unregistered(False, "static", "HEAD"))
        finally:
            for k, val in saved_env.items():
                if val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = val

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _copy_repo_snapshot(repo, include_git=True)
            _write(repo / "tests" / "test_brand_new_unreg.py", '"""Unregistered suite."""\nimport unittest\n')

            # Strict failure on dev and main
            r_dev = self._run_verify(repo, ["--fast", "--mode", "static"])
            self.assertNotEqual(r_dev.returncode, 0)
            self.assertIn("tests/AGENTS.md missing catalog entry for test_brand_new_unreg.py", r_dev.stderr)

            _git(repo, "checkout", "-b", "main")
            r_main = self._run_verify(repo, ["--fast", "--mode", "static"])
            self.assertNotEqual(r_main.returncode, 0)

            # Explicit flag passes
            r_flag = self._run_verify(repo, ["--fast", "--mode", "static", "--allow-unregistered-tests"])
            self.assertEqual(r_flag.returncode, 0, r_flag.stderr or r_flag.stdout)

            # Detached HEAD with GITHUB_HEAD_REF=test or GITHUB_REF_NAME=test auto-forwards
            _git(repo, "checkout", "--detach", "HEAD")
            r_head_ref = self._run_verify(repo, ["--fast", "--mode", "static"], env_extra={"GITHUB_HEAD_REF": "test"})
            self.assertEqual(r_head_ref.returncode, 0, r_head_ref.stderr or r_head_ref.stdout)
            r_ref_name = self._run_verify(repo, ["--fast", "--mode", "static"], env_extra={"GITHUB_REF_NAME": "test"})
            self.assertEqual(r_ref_name.returncode, 0, r_ref_name.stderr or r_ref_name.stdout)

    def test_verify_run_from_ref_symlink_overlay_positive_and_negative(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo, branch="dev")
            _write(repo / "scripts" / "verify.py", (REPO_ROOT / "scripts" / "verify.py").read_text("utf-8"))
            _write(repo / "file_browser.py", "TAG = 'broken'\n")
            _write(repo / "test_file_browser.py", "import unittest\n")
            _write(repo / "tests" / "__init__.py", '"""Pkg."""\n')
            _write(repo / "tests" / "helpers.py", (REPO_ROOT / "tests" / "helpers.py").read_text("utf-8"))
            _write(repo / "tests" / "test_repro.py", '"""Dev copy."""\nimport unittest\nclass Repro(unittest.TestCase):\n    def test_tag(self):\n        self.fail("dev test should never be imported")\n')
            _commit_all(repo, "dev broken")

            _git(repo, "checkout", "-b", "test")
            _write(
                repo / "tests" / "test_repro.py",
                '"""Test branch repro."""\n'
                "import pathlib, unittest\n"
                "from .helpers import BUNDLE, REPO_ROOT\n"
                "class Repro(unittest.TestCase):\n"
                "    def test_tag(self):\n"
                "        self.assertIn('tfb-repro-', str(pathlib.Path(__file__).resolve()))\n"
                "        self.assertEqual(BUNDLE.TAG, 'fixed')\n",
            )
            _commit_all(repo, "test repro commit")
            _git(repo, "checkout", "dev")

            # Missing --test and unknown ref exit 2
            self.assertEqual(self._run_verify(repo, ["--run-from-ref", "test"]).returncode, 2)
            self.assertEqual(self._run_verify(repo, ["--run-from-ref", "no-such-ref", "--test", "tests.test_repro.Repro.test_tag"]).returncode, 2)

            # Negative: fails against dev's broken file_browser.py with clean working tree
            r_fail = self._run_verify(repo, ["--run-from-ref", "test", "--test", "tests.test_repro.Repro.test_tag"])
            self.assertNotEqual(r_fail.returncode, 0)
            self.assertEqual(_git(repo, "status", "--porcelain").stdout.strip(), "")

            # Positive: passes once dev's file_browser.py is fixed without touching tests/
            _write(repo / "file_browser.py", "TAG = 'fixed'\n")
            r_pass = self._run_verify(repo, ["--run-from-ref", "test", "--test", "tests.test_repro.Repro.test_tag"])
            self.assertEqual(r_pass.returncode, 0, r_pass.stderr or r_pass.stdout)


class ScreenshotGeneratorTests(unittest.TestCase):
    """Tests for deterministic screenshot generation and .version-badge enforcement."""

    def test_generate_screenshots_writes_4_valid_1280x800_pngs_to_temp_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "shots"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-BP",
                    str(REPO_ROOT / "scripts" / "generate_screenshots.py"),
                    "--out-dir",
                    str(out_dir),
                    "--bundle",
                    str(REPO_ROOT / "file_browser.py"),
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            for name in ("main-view.png", "bulk-and-actions.png", "shortcuts-modal.png", "dark-mode.png"):
                fp = out_dir / name
                self.assertTrue(fp.is_file(), f"missing screenshot: {name}")
                self.assertEqual(_png_dimensions(fp), (1280, 800), f"bad dimensions for {name}")
                self.assertGreater(fp.stat().st_size, 1024, f"unexpectedly tiny PNG: {name}")

    def test_generate_screenshots_rejects_missing_bundle_and_version_badge_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            out_dir = tmp_dir / "shots"
            missing = subprocess.run(
                [
                    sys.executable,
                    "-BP",
                    str(REPO_ROOT / "scripts" / "generate_screenshots.py"),
                    "--out-dir",
                    str(out_dir),
                    "--bundle",
                    str(tmp_dir / "does_not_exist.py"),
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(missing.returncode, 1)

            # Copy generator into temp root with VERSION=9.9.9 to trigger badge mismatch guard
            fake_root = tmp_dir / "fake_repo"
            _write(fake_root / "VERSION", "9.9.9\n")
            _write(fake_root / "scripts" / "generate_screenshots.py", (REPO_ROOT / "scripts" / "generate_screenshots.py").read_text("utf-8"))
            mismatch_out = tmp_dir / "mismatch_shots"
            mismatch = subprocess.run(
                [
                    sys.executable,
                    "-BP",
                    str(fake_root / "scripts" / "generate_screenshots.py"),
                    "--out-dir",
                    str(mismatch_out),
                    "--bundle",
                    str(REPO_ROOT / "file_browser.py"),
                ],
                cwd=str(fake_root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(mismatch.returncode, 0)
            self.assertIn("version badge mismatch", mismatch.stderr)
            self.assertEqual(list(mismatch_out.glob("*.png")), [])
