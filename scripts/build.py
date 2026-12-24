#!/usr/bin/env python3
"""Zero-dependency single-file bundler for Tiny File Browser.

Concatenates src/tfb/*.py and embeds src/tfb/static/* into a standalone
standard-library-only ./file_browser.py executable that supports:
    curl -fsSL <raw-url> | python3 - --root "$PWD" --bind wg0

Usage:
    python3 scripts/build.py           # Generate ./file_browser.py
    python3 scripts/build.py --check   # Verify ./file_browser.py is up to date
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src" / "tfb"
STATIC_DIR = SRC_DIR / "static"
VERSION_FILE = REPO_ROOT / "VERSION"
OUTPUT_FILE = REPO_ROOT / "file_browser.py"

MODULE_ORDER = [
    "config.py",
    "fs.py",
    "multipart.py",
    "archive.py",
    "ws.py",
    "http_handler.py",
    "server.py",
    "cli.py",
]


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

    body_lines = [line for lineno, line in enumerate(lines, start=1) if lineno not in skipped_lines]
    body = "\n".join(body_lines).strip()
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


def build_bundle() -> str:
    """Build the complete single-file file_browser.py source string."""
    version = VERSION_FILE.read_text(encoding="utf-8").strip()
    config_src = (SRC_DIR / "config.py").read_text(encoding="utf-8")
    if f'__version__ = "{version}"' not in config_src:
        raise RuntimeError(f"VERSION ({version}) does not match __version__ in src/tfb/config.py")

    all_imports: list[str] = ["import html"]
    sections: list[tuple[str, str]] = []

    for filename in MODULE_ORDER:
        mod_path = SRC_DIR / filename
        imports, body = _extract_module(mod_path)
        all_imports.extend(imports)
        sections.append((filename, body))

    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    app_css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    embedded_assets = (
        f"_EMBEDDED_INDEX_HTML = {index_html!r}\n"
        f"_EMBEDDED_APP_CSS = {app_css!r}\n"
        f"_EMBEDDED_APP_JS = {app_js!r}\n\n\n"
        "def render_shell_html(app_name: str, version: str) -> str:\n"
        '    """Render the self-contained SPA HTML shell with inlined CSS and JS."""\n'
        "    return (\n"
        "        _EMBEDDED_INDEX_HTML\n"
        '        .replace("__APP_TITLE__", html.escape(app_name))\n'
        '        .replace("__APP_VERSION__", html.escape(version))\n'
        '        .replace("/*__APP_CSS__*/", _EMBEDDED_APP_CSS)\n'
        '        .replace("/*__APP_JS__*/", _EMBEDDED_APP_JS)\n'
        "    )"
    )

    header = f'''#!/usr/bin/env python3
"""
Tiny File Browser v{version} — single-file zero-dependency Python web file manager.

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
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone file_browser.py from src/tfb/.")
    parser.add_argument("--check", action="store_true", help="exit non-zero if file_browser.py is out of date")
    args = parser.parse_args(argv)

    bundle = build_bundle()
    if args.check:
        if not OUTPUT_FILE.exists():
            print(f"error: {OUTPUT_FILE} does not exist; run python3 scripts/build.py", file=sys.stderr)
            return 1
        current = OUTPUT_FILE.read_text(encoding="utf-8")
        if current != bundle:
            print(f"error: {OUTPUT_FILE} is out of date; run python3 scripts/build.py", file=sys.stderr)
            return 1
        print(f"OK: {OUTPUT_FILE.name} is up to date ({len(bundle)} bytes)")
        return 0

    OUTPUT_FILE.write_text(bundle, encoding="utf-8")
    os.chmod(OUTPUT_FILE, 0o755)
    print(f"Built {OUTPUT_FILE} ({len(bundle)} bytes, {bundle.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
