"""Shared Playwright Chromium harness and subprocess server for E2E test suites."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlsplit

from .helpers import REPO_ROOT

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - optional dev dependency
    sync_playwright = None  # type: ignore[assignment]


_LISTEN_RE = re.compile(r"Listening:\s+(?:\[([^\]]+)\]|([^:\s]+)):(\d+)")


def _drain_stream(stream) -> None:
    try:
        for _line in stream:
            pass
    except (OSError, ValueError):
        pass


def _is_allowed_browser_request_url(url: str) -> bool:
    """Allow only loopback origins and in-memory schemes inside Playwright E2E runs."""
    parsed = urlsplit(url)
    if parsed.scheme in ("data", "blob", "about"):
        return True
    if parsed.scheme in ("http", "https", "ws", "wss") and parsed.hostname in ("127.0.0.1", "::1", "localhost"):
        return True
    return False


class _SubprocessServer:
    """Launch Tiny File Browser as a real OS subprocess and stop it cleanly."""

    def __init__(self, args: list[str], env: dict[str, str] | None = None) -> None:
        self.args = args
        self.env = env
        self.proc: subprocess.Popen[str] | None = None
        self.port: int = 0
        self.base_url: str = ""

    def start(self) -> "_SubprocessServer":
        self.proc = subprocess.Popen(
            self.args,
            cwd=str(REPO_ROOT),
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert self.proc.stdout is not None and self.proc.stderr is not None
        deadline = time.monotonic() + 10.0
        banner_lines: list[str] = []
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                if self.proc.poll() is not None:
                    err = self.proc.stderr.read()
                    raise RuntimeError(
                        f"Server exited early ({self.proc.returncode}): {''.join(banner_lines)}{err}"
                    )
                time.sleep(0.02)
                continue
            banner_lines.append(line)
            match = _LISTEN_RE.search(line)
            if match:
                host = match.group(1) or match.group(2)
                self.port = int(match.group(3))
                self.base_url = f"http://{host}:{self.port}"
                threading.Thread(target=_drain_stream, args=(self.proc.stdout,), daemon=True).start()
                threading.Thread(target=_drain_stream, args=(self.proc.stderr,), daemon=True).start()
                return self
        self.stop()
        raise RuntimeError(f"Timed out waiting for server banner: {''.join(banner_lines)}")

    def stop(self) -> None:
        proc = self.proc
        if proc is None:
            return
        self.proc = None
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
        finally:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()


@unittest.skipUnless(
    sync_playwright is not None or os.environ.get("TFB_REQUIRE_E2E") == "1",
    "playwright is not installed",
)
class E2EBaseCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if sync_playwright is None:
            raise RuntimeError(
                "playwright is required when TFB_REQUIRE_E2E=1; run "
                "`python3 -BP -m pip install playwright && python3 -BP -m playwright install --with-deps chromium`"
            )
        cls._pw = sync_playwright().start()
        cls._browser = cls._pw.chromium.launch(ignore_default_args=["--hide-scrollbars"])
        cls._version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._browser.close()
        cls._pw.stop()

    def _start_bundle_server(self, root: Path, extra_args: list[str] | None = None) -> _SubprocessServer:
        cmd = [
            sys.executable,
            "-B",
            str(REPO_ROOT / "file_browser.py"),
            "--root",
            str(root),
            "--bind",
            "127.0.0.1",
            "--port",
            "0",
        ]
        if extra_args:
            cmd.extend(extra_args)
        srv = _SubprocessServer(cmd).start()
        self.addCleanup(srv.stop)
        return srv

    def _start_dev_server(self, root: Path) -> _SubprocessServer:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "tfb",
            "--root",
            str(root),
            "--bind",
            "127.0.0.1",
            "--port",
            "0",
        ]
        srv = _SubprocessServer(cmd, env=env).start()
        self.addCleanup(srv.stop)
        return srv

    def _make_temp_dir(self) -> Path:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def _open_page(
        self,
        *,
        viewport: tuple[int, int] = (1280, 800),
        color_scheme: str = "light",
        allow_console_errors: bool = False,
        reduced_motion: str = "no-preference",
        has_touch: bool = False,
        expected_http_error_statuses: tuple[int, ...] = (),
    ):
        ctx = self._browser.new_context(
            viewport={"width": viewport[0], "height": viewport[1]},
            color_scheme=color_scheme,
            reduced_motion=reduced_motion,
            has_touch=has_touch,
        )
        page = ctx.new_page()
        page_errors: list[str] = []
        console_errors: list[str] = []
        native_dialogs: list[tuple[str, str]] = []
        outbound_requests: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("dialog", lambda d: (native_dialogs.append((d.type, d.message)), d.dismiss()))
        page.on(
            "request",
            lambda req: outbound_requests.append(req.url) if not _is_allowed_browser_request_url(req.url) else None,
        )

        def _cleanup() -> None:
            ctx.close()
            self.assertEqual(outbound_requests, [], f"Forbidden non-loopback browser requests: {outbound_requests}")
            self.assertEqual(native_dialogs, [], f"Unexpected native browser dialogs: {native_dialogs}")
            self.assertEqual(page_errors, [], f"Uncaught page errors: {page_errors}")
            if not allow_console_errors:
                if expected_http_error_statuses:
                    allowed_markers = tuple(
                        f"Failed to load resource: the server responded with a status of {code} "
                        for code in expected_http_error_statuses
                    )
                    unexpected_console_errors = [
                        msg for msg in console_errors if not any(marker in msg for marker in allowed_markers)
                    ]
                    self.assertEqual(
                        unexpected_console_errors,
                        [],
                        f"Unexpected console errors: {unexpected_console_errors}",
                    )
                else:
                    self.assertEqual(console_errors, [], f"Console errors: {console_errors}")

        self.addCleanup(_cleanup)
        return page

    def _wait_ready(self, page) -> None:
        page.wait_for_selector("#file-tbody tr")
        page.wait_for_selector("#sync-status.live", timeout=5000)

    def _wait_raf(self, page, frames: int = 3) -> None:
        page.evaluate(
            f"() => new Promise(r => {{ let n={frames}; const f=()=>--n?requestAnimationFrame(f):r(); requestAnimationFrame(f); }})"
        )

    def _wait_animations(self, page) -> None:
        page.evaluate("() => Promise.all(document.getAnimations().map(a => a.finished.catch(() => {})))")
