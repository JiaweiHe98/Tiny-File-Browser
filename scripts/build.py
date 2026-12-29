#!/usr/bin/env python3
"""Single-file bundler for Tiny File Browser.

Concatenates src/tfb/*.py, compiles frontend assets via pinned esbuild
(JS/CSS) plus stdlib minify_html(), pre-gzips the SPA shell, and emits a
standalone runtime-zero-dependency ./file_browser.py executable:
    curl --compressed -fsSL <raw-url> | python3 - --root "$PWD" --bind wg0

Usage:
    python3 scripts/build.py           # Generate ./file_browser.py
    python3 scripts/build.py --check   # Verify ./file_browser.py is up to date
    python3 scripts/build.py --stats   # Print module & compression breakdown
"""

from __future__ import annotations

import argparse
import ast
import base64
import gzip
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tokenize


REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src" / "tfb"
STATIC_DIR = SRC_DIR / "static"
VERSION_FILE = REPO_ROOT / "VERSION"
PACKAGE_JSON = REPO_ROOT / "package.json"
OUTPUT_FILE = REPO_ROOT / "file_browser.py"

MODULE_ORDER = [
    "config.py",
    "integrity.py",
    "fs.py",
    "exif.py",
    "diff.py",
    "multipart.py",
    "archive.py",
    "ws.py",
    "watcher.py",
    "http_base.py",
    "http_api_read.py",
    "http_api_write.py",
    "http_transfer.py",
    "http_upload.py",
    "http_handler.py",
    "server.py",
    "cli.py",
]

# Temporary bridge between Prep-B (Governance) and Wave 1a (Dev integrity kernel extraction);
# removed in isolated Governance Prep-C once src/tfb/integrity.py exists.
_OPTIONAL_UNTIL_INTEGRITY_SPLIT = frozenset({"integrity.py"})

_RAW_BLOCK_RE = re.compile(
    r"(<(?:pre|textarea|script|style)\b[^>]*>.*?</(?:pre|textarea|script|style)>)",
    flags=re.IGNORECASE | re.DOTALL,
)
_TAG_SPLIT_RE = re.compile(r"(<[^>]+>)")
_QUOTED_ATTR_RE = re.compile(r'("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')')
_COMMENT_RE = re.compile(r"<!--.*?-->", flags=re.DOTALL)
_WS_RUN_RE = re.compile(r"\s+")
_PLACEHOLDER_STYLE_RE = re.compile(
    r"^(<style\b[^>]*>)\s*(/\*__APP_CSS__\*/)\s*(</style>)$",
    flags=re.IGNORECASE | re.DOTALL,
)
_PLACEHOLDER_SCRIPT_RE = re.compile(
    r"^(<script\b[^>]*>)\s*(/\*__APP_JS__\*/)\s*(</script>)$",
    flags=re.IGNORECASE | re.DOTALL,
)


def pinned_esbuild_version() -> str:
    """Return the exact pinned esbuild version declared in package.json."""
    if not PACKAGE_JSON.exists():
        raise RuntimeError(f"missing {PACKAGE_JSON}; cannot determine pinned esbuild version")
    data = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    raw = str(data.get("devDependencies", {}).get("esbuild", "")).strip()
    version = raw.lstrip("^~")
    if not version:
        raise RuntimeError("devDependencies.esbuild is missing in package.json")
    return version


def resolve_esbuild_binary() -> tuple[str, str]:
    """Locate esbuild and verify it matches the pinned version in package.json."""
    expected = pinned_esbuild_version()
    local_bin = REPO_ROOT / "node_modules" / ".bin" / ("esbuild.cmd" if os.name == "nt" else "esbuild")
    binary: str | None = None
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        binary = str(local_bin)
    else:
        binary = shutil.which("esbuild")

    if not binary:
        raise RuntimeError("esbuild not found; run `npm ci` to install build dependencies")

    proc = subprocess.run([binary, "--version"], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"failed to run esbuild --version ({binary}): {err}")
    found = proc.stdout.strip()
    if found != expected:
        raise RuntimeError(
            f"esbuild version mismatch: found {found}, expected {expected}; run `npm ci`"
        )
    return binary, found


def compile_with_esbuild(source: str, loader: str) -> str:
    """Minify JS or CSS via pinned esbuild using stdin/stdout (no temp files)."""
    binary, _version = resolve_esbuild_binary()
    cmd = [binary, f"--loader={loader}", "--minify"]
    if loader == "js":
        cmd.append("--target=es2020")
    proc = subprocess.run(cmd, input=source.encode("utf-8"), capture_output=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"esbuild ({loader}) failed: {err}")
    return proc.stdout.decode("utf-8").rstrip("\n")


def _minify_tag(tag: str) -> str:
    """Collapse whitespace inside an HTML opening/closing tag outside quoted attributes."""
    parts = _QUOTED_ATTR_RE.split(tag)
    for idx in range(0, len(parts), 2):
        parts[idx] = _WS_RUN_RE.sub(" ", parts[idx])
    return "".join(parts)


def minify_html(src: str) -> str:
    """Minify HTML shell while preserving <pre>, <textarea>, <script>, <style>, and quoted attrs."""
    blocks = _RAW_BLOCK_RE.split(src)
    out: list[str] = []
    for idx, block in enumerate(blocks):
        if not block:
            continue
        if idx % 2 == 1:
            # Raw-text block: preserve <pre>/<textarea> byte-for-byte; tighten placeholder tags only.
            style_match = _PLACEHOLDER_STYLE_RE.match(block)
            if style_match:
                out.append(f"{style_match.group(1)}{style_match.group(2)}{style_match.group(3)}")
                continue
            script_match = _PLACEHOLDER_SCRIPT_RE.match(block)
            if script_match:
                out.append(f"{script_match.group(1)}{script_match.group(2)}{script_match.group(3)}")
                continue
            out.append(block)
            continue

        stripped = _COMMENT_RE.sub("", block)
        tokens = _TAG_SPLIT_RE.split(stripped)
        for tidx, token in enumerate(tokens):
            if not token:
                continue
            if tidx % 2 == 1:
                out.append(_minify_tag(token))
            elif token.strip():
                out.append(_WS_RUN_RE.sub(" ", token))
    return "".join(out).strip()


def load_static_manifest(static_dir: Path = STATIC_DIR) -> tuple[list[Path], list[Path]]:
    """Return ordered (css_paths, js_paths) from required manifest.json."""
    manifest_path = static_dir / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"missing static manifest: {manifest_path}")

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise RuntimeError(f"{manifest_path}: root must be an object with schema_version == 1")

    resolved: dict[str, list[Path]] = {}
    root_resolved = static_dir.resolve()
    for kind in ("css", "js"):
        entries = data.get(kind)
        if not isinstance(entries, list) or not entries:
            raise RuntimeError(f"{manifest_path}: '{kind}' must be a non-empty list")
        pat = re.compile(rf"{kind}/[A-Za-z0-9._-]+\.{kind}")
        seen: set[str] = set()
        paths: list[Path] = []
        for item in entries:
            if not isinstance(item, str) or ".." in item or not pat.fullmatch(item):
                raise RuntimeError(f"{manifest_path}: invalid {kind} entry {item!r}")
            if item in seen:
                raise RuntimeError(f"{manifest_path}: duplicate {kind} entry {item!r}")
            seen.add(item)
            fp = (static_dir / item).resolve()
            try:
                fp.relative_to(root_resolved)
            except ValueError as exc:
                raise RuntimeError(f"{manifest_path}: {kind} entry escapes static dir: {item!r}") from exc
            if not fp.is_file():
                raise RuntimeError(f"{manifest_path}: missing {kind} file {item!r}")
            paths.append(fp)
        resolved[kind] = paths
    return resolved["css"], resolved["js"]


def load_static_assets(static_dir: Path = STATIC_DIR) -> tuple[str, str, str]:
    """Load index.html plus deterministically assembled CSS and single-IIFE JS."""
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    css_files, js_files = load_static_manifest(static_dir)
    app_css = "\n".join(p.read_text(encoding="utf-8") for p in css_files)
    js_body = "\n".join(p.read_text(encoding="utf-8") for p in js_files)
    app_js = f'(function () {{\n"use strict";\n{js_body}\n}}());\n'
    return index_html, app_css, app_js


def compile_shell_html(
    index_html: str,
    app_css: str,
    app_js: str,
    app_name: str,
    version: str,
) -> str:
    """Compile HTML/CSS/JS static assets into the minified standalone SPA shell."""
    import html

    min_html = minify_html(index_html)
    min_css = compile_with_esbuild(app_css, "css")
    min_js = compile_with_esbuild(app_js, "js")
    return (
        min_html
        .replace("__APP_TITLE__", html.escape(app_name))
        .replace("__APP_VERSION__", html.escape(version))
        .replace("/*__APP_CSS__*/", min_css)
        .replace("/*__APP_JS__*/", min_js)
    )


def _extract_app_name(config_src: str) -> str:
    """Read APP_NAME constant from src/tfb/config.py via AST."""
    tree = ast.parse(config_src, filename=str(SRC_DIR / "config.py"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == "APP_NAME"
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                ):
                    return node.value.value
    raise RuntimeError("APP_NAME string constant not found in src/tfb/config.py")


def _extract_module(path: Path) -> tuple[list[str], str]:
    """Return (stdlib_import_lines, body_code) from a source module."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source, filename=str(path))

    imports: list[str] = []
    skip_ranges: list[tuple[int, int]] = []

    for index, node in enumerate(tree.body):
        # Strip leading module docstring.
        if (
            index == 0
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            skip_ranges.append((node.lineno, node.end_lineno or node.lineno))
            continue

        if isinstance(node, ast.ImportFrom):
            start, end = node.lineno, node.end_lineno or node.lineno
            skip_ranges.append((start, end))
            if node.module == "__future__" or node.level > 0:
                continue
            snippet = "\n".join(lines[start - 1 : end])
            imports.append(snippet)
            continue

        if isinstance(node, ast.Import):
            start, end = node.lineno, node.end_lineno or node.lineno
            skip_ranges.append((start, end))
            snippet = "\n".join(lines[start - 1 : end])
            imports.append(snippet)
            continue

    skipped_lines: set[int] = set()
    for start, end in skip_ranges:
        skipped_lines.update(range(start, end + 1))

    # Strip function/class docstrings only when body has additional statements.
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if (
                len(node.body) > 1
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                start = node.body[0].lineno
                end = node.body[0].end_lineno or start
                skipped_lines.update(range(start, end + 1))

    # Strip full-line comments via tokenize (safe against '#' inside multiline strings).
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            lineno, col = tok.start
            if lines[lineno - 1][:col].strip() == "":
                skipped_lines.add(lineno)

    body_lines = [line for lineno, line in enumerate(lines, start=1) if lineno not in skipped_lines]
    collapsed_lines: list[str] = []
    blank_run = 0
    for line in body_lines:
        if not line.strip():
            blank_run += 1
            if blank_run <= 2:
                collapsed_lines.append("")
        else:
            blank_run = 0
            collapsed_lines.append(line)
    body = "\n".join(collapsed_lines).strip()
    return imports, body


def _merge_imports(import_snippets: list[str]) -> str:
    """Deduplicate and sort top-level stdlib imports cleanly."""
    plain_imports: set[str] = set()
    from_imports: dict[str, set[str]] = {}

    for snippet in import_snippets:
        node = ast.parse(snippet).body[0]
        if isinstance(node, ast.Import):
            for alias in node.names:
                stmt = f"import {alias.name} as {alias.asname}" if alias.asname else f"import {alias.name}"
                plain_imports.add(stmt)
        elif isinstance(node, ast.ImportFrom) and node.module:
            bucket = from_imports.setdefault(node.module, set())
            for alias in node.names:
                entry = f"{alias.name} as {alias.asname}" if alias.asname else alias.name
                bucket.add(entry)

    out_lines: list[str] = sorted(plain_imports)
    for mod in sorted(from_imports):
        names = ", ".join(sorted(from_imports[mod]))
        out_lines.append(f"from {mod} import {names}")
    return "\n".join(out_lines)


def _wrap_b85_literal(encoded: bytes, width: int = 100) -> str:
    """Format base85 bytes as wrapped 100-char ASCII byte literal lines."""
    lines = [f'    b"{encoded[i : i + width].decode("ascii")}"' for i in range(0, len(encoded), width)]
    return "(\n" + "\n".join(lines) + "\n)"


def _gzip_deterministic(data: bytes, compresslevel: int = 9) -> bytes:
    """Compress data with mtime=0 and canonical Unix OS byte (0x03) for cross-platform builds."""
    raw = bytearray(gzip.compress(data, compresslevel=compresslevel, mtime=0))
    if len(raw) >= 10:
        raw[9] = 0x03
    return bytes(raw)


def build_bundle_with_stats() -> tuple[str, dict[str, object]]:
    """Build the complete single-file file_browser.py source string and collect size stats."""
    version = VERSION_FILE.read_text(encoding="utf-8").strip()
    config_src = (SRC_DIR / "config.py").read_text(encoding="utf-8")
    if f'__version__ = "{version}"' not in config_src:
        raise RuntimeError(f"VERSION ({version}) does not match __version__ in src/tfb/config.py")
    app_name = _extract_app_name(config_src)

    all_imports: list[str] = [
        "import base64",
        "import gzip",
        "import hashlib",
        "import html",
        "import threading",
        "from dataclasses import dataclass",
    ]
    sections: list[tuple[str, str]] = []
    module_sizes: dict[str, int] = {}

    for filename in MODULE_ORDER:
        mod_path = SRC_DIR / filename
        if not mod_path.is_file() and filename in _OPTIONAL_UNTIL_INTEGRITY_SPLIT:
            continue
        imports, body = _extract_module(mod_path)
        all_imports.extend(imports)
        sections.append((filename, body))
        module_sizes[filename] = mod_path.stat().st_size

    index_html_raw, app_css_raw, app_js_raw = load_static_assets(STATIC_DIR)

    _binary, esbuild_ver = resolve_esbuild_binary()
    index_html_min = minify_html(index_html_raw)
    app_css_min = compile_with_esbuild(app_css_raw, "css")
    app_js_min = compile_with_esbuild(app_js_raw, "js")

    import html as _html

    compiled_shell = (
        index_html_min
        .replace("__APP_TITLE__", _html.escape(app_name))
        .replace("__APP_VERSION__", _html.escape(version))
        .replace("/*__APP_CSS__*/", app_css_min)
        .replace("/*__APP_JS__*/", app_js_min)
    )
    plain_bytes = compiled_shell.encode("utf-8")
    gzip_bytes = _gzip_deterministic(plain_bytes, compresslevel=9)
    b85_bytes = base64.b85encode(gzip_bytes)
    wrapped_b85 = _wrap_b85_literal(b85_bytes, width=100)

    embedded_assets = (
        f"_EMBEDDED_SHELL_GZIP_B85 = {wrapped_b85}\n\n\n"
        "@dataclass(frozen=True)\n"
        "class ShellAsset:\n"
        '    """Compiled SPA shell representations and distinct ETags."""\n\n'
        "    plain: bytes\n"
        "    gzip: bytes\n"
        "    etag_plain: str\n"
        "    etag_gzip: str\n\n\n"
        "_SHELL_LOCK = threading.Lock()\n"
        "_SHELL_CACHE: dict[tuple[str, str], ShellAsset] = {}\n\n\n"
        "def get_shell_asset(app_name: str, version: str) -> ShellAsset:\n"
        '    """Return cached plain/gzipped SPA shell and distinct representation ETags."""\n'
        "    key = (app_name, version)\n"
        "    with _SHELL_LOCK:\n"
        "        cached = _SHELL_CACHE.get(key)\n"
        "        if cached is not None:\n"
        "            return cached\n"
        "        if key == (APP_NAME, __version__):\n"
        "            gz = base64.b85decode(_EMBEDDED_SHELL_GZIP_B85)\n"
        "            plain = gzip.decompress(gz)\n"
        "        else:\n"
        "            base_asset = _SHELL_CACHE.get((APP_NAME, __version__))\n"
        "            if base_asset is None:\n"
        "                base_plain = gzip.decompress(base64.b85decode(_EMBEDDED_SHELL_GZIP_B85))\n"
        "            else:\n"
        "                base_plain = base_asset.plain\n"
        "            text = (\n"
        '                base_plain.decode("utf-8")\n'
        "                .replace(html.escape(APP_NAME), html.escape(app_name))\n"
        '                .replace(f"v{html.escape(__version__)}", f"v{html.escape(version)}")\n'
        "            )\n"
        '            plain = text.encode("utf-8")\n'
        "            gz = gzip.compress(plain, compresslevel=9, mtime=0)\n"
        "        digest = hashlib.sha256(plain).hexdigest()[:16]\n"
        "        asset = ShellAsset(\n"
        "            plain=plain,\n"
        "            gzip=gz,\n"
        '            etag_plain=f\'"{digest}"\',\n'
        '            etag_gzip=f\'"{digest}-gz"\',\n'
        "        )\n"
        "        _SHELL_CACHE[key] = asset\n"
        "        return asset\n\n\n"
        "def render_shell_html(app_name: str, version: str) -> str:\n"
        '    """Render the self-contained SPA HTML shell with inlined CSS and JS."""\n'
        '    return get_shell_asset(app_name, version).plain.decode("utf-8")'
    )

    header = f'''#!/usr/bin/env python3
"""
Tiny File Browser v{version} — single-file zero-runtime-dependency Python web file manager.

AUTO-GENERATED by scripts/build.py from src/tfb/. Do not edit directly;
modify files under src/tfb/ and run `python3 scripts/build.py`.

Quick run:
    python3 file_browser.py --root . --bind 127.0.0.1 --port 8000

Bind directly to a WireGuard interface:
    python3 file_browser.py --root "$PWD" --bind wg0

Read-only with auto-generated token and idle auto-exit:
    python3 file_browser.py --root "$PWD" --bind wg0 --read-only --token auto --idle-timeout 30
"""

from __future__ import annotations

{_merge_imports(all_imports)}
'''

    parts = [header.rstrip()]
    for name, body in sections:
        parts.append(f"\n\n# {'=' * 74}\n# Module: tfb/{name}\n# {'=' * 74}\n\n{body}")
        if name == "ws.py":
            parts.append(f"\n\n# {'=' * 74}\n# Module: tfb/assets.py (embedded)\n# {'=' * 74}\n\n{embedded_assets}")

    parts.append('\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n')
    result = "".join(parts)

    # Syntax-check generated bundle before writing.
    ast.parse(result, filename=str(OUTPUT_FILE))

    bundle_bytes = result.encode("utf-8")
    bundle_gzip_bytes = _gzip_deterministic(bundle_bytes, compresslevel=9)
    stats: dict[str, object] = {
        "version": version,
        "esbuild_version": esbuild_ver,
        "modules": module_sizes,
        "modules_total": sum(module_sizes.values()),
        "frontend_raw": {
            "index.html": len(index_html_raw.encode("utf-8")),
            "app.css": len(app_css_raw.encode("utf-8")),
            "app.js": len(app_js_raw.encode("utf-8")),
        },
        "frontend_compiled": {
            "index.html": len(index_html_min.encode("utf-8")),
            "app.css": len(app_css_min.encode("utf-8")),
            "app.js": len(app_js_min.encode("utf-8")),
        },
        "shell_plain": len(plain_bytes),
        "shell_gzip": len(gzip_bytes),
        "shell_b85_raw": len(b85_bytes),
        "shell_b85_wrapped": len(wrapped_b85.encode("utf-8")),
        "bundle_bytes": len(bundle_bytes),
        "bundle_gzip_bytes": len(bundle_gzip_bytes),
        "bundle_lines": result.count("\n"),
    }
    return result, stats


def build_bundle() -> str:
    """Build the complete single-file file_browser.py source string."""
    bundle, _stats = build_bundle_with_stats()
    return bundle


def format_stats(stats: dict[str, object]) -> str:
    """Format build breakdown stats for terminal output."""
    modules = stats["modules"]
    fe_raw = stats["frontend_raw"]
    fe_min = stats["frontend_compiled"]
    assert isinstance(modules, dict) and isinstance(fe_raw, dict) and isinstance(fe_min, dict)

    lines = [
        f"Tiny File Browser v{stats['version']} build stats (esbuild {stats['esbuild_version']}):",
        "  Python modules (source):",
    ]
    for name, size in modules.items():
        lines.append(f"    {name:<16} {size:>7,} B ({size / 1024:.1f} KB)")
    mod_total = int(stats["modules_total"])  # type: ignore[arg-type]
    lines.append(f"    {'total':<16} {mod_total:>7,} B ({mod_total / 1024:.1f} KB)")

    lines.append("  Frontend assets (raw -> compiled):")
    for name in ("index.html", "app.css", "app.js"):
        r = int(fe_raw[name])
        m = int(fe_min[name])
        pct = (1.0 - m / r) * 100.0 if r else 0.0
        lines.append(f"    {name:<16} {r:>7,} B -> {m:>7,} B (-{pct:.1f}%)")

    shell_plain = int(stats["shell_plain"])  # type: ignore[arg-type]
    shell_gzip = int(stats["shell_gzip"])  # type: ignore[arg-type]
    b85_raw = int(stats["shell_b85_raw"])  # type: ignore[arg-type]
    b85_wrapped = int(stats["shell_b85_wrapped"])  # type: ignore[arg-type]
    bundle_bytes = int(stats["bundle_bytes"])  # type: ignore[arg-type]
    bundle_gz = int(stats["bundle_gzip_bytes"])  # type: ignore[arg-type]
    bundle_lines = int(stats["bundle_lines"])  # type: ignore[arg-type]

    lines.extend([
        "  Embedded SPA shell:",
        f"    {'plain HTML':<16} {shell_plain:>7,} B ({shell_plain / 1024:.1f} KB)",
        f"    {'gzip -9':<16} {shell_gzip:>7,} B ({shell_gzip / 1024:.1f} KB)",
        f"    {'base85 raw':<16} {b85_raw:>7,} B ({b85_raw / 1024:.1f} KB)",
        f"    {'base85 wrapped':<16} {b85_wrapped:>7,} B ({b85_wrapped / 1024:.1f} KB)",
        "  Single-file bundle (file_browser.py):",
        f"    {'disk size':<16} {bundle_bytes:>7,} B ({bundle_bytes / 1024:.1f} KB, {bundle_lines:,} lines)",
        f"    {'gzip -9 wire':<16} {bundle_gz:>7,} B ({bundle_gz / 1024:.1f} KB)",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone file_browser.py from src/tfb/.")
    parser.add_argument("--check", action="store_true", help="exit non-zero if file_browser.py is out of date")
    parser.add_argument("--stats", action="store_true", help="print module and frontend compression breakdown")
    args = parser.parse_args(argv)

    bundle, stats = build_bundle_with_stats()
    if args.check:
        if not OUTPUT_FILE.exists():
            print(f"error: {OUTPUT_FILE} does not exist; run python3 scripts/build.py", file=sys.stderr)
            return 1
        current = OUTPUT_FILE.read_text(encoding="utf-8")
        if current != bundle:
            print(f"error: {OUTPUT_FILE} is out of date; run python3 scripts/build.py", file=sys.stderr)
            return 1
        print(f"OK: {OUTPUT_FILE.name} is up to date ({len(bundle.encode('utf-8'))} bytes)")
        if args.stats:
            print(format_stats(stats))
        return 0

    if args.stats:
        print(format_stats(stats))
        return 0

    OUTPUT_FILE.write_text(bundle, encoding="utf-8")
    os.chmod(OUTPUT_FILE, 0o755)
    print(f"Built {OUTPUT_FILE} ({len(bundle.encode('utf-8'))} bytes, {bundle.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
