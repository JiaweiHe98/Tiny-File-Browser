#!/usr/bin/env python3
"""Deterministic 1280x800 README screenshot generator for Tiny File Browser.

Launches the standalone file_browser.py bundle against a clean seeded temporary
workspace, verifies the rendered .version-badge equals v<VERSION>, and captures:
    main-view.png, bulk-and-actions.png, shortcuts-modal.png, dark-mode.png

Invoke with safe path mode:
    python3 -BP scripts/generate_screenshots.py [--out-dir docs/screenshots] [--bundle file_browser.py]
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright


REPO_ROOT = Path(__file__).resolve().parent.parent
_LISTEN_RE = re.compile(r"Listening:\s+(?:\[([^\]]+)\]|([^:\s]+)):(\d+)")


def _drain(stream) -> None:
    try:
        for _line in stream:
            pass
    except (OSError, ValueError):
        pass


def _seed_workspace(root: Path, version: str) -> None:
    for dname in ("docs", "empty-folder", "images", "logs"):
        (root / dname).mkdir(parents=True, exist_ok=True)
    os.symlink(root / "docs", root / "docs-symlink")
    os.symlink(root / "missing-target", root / "broken-symlink")

    for name in ("CHANGELOG.md", "README.md", "VERSION"):
        src = REPO_ROOT / name
        if src.is_file():
            shutil.copy2(src, root / name)
        else:
            (root / name).write_text(f"{version}\n" if name == "VERSION" else f"# {name}\n", encoding="utf-8")

    (root / "cli_sample.py").write_text("# Sample Python script for Tiny File Browser screenshots\n" * 100, encoding="utf-8")
    (root / "config.json").write_text('{\n  "bind": "127.0.0.1",\n  "port": 8000,\n  "mode": "vpn"\n}\n', encoding="utf-8")


def _expand_for_dark_mode_scroll(root: Path) -> None:
    for dname in ("releases", "scripts", "templates"):
        (root / dname).mkdir(exist_ok=True)
    extra_files = {
        "archive-index.txt": "Release archive manifest for screenshot overflow cues.\n" * 3,
        "deploy.sh": "#!/usr/bin/env bash\necho deploy\n",
        "docker-compose.yml": "services:\n  app:\n    image: python\n",
        "Makefile": "check:\n\tpython3 -BP scripts/build.py\n",
    }
    for name, body in extra_files.items():
        (root / name).write_text(body, encoding="utf-8")
    for idx in range(1, 12):
        (root / f"report-{idx:02d}.log").write_text(f"log entry {idx}\n", encoding="utf-8")


def _start_server(bundle: Path, workspace: Path) -> tuple[subprocess.Popen[str], str]:
    proc = subprocess.Popen(
        [sys.executable, "-BP", str(bundle), "--root", str(workspace), "--bind", "127.0.0.1", "--port", "0"],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None and proc.stderr is not None
    deadline = time.monotonic() + 10.0
    collected: list[str] = []
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                err = proc.stderr.read()
                raise RuntimeError(f"bundle exited early ({proc.returncode}): {''.join(collected)}{err}")
            time.sleep(0.02)
            continue
        collected.append(line)
        m = _LISTEN_RE.search(line)
        if m:
            host = m.group(1) or m.group(2)
            port = int(m.group(3))
            threading.Thread(target=_drain, args=(proc.stdout,), daemon=True).start()
            threading.Thread(target=_drain, args=(proc.stderr,), daemon=True).start()
            return proc, f"http://{host}:{port}/"
    proc.terminate()
    raise RuntimeError(f"timed out waiting for server banner: {''.join(collected)}")


def _wait_raf(page, frames: int = 4) -> None:
    page.evaluate(
        f"() => new Promise(r => {{ let n={frames}; const f=()=>--n?requestAnimationFrame(f):r(); requestAnimationFrame(f); }})"
    )


def generate_screenshots(out_dir: Path, bundle: Path) -> list[Path]:
    version = (REPO_ROOT / "VERSION").read_text("utf-8").strip()
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    with tempfile.TemporaryDirectory(prefix="tfb-screenshots-") as tmp:
        workspace = Path(tmp) / "workspace"
        workspace.mkdir()
        _seed_workspace(workspace, version)
        proc, url = _start_server(bundle, workspace)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(ignore_default_args=["--hide-scrollbars"])
                try:
                    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, color_scheme="light")
                    page = ctx.new_page()
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_selector("#file-tbody tr")
                    page.wait_for_selector("#sync-status.live", timeout=5000)
                    badge_text = page.locator(".version-badge").inner_text().strip()
                    expected_badge = f"v{version}"
                    if badge_text != expected_badge:
                        raise RuntimeError(f"version badge mismatch: rendered {badge_text!r}, expected {expected_badge!r}")
                    _wait_raf(page)

                    # 1. main-view.png (light mode, conflict dropdown open)
                    page.click("#conflict-trigger")
                    page.wait_for_selector("#conflict-panel:not([hidden])")
                    _wait_raf(page)
                    p1 = out_dir / "main-view.png"
                    page.screenshot(path=str(p1))
                    written.append(p1)
                    page.keyboard.press("Escape")

                    # 2. bulk-and-actions.png (2 files selected + bulk context menu)
                    for target_name in ("cli_sample.py", "README.md"):
                        row = page.locator(f'#file-tbody tr:has-text("{target_name}") input[type="checkbox"]')
                        row.click()
                    page.wait_for_selector("#bulk-bar:not([hidden])")
                    page.locator('#file-tbody tr:has-text("cli_sample.py")').click(button="right")
                    page.wait_for_selector("#row-menu:not([hidden])")
                    _wait_raf(page)
                    p2 = out_dir / "bulk-and-actions.png"
                    page.screenshot(path=str(p2))
                    written.append(p2)
                    page.keyboard.press("Escape")
                    page.click("#bulk-clear-btn")

                    # 3. shortcuts-modal.png (help dialog open)
                    page.click("#help-btn")
                    page.wait_for_selector("#help-dialog[open]")
                    _wait_raf(page)
                    p3 = out_dir / "shortcuts-modal.png"
                    page.screenshot(path=str(p3))
                    written.append(p3)
                    page.keyboard.press("Escape")

                    # 4. dark-mode.png (dark theme + vertical scroll-overflow cues)
                    _expand_for_dark_mode_scroll(workspace)
                    page.click("#refresh-btn")
                    page.wait_for_function("document.querySelectorAll('#file-tbody tr').length >= 25")
                    page.click("#theme-btn")
                    page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
                    page.evaluate("() => { const w = document.getElementById('table-wrap'); w.scrollTop = 180; }")
                    _wait_raf(page, 6)
                    p4 = out_dir / "dark-mode.png"
                    page.screenshot(path=str(p4))
                    written.append(p4)
                    ctx.close()
                finally:
                    browser.close()
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate all 4 deterministic 1280x800 README screenshots.")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "docs" / "screenshots"), help="Output directory")
    parser.add_argument("--bundle", default=str(REPO_ROOT / "file_browser.py"), help="Path to standalone bundle")
    args = parser.parse_args(argv)

    bundle = Path(args.bundle).resolve()
    if not bundle.is_file():
        print(f"error: bundle not found: {bundle}", file=sys.stderr)
        return 1
    out_dir = Path(args.out_dir).resolve()
    files = generate_screenshots(out_dir, bundle)
    for fp in files:
        print(f"Generated {fp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
