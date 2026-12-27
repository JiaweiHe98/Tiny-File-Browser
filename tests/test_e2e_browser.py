"""Real-browser E2E and subprocess integration tests powered by Playwright Chromium."""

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
import urllib.error
from urllib.parse import urlsplit
import urllib.request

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
class BrowserE2EAndIntegrationTests(unittest.TestCase):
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

    def test_boot_version_dev_parity_and_stdin_cli(self) -> None:
        bundle_src = (REPO_ROOT / "file_browser.py").read_text(encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-", "--version"],
            input=bundle_src,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), f"Tiny File Browser {self._version}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hello.txt").write_text("hi\n", encoding="utf-8")

            # Dev-mode subprocess parity
            dev_srv = self._start_dev_server(root)
            dev_page = self._open_page()
            dev_page.goto(f"{dev_srv.base_url}/", wait_until="networkidle")
            self._wait_ready(dev_page)
            self.assertEqual(dev_page.locator(".version-badge").text_content(), f"v{self._version}")
            self.assertTrue(dev_page.locator("#theme-btn").is_visible())
            self.assertTrue(dev_page.locator("#table-shell").is_visible())

            # Bundled subprocess 2-RTT boot & gzip shell check
            bundle_srv = self._start_bundle_server(root)
            page = self._open_page()
            responses: dict[str, tuple[int, dict[str, str]]] = {}

            def _on_resp(resp) -> None:
                if resp.url == f"{bundle_srv.base_url}/":
                    responses["shell"] = (resp.status, dict(resp.headers))
                elif "/_tfb/api/list" in resp.url:
                    responses["list"] = (resp.status, dict(resp.headers))
                    self.assertIn("include_info=1", resp.url)

            page.on("response", _on_resp)
            page.goto(f"{bundle_srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)
            self.assertEqual(page.locator(".version-badge").text_content(), f"v{self._version}")
            self.assertIn("shell", responses)
            self.assertEqual(responses["shell"][0], 200)
            self.assertEqual(responses["shell"][1].get("content-encoding"), "gzip")
            self.assertTrue(responses["shell"][1].get("etag"))
            self.assertIn("list", responses)
            self.assertEqual(responses["list"][0], 200)

    def test_theme_toggle_persistence_and_os_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample.txt").write_text("data", encoding="utf-8")
            srv = self._start_bundle_server(root)

            def _read(pg) -> dict[str, object]:
                return pg.evaluate(
                    """() => ({
                        theme: document.documentElement.dataset.theme,
                        sun: getComputedStyle(document.querySelector('#theme-btn .icon-sun')).display,
                        moon: getComputedStyle(document.querySelector('#theme-btn .icon-moon')).display,
                        bg: getComputedStyle(document.body).backgroundColor,
                        primaryColor: getComputedStyle(document.getElementById('choose-files')).color,
                        stored: localStorage.getItem('tfb_theme_v2'),
                    })"""
                )

            # OS light -> toggle dark -> reload persists -> toggle light
            page = self._open_page(viewport=(900, 520), color_scheme="light")
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)
            s1 = _read(page)
            self.assertEqual(s1["theme"], "light")
            self.assertNotEqual(s1["moon"], "none")
            self.assertEqual(s1["sun"], "none")
            self.assertEqual(s1["bg"], "rgb(244, 246, 248)")
            self.assertIsNone(s1["stored"])

            page.click("#theme-btn")
            s2 = _read(page)
            self.assertEqual(s2["theme"], "dark")
            self.assertNotEqual(s2["sun"], "none")
            self.assertEqual(s2["moon"], "none")
            self.assertEqual(s2["bg"], "rgb(16, 20, 24)")
            self.assertEqual(s2["primaryColor"], "rgb(12, 25, 38)")
            self.assertEqual(s2["stored"], "dark")

            page.reload(wait_until="networkidle")
            self._wait_ready(page)
            s3 = _read(page)
            self.assertEqual(s3["theme"], "dark")
            self.assertEqual(s3["bg"], "rgb(16, 20, 24)")
            self.assertEqual(s3["stored"], "dark")

            page.click("#theme-btn")
            s4 = _read(page)
            self.assertEqual(s4["theme"], "light")
            self.assertEqual(s4["stored"], "light")

            # OS dark -> auto dark -> override to light
            dark_page = self._open_page(viewport=(900, 520), color_scheme="dark")
            dark_page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(dark_page)
            d1 = _read(dark_page)
            self.assertEqual(d1["theme"], "dark")
            self.assertEqual(d1["bg"], "rgb(16, 20, 24)")

            dark_page.click("#theme-btn")
            d2 = _read(dark_page)
            self.assertEqual(d2["theme"], "light")
            self.assertEqual(d2["bg"], "rgb(244, 246, 248)")
            self.assertEqual(d2["stored"], "light")

    def test_responsive_toolbar_no_bounce_and_fixed_columns(self) -> None:
        widths = [920, 840, 760, 685, 681, 680, 679, 678, 677, 676, 667, 660, 485, 481, 480, 360]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "file.txt").write_text("hello", encoding="utf-8")
            srv = self._start_bundle_server(root)

            for font_css in ("", 'body { font-family: "Liberation Sans", sans-serif !important; }'):
                for policy in ("Rename", "Overwrite", "Skip"):
                    page = self._open_page(viewport=(960, 800))
                    page.goto(f"{srv.base_url}/", wait_until="networkidle")
                    self._wait_ready(page)
                    if font_css:
                        page.add_style_tag(content=font_css)
                    page.evaluate(f"document.getElementById('conflict-label').textContent = '{policy}';")

                    prev_tb_h = 0
                    prev_tw_y = 0
                    snaps: dict[int, dict[str, object]] = {}
                    for w in widths:
                        page.set_viewport_size({"width": w, "height": 800})
                        self._wait_raf(page, 2)
                        info = page.evaluate(
                            """() => {
                                const tb = document.querySelector('.toolbar').getBoundingClientRect();
                                const tw = document.querySelector('#table-shell').getBoundingClientRect();
                                const cols = Array.from(document.querySelectorAll('#file-table th')).map(th => Math.round(th.getBoundingClientRect().width));
                                const btn = document.getElementById('theme-btn').getBoundingClientRect();
                                const hdr = document.querySelector('.header-actions').getBoundingClientRect();
                                return {
                                    tbH: Math.round(tb.height),
                                    twY: Math.round(tw.y),
                                    cols,
                                    docScrollW: document.documentElement.scrollWidth,
                                    btnVisible: btn.width > 0 && btn.left >= hdr.left - 1 && btn.right <= hdr.right + 1,
                                };
                            }"""
                        )
                        self.assertGreaterEqual(info["tbH"], prev_tb_h - 2, f"toolbar bounce at w={w} ({policy})")
                        self.assertGreaterEqual(info["twY"], prev_tw_y - 2, f"table bounce at w={w} ({policy})")
                        prev_tb_h = info["tbH"]
                        prev_tw_y = info["twY"]
                        snaps[w] = info

                    self.assertEqual(snaps[681]["tbH"], snaps[680]["tbH"])
                    self.assertEqual(snaps[680]["tbH"], snaps[677]["tbH"])
                    self.assertEqual(snaps[681]["twY"], snaps[680]["twY"])
                    self.assertEqual(snaps[680]["twY"], snaps[677]["twY"])
                    self.assertEqual(snaps[481]["tbH"], snaps[480]["tbH"])
                    self.assertEqual(snaps[481]["twY"], snaps[480]["twY"])
                    self.assertEqual(snaps[680]["cols"][0], 38)
                    self.assertEqual(snaps[680]["cols"][4], 112)
                    self.assertLessEqual(snaps[360]["docScrollW"], 360)
                    self.assertTrue(snaps[360]["btnVisible"])

    def test_scroll_overflow_cues_scrollbar_and_footer_range(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ten = root / "ten"
            ten.mkdir()
            for i in range(1, 11):
                (ten / f"item_{i:02d}.txt").write_text(f"row {i}\n", encoding="utf-8")

            thirty = root / "thirty"
            thirty.mkdir()
            for i in range(1, 31):
                name = f"alpha_{i - 28:02d}.txt" if i >= 29 else f"file_{i:02d}.txt"
                (thirty / name).write_text("line\n" * i, encoding="utf-8")

            srv = self._start_bundle_server(root)

            def _state(pg) -> dict[str, object]:
                return pg.evaluate(
                    """() => {
                        const sh = document.getElementById('table-shell');
                        return {
                            canUp: sh.classList.contains('can-scroll-up'),
                            canDown: sh.classList.contains('can-scroll-down'),
                            footer: document.getElementById('footer-stats').textContent,
                            theadH: sh.style.getPropertyValue('--thead-h').trim(),
                            vscrollW: sh.style.getPropertyValue('--vscroll-w').trim(),
                            hscrollH: sh.style.getPropertyValue('--hscroll-h').trim(),
                        };
                    }"""
                )

            # Large viewport -> no overflow cues
            lg = self._open_page(viewport=(1280, 800))
            lg.goto(f"{srv.base_url}/ten", wait_until="networkidle")
            self._wait_ready(lg)
            self._wait_raf(lg, 4)
            s_lg = _state(lg)
            self.assertFalse(s_lg["canUp"])
            self.assertFalse(s_lg["canDown"])
            self.assertNotIn("Showing ", s_lg["footer"])

            # Small viewport -> top, mid, bottom, H+V, filtered
            sm = self._open_page(viewport=(800, 400))
            sm.goto(f"{srv.base_url}/thirty", wait_until="networkidle")
            self._wait_ready(sm)
            self._wait_raf(sm, 4)
            s_top = _state(sm)
            self.assertFalse(s_top["canUp"])
            self.assertTrue(s_top["canDown"])
            self.assertTrue(str(s_top["footer"]).startswith("Showing 1\u2013"))
            self.assertIn("of 30 items", str(s_top["footer"]))
            self.assertGreater(int(str(s_top["theadH"]).rstrip("px")), 28)
            self.assertEqual(s_top["vscrollW"], "10px")

            sm.evaluate("document.getElementById('table-wrap').scrollTop = 350")
            self._wait_raf(sm, 4)
            s_mid = _state(sm)
            self.assertTrue(s_mid["canUp"])
            self.assertTrue(s_mid["canDown"])
            m = re.match(r"Showing (\d+)\u2013(\d+) of 30 items", str(s_mid["footer"]))
            self.assertIsNotNone(m, str(s_mid["footer"]))
            assert m is not None
            self.assertGreater(int(m.group(1)), 1)
            self.assertLess(int(m.group(2)), 30)

            sm.evaluate("const tw = document.getElementById('table-wrap'); tw.scrollTop = tw.scrollHeight;")
            self._wait_raf(sm, 4)
            s_bot = _state(sm)
            self.assertTrue(s_bot["canUp"])
            self.assertFalse(s_bot["canDown"])
            self.assertRegex(str(s_bot["footer"]), r"\u201330 of 30 items")

            sm.set_viewport_size({"width": 700, "height": 400})
            sm.evaluate("document.getElementById('table-wrap').scrollTop = 0")
            self._wait_raf(sm, 4)
            s_hv = _state(sm)
            self.assertEqual(s_hv["vscrollW"], "10px")
            self.assertEqual(s_hv["hscrollH"], "10px")

            sm.fill("#filter-input", "alpha_")
            self._wait_raf(sm, 4)
            s_flt = _state(sm)
            self.assertFalse(s_flt["canUp"])
            self.assertFalse(s_flt["canDown"])
            self.assertNotIn("Showing ", str(s_flt["footer"]))
            srv.stop()

    def test_navigation_breadcrumbs_and_path_jump(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deep = root / "alpha" / "beta" / "gamma" / "delta"
            deep.mkdir(parents=True)
            (deep / "leaf.txt").write_text("deep file\n", encoding="utf-8")

            srv = self._start_bundle_server(root)
            page = self._open_page(viewport=(1000, 700))
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)

            for folder in ("alpha", "beta", "gamma", "delta"):
                page.locator(f'.name-link:has-text("{folder}")').dblclick()
                page.wait_for_url(f"**/{folder}")
                self._wait_ready(page)

            self.assertIn("leaf.txt", page.locator("#file-tbody").text_content() or "")

            # Narrow to force breadcrumb overflow folding into ··· dropdown
            page.set_viewport_size({"width": 420, "height": 700})
            page.wait_for_selector(".crumb-ellipsis", timeout=3000)
            page.click(".crumb-ellipsis")
            page.wait_for_selector("#crumb-menu:not([hidden]) .menu-item")
            page.locator('#crumb-menu .menu-item:has-text("beta")').click()
            page.wait_for_url("**/alpha/beta")

            # Ctrl+L path edit jump
            page.keyboard.press("Control+l")
            page.wait_for_selector("#path-edit-input:visible")
            page.fill("#path-edit-input", "/alpha")
            page.press("#path-edit-input", "Enter")
            page.wait_for_url("**/alpha")

            # Back button to root
            page.click("#back-btn")
            page.wait_for_url(f"{srv.base_url}/")

    def test_file_crud_upload_preview_edit_bulk_and_shortcuts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hello.txt").write_text("original line\n", encoding="utf-8")
            (root / "second.txt").write_text("second content\n", encoding="utf-8")
            (root / "third.txt").write_text("third content\n", encoding="utf-8")
            (root / ".secret").write_text("hidden token\n", encoding="utf-8")
            nested = root / "sub"
            nested.mkdir()
            (nested / "deep_target.txt").write_text("found recursively\n", encoding="utf-8")

            upload_src = root / "_stage"
            upload_src.mkdir()
            upload_file = upload_src / "note.txt"
            upload_file.write_text("uploaded v1\n", encoding="utf-8")
            # Keep staging directory out of root browsing checks by placing outside root
            with tempfile.TemporaryDirectory() as stage_tmp:
                stage_file = Path(stage_tmp) / "note.txt"
                stage_file.write_text("uploaded v1\n", encoding="utf-8")
                (upload_src / "note.txt").unlink()
                upload_src.rmdir()

                srv = self._start_bundle_server(root)
                page = self._open_page(viewport=(1280, 800))
                page.goto(f"{srv.base_url}/", wait_until="networkidle")
                self._wait_ready(page)

                # Create folder
                page.click("#new-folder-btn")
                page.fill("#prompt-input", "created-dir")
                page.click("#prompt-submit-btn")
                page.wait_for_selector('.name-link:has-text("created-dir")')
                self.assertTrue((root / "created-dir").is_dir())

                # Upload (rename policy) twice
                page.set_input_files("#file-input", str(stage_file))
                page.wait_for_selector('.name-link:has-text("note.txt")')
                page.wait_for_selector('#upload-status[data-state="done"]')
                page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached")
                page.click("#close-upload-status")
                self.assertTrue(page.locator("#upload-status").is_hidden())
                page.set_input_files("#file-input", str(stage_file))
                page.wait_for_function(
                    "() => document.querySelectorAll('#file-tbody .name-link').length >= 6 && document.getElementById('upload-label').textContent.includes('1 uploaded')"
                )
                page.wait_for_selector('#upload-status[data-state="done"]')
                page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached")
                note_files = sorted(p.name for p in root.glob("note*.txt"))
                self.assertEqual(len(note_files), 2, note_files)

                # Switch conflict policy to Skip and re-upload
                page.click("#conflict-trigger")
                page.click('#conflict-panel [data-value="skip"]')
                page.set_input_files("#file-input", str(stage_file))
                page.wait_for_function(
                    "() => document.getElementById('upload-results').textContent.includes('Skipped')"
                )
                page.wait_for_selector('#upload-status[data-state="warn"]')
                page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached")
                page.click("#close-upload-status")
                self.assertTrue(page.locator("#upload-status").is_hidden())

                # Preview & inline edit
                page.locator('.name-link:has-text("hello.txt")').dblclick()
                page.wait_for_selector("#preview-dialog[open]")
                page.wait_for_selector("#preview-edit-btn:not([hidden])")
                page.click("#preview-wrap-btn")
                self.assertEqual(page.locator("#preview-wrap-btn").text_content(), "Wrap: Off")
                page.click("#preview-edit-btn")
                page.fill("#preview-editor-textarea", "edited via e2e\n")
                page.click("#preview-save-btn")
                page.wait_for_function(
                    "() => document.querySelector('#preview-body pre.preview-code')?.textContent === 'edited via e2e\\n'"
                )
                self.assertEqual((root / "hello.txt").read_text(encoding="utf-8"), "edited via e2e\n")
                page.click("#preview-close-btn")

                # Rename via row menu
                page.click('button[aria-label="Actions for hello.txt"]')
                page.locator('#row-menu .menu-item:has-text("Rename")').click()
                page.fill("#prompt-input", "hello-renamed.txt")
                page.click("#prompt-submit-btn")
                page.wait_for_selector('.name-link:has-text("hello-renamed.txt")')
                self.assertFalse((root / "hello.txt").exists())
                self.assertTrue((root / "hello-renamed.txt").exists())

                # Delete via row menu (custom #confirm-dialog)
                page.click('button[aria-label="Actions for hello-renamed.txt"]')
                page.locator('#row-menu .menu-item:has-text("Delete")').click()
                page.wait_for_selector("#confirm-dialog[open]")
                self.assertEqual(page.locator("#confirm-title").text_content(), "Delete File")
                page.click("#confirm-submit-btn")
                page.wait_for_function(
                    "() => !document.getElementById('file-tbody').textContent.includes('hello-renamed.txt')"
                )
                self.assertFalse((root / "hello-renamed.txt").exists())

                # Shift+Click range select + Bulk ZIP download + clear
                checkboxes = page.locator("#file-tbody input[type='checkbox']")
                checkboxes.nth(0).click()
                checkboxes.nth(2).click(modifiers=["Shift"])
                self.assertIn("3 selected", page.locator("#bulk-summary").text_content() or "")
                with page.expect_response(lambda r: "/_tfb/api/archive" in r.url and r.request.method == "POST") as resp_info:
                    page.click("#bulk-zip-btn")
                arch_resp = resp_info.value
                self.assertEqual(arch_resp.status, 200)
                self.assertIn("application/zip", arch_resp.headers.get("content-type", ""))
                page.click("#bulk-clear-btn")
                self.assertTrue(page.locator("#bulk-bar").is_hidden())

                # Hidden dotfiles toggle
                self.assertNotIn(".secret", page.locator("#file-tbody").text_content() or "")
                page.check("#hidden-toggle")
                page.wait_for_selector('.name-link:has-text(".secret")')
                page.uncheck("#hidden-toggle")
                self.assertNotIn(".secret", page.locator("#file-tbody").text_content() or "")

                # Recursive search
                page.check("#recursive-toggle")
                page.fill("#filter-input", "deep_target")
                page.wait_for_selector('.name-link:has-text("deep_target.txt")')
                page.fill("#filter-input", "")
                page.uncheck("#recursive-toggle")

                # Sorting by Size and Modified
                page.click('th[data-sort="size"] .sort-btn')
                self.assertEqual(page.locator('th[data-sort="size"] .sort-arrow').text_content(), "▲")
                page.click('th[data-sort="mtime"] .sort-btn')
                self.assertEqual(page.locator('th[data-sort="mtime"] .sort-arrow').text_content(), "▲")

                # Keyboard shortcuts modal open & close
                page.keyboard.press("?")
                page.wait_for_selector("#help-dialog[open]")
                page.keyboard.press("Escape")
                page.wait_for_function("() => !document.getElementById('help-dialog').open")

    def test_two_tab_websocket_live_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            srv = self._start_bundle_server(root)

            page_a = self._open_page()
            page_b = self._open_page()
            page_a.goto(f"{srv.base_url}/", wait_until="networkidle")
            page_b.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page_a)
            self._wait_ready(page_b)

            page_a.click("#new-folder-btn")
            page_a.fill("#prompt-input", "live-sync-dir")
            page_a.click("#prompt-submit-btn")
            page_a.wait_for_selector('.name-link:has-text("live-sync-dir")')
            page_b.wait_for_selector('.name-link:has-text("live-sync-dir")', timeout=5000)

    def test_readonly_and_token_auth_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "readme.txt").write_text("read only test\n", encoding="utf-8")

            # Read-only mode
            ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
            ro_page = self._open_page(viewport=(920, 600))
            ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
            self._wait_ready(ro_page)
            self.assertTrue(ro_page.locator("#readonly-badge").is_visible())
            self.assertTrue(ro_page.locator("#write-controls").is_hidden())

            # Read-only bulk bar: 0px shift, ZIP & Clear visible, write-only actions & upload dock hidden
            ro_before = ro_page.evaluate(
                "() => ({ sh: document.getElementById('table-shell').getBoundingClientRect().y, r0: document.querySelector('#file-tbody tr').getBoundingClientRect().y })"
            )
            ro_page.locator("#file-tbody input[type='checkbox']").nth(0).click()
            self._wait_animations(ro_page)
            ro_after = ro_page.evaluate(
                "() => ({ sh: document.getElementById('table-shell').getBoundingClientRect().y, r0: document.querySelector('#file-tbody tr').getBoundingClientRect().y })"
            )
            self.assertLessEqual(abs(ro_after["sh"] - ro_before["sh"]), 1.0)
            self.assertLessEqual(abs(ro_after["r0"] - ro_before["r0"]), 1.0)
            self.assertTrue(ro_page.locator("#bulk-bar").is_visible())
            self.assertTrue(ro_page.locator("#bulk-zip-btn").is_visible())
            self.assertTrue(ro_page.locator("#bulk-clear-btn").is_visible())
            for hidden_sel in ("#bulk-move-btn", "#bulk-copy-btn", "#bulk-delete-btn", "#upload-status"):
                self.assertTrue(ro_page.locator(hidden_sel).is_hidden(), hidden_sel)
            ro_page.click("#bulk-clear-btn")
            self.assertTrue(ro_page.locator("#bulk-bar").is_hidden())

            ro_page.click('button[aria-label="Actions for readme.txt"]')
            menu_text = ro_page.locator("#row-menu").text_content() or ""
            for forbidden in ("Rename", "Move...", "Copy...", "Delete"):
                self.assertNotIn(forbidden, menu_text)
            ro_page.keyboard.press("Escape")

            for w in (920, 681, 680, 677, 480, 360):
                ro_page.set_viewport_size({"width": w, "height": 600})
                self._wait_raf(ro_page, 2)
                tb_h = ro_page.evaluate("() => Math.round(document.querySelector('.toolbar').getBoundingClientRect().height)")
                self.assertLessEqual(tb_h, 40, f"read-only toolbar wrapped at w={w}: {tb_h}")

            # Token auth mode
            token = "e2e-secret-token"
            tok_srv = self._start_bundle_server(root, extra_args=["--token", token])
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"{tok_srv.base_url}/")
            self.assertEqual(ctx.exception.code, 401)
            ctx.exception.close()

            tok_page = self._open_page()
            tok_page.goto(f"{tok_srv.base_url}/?token={token}", wait_until="networkidle")
            self._wait_ready(tok_page)
            self.assertEqual(tok_page.url, f"{tok_srv.base_url}/")
            self.assertIn("readme.txt", tok_page.locator("#file-tbody").text_content() or "")

    def test_preview_modal_long_filename_keeps_actions_aligned(self) -> None:
        long_txt = ("very_long_report_filename_with_descenders_gpqyj_" * 3)[:136] + ".txt"
        long_png = ("extremely_long_screenshot_image_filename_gpqyj__" * 3)[:136] + ".png"
        # Minimal valid 1x1 PNG
        tiny_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
            b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / long_txt).write_text("preview header layout check\n", encoding="utf-8")
            (root / long_png).write_bytes(tiny_png)
            srv = self._start_bundle_server(root)

            def _metrics(pg) -> dict[str, object]:
                return pg.evaluate(
                    """() => {
                        const dlg = document.getElementById('preview-dialog');
                        const dRect = dlg.getBoundingClientRect();
                        const tg = dlg.querySelector('.modal-title-group').getBoundingClientRect();
                        const title = document.getElementById('preview-title');
                        const tRect = title.getBoundingClientRect();
                        const actionsEl = dlg.querySelector('.modal-actions');
                        const aRect = actionsEl.getBoundingClientRect();
                        const btns = Array.from(actionsEl.querySelectorAll('button, a'))
                            .filter(el => !el.hidden && getComputedStyle(el).display !== 'none');
                        const fsEl = document.getElementById('preview-fullscreen-btn');
                        const fRect = fsEl.getBoundingClientRect();
                        const closeEl = document.getElementById('preview-close-btn');
                        const cRect = closeEl.getBoundingClientRect();
                        const centers = btns.concat([fsEl, closeEl]).map(el => {
                            const r = el.getBoundingClientRect();
                            return r.top + r.height / 2;
                        });
                        return {
                            dlgScrollW: dlg.scrollWidth,
                            dlgClientW: dlg.clientWidth,
                            dlgRight: dRect.right,
                            titleAttr: title.title,
                            titleScrollW: title.scrollWidth,
                            titleClientW: title.clientWidth,
                            titleH: tRect.height,
                            titleRight: tRect.right,
                            titleGroupBottom: tg.bottom,
                            actionsLeft: aRect.left,
                            actionsTop: aRect.top,
                            fsTop: fRect.top,
                            fsRight: fRect.right,
                            closeLeft: cRect.left,
                            closeTop: cRect.top,
                            closeRight: cRect.right,
                            maxCenterDiff: Math.max(...centers) - Math.min(...centers),
                        };
                    }"""
                )

            # Desktop check: 1280x800 and 900x600 for both long .txt and long .png
            for vp in ((1280, 800), (900, 600)):
                page = self._open_page(viewport=vp)
                page.goto(f"{srv.base_url}/", wait_until="networkidle")
                self._wait_ready(page)

                for fname, wait_sel in ((long_txt, "#preview-edit-btn:not([hidden])"), (long_png, "#preview-image")):
                    page.locator(f'.name-link[title="{fname}"]').dblclick()
                    page.wait_for_selector("#preview-dialog[open]")
                    page.wait_for_selector(wait_sel)
                    self._wait_raf(page, 2)
                    m = _metrics(page)
                    self.assertEqual(m["titleAttr"], fname)
                    self.assertGreater(m["titleScrollW"], m["titleClientW"], f"expected ellipsis at {vp} for {fname}")
                    self.assertLess(m["titleH"], 28, f"expected single-line title at {vp}: {m}")
                    self.assertLess(m["titleRight"], m["actionsLeft"], f"title overlapped actions at {vp}: {m}")
                    self.assertLessEqual(m["maxCenterDiff"], 4.0, f"header buttons wrapped at {vp} for {fname}: {m}")
                    self.assertLessEqual(m["fsRight"], m["closeLeft"] + 1, f"fullscreen overlapped close at {vp}: {m}")
                    self.assertLessEqual(m["closeRight"], m["dlgRight"] + 1, f"close btn overflowed at {vp}: {m}")
                    self.assertLessEqual(m["dlgScrollW"], m["dlgClientW"] + 1, f"dialog overflowed at {vp}: {m}")
                    page.click("#preview-close-btn")
                    page.wait_for_function("() => !document.getElementById('preview-dialog').open")

            # Mobile check: 360x640 -> fullscreen + close stay top-right on Row 1, actions below Row 1, no overflow
            mob = self._open_page(viewport=(360, 640))
            mob.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(mob)
            mob.locator(f'.name-link[title="{long_txt}"]').dblclick()
            mob.wait_for_selector("#preview-dialog[open]")
            mob.wait_for_selector("#preview-edit-btn:not([hidden])")
            self._wait_raf(mob, 2)
            mm = _metrics(mob)
            self.assertEqual(mm["titleAttr"], long_txt)
            self.assertLessEqual(mm["fsTop"], mm["titleGroupBottom"], f"fullscreen dropped below title group on mobile: {mm}")
            self.assertLessEqual(mm["closeTop"], mm["titleGroupBottom"], f"close dropped below title group on mobile: {mm}")
            self.assertLessEqual(mm["fsRight"], mm["closeLeft"] + 1, f"fullscreen overlapped close on mobile: {mm}")
            self.assertLessEqual(mm["closeRight"], mm["dlgRight"] + 1, f"close overflowed on mobile: {mm}")
            self.assertGreaterEqual(mm["actionsTop"], mm["titleGroupBottom"] - 1, f"actions overlapped row 1 on mobile: {mm}")
            self.assertLessEqual(mm["dlgScrollW"], mm["dlgClientW"] + 1, f"mobile dialog overflowed: {mm}")

    def test_zero_layout_shift_multi_viewport_collision_scroll_dark_and_reduced_motion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as stage_tmp:
            root = Path(tmp)
            for i in range(1, 6):
                (root / f"folder_{i:02d}").mkdir()
            for i in range(1, 22):
                (root / f"file_{i:02d}.txt").write_text("line\n" * i, encoding="utf-8")
            stage_file = Path(stage_tmp) / "up.txt"
            stage_file.write_text("upload payload\n", encoding="utf-8")

            srv = self._start_bundle_server(root)
            page = self._open_page(viewport=(1280, 800), color_scheme="light")
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)

            def _y_pos() -> dict[str, float]:
                self._wait_animations(page)
                self._wait_raf(page, 2)
                return page.evaluate(
                    "() => ({ sh: document.getElementById('table-shell').getBoundingClientRect().y, r0: document.querySelector('#file-tbody tr').getBoundingClientRect().y })"
                )

            base = _y_pos()
            cbs = page.locator("#file-tbody input[type='checkbox']")
            cbs.nth(0).click()
            p_sel = _y_pos()
            self.assertLessEqual(abs(p_sel["sh"] - base["sh"]), 1.0)
            self.assertLessEqual(abs(p_sel["r0"] - base["r0"]), 1.0)

            cbs.nth(2).click(modifiers=["Shift"])
            p_shift = _y_pos()
            self.assertLessEqual(abs(p_shift["sh"] - base["sh"]), 1.0)
            self.assertLessEqual(abs(p_shift["r0"] - base["r0"]), 1.0)

            # Start upload -> expanded dock -> collapsed dock -> done -> dismiss
            page.set_input_files("#file-input", str(stage_file))
            page.wait_for_selector('#upload-status[data-state="done"]')
            page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached")
            p_up_exp = _y_pos()
            self.assertLessEqual(abs(p_up_exp["sh"] - base["sh"]), 1.0)
            self.assertLessEqual(abs(p_up_exp["r0"] - base["r0"]), 1.0)

            # Check 4-viewport zero collision, non-clipping, single-line footer
            for vp in ((1280, 800), (1024, 700), (680, 600), (360, 640)):
                page.set_viewport_size({"width": vp[0], "height": vp[1]})
                page.click("#copy-path-btn")
                page.wait_for_selector("#toast-container .toast")
                self._wait_animations(page)
                self._wait_raf(page, 2)
                m = page.evaluate(
                    """() => {
                        const toast = document.querySelector('#toast-container .toast').getBoundingClientRect();
                        const up = document.getElementById('upload-status').getBoundingClientRect();
                        const footer = document.querySelector('.app-footer').getBoundingClientRect();
                        const bulkEl = document.getElementById('bulk-bar');
                        const bulk = bulkEl.getBoundingClientRect();
                        const check = document.querySelector('th.check-cell').getBoundingClientRect();
                        const r0 = document.querySelector('#file-tbody tr').getBoundingClientRect();
                        const btns = Array.from(bulkEl.querySelectorAll('button')).filter(b => !b.hidden && getComputedStyle(b).display !== 'none');
                        return {
                            toastBottom: toast.bottom,
                            upTop: up.top,
                            upBottom: up.bottom,
                            footerTop: footer.top,
                            footerH: footer.height,
                            bulkBottom: bulk.bottom,
                            bulkLeft: bulk.left,
                            bulkRight: bulk.right,
                            bulkScrollW: bulkEl.scrollWidth,
                            bulkClientW: bulkEl.clientWidth,
                            checkRight: check.right,
                            r0Top: r0.top,
                            docScrollW: document.documentElement.scrollWidth,
                            maxBtnRight: Math.max(...btns.map(b => b.getBoundingClientRect().right)),
                            maxBtnBottom: Math.max(...btns.map(b => b.getBoundingClientRect().bottom)),
                        };
                    }"""
                )
                self.assertLessEqual(m["toastBottom"], m["upTop"] + 0.5, f"toast overlapped upload at {vp}: {m}")
                self.assertLessEqual(m["upBottom"], m["footerTop"] + 0.5, f"upload overlapped footer at {vp}: {m}")
                self.assertLessEqual(m["footerH"], 34.0, f"footer wrapped at {vp}: {m}")
                self.assertLessEqual(m["bulkBottom"], m["r0Top"] + 1.0, f"bulk bar overlapped row 0 at {vp}: {m}")
                self.assertLessEqual(m["docScrollW"], vp[0], f"horizontal overflow at {vp}: {m}")
                self.assertLessEqual(m["bulkScrollW"], m["bulkClientW"] + 1, f"bulk bar overflowed at {vp}: {m}")
                self.assertGreaterEqual(m["bulkLeft"], m["checkRight"] - 1, f"bulk bar overlapped check cell at {vp}: {m}")
                self.assertLessEqual(m["maxBtnRight"], m["bulkRight"] + 1, f"bulk button clipped right at {vp}: {m}")
                self.assertLessEqual(m["maxBtnBottom"], m["bulkBottom"] + 1, f"bulk button wrapped at {vp}: {m}")

            # Real #row-menu vs #floating-dock overlap verified with elementFromPoint()
            page.set_viewport_size({"width": 900, "height": 520})
            page.evaluate("document.getElementById('table-wrap').scrollTop = 0")
            self._wait_raf(page, 2)
            overlapped = False
            action_btns = page.locator("#file-tbody tr .row-btn[aria-label^='Actions for ']")
            for idx in range(action_btns.count() - 1, -1, -1):
                btn = action_btns.nth(idx)
                btn.evaluate(
                    """(el) => {
                        const wrap = document.getElementById('table-wrap');
                        const row = el.closest('tr');
                        if (wrap && row) wrap.scrollTop = Math.max(0, row.offsetTop - 42);
                    }"""
                )
                self._wait_raf(page, 1)
                clickable = btn.evaluate(
                    """(el) => {
                        const r = el.getBoundingClientRect();
                        if (r.top < 0 || r.bottom > window.innerHeight) return false;
                        const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                        return Boolean(hit && (hit === el || el.contains(hit)));
                    }"""
                )
                if not clickable:
                    continue
                btn.click()
                self._wait_animations(page)
                probe = page.evaluate(
                    """() => {
                        const menu = document.getElementById('row-menu');
                        const up = document.getElementById('upload-status');
                        const mr = menu.getBoundingClientRect();
                        const ur = up.getBoundingClientRect();
                        const left = Math.max(mr.left, ur.left);
                        const right = Math.min(mr.right, ur.right);
                        const top = Math.max(mr.top, ur.top);
                        const bottom = Math.min(mr.bottom, ur.bottom);
                        if (right - left <= 2 || bottom - top <= 2) return { hit: false };
                        const cx = (left + right) / 2;
                        const cy = (top + bottom) / 2;
                        const el = document.elementFromPoint(cx, cy);
                        return { hit: true, onTop: Boolean(el && menu.contains(el)), tag: el ? el.tagName : null };
                    }"""
                )
                page.keyboard.press("Escape")
                if probe["hit"]:
                    self.assertTrue(probe["onTop"], f"#row-menu buried under #floating-dock: {probe}")
                    overlapped = True
                    break
            self.assertTrue(overlapped, "Expected at least one row menu to overlap expanded #upload-status")

            # Collapsed tray shift check, dismiss, and clear
            page.set_viewport_size({"width": 1280, "height": 800})
            page.evaluate("document.getElementById('table-wrap').scrollTop = 0")
            self._wait_raf(page, 2)
            page.click("#upload-collapse-btn")
            p_up_col = _y_pos()
            self.assertLessEqual(abs(p_up_col["sh"] - base["sh"]), 1.0)
            self.assertLessEqual(abs(p_up_col["r0"] - base["r0"]), 1.0)
            page.click("#close-upload-status")
            p_up_cls = _y_pos()
            self.assertLessEqual(abs(p_up_cls["sh"] - base["sh"]), 1.0)
            page.click("#bulk-clear-btn")
            p_clr = _y_pos()
            self.assertLessEqual(abs(p_clr["sh"] - base["sh"]), 1.0)

            # Horizontal scroll sticky th.check-cell at 700x500
            page.set_viewport_size({"width": 700, "height": 500})
            self._wait_raf(page, 3)
            page.evaluate("document.getElementById('table-wrap').scrollLeft = 80")
            self._wait_raf(page, 2)
            page.locator("#file-tbody input[type='checkbox']").nth(0).click()
            self._wait_raf(page, 2)
            hs = page.evaluate(
                """() => {
                    const sh = document.getElementById('table-shell');
                    const cc = document.querySelector('th.check-cell').getBoundingClientRect();
                    const bb = document.getElementById('bulk-bar').getBoundingClientRect();
                    const sa = document.getElementById('select-all');
                    const sr = sa.getBoundingClientRect();
                    const hit = document.elementFromPoint(sr.left + sr.width / 2, sr.top + sr.height / 2);
                    return {
                        hscrollH: sh.style.getPropertyValue('--hscroll-h').trim(),
                        ccLeft: cc.left,
                        shLeft: sh.getBoundingClientRect().left,
                        bbLeft: bb.left,
                        ccRight: cc.right,
                        hitSelectAll: hit === sa,
                    };
                }"""
            )
            self.assertEqual(hs["hscrollH"], "10px")
            self.assertLessEqual(abs(hs["ccLeft"] - (hs["shLeft"] + 1)), 1.5)
            self.assertGreaterEqual(hs["bbLeft"], hs["ccRight"] - 1.5)
            self.assertTrue(hs["hitSelectAll"], f"Sticky #select-all covered after hscroll: {hs}")

            # Light-mode confirm button color check
            page.click("#bulk-delete-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            light_colors = page.evaluate(
                """() => {
                    const btn = document.getElementById('confirm-submit-btn');
                    return { bg: getComputedStyle(btn).backgroundColor, color: getComputedStyle(btn).color };
                }"""
            )
            self.assertEqual(light_colors["bg"], "rgb(178, 51, 51)")
            self.assertEqual(light_colors["color"], "rgb(255, 255, 255)")
            page.click("#confirm-cancel-btn")

            # Dark mode exact color checks at 1280x800 and 360x640
            dark_page = self._open_page(viewport=(1280, 800), color_scheme="dark")
            dark_page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(dark_page)
            dark_page.locator("#file-tbody input[type='checkbox']").nth(0).click()
            dark_page.set_input_files("#file-input", str(stage_file))
            dark_page.wait_for_selector('#upload-status[data-state="done"]')
            for vp in ((1280, 800), (360, 640)):
                dark_page.set_viewport_size({"width": vp[0], "height": vp[1]})
                self._wait_raf(dark_page, 2)
                dc = dark_page.evaluate(
                    """() => ({
                        bulkBg: getComputedStyle(document.getElementById('bulk-bar')).backgroundColor,
                        checkBg: getComputedStyle(document.querySelector('th.check-cell')).backgroundColor,
                        upBg: getComputedStyle(document.getElementById('upload-status')).backgroundColor,
                    })"""
                )
                self.assertEqual(dc["bulkBg"], "rgb(22, 43, 61)")
                self.assertEqual(dc["checkBg"], "rgb(22, 43, 61)")
                self.assertEqual(dc["upBg"], "rgb(23, 29, 35)")
            dark_page.click("#bulk-delete-btn")
            dark_page.wait_for_selector("#confirm-dialog[open]")
            dark_dlg = dark_page.evaluate(
                """() => {
                    const btn = document.getElementById('confirm-submit-btn');
                    return {
                        confirmBg: getComputedStyle(document.getElementById('confirm-dialog')).backgroundColor,
                        promptBg: getComputedStyle(document.getElementById('prompt-dialog')).backgroundColor,
                        btnBg: getComputedStyle(btn).backgroundColor,
                        btnColor: getComputedStyle(btn).color,
                    };
                }"""
            )
            self.assertEqual(dark_dlg["confirmBg"], dark_dlg["promptBg"])
            self.assertEqual(dark_dlg["btnBg"], "rgb(255, 137, 137)")
            self.assertEqual(dark_dlg["btnColor"], "rgb(27, 11, 11)")
            dark_page.click("#confirm-cancel-btn")

            # Reduced motion check
            rm_page = self._open_page(viewport=(1280, 800), reduced_motion="reduce")
            rm_page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(rm_page)
            rm_page.locator("#file-tbody input[type='checkbox']").nth(0).click()
            rm_page.set_input_files("#file-input", str(stage_file))
            rm_page.wait_for_selector('#upload-status[data-state="done"]')
            anims = rm_page.evaluate(
                """() => ({
                    bulk: getComputedStyle(document.getElementById('bulk-bar')).animationName,
                    up: getComputedStyle(document.getElementById('upload-status')).animationName,
                })"""
            )
            self.assertEqual(anims["bulk"], "none")
            self.assertEqual(anims["up"], "none")

    def test_select_all_indeterminate_shift_clamp_escape_and_honest_sizing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
            root = Path(tmp)
            outside_file = Path(outside_tmp) / "secret.txt"
            outside_file.write_text("X" * 9999, encoding="utf-8")
            (root / "dir_a").mkdir()
            (root / "dir_empty").mkdir()
            (root / "a_file.txt").write_text("hello", encoding="utf-8")  # 5 B
            (root / "b_empty.txt").write_bytes(b"")  # 0 B
            (root / "c_file.txt").write_text("world!", encoding="utf-8")  # 6 B
            os.symlink("missing_target", root / "d_broken")
            os.symlink(str(outside_file), root / "e_escaped")

            srv = self._start_bundle_server(root)
            page = self._open_page(viewport=(1280, 800))
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)

            def _sa() -> dict[str, bool]:
                return page.evaluate(
                    "() => { const s = document.getElementById('select-all'); return { checked: s.checked, ind: s.indeterminate }; }"
                )

            def _row_cb(name: str):
                return page.locator(f'input[aria-label="Select {name}"]')

            # Initial indeterminate state & footer mixed stats
            self.assertEqual(_sa(), {"checked": False, "ind": False})
            footer_mixed = page.locator("#footer-stats").text_content() or ""
            self.assertEqual(footer_mixed, "7 items (2 folders, 3 files: 11 B, 2 other)")

            # Single select -> indeterminate; pure folder
            _row_cb("dir_a").click()
            self.assertEqual(_sa(), {"checked": False, "ind": True})
            self.assertEqual(page.locator("#bulk-summary").text_content(), "1 selected (1 folder)")
            self.assertIn("folder sizes are not calculated", page.locator("#bulk-summary").get_attribute("title") or "")

            # Folder + file mix -> never show partial byte sum in main text
            _row_cb("a_file.txt").click()
            self.assertEqual(page.locator("#bulk-summary").text_content(), "2 selected (1 folder, 1 file)")
            mixed_title = page.locator("#bulk-summary").get_attribute("title") or ""
            self.assertIn("2 selected (1 folder, 1 file)", mixed_title)
            self.assertIn("1 file: 5 B", mixed_title)

            # Dropdown-first Escape: open row menu, 1st Escape closes menu keeping selection, 2nd clears selection
            page.click('button[aria-label="Actions for a_file.txt"]')
            page.wait_for_selector("#row-menu:not([hidden])")
            page.keyboard.press("Escape")
            self.assertTrue(page.locator("#row-menu").is_hidden())
            self.assertTrue(page.locator("#bulk-bar").is_visible())
            page.keyboard.press("Escape")
            self.assertTrue(page.locator("#bulk-bar").is_hidden())
            self.assertEqual(_sa(), {"checked": False, "ind": False})

            # Pure 0 B empty file
            _row_cb("b_empty.txt").click()
            self.assertEqual(page.locator("#bulk-summary").text_content(), "1 selected (0 B)")
            self.assertEqual(page.locator("#bulk-summary").get_attribute("title"), "1 selected (0 B)")

            # Pure measurable files
            _row_cb("a_file.txt").click()
            _row_cb("c_file.txt").click()
            self.assertEqual(page.locator("#bulk-summary").text_content(), "3 selected (11 B)")
            page.click("#bulk-clear-btn")

            # Single broken symlink, broken + file, escaped + file (no external size leak)
            _row_cb("d_broken").click()
            self.assertEqual(page.locator("#bulk-summary").text_content(), "1 selected (1 other)")
            _row_cb("a_file.txt").click()
            self.assertEqual(page.locator("#bulk-summary").text_content(), "2 selected (1 file, 1 other)")
            _row_cb("d_broken").click()
            _row_cb("e_escaped").click()
            self.assertEqual(page.locator("#bulk-summary").text_content(), "2 selected (1 file, 1 other)")
            esc_title = page.locator("#bulk-summary").get_attribute("title") or ""
            self.assertNotIn("9.8 KB", esc_title)
            self.assertIn("1 file: 5 B", esc_title)
            page.click("#bulk-clear-btn")

            # Manually select all visible -> checked=true, ind=false; uncheck 1 -> ind=true
            all_names = ["dir_a", "dir_empty", "a_file.txt", "b_empty.txt", "c_file.txt", "d_broken", "e_escaped"]
            for n in all_names:
                _row_cb(n).click()
            self.assertEqual(_sa(), {"checked": True, "ind": False})
            _row_cb("c_file.txt").click()
            self.assertEqual(_sa(), {"checked": False, "ind": True})
            page.click("#bulk-clear-btn")

            # selectedMeta retention across filter hiding selected rows
            _row_cb("dir_a").click()
            _row_cb("a_file.txt").click()
            page.fill("#filter-input", "c_file")
            self.assertEqual(page.locator("#bulk-summary").text_content(), "2 selected (1 folder, 1 file)")
            # Filter shrink + Shift+Click must not throw TypeError
            _row_cb("c_file.txt").click(modifiers=["Shift"])
            page.fill("#filter-input", "")
            page.click("#bulk-clear-btn")

            # preserveScroll refresh prunes externally deleted file
            _row_cb("a_file.txt").click()
            _row_cb("c_file.txt").click()
            self.assertEqual(page.locator("#bulk-summary").text_content(), "2 selected (11 B)")
            (root / "c_file.txt").unlink()
            page.click("#refresh-btn")
            page.wait_for_function("() => !document.getElementById('file-tbody').textContent.includes('c_file.txt')")
            self.assertEqual(page.locator("#bulk-summary").text_content(), "1 selected (5 B)")
            page.click("#bulk-clear-btn")

            # Folder-only view omits 0 B; empty folder shows 0 items & unchecked select-all
            page.locator('.name-link:has-text("dir_a")').dblclick()
            page.wait_for_url("**/dir_a")
            self._wait_ready(page)
            self.assertEqual(page.locator("#footer-stats").text_content(), "0 items")
            self.assertEqual(_sa(), {"checked": False, "ind": False})
            page.click("#back-btn")
            page.wait_for_url(f"{srv.base_url}/")
            (root / "folder_only_test").mkdir()
            (root / "folder_only_test" / "sub1").mkdir()
            (root / "folder_only_test" / "sub2").mkdir()
            page.click("#refresh-btn")
            page.wait_for_selector('.name-link:has-text("folder_only_test")')
            page.locator('.name-link:has-text("folder_only_test")').dblclick()
            page.wait_for_url("**/folder_only_test")
            self._wait_ready(page)
            self.assertEqual(page.locator("#footer-stats").text_content(), "2 items (2 folders)")

    def test_upload_dock_lifecycle_fifo_queue_empty_dirs_and_error_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as stage_tmp:
            root = Path(tmp)
            (root / "dirA").mkdir()
            (root / "dirB").mkdir()
            (root / "dirA" / "batch2.txt").write_text("existing\n", encoding="utf-8")

            f1 = Path(stage_tmp) / "batch1.txt"
            f1.write_text("first batch payload\n", encoding="utf-8")
            f2 = Path(stage_tmp) / "batch2.txt"
            f2.write_text("new batch2 payload\n", encoding="utf-8")
            f_zero = Path(stage_tmp) / "zero.txt"
            f_zero.write_bytes(b"")

            srv = self._start_bundle_server(root)
            page = self._open_page(viewport=(1280, 800))
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)

            # Controlled non-blocking held route for upload lifecycle & FIFO queue testing
            held = []

            def _hold_upload(route) -> None:
                held.append(route)

            page.route("**/_tfb/api/upload*", _hold_upload)
            self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))

            # Start Batch 1 in root
            page.set_input_files("#file-input", str(f1))
            page.wait_for_function("() => document.getElementById('upload-status').dataset.state === 'uploading'")
            page.wait_for_timeout(150)
            self.assertEqual(len(held), 1)
            self.assertEqual(page.locator("#upload-collapse-btn").get_attribute("aria-expanded"), "true")

            # Toggle collapse via button and non-button header click (no double-toggle)
            page.click("#upload-collapse-btn")
            self.assertEqual(page.locator("#upload-collapse-btn").get_attribute("aria-expanded"), "false")
            self.assertTrue(page.locator("#upload-speed").is_hidden())
            self.assertEqual(
                page.evaluate("() => getComputedStyle(document.getElementById('upload-status')).borderRadius"),
                "12px",
            )
            page.locator("#upload-label").click()
            self.assertEqual(page.locator("#upload-collapse-btn").get_attribute("aria-expanded"), "true")

            # Active-upload x minimizes instead of hiding; 2nd click shows feedback toast
            page.click("#close-upload-status")
            self.assertTrue(page.locator("#upload-status").is_visible())
            self.assertEqual(page.locator("#upload-collapse-btn").get_attribute("aria-expanded"), "false")
            self.assertTrue(page.locator("#cancel-upload-btn").is_visible())
            page.click("#close-upload-status")
            page.wait_for_selector("#toast-container .toast:has-text('Cancel to stop')")

            # Escape clears selection without hiding/aborting active upload
            page.locator('input[aria-label="Select dirA"]').click()
            self.assertTrue(page.locator("#bulk-bar").is_visible())
            page.keyboard.press("Escape")
            self.assertTrue(page.locator("#bulk-bar").is_hidden())
            self.assertTrue(page.locator("#upload-status").is_visible())

            # Navigate to /dirA, switch conflict to Skip, queue Batch 2, navigate to /dirB
            page.locator('.name-link:has-text("dirA")').dblclick()
            page.wait_for_url("**/dirA")
            self._wait_ready(page)
            page.click("#conflict-trigger")
            page.click('#conflict-panel [data-value="skip"]')
            page.set_input_files("#file-input", str(f2))
            page.wait_for_selector("#toast-container .toast:has-text('Queued 1 item after current upload')")
            page.click("#back-btn")
            page.wait_for_url(f"{srv.base_url}/")
            page.locator('.name-link:has-text("dirB")').dblclick()
            page.wait_for_url("**/dirB")
            self._wait_ready(page)

            # Release Batch 1 then Batch 2
            held.pop(0).continue_()
            page.wait_for_function("() => document.getElementById('upload-results').textContent.includes('batch2.txt')")
            # Wait for route handler to receive Batch 2 request
            deadline = time.monotonic() + 3.0
            while not held and time.monotonic() < deadline:
                page.wait_for_timeout(30)
            self.assertEqual(len(held), 1)
            held.pop(0).continue_()
            page.wait_for_selector('#upload-status[data-state="warn"]')
            page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached")
            res_text = page.locator("#upload-results").text_content() or ""
            self.assertIn("batch1.txt", res_text)
            self.assertIn("batch2.txt", res_text)
            self.assertIn("Skipped", res_text)
            self.assertEqual((root / "dirA" / "batch2.txt").read_text(encoding="utf-8"), "existing\n")
            self.assertTrue((root / "batch1.txt").is_file())
            self.assertFalse((root / "dirB" / "batch2.txt").exists())

            # Close idle dock
            page.click("#close-upload-status")
            self.assertTrue(page.locator("#upload-status").is_hidden())

            # Cancel held Batch + queued Batch -> aborts active and clears queue
            page.set_input_files("#file-input", str(f1))
            deadline = time.monotonic() + 3.0
            while not held and time.monotonic() < deadline:
                page.wait_for_timeout(30)
            page.set_input_files("#file-input", str(f2))
            page.wait_for_selector("#toast-container .toast:has-text('Queued 1 item')")
            page.click("#cancel-upload-btn")
            page.wait_for_selector('#upload-status[data-state="warn"]')
            page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached")
            self.assertIn("Upload canceled", page.locator("#upload-label").text_content() or "")
            page.click("#close-upload-status")

            # Unroute held interceptor before normal uploads
            page.unroute_all(behavior="ignoreErrors")

            # Synthetic drop: empty-folder-only
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)
            page.evaluate(
                """() => {
                    const ev = new Event('drop', { bubbles: true, cancelable: true });
                    Object.defineProperty(ev, 'dataTransfer', {
                        value: {
                            types: ['Files'],
                            files: [],
                            items: [{
                                webkitGetAsEntry: () => ({
                                    isFile: false,
                                    isDirectory: true,
                                    name: 'empty-only-dir',
                                    createReader: () => ({ readEntries: (cb) => cb([]) }),
                                }),
                            }],
                        },
                    });
                    document.dispatchEvent(ev);
                }"""
            )
            page.wait_for_selector('#upload-status[data-state="done"]')
            self.assertTrue((root / "empty-only-dir").is_dir())
            self.assertEqual(page.locator("#upload-label").text_content(), "1 empty folder created")
            self.assertEqual(page.locator("#upload-speed").text_content(), "")
            self.assertIn("Folder created", page.locator("#upload-results").text_content() or "")
            page.click("#close-upload-status")

            # Synthetic drop: mixed file + empty subdir
            page.evaluate(
                """() => {
                    const ev = new Event('drop', { bubbles: true, cancelable: true });
                    const mkDir = (name, children) => {
                        let done = false;
                        return {
                            isFile: false,
                            isDirectory: true,
                            name,
                            createReader: () => ({ readEntries: (cb) => { if (done) return cb([]); done = true; cb(children); } }),
                        };
                    };
                    const mkFile = (name, text) => ({
                        isFile: true,
                        isDirectory: false,
                        name,
                        file: (cb) => cb(new File([text], name, { type: 'text/plain' })),
                    });
                    Object.defineProperty(ev, 'dataTransfer', {
                        value: {
                            types: ['Files'],
                            files: [],
                            items: [{
                                webkitGetAsEntry: () => mkDir('mixed-drop', [mkFile('hello.txt', 'hi'), mkDir('sub-empty', [])]),
                            }],
                        },
                    });
                    document.dispatchEvent(ev);
                }"""
            )
            page.wait_for_selector('#upload-status[data-state="done"]')
            self.assertTrue((root / "mixed-drop" / "sub-empty").is_dir())
            self.assertTrue((root / "mixed-drop" / "hello.txt").is_file())
            self.assertEqual(page.locator("#upload-label").text_content(), "1 uploaded, 1 empty folder")
            page.click("#close-upload-status")

            # 0 B regular file completes without "0 B/s avg"
            page.set_input_files("#file-input", str(f_zero))
            page.wait_for_selector('#upload-status[data-state="done"]')
            self.assertEqual(page.locator("#upload-speed").text_content(), "")
            page.click("#close-upload-status")

            # Error state (HTTP 500) in dedicated context allowing console errors
            err_page = self._open_page(viewport=(1280, 800), allow_console_errors=True)
            err_page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(err_page)
            err_page.route(
                "**/_tfb/api/upload*",
                lambda r: r.fulfill(status=500, content_type="application/json", body='{"ok":false,"error":"disk full"}'),
            )
            self.addCleanup(lambda: err_page.unroute_all(behavior="ignoreErrors"))
            err_page.set_input_files("#file-input", str(f1))
            err_page.wait_for_selector('#upload-status[data-state="error"]')
            self.assertIn("disk full", err_page.locator("#upload-results").text_content() or "")

    def test_confirm_delete_modal_variants_and_plain_http_copy_fallback(self) -> None:
        long_name = ("extremely_long_filename_for_confirm_dialog_wrap_check_" * 3)[:136] + ".txt"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_dir = root / "real_folder"
            real_dir.mkdir()
            (real_dir / "keep.txt").write_text("do not delete target\n", encoding="utf-8")
            (root / "plain.txt").write_text("hello preview\n", encoding="utf-8")
            (root / "extra.txt").write_text("extra\n", encoding="utf-8")
            (root / long_name).write_text("long file\n", encoding="utf-8")
            os.symlink("real_folder", root / "link_to_dir")
            os.symlink("no_such_file", root / "broken_link")

            srv = self._start_bundle_server(root)
            page = self._open_page(viewport=(1280, 800))
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)

            # Single real folder -> recursive warning; Cancel button keeps folder
            page.click('button[aria-label="Actions for real_folder"]')
            page.locator('#row-menu .menu-item:has-text("Delete")').click()
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "Delete Folder")
            self.assertIn("all of its contents permanently", page.locator("#confirm-message").text_content() or "")
            # Default focus on Cancel -> pressing Enter aborts delete safely
            self.assertEqual(page.evaluate("() => document.activeElement.id"), "confirm-cancel-btn")
            page.keyboard.press("Enter")
            page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
            self.assertTrue(real_dir.is_dir())

            # Bulk delete of symlink-to-dir + regular file must NOT warn about recursive folder deletion
            page.locator('input[aria-label="Select link_to_dir"]').click()
            page.locator('input[aria-label="Select extra.txt"]').click()
            page.click("#bulk-delete-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "Delete 2 Items")
            self.assertNotIn("recursively", page.locator("#confirm-hint").text_content() or "")
            page.click("#confirm-cancel-btn")
            page.click("#bulk-clear-btn")

            # Single symlink-to-directory -> Delete Symlink (NOT Delete Folder); target survives
            page.click('button[aria-label="Actions for link_to_dir"]')
            page.locator('#row-menu .menu-item:has-text("Delete")').click()
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "Delete Symlink")
            self.assertIn("Only the symlink is removed", page.locator("#confirm-hint").text_content() or "")
            page.click("#confirm-submit-btn")
            page.wait_for_function("() => !document.getElementById('file-tbody').textContent.includes('link_to_dir')")
            self.assertFalse((root / "link_to_dir").is_symlink())
            self.assertTrue((real_dir / "keep.txt").is_file())

            # Single broken symlink -> Delete Symlink; cancel via X
            page.click('button[aria-label="Actions for broken_link"]')
            page.locator('#row-menu .menu-item:has-text("Delete")').click()
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "Delete Symlink")
            page.click("#confirm-cancel-x")
            self.assertTrue((root / "broken_link").is_symlink())

            # 1-item bulk delete resolves real filename (not "selected items")
            page.locator('input[aria-label="Select extra.txt"]').click()
            page.click("#bulk-delete-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "Delete File")
            self.assertIn('Delete "extra.txt" permanently?', page.locator("#confirm-message").text_content() or "")
            # Escape closes modal without clearing selection; hasOpenModal blocks shortcuts
            page.keyboard.press("?")
            self.assertFalse(page.evaluate("() => document.getElementById('help-dialog').open"))
            page.keyboard.press("Escape")
            page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
            self.assertTrue(page.locator("#bulk-bar").is_visible())

            # Long filename wraps cleanly inside #confirm-dialog
            page.click("#bulk-clear-btn")
            page.click(f'button[aria-label="Actions for {long_name}"]')
            page.locator('#row-menu .menu-item:has-text("Delete")').click()
            page.wait_for_selector("#confirm-dialog[open]")
            wrap = page.evaluate(
                "() => { const d = document.getElementById('confirm-dialog'); return { sw: d.scrollWidth, cw: d.clientWidth }; }"
            )
            self.assertLessEqual(wrap["sw"], wrap["cw"] + 1)
            page.click("#confirm-cancel-btn")

            # Bulk mixed delete including real folder -> recursive hint; confirm deletes both & resets #select-all
            page.locator('input[aria-label="Select real_folder"]').click()
            page.locator('input[aria-label="Select extra.txt"]').click()
            page.click("#bulk-delete-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "Delete 2 Items")
            self.assertIn("recursively", page.locator("#confirm-hint").text_content() or "")
            page.click("#confirm-submit-btn")
            page.wait_for_function("() => !document.getElementById('file-tbody').textContent.includes('real_folder')")
            self.assertFalse(real_dir.exists())
            self.assertFalse((root / "extra.txt").exists())
            self.assertFalse(page.evaluate("() => document.getElementById('select-all').checked"))

            # Tier 1 plain-HTTP copyText fallback (navigator.clipboard undefined) incl. inside open #preview-dialog
            t1 = self._open_page(viewport=(1280, 800))
            t1.add_init_script("Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });")
            t1.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(t1)
            t1.click("#copy-path-btn")
            t1.wait_for_selector("#toast-container .toast:has-text('Copied path: /')")
            self.assertFalse(t1.evaluate("() => document.getElementById('prompt-dialog').open"))
            t1.locator('.name-link:has-text("plain.txt")').dblclick()
            t1.wait_for_selector("#preview-copy-btn:not([hidden])")
            t1.click("#preview-copy-btn")
            t1.wait_for_selector("#toast-container .toast:has-text('Copied preview content')")
            self.assertFalse(t1.evaluate("() => document.getElementById('prompt-dialog').open"))

            # Tier 2 plain-HTTP copyText fallback (writeText rejects + execCommand returns false) -> read-only #prompt-dialog
            t2 = self._open_page(viewport=(1280, 800))
            t2.add_init_script(
                """
                Object.defineProperty(navigator, 'clipboard', {
                    value: { writeText: () => Promise.reject(new Error('blocked')) },
                    configurable: true,
                });
                document.execCommand = () => false;
                """
            )
            t2.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(t2)
            t2.click("#copy-path-btn")
            t2.wait_for_selector("#prompt-dialog[open]")
            self.assertTrue(t2.evaluate("() => document.getElementById('prompt-input').readOnly"))
            self.assertEqual(t2.locator("#prompt-input").input_value(), "/")
            self.assertTrue(t2.locator("#prompt-cancel-btn").is_hidden())
            t2.click("#prompt-submit-btn")
            t2.wait_for_function("() => !document.getElementById('prompt-dialog').open")
            # Ensure #prompt-dialog state is cleanly restored for New Folder
            t2.click("#new-folder-btn")
            t2.wait_for_selector("#prompt-dialog[open]")
            self.assertFalse(t2.evaluate("() => document.getElementById('prompt-input').readOnly"))
            self.assertTrue(t2.evaluate("() => document.getElementById('prompt-input').required"))
            self.assertTrue(t2.locator("#prompt-cancel-btn").is_visible())
            t2.fill("#prompt-input", "post-copy-dir")
            t2.click("#prompt-submit-btn")
            t2.wait_for_selector('.name-link:has-text("post-copy-dir")')
            self.assertTrue((root / "post-copy-dir").is_dir())

    def test_v220_cold_start_2rtt_smart_zip_toggle_and_context_menus(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            root.mkdir()
            sub = root / "reports"
            sub.mkdir()
            for idx in range(1, 6):
                (sub / f"q{idx}.pdf").write_bytes(b"%PDF-1.4\n")
            (root / "a.txt").write_text("alpha", encoding="utf-8")
            (root / "b.txt").write_text("beta", encoding="utf-8")
            (root / "c.txt").write_text("gamma", encoding="utf-8")
            (root / "d.txt").write_text("delta", encoding="utf-8")
            srv = self._start_bundle_server(root)

            # 1. Cold-start 2-RTT check + zero /_tfb/api/exif on boot
            reqs: list[str] = []
            page = self._open_page(viewport=(1280, 800))
            page.on("request", lambda r: reqs.append(r.url))
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)
            api_reqs = [u for u in reqs if "/_tfb/api/" in u]
            self.assertEqual(len(api_reqs), 1, f"expected strictly 1 API RTT on cold boot: {api_reqs}")
            self.assertIn("/_tfb/api/list?path=%2F&include_info=1", api_reqs[0])
            for lazy_ep in ("/_tfb/api/exif", "/_tfb/api/thumb", "/_tfb/api/diff", "snippet=1"):
                self.assertFalse(any(lazy_ep in u for u in reqs), f"unexpected eager call {lazy_ep}: {reqs}")

            # 2. Smart #bulk-bar: 1 folder -> Download ZIP, 1 regular file -> direct Download, >=2 -> smart ZIP
            page.locator('input[aria-label="Select reports"]').click()
            self.assertIn("ZIP", page.locator("#bulk-zip-btn").text_content() or "")
            with page.expect_download() as dl_dir:
                page.click("#bulk-zip-btn")
            self.assertEqual(dl_dir.value.suggested_filename, "reports.zip")
            page.click("#bulk-clear-btn")

            page.locator('.name-link:has-text("reports")').dblclick()
            page.wait_for_selector('.name-link:has-text("q1.pdf")')
            cbs = page.locator("#file-tbody input[type='checkbox']")
            cbs.nth(0).click()
            self.assertEqual((page.locator("#bulk-zip-btn").text_content() or "").strip(), "Download")
            with page.expect_download() as dl1:
                page.click("#bulk-zip-btn")
            self.assertEqual(dl1.value.suggested_filename, "q1.pdf")

            cbs.nth(1).click()
            self.assertIn("ZIP", page.locator("#bulk-zip-btn").text_content() or "")
            with page.expect_download() as dl2:
                page.click("#bulk-zip-btn")
            self.assertRegex(dl2.value.suggested_filename, r"^reports_q1_q2_\d{8}-\d{4}\.zip$")

            cbs.nth(2).click()
            cbs.nth(3).click()
            cbs.nth(4).click()
            with page.expect_download() as dl5:
                page.click("#bulk-zip-btn")
            self.assertRegex(dl5.value.suggested_filename, r"^reports_q1\+4more_\d{8}-\d{4}\.zip$")
            self.assertNotIn("selection.zip", dl5.value.suggested_filename)

            # Recursive cross-directory ZIP download
            page.click("#back-btn")
            page.wait_for_selector('.name-link:has-text("a.txt")')
            page.check("#recursive-toggle")
            page.fill("#filter-input", "q")
            page.wait_for_selector('.name-link:has-text("q5.pdf")')
            page.check("#select-all")
            with page.expect_download() as dlr:
                page.click("#bulk-zip-btn")
            self.assertRegex(dlr.value.suggested_filename, r"^reports_q1\+4more_\d{8}-\d{4}\.zip$")
            page.fill("#filter-input", "")
            page.uncheck("#recursive-toggle")
            page.click("#bulk-clear-btn")

            # 3. Toggleable '...' row menu (aria-expanded + .menu-open)
            page.wait_for_selector('button[aria-label="Actions for a.txt"]')
            more_btn = page.locator('button[aria-label="Actions for a.txt"]')
            more_btn.click()
            page.wait_for_selector("#row-menu:not([hidden])")
            self.assertEqual(more_btn.get_attribute("aria-expanded"), "true")
            self.assertTrue(page.locator("#file-tbody tr:has-text('a.txt')").evaluate("el => el.classList.contains('menu-open')"))
            more_btn.click()
            self.assertTrue(page.locator("#row-menu").is_hidden())
            self.assertEqual(more_btn.get_attribute("aria-expanded"), "false")
            self.assertFalse(page.locator("#file-tbody tr:has-text('a.txt')").evaluate("el => el.classList.contains('menu-open')"))

            # 4. Smart right-click context menu: single-row, bulk mode, unselected row, bottom-right clamp, inputs untouched
            row_a = page.locator("#file-tbody tr:has-text('a.txt')")
            row_a.click(button="right")
            page.wait_for_selector("#row-menu:not([hidden])")
            self.assertIn("Preview", page.locator("#row-menu").text_content() or "")
            page.keyboard.press("Escape")

            # Select 2 rows (a.txt, b.txt) -> right-click selected row shows Bulk Context Menu
            row_a.locator("input[type='checkbox']").click()
            page.locator("#file-tbody tr:has-text('b.txt') input[type='checkbox']").click()
            row_a.click(button="right")
            page.wait_for_selector("#row-menu:not([hidden])")
            bulk_menu_text = page.locator("#row-menu").text_content() or ""
            for expected in ("2 selected", "Download ZIP", "Move...", "Copy...", "Delete", "Clear selection"):
                self.assertIn(expected, bulk_menu_text)

            # Right-click unselected row (c.txt) outside the open menu shows single-row menu
            page.locator("#file-tbody tr:has-text('c.txt')").click(button="right", position={"x": 200, "y": 16})
            page.wait_for_selector("#row-menu:not([hidden])")
            self.assertNotIn("2 selected", page.locator("#row-menu").text_content() or "")
            self.assertIn("Rename", page.locator("#row-menu").text_content() or "")

            # Edge clamp check
            menu_box = page.locator("#row-menu").bounding_box()
            assert menu_box
            self.assertLessEqual(menu_box["x"] + menu_box["width"], 1280)
            self.assertLessEqual(menu_box["y"] + menu_box["height"], 800)

            # Input right-click does NOT open #row-menu
            page.click("#filter-input", button="right")
            self.assertTrue(page.locator("#row-menu").is_hidden())

            # Read-only bulk right-click hides write actions
            ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
            ro_page = self._open_page(viewport=(1280, 800))
            ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
            self._wait_ready(ro_page)
            ro_cbs = ro_page.locator("#file-tbody input[type='checkbox']")
            ro_cbs.nth(1).click()
            ro_cbs.nth(2).click()
            ro_page.locator("#file-tbody tr").nth(1).click(button="right")
            ro_page.wait_for_selector("#row-menu:not([hidden])")
            ro_text = ro_page.locator("#row-menu").text_content() or ""
            self.assertIn("Download ZIP", ro_text)
            self.assertIn("Clear selection", ro_text)
            for forbidden in ("Move...", "Copy...", "Delete"):
                self.assertNotIn(forbidden, ro_text)

    def test_v220_interactive_picker_dialog_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            root.mkdir()
            (root / "src").mkdir()
            (root / "src" / "nested").mkdir()
            (root / "dest").mkdir()
            (root / "dest" / "conflict.txt").write_text("existing", encoding="utf-8")
            (root / "conflict.txt").write_text("incoming", encoding="utf-8")
            (root / "note.txt").write_text("hello", encoding="utf-8")
            srv = self._start_bundle_server(root)

            page = self._open_page(viewport=(1280, 800), allow_console_errors=True)
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)

            # Move same-dir disabled; select dest -> CTA updates; deselect -> reverts; live conflict
            page.locator('button[aria-label="Actions for conflict.txt"]').click()
            page.locator('#row-menu .menu-item:has-text("Move...")').click()
            page.wait_for_selector("#picker-dialog[open]")
            page.wait_for_selector("#picker-status:has-text('Already in this folder')")
            self.assertTrue(page.locator("#picker-submit-btn").is_disabled())

            dest_row = page.locator('.picker-row[data-path="/dest"]')
            dest_row.click()
            self.assertEqual(page.locator("#picker-submit-btn").text_content(), 'Move to "dest"')
            self.assertFalse(page.locator("#picker-submit-btn").is_disabled())
            # Click submit -> backend 409 keeps picker open inline!
            page.click("#picker-submit-btn")
            page.wait_for_selector('#picker-status.error:has-text("already exists")')
            self.assertTrue(page.evaluate("() => document.getElementById('picker-dialog').open"))

            # Enter dest via trailing chevron -> live conflict disables Move here
            dest_row.locator(".picker-enter-btn").click()
            page.wait_for_selector(".picker-empty")
            self.assertTrue(page.locator("#picker-submit-btn").is_disabled())
            self.assertIn("already exists", page.locator("#picker-status").text_content() or "")

            # Ctrl+L invalid path stays open with error; layered Escape exits path edit first
            page.keyboard.press("Control+l")
            page.wait_for_selector("#picker-path-form:not([hidden])")
            page.fill("#picker-path-input", "/does-not-exist")
            page.locator("#picker-path-input").press("Enter")
            page.wait_for_selector("#picker-status.error")
            page.keyboard.press("Escape")
            self.assertTrue(page.locator("#picker-path-form").is_hidden())
            self.assertTrue(page.evaluate("() => document.getElementById('picker-dialog').open"))

            # Backspace navigates up; inline + New folder auto-selects; layered Escape closes mkdir only
            page.keyboard.press("Backspace")
            page.wait_for_function("() => document.getElementById('picker-dest').textContent.endsWith(': /')")
            page.click("#picker-mkdir-btn")
            page.wait_for_selector("#picker-mkdir-form:not([hidden])")
            page.keyboard.press("Escape")
            self.assertTrue(page.locator("#picker-mkdir-form").is_hidden())
            self.assertTrue(page.evaluate("() => document.getElementById('picker-dialog').open"))

            page.click("#picker-mkdir-btn")
            page.fill("#picker-mkdir-input", "created_here")
            page.click("#picker-mkdir-submit")
            page.wait_for_selector('.picker-row.is-selected[data-path="/created_here"]')
            page.click("#picker-submit-btn")
            page.wait_for_function("() => !document.getElementById('picker-dialog').open")
            page.wait_for_selector("#toast-container .toast:has-text('Moved 1 item to /created_here')")
            self.assertTrue((root / "created_here" / "conflict.txt").exists())

            # Self-nesting disabled for real dir; Copy same-dir allowed with exact "Copied" grammar
            page.locator('button[aria-label="Actions for src"]').click()
            page.locator('#row-menu .menu-item:has-text("Move...")').click()
            page.wait_for_selector("#picker-dialog[open]")
            page.wait_for_selector('.picker-row[data-path="/src"]')
            self.assertIn("Selected", page.locator('.picker-row[data-path="/src"]').text_content() or "")
            self.assertTrue(page.locator('.picker-row[data-path="/src"]').evaluate("el => el.classList.contains('is-disabled')"))
            page.click("#picker-cancel-btn")

            page.locator('button[aria-label="Actions for note.txt"]').click()
            page.locator('#row-menu .menu-item:has-text("Copy...")').click()
            page.wait_for_selector("#picker-dialog[open]")
            page.wait_for_function("() => document.getElementById('picker-dest').textContent.endsWith(': /')")
            self.assertFalse(page.locator("#picker-submit-btn").is_disabled())
            page.click("#picker-submit-btn")
            page.wait_for_selector("#toast-container .toast:has-text('Copied 1 item to /')")
            self.assertNotIn("Copyd", page.locator("#toast-container").text_content() or "")
            self.assertTrue((root / "note (1).txt").exists())

            # Mobile 360x640 + dark mode overflow check
            mob = self._open_page(viewport=(360, 640), color_scheme="dark")
            mob.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(mob)
            mob.locator('button[aria-label="Actions for note.txt"]').click()
            mob.locator('#row-menu .menu-item:has-text("Copy...")').click()
            mob.wait_for_selector("#picker-dialog[open]")
            ov = mob.evaluate("() => { const d = document.getElementById('picker-dialog'); return d.scrollWidth <= d.clientWidth + 1; }")
            self.assertTrue(ov, "picker overflowed horizontally at 360px")

    def test_v220_modal_toast_layer_sha_bar_tooltip_fullscreen_and_image_exif(self) -> None:
        import hashlib
        import struct
        import zlib
        from .test_http_api import HttpApiFeatureTests

        long_name = ("super_long_descriptive_filename_with_tooltip_check_" * 3)[:130] + ".txt"
        content = b"top layer toast & sha-256 test payload\n"
        expected_sha = hashlib.sha256(content).hexdigest()
        def _png_chunk(ctype: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

        raw_rows = b"".join(b"\x00" + b"\x20\x80\xff\x80" * 10 for _ in range(10))
        tiny_png = (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 10, 10, 8, 6, 0, 0, 0))
            + _png_chunk(b"IDAT", zlib.compress(raw_rows))
            + _png_chunk(b"IEND", b"")
        )
        # Valid minimal 1x1 JPEG bytes with our synthetic APP1 Exif inserted right after SOI.
        base_jpeg = bytes.fromhex(
            "ffd8ffe000104a46494600010101004800480000"
            "ffdb004300030202030202030303030403030405"
            "0805050404050a070706080c0a0c0c0b0a0b0b0d"
            "0e12100d0e110e0b0b1016101113141515150c0f"
            "171816141812141514ffc0000b08000100010101"
            "1100ffc400140001000000000000000000000000"
            "00000009ffc40014100100000000000000000000"
            "000000000000ffda0008010100003f00d2cf20ffd9"
        )
        tiff_le = HttpApiFeatureTests._build_synthetic_tiff_exif("<")
        app1 = b"Exif\x00\x00" + tiff_le
        exif_jpg = base_jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + base_jpeg[2:]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            root.mkdir()
            (root / long_name).write_bytes(content)
            (root / "short.txt").write_text("hi", encoding="utf-8")
            (root / "alpha.png").write_bytes(tiny_png)
            (root / "camera.jpg").write_bytes(exif_jpg)
            link_target = root / "short.txt"
            (root / "to_short").symlink_to(link_target)
            srv = self._start_bundle_server(root)

            page = self._open_page(viewport=(1280, 800), allow_console_errors=True)
            page.add_init_script("Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });")
            checksum_reqs: list[str] = []
            page.on("request", lambda r: checksum_reqs.append(r.url) if "/_tfb/api/checksum" in r.url else None)
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)

            # Custom #name-tooltip: truncated name shows >= 13px and stashes/restores title; short name stays hidden
            short_link = page.locator('.name-link[title="short.txt"]')
            short_link.hover()
            page.wait_for_timeout(320)
            self.assertTrue(page.locator("#name-tooltip").is_hidden())

            sym_link = page.locator('.name-link[title^="to_short"]')
            sym_link.hover()
            page.wait_for_selector("#name-tooltip:not([hidden])")
            self.assertIn("\u2192", page.locator("#name-tooltip").text_content() or "")
            page.mouse.move(10, 10)
            page.wait_for_selector("#name-tooltip[hidden]", state="attached")

            long_link = page.locator('#file-tbody tr:has-text("super_long_descriptive_filename") .name-link')
            self.assertEqual(long_link.get_attribute("title"), long_name)
            long_link.hover()
            page.wait_for_selector("#name-tooltip:not([hidden])")
            tip_fs = page.evaluate("() => parseFloat(getComputedStyle(document.querySelector('.name-tooltip-main')).fontSize)")
            self.assertGreaterEqual(tip_fs, 13.0)
            self.assertIsNone(long_link.get_attribute("title"))
            page.mouse.move(10, 10)
            page.wait_for_selector("#name-tooltip[hidden]", state="attached")
            self.assertEqual(long_link.get_attribute("title"), long_name)

            # Open preview -> hover truncated #preview-title -> tooltip paints .in-modal above backdrop
            long_link.dblclick()
            page.wait_for_selector("#preview-dialog[open]")
            page.wait_for_selector("#preview-edit-btn:not([hidden])")
            page.locator("#preview-title").hover()
            page.wait_for_selector("#name-tooltip.in-modal:not([hidden])")
            self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').contains(document.getElementById('name-tooltip'))"))
            page.mouse.move(10, 10)

            # SHA-256 button -> Top-Layer toast via elementFromPoint, .is-copied, 64-hex bar, cache hit
            page.click("#preview-sha-btn")
            page.wait_for_selector("#preview-sha-bar:not([hidden])")
            page.wait_for_selector("#toast-container.in-modal .toast")
            self.assertEqual(page.locator("#preview-sha-value").text_content(), expected_sha)
            self.assertTrue(page.locator("#preview-sha-btn").evaluate("el => el.classList.contains('is-copied')"))
            top_check = page.evaluate(
                """() => {
                    const t = document.querySelector('#toast-container .toast');
                    const r = t.getBoundingClientRect();
                    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                    return Boolean(hit && t.contains(hit));
                }"""
            )
            self.assertTrue(top_check, "toast rendered behind dialog::backdrop")
            self.assertEqual(len(checksum_reqs), 1)
            page.click("#preview-sha-close-btn")
            self.assertTrue(page.locator("#preview-sha-bar").is_hidden())
            page.click("#preview-sha-btn")
            page.wait_for_selector("#preview-sha-bar:not([hidden])")
            self.assertEqual(len(checksum_reqs), 1, "re-clicking SHA-256 should hit cache")

            # Saving invalidates SHA cache & hides bar
            page.click("#preview-edit-btn")
            page.fill("#preview-editor-textarea", "updated content\n")
            page.click("#preview-save-btn")
            page.wait_for_selector("#preview-sha-bar[hidden]", state="attached")

            # Fullscreen toggle via button and 'f'; 1st Esc exits fullscreen, 2nd Esc closes preview
            page.click("#preview-fullscreen-btn")
            self._wait_animations(page)
            self._wait_raf(page, 2)
            dlg_box = page.locator("#preview-dialog").bounding_box()
            assert dlg_box
            self.assertAlmostEqual(dlg_box["width"], 1280, delta=2)
            self.assertAlmostEqual(dlg_box["height"], 800, delta=2)
            page.keyboard.press("Escape")
            self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))
            self.assertFalse(page.evaluate("() => document.getElementById('preview-dialog').classList.contains('is-fullscreen')"))
            page.keyboard.press("f")
            self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').classList.contains('is-fullscreen')"))
            page.keyboard.press("Escape")
            page.keyboard.press("Escape")
            page.wait_for_function("() => !document.getElementById('preview-dialog').open")
            # Closing modal fires async 'close' event which returns #toast-container as first child of #floating-dock
            page.wait_for_function(
                "() => document.getElementById('floating-dock').firstElementChild === document.getElementById('toast-container')"
            )

            # Image Viewer Pro: alpha PNG grid default ON, padding 0px, zoom/fit/1:1/pan/g toggle, EXIF drawer
            page.locator('.name-link:has-text("alpha.png")').dblclick()
            page.wait_for_selector("#preview-image")
            self.assertEqual(page.evaluate("() => getComputedStyle(document.getElementById('preview-body')).padding"), "0px")
            self.assertTrue(page.locator("#preview-image").evaluate("el => el.classList.contains('has-grid')"))
            page.click("#preview-img-grid-btn")
            self.assertFalse(page.locator("#preview-image").evaluate("el => el.classList.contains('has-grid')"))
            page.keyboard.press("g")
            self.assertTrue(page.locator("#preview-image").evaluate("el => el.classList.contains('has-grid')"))
            page.click("#preview-img-zoom-in")
            self.assertNotEqual(page.locator("#preview-img-zoom-val").text_content(), "100%")
            page.click("#preview-img-actual-btn")
            self.assertEqual(page.locator("#preview-img-zoom-val").text_content(), "100%")
            page.click("#preview-exif-btn")
            page.wait_for_selector("#preview-exif-drawer:not([hidden])")
            page.wait_for_function("() => document.getElementById('preview-exif-drawer').textContent.includes('No EXIF metadata found')")
            page.click("#preview-close-btn")

            # JPEG alpha grid default OFF; EXIF drawer parses Camera/Exposure/GPS + Copy GPS .is-copied
            page.locator('.name-link:has-text("camera.jpg")').dblclick()
            page.wait_for_selector("#preview-image")
            self.assertFalse(page.locator("#preview-image").evaluate("el => el.classList.contains('has-grid')"))
            page.click("#preview-exif-btn")
            page.wait_for_function("() => document.getElementById('preview-exif-drawer').textContent.includes('TestCam X100')")
            exif_text = page.locator("#preview-exif-drawer").text_content() or ""
            self.assertIn("f/1.8", exif_text)
            self.assertIn("1/250 s", exif_text)
            self.assertIn("37.774917, -122.419417", exif_text)
            page.locator('#preview-exif-drawer button:has-text("Copy GPS")').click()
            page.wait_for_selector('#preview-exif-drawer .exif-footer button.is-copied')
            page.wait_for_selector('#toast-container.in-modal .toast:has-text("GPS coordinates copied")')
            page.click("#preview-close-btn")

            # Tier 2 fallback inside fullscreen preview: Escape closes Tier 2 ONLY without exiting fullscreen, and button NOT .is-copied
            t2 = self._open_page(viewport=(1280, 800))
            t2.add_init_script(
                """
                Object.defineProperty(navigator, 'clipboard', {
                    value: { writeText: () => Promise.reject(new Error('blocked')) },
                    configurable: true,
                });
                document.execCommand = () => false;
                """
            )
            t2.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(t2)
            t2.locator('.name-link:has-text("short.txt")').dblclick()
            t2.wait_for_selector("#preview-copy-btn:not([hidden])")
            t2.click("#preview-fullscreen-btn")
            t2.click("#preview-copy-btn")
            t2.wait_for_selector("#prompt-dialog[open]")
            self.assertFalse(t2.locator("#preview-copy-btn").evaluate("el => el.classList.contains('is-copied')"))
            t2.keyboard.press("Escape")
            t2.wait_for_function("() => !document.getElementById('prompt-dialog').open")
            self.assertTrue(t2.evaluate("() => document.getElementById('preview-dialog').classList.contains('is-fullscreen')"))

            # Reduced motion disables preview transition
            rm = self._open_page(viewport=(1280, 800), reduced_motion="reduce")
            rm.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(rm)
            rm.locator('.name-link:has-text("short.txt")').dblclick()
            rm.wait_for_selector("#preview-dialog[open]")
            dur = rm.evaluate("() => getComputedStyle(document.getElementById('preview-dialog')).transitionDuration")
            self.assertEqual(dur, "0s")

    def test_v220_external_fs_live_sync_and_deleted_folder_recovery(self) -> None:
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            root.mkdir()
            folder = root / "watched_dir"
            folder.mkdir()
            (folder / "doc.txt").write_text("initial text\n", encoding="utf-8")
            srv = self._start_bundle_server(root)

            page = self._open_page(viewport=(1280, 800), allow_console_errors=True)
            page.goto(f"{srv.base_url}/watched_dir", wait_until="networkidle")
            self._wait_ready(page)
            page.wait_for_selector('.name-link:has-text("doc.txt")')

            # External create updates browser automatically
            (folder / "sftp_new.txt").write_text("arrived externally", encoding="utf-8")
            page.wait_for_selector('.name-link:has-text("sftp_new.txt")', timeout=5000)

            # Open inline editor -> unsaved text MUST be preserved on external modification
            page.locator('.name-link:has-text("doc.txt")').dblclick()
            page.wait_for_selector("#preview-edit-btn:not([hidden])")
            page.click("#preview-edit-btn")
            page.fill("#preview-editor-textarea", "my unsaved draft")
            (folder / "sftp_second.txt").write_text("another file", encoding="utf-8")
            page.wait_for_selector('.name-link:has-text("sftp_second.txt")', timeout=5000)
            self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "my unsaved draft")
            page.click("#preview-close-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            page.click("#confirm-alt-btn")
            page.wait_for_function("() => !document.getElementById('preview-dialog').open")

            # External deletion of current folder recovers automatically to parent '/'
            shutil.rmtree(folder)
            page.wait_for_function("() => window.location.pathname === '/'", timeout=5000)
            page.wait_for_selector("#toast-container .toast:has-text('moved or removed')", timeout=5000)

    def test_v221_picker_zero_jump_and_sha_bar_zero_shift(self) -> None:
        import struct

        # Valid 1x1 PNG (so Image Viewer works reliably)
        png_1x1 = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
            "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
        )
        root = self._make_temp_dir()
        (root / "alpha.txt").write_text("sha shift check\n" * 40, encoding="utf-8")
        (root / "photo.png").write_bytes(png_1x1)
        (root / "empty_dir").mkdir()
        (root / "sub_a").mkdir()
        (root / "sub_b").mkdir()
        for i in range(15):
            (root / "sub_b" / f"child_{i:02d}").mkdir()

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Zero-jump Move picker when item is already in current folder
        page.click('button[aria-label="Actions for alpha.txt"]')
        page.locator('#row-menu .menu-item:has-text("Move...")').click()
        page.wait_for_selector("#picker-dialog[open]")
        b_open = page.locator("#picker-dialog").bounding_box()
        assert b_open is not None
        page.wait_for_selector('#picker-status:has-text("Already in this folder")')
        self._wait_raf(page, 2)
        b_loaded = page.locator("#picker-dialog").bounding_box()
        assert b_loaded is not None
        self.assertLessEqual(abs(b_loaded["y"] - b_open["y"]), 1.0)
        self.assertLessEqual(abs(b_loaded["height"] - b_open["height"]), 1.0)

        # Toggle subfolder selection and navigate into empty folder -> height/y stay locked
        page.locator('.picker-row:has-text("sub_a")').click()
        self._wait_raf(page, 2)
        b_sel = page.locator("#picker-dialog").bounding_box()
        assert b_sel is not None
        self.assertLessEqual(abs(b_sel["y"] - b_open["y"]), 1.0)
        self.assertLessEqual(abs(b_sel["height"] - b_open["height"]), 1.0)

        page.locator('.picker-row:has-text("empty_dir") .picker-enter-btn').click()
        page.wait_for_selector('.picker-empty:has-text("No subfolders")')
        self._wait_raf(page, 2)
        b_empty = page.locator("#picker-dialog").bounding_box()
        assert b_empty is not None
        self.assertLessEqual(abs(b_empty["y"] - b_open["y"]), 1.0)
        self.assertLessEqual(abs(b_empty["height"] - b_open["height"]), 1.0)
        page.click("#picker-cancel-btn")
        page.wait_for_function("() => !document.getElementById('picker-dialog').open")

        # 2. Zero-shift floating #preview-sha-bar & fixed button widths (text + image)
        page.locator('.name-link:has-text("alpha.txt")').dblclick()
        page.wait_for_selector("#preview-copy-btn:not([hidden])")
        body_before = page.locator("#preview-body").bounding_box()
        sha_btn_before = page.locator("#preview-sha-btn").bounding_box()
        dl_btn_before = page.locator("#preview-download-link").bounding_box()
        assert body_before and sha_btn_before and dl_btn_before
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        self._wait_raf(page, 3)
        body_after = page.locator("#preview-body").bounding_box()
        sha_btn_after = page.locator("#preview-sha-btn").bounding_box()
        dl_btn_after = page.locator("#preview-download-link").bounding_box()
        assert body_after and sha_btn_after and dl_btn_after
        self.assertLessEqual(abs(body_after["y"] - body_before["y"]), 0.5)
        self.assertLessEqual(abs(sha_btn_after["width"] - sha_btn_before["width"]), 1.0)
        self.assertLessEqual(abs(dl_btn_after["x"] - dl_btn_before["x"]), 1.0)
        self.assertEqual(
            page.evaluate("() => getComputedStyle(document.getElementById('preview-sha-bar')).position"),
            "absolute",
        )
        page.click("#preview-close-btn")

        page.locator('.name-link:has-text("photo.png")').dblclick()
        page.wait_for_selector("#preview-image")
        self._wait_raf(page, 3)
        tf_before = page.evaluate("() => document.getElementById('preview-image').style.transform")
        img_body_before = page.locator("#preview-body").bounding_box()
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        self._wait_raf(page, 3)
        tf_after = page.evaluate("() => document.getElementById('preview-image').style.transform")
        img_body_after = page.locator("#preview-body").bounding_box()
        assert img_body_before and img_body_after
        self.assertEqual(tf_after, tf_before)
        self.assertLessEqual(abs(img_body_after["y"] - img_body_before["y"]), 0.5)
        _ = struct  # keep import clean

    def test_v221_drag_drop_upload_move_copy_self_nest_and_readonly(self) -> None:
        root = self._make_temp_dir()
        dest = root / "dest"
        dest.mkdir()
        nested = dest / "nested"
        nested.mkdir()
        (root / "move_me.txt").write_text("move payload", encoding="utf-8")
        (root / "batch_1.txt").write_text("b1", encoding="utf-8")
        (root / "batch_2.txt").write_text("b2", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # Helper to dispatch synthetic external file drop
        def _ext_drop(selector: str, filename: str, content: str) -> None:
            page.evaluate(
                """([sel, name, text]) => {
                    const target = document.querySelector(sel);
                    if (!target) throw new Error('missing drop target: ' + sel);
                    const dt = new DataTransfer();
                    dt.items.add(new File([text], name, { type: 'text/plain' }));
                    target.dispatchEvent(new DragEvent('dragenter', { bubbles: true, cancelable: true, dataTransfer: dt }));
                    target.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
                    target.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
                }""",
                [selector, filename, content],
            )

        # External drop onto subfolder row uploads inside /dest (not root)
        _ext_drop('tr[data-drop-dir="/dest"]', "into_dest.txt", "target upload")
        page.wait_for_selector('#upload-status[data-state="done"]')
        self.assertTrue((dest / "into_dest.txt").exists())
        self.assertFalse((root / "into_dest.txt").exists())
        self.assertTrue(page.locator("#drop-pill").is_hidden())

        # External drop onto blank canvas uploads to current directory (root)
        _ext_drop("#table-wrap", "into_root.txt", "root upload")
        page.wait_for_selector('.name-link:has-text("into_root.txt")')
        self.assertTrue((root / "into_root.txt").exists())

        # Internal single drag-to-move on unselected item keeps #bulk-bar hidden,
        # applies .is-drag-source -> .is-drag-copy-source on Alt, and cleans up on drop/dragend.
        drag_vis = page.evaluate(
            """() => {
                const src = document.querySelector('tr[data-path="/move_me.txt"]');
                const dst = document.querySelector('tr[data-drop-dir="/dest"]');
                const dt = new DataTransfer();
                src.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt }));
                const bulkHidden = document.getElementById('bulk-bar').hidden;
                const moveCls = src.classList.contains('is-drag-source');
                dst.dispatchEvent(new DragEvent('dragenter', { bubbles: true, cancelable: true, dataTransfer: dt }));
                dst.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt, altKey: true }));
                const copyCls = src.classList.contains('is-drag-copy-source') && !src.classList.contains('is-drag-source');
                dst.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt, altKey: false }));
                dst.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt, altKey: false }));
                src.dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: dt }));
                const cleared = !src.classList.contains('is-drag-source') && !src.classList.contains('is-drag-copy-source');
                return { bulkHidden, moveCls, copyCls, cleared };
            }"""
        )
        self.assertEqual(drag_vis, {"bulkHidden": True, "moveCls": True, "copyCls": True, "cleared": True})
        page.wait_for_selector('#toast-container .toast:has-text("Moved 1 item to /dest")')
        self.assertTrue((dest / "move_me.txt").exists())
        self.assertFalse((root / "move_me.txt").exists())
        self.assertTrue(page.locator("#drop-pill").is_hidden())

        # Dragging a different unselected item while batch_1.txt is selected preserves selection
        page.locator('input[aria-label="Select batch_1.txt"]').click()
        (root / "solo_card.txt").write_text("card drag\n", encoding="utf-8")
        page.click("#refresh-btn")
        page.wait_for_selector('tr[data-path="/solo_card.txt"]')
        page.click("#view-card-btn")
        page.wait_for_selector('.file-card[data-path="/solo_card.txt"] .card-snippet-pre')
        page.evaluate(
            """() => {
                const src = document.querySelector('.file-card[data-path="/solo_card.txt"]');
                const dst = document.querySelector('.folder-card[data-drop-dir="/dest"]');
                const dt = new DataTransfer();
                src.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt }));
                dst.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
                dst.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
                src.dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: dt }));
            }"""
        )
        page.wait_for_selector('#toast-container .toast:has-text("Moved 1 item to /dest")')
        self.assertTrue((dest / "solo_card.txt").exists())
        self.assertIn("1 selected", page.locator("#bulk-summary").text_content() or "")
        page.click("#view-list-btn")
        page.wait_for_selector("#file-table:not([hidden])")

        # Internal multi-select Alt-drag-to-copy onto subfolder row
        page.locator('#file-tbody input[aria-label="Select batch_2.txt"]').click()
        page.evaluate(
            """() => {
                const src = document.querySelector('tr[data-path="/batch_1.txt"]');
                const dst = document.querySelector('tr[data-drop-dir="/dest"]');
                const dt = new DataTransfer();
                src.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt, altKey: true }));
                dst.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt, altKey: true }));
                dst.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt, altKey: true }));
                src.dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: dt }));
            }"""
        )
        page.wait_for_selector('#toast-container .toast:has-text("Copied 2 items to /dest")')
        self.assertTrue((root / "batch_1.txt").exists())
        self.assertTrue((dest / "batch_1.txt").exists())
        self.assertTrue((dest / "batch_2.txt").exists())

        # Self-nesting drag blocked
        page.evaluate(
            """() => {
                const src = document.querySelector('tr[data-path="/dest"]');
                const dt = new DataTransfer();
                src.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt }));
                src.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
                src.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
                src.dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: dt }));
            }"""
        )
        page.wait_for_selector('#toast-container .toast:has-text("Cannot drop folder into itself")')
        self.assertTrue(page.locator("#drop-pill").is_hidden())

        # Navigate into /dest/nested -> drop onto breadcrumb root and #back-btn
        page.locator('#file-tbody .name-link:has-text("dest")').dblclick()
        page.wait_for_url("**/dest")
        self._wait_ready(page)
        page.locator('#file-tbody .name-link:has-text("nested")').dblclick()
        page.wait_for_url("**/dest/nested")
        self._wait_ready(page)
        _ext_drop('.crumb-item[data-drop-dir="/"]', "to_root_crumb.txt", "crumb")
        page.wait_for_selector('#upload-results:has-text("to_root_crumb.txt")')
        page.wait_for_selector('#upload-status[data-state="done"]')
        self.assertTrue((root / "to_root_crumb.txt").exists())
        _ext_drop("#back-btn", "to_parent_back.txt", "back")
        page.wait_for_selector('#upload-results:has-text("to_parent_back.txt")')
        page.wait_for_selector('#upload-status[data-state="done"]')
        self.assertTrue((dest / "to_parent_back.txt").exists())

        # Read-only disables dragging & drops
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800))
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        self.assertFalse(ro_page.evaluate("() => Boolean(document.querySelector('tr[data-path=\"/dest\"]').draggable)"))

    def test_v221_card_mode_unified_interaction_marquee_canvas_menu_touch_and_mobile(self) -> None:
        import struct

        png_1x1 = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
            "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
        )
        # Valid 8x8 RGB JPEG thumbnail so Chromium decodes img.onload cleanly
        tiny_thumb = bytes.fromhex(
            "ffd8ffe000104a46494600010100000100010000ffdb00430006040506050406060506070706080a"
            "100a0a09090a140e0f0c1017141818171416161a1d251f1a1b231c1616202c20232627292a29191f"
            "2d302d283025282928ffdb0043010707070a080a130a0a13281a161a282828282828282828282828"
            "2828282828282828282828282828282828282828282828282828282828282828282828282828ffc0"
            "0011080008000803012200021101031101ffc4001f00000105010101010101000000000000000001"
            "02030405060708090a0bffc400b5100002010303020403050504040000017d010203000411051221"
            "31410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a2526272829"
            "2a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a"
            "838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6"
            "c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffc4001f010003"
            "0101010101010101010000000000000102030405060708090a0bffc400b511000201020404030407"
            "05040400010277000102031104052131061241510761711322328108144291a1b1c109233352f015"
            "6272d10a162434e125f11718191a262728292a35363738393a434445464748494a53545556575859"
            "5a636465666768696a737475767778797a82838485868788898a92939495969798999aa2a3a4a5a6"
            "a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9ea"
            "f2f3f4f5f6f7f8f9faffda000c03010002110311003f006514515f7a7c61ffd9"
        )
        ifd0 = struct.pack("<H", 1) + struct.pack("<HHII", 0x0112, 3, 1, 1) + struct.pack("<I", 26)
        ifd1 = (
            struct.pack("<H", 2)
            + struct.pack("<HHII", 0x0201, 4, 1, 56)
            + struct.pack("<HHII", 0x0202, 4, 1, len(tiny_thumb))
            + struct.pack("<I", 0)
        )
        tiff = b"II" + struct.pack("<HI", 42, 8) + ifd0 + ifd1 + tiny_thumb
        app1 = b"Exif\x00\x00" + tiff
        big_jpg = b"\xff\xd8\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + (b"\x00" * (140 * 1024)) + b"\xff\xd9"

        root = self._make_temp_dir()
        (root / "dir_one").mkdir()
        (root / "alpha.png").write_bytes(png_1x1)
        (root / "camera.jpg").write_bytes(big_jpg)
        (root / "readme.txt").write_text("Line 1 snippet\nLine 2 snippet\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # #view-toggle sits in .header-row right of #address-bar and left of ZIP; check Day/Dark active tint swap
        pos = page.evaluate(
            """() => {
                const ab = document.getElementById('address-bar').getBoundingClientRect();
                const vt = document.getElementById('view-toggle').getBoundingClientRect();
                const z = document.getElementById('download-dir-btn').getBoundingClientRect();
                return { abRight: ab.right, vtLeft: vt.left, vtRight: vt.right, zLeft: z.left };
            }"""
        )
        self.assertLessEqual(pos["abRight"], pos["vtLeft"] + 2)
        self.assertLessEqual(pos["vtRight"], pos["zLeft"] + 2)
        vt_light = page.evaluate(
            """() => [getComputedStyle(document.getElementById('view-list-btn')).backgroundColor,
                      getComputedStyle(document.getElementById('view-card-btn')).backgroundColor]"""
        )
        self.assertNotEqual(vt_light[0], vt_light[1])

        # Two-state desktop interaction in List mode:
        # 1) Plain single-click only focuses (.focused) — #bulk-bar stays hidden, checkbox unchecked
        page.locator('tr[data-path="/readme.txt"]').click()
        self.assertTrue(page.locator('tr[data-path="/readme.txt"]').evaluate("el => el.classList.contains('focused')"))
        self.assertTrue(page.locator("#bulk-bar").is_hidden())
        self.assertFalse(page.locator('input[aria-label="Select readme.txt"]').is_checked())
        self.assertFalse(page.evaluate("() => document.getElementById('preview-dialog').open"))

        # Document-level blank-click clears .focused (e.g. header blank area / footer)
        page.locator(".app-footer").click(position={"x": 400, "y": 10})
        self.assertEqual(page.locator("tr.focused").count(), 0)
        page.locator('tr[data-path="/readme.txt"]').click()
        self.assertEqual(page.locator("tr.focused").count(), 1)
        page.locator(".app-header").click(position={"x": 640, "y": 12})
        self.assertEqual(page.locator("tr.focused").count(), 0)
        page.locator('tr[data-path="/readme.txt"]').click()

        # 2) Focusing <a class="name-link"> and pressing Enter opens preview (never native download)
        page.locator('tr[data-path="/readme.txt"] a.name-link').focus()
        page.keyboard.press("Enter")
        page.wait_for_selector("#preview-dialog[open]")
        page.click("#preview-close-btn")

        # Capture-phase outside click closes List right-click menu (even when clicking another row/checkbox) & '...' still toggles
        page.locator('tr[data-path="/readme.txt"]').click(button="right")
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('tr[data-path="/alpha.png"]').click()
        self.assertTrue(page.locator("#row-menu").is_hidden())
        page.locator('tr[data-path="/readme.txt"]').click(button="right")
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('input[aria-label="Select alpha.png"]').click()
        self.assertTrue(page.locator("#row-menu").is_hidden())
        page.click("#bulk-clear-btn")
        more_btn_r = page.locator('button[aria-label="Actions for readme.txt"]')
        more_btn_r.click()
        page.wait_for_selector("#row-menu:not([hidden])")
        more_btn_r.click()
        self.assertTrue(page.locator("#row-menu").is_hidden())

        # 3) Selection Mode: right-click Select clears stale .focused; plain click appends/toggles; 0 exits back to focus highlight
        page.locator('tr[data-path="/alpha.png"]').click()
        self.assertTrue(page.locator('tr[data-path="/alpha.png"]').evaluate("el => el.classList.contains('focused')"))
        page.locator('tr[data-path="/readme.txt"]').click(button="right")
        page.wait_for_selector('#row-menu .menu-item:has-text("Select")')
        page.locator('#row-menu .menu-item:has-text("Select")').click()
        self.assertEqual(page.locator("#bulk-summary").text_content(), "1 selected (30 B)")
        self.assertEqual(page.locator("tr.focused").count(), 0)
        page.locator('tr[data-path="/alpha.png"]').click()
        self.assertIn("2 selected", page.locator("#bulk-summary").text_content() or "")
        self.assertEqual(page.locator("tr.focused").count(), 0)
        # Clicking interactive controls (#theme-btn, #bulk-summary) must NOT wipe selection
        page.click("#theme-btn")
        self.assertIn("2 selected", page.locator("#bulk-summary").text_content() or "")
        page.click("#theme-btn")
        page.locator("#bulk-summary").click()
        self.assertIn("2 selected", page.locator("#bulk-summary").text_content() or "")
        # Toggle off items via plain click -> last deselect auto-exits Selection Mode
        page.locator('tr[data-path="/alpha.png"]').click()
        self.assertEqual(page.locator("#bulk-summary").text_content(), "1 selected (30 B)")
        page.locator('tr[data-path="/readme.txt"]').click(button="right")
        page.wait_for_selector('#row-menu .menu-item:has-text("Deselect")')
        page.keyboard.press("Escape")
        page.locator('tr[data-path="/readme.txt"]').click()
        self.assertTrue(page.locator("#bulk-bar").is_hidden())
        self.assertEqual(page.locator("tr.focused").count(), 0)
        # Next plain click is back in Browse Mode (.focused highlight only)
        page.locator('tr[data-path="/alpha.png"]').click()
        self.assertTrue(page.locator('tr[data-path="/alpha.png"]').evaluate("el => el.classList.contains('focused')"))
        self.assertTrue(page.locator("#bulk-bar").is_hidden())

        # 4) Ctrl+Click, Ctrl+A, document-level blank-click clear (footer/toolbar/canvas), layered Esc
        page.locator('tr[data-path="/alpha.png"]').click(modifiers=["Control"])
        self.assertIn("1 selected", page.locator("#bulk-summary").text_content() or "")
        page.keyboard.press("Control+a")
        self.assertIn("4 selected", page.locator("#bulk-summary").text_content() or "")
        # Option D1: 1st blank click closes open menu only (preserves selection); 2nd clears selection
        page.locator('tr[data-path="/alpha.png"]').click(button="right")
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator(".app-footer").click(position={"x": 400, "y": 10})
        self.assertTrue(page.locator("#row-menu").is_hidden())
        self.assertFalse(page.locator("#bulk-bar").is_hidden())
        self.assertIn("4 selected", page.locator("#bulk-summary").text_content() or "")
        page.locator(".app-footer").click(position={"x": 400, "y": 10})
        self.assertTrue(page.locator("#bulk-bar").is_hidden())
        self.assertEqual(page.locator("tr.focused").count(), 0)
        page.locator('tr[data-path="/alpha.png"]').click(modifiers=["Control"])
        self.assertIn("1 selected", page.locator("#bulk-summary").text_content() or "")
        page.locator(".toolbar-panel").click(position={"x": 640, "y": 4})
        self.assertTrue(page.locator("#bulk-bar").is_hidden())
        page.locator('tr[data-path="/readme.txt"]').click()
        page.keyboard.press("Enter")
        page.wait_for_selector("#preview-dialog[open]")
        page.click("#preview-close-btn")
        page.keyboard.press("Escape")
        self.assertEqual(page.locator("tr.focused").count(), 0)

        # Blank-canvas right-click context menu in List mode
        page.locator("#table-wrap").click(button="right", position={"x": 400, "y": 500})
        page.wait_for_selector("#row-menu:not([hidden])")
        menu_txt = page.locator("#row-menu").text_content() or ""
        for expected in ("New folder", "Upload files", "Upload folder", "Refresh", "Select all", "Switch to Card view"):
            self.assertIn(expected, menu_txt)
        page.locator('#row-menu .menu-item:has-text("Switch to Card view")').click()
        page.wait_for_selector("#card-grid-view:not([hidden])")
        self.assertEqual(page.evaluate("() => localStorage.getItem('tfb_view_v2')"), "card")
        page.evaluate("() => Promise.all(document.getElementById('view-toggle').getAnimations({ subtree: true }).map(a => a.finished.catch(() => {})))")
        vt_light_card = page.evaluate(
            """() => [getComputedStyle(document.getElementById('view-list-btn')).backgroundColor,
                      getComputedStyle(document.getElementById('view-card-btn')).backgroundColor]"""
        )
        self.assertEqual(vt_light_card, [vt_light[1], vt_light[0]])

        # Joined .sort-control-group alignment and Asc <-> Desc label toggle
        sort_gap = page.evaluate(
            """() => {
                const t = document.getElementById('sort-trigger').getBoundingClientRect();
                const d = document.getElementById('sort-dir-btn').getBoundingClientRect();
                return Math.abs(d.left - t.right);
            }"""
        )
        self.assertLessEqual(sort_gap, 2)
        self.assertIn("Asc", page.locator("#sort-dir-btn").text_content() or "")
        page.click("#sort-dir-btn")
        self.assertIn("Desc", page.locator("#sort-dir-btn").text_content() or "")
        page.click("#sort-dir-btn")
        self.assertIn("Asc", page.locator("#sort-dir-btn").text_content() or "")

        # Lazy IFD1 thumb + text snippet loaded; JPEG is-cover vs PNG is-contain + .has-grid
        page.wait_for_selector('.file-card[data-path="/camera.jpg"] img.card-thumb-img.is-cover')
        page.wait_for_selector('.file-card[data-path="/alpha.png"] img.card-thumb-img.is-contain')
        self.assertTrue(
            page.locator('.file-card[data-path="/alpha.png"] .card-preview').evaluate("el => el.classList.contains('has-grid')")
        )
        page.wait_for_selector('.file-card[data-path="/readme.txt"] .card-snippet-pre:has-text("Line 1 snippet")')
        self.assertTrue(any("/_tfb/api/thumb" in u for u in reqs))
        self.assertTrue(any("snippet=1" in u for u in reqs))

        # Card Mode: capture-phase outside click closes right-click menu
        page.locator('.file-card[data-path="/alpha.png"]').click(button="right")
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('.file-card[data-path="/camera.jpg"]').click()
        self.assertTrue(page.locator("#row-menu").is_hidden())
        page.locator(".app-footer").click(position={"x": 400, "y": 10})

        # Single-click focus + Shift+Click spans Folders + Files; 0px shift on #bulk-bar reveal
        grid_before = page.locator("#card-grid-view").bounding_box()
        assert grid_before is not None
        page.locator('.folder-card[data-path="/dir_one"]').click()
        self.assertTrue(page.locator("#bulk-bar").is_hidden())
        page.locator('.file-card[data-path="/camera.jpg"]').click(modifiers=["Shift"])
        self.assertIn("3 selected", page.locator("#bulk-summary").text_content() or "")
        grid_after = page.locator("#card-grid-view").bounding_box()
        assert grid_after is not None
        self.assertLessEqual(abs(grid_after["y"] - grid_before["y"]), 0.5)

        # Card Mode Selection Mode toggle + auto-exit when last item unchecked
        page.locator('.file-card[data-path="/readme.txt"]').click()
        self.assertIn("4 selected", page.locator("#bulk-summary").text_content() or "")
        page.locator('.file-card[data-path="/readme.txt"]').click()
        self.assertIn("3 selected", page.locator("#bulk-summary").text_content() or "")

        # Bulk context menu Clear selection updates in-place (zero thumbnail/snippet reload)
        prev_reqs = len(reqs)
        page.locator('.file-card[data-path="/alpha.png"]').click(button="right")
        page.wait_for_selector('#row-menu .menu-item:has-text("Clear selection")')
        page.locator('#row-menu .menu-item:has-text("Clear selection")').click()
        self.assertTrue(page.locator("#bulk-bar").is_hidden())
        self.assertFalse(any(("/_tfb/api/thumb" in u or "snippet=1" in u) for u in reqs[prev_reqs:]))
        # Card checkbox -> plain click toggle off exits Selection Mode -> next plain click highlights
        page.locator('.file-card[data-path="/alpha.png"] .card-check').click(force=True)
        self.assertIn("1 selected", page.locator("#bulk-summary").text_content() or "")
        page.locator('.file-card[data-path="/alpha.png"]').click()
        self.assertTrue(page.locator("#bulk-bar").is_hidden())
        page.locator('.file-card[data-path="/camera.jpg"]').click()
        self.assertTrue(page.locator('.file-card[data-path="/camera.jpg"]').evaluate("el => el.classList.contains('focused')"))
        self.assertTrue(page.locator("#bulk-bar").is_hidden())

        # Mouse-only blank-space Marquee selection inside Card Mode
        c_rect = page.locator('.file-card[data-path="/alpha.png"]').bounding_box()
        wrap_rect = page.locator("#table-wrap").bounding_box()
        assert c_rect and wrap_rect
        start_x = wrap_rect["x"] + wrap_rect["width"] - 25
        start_y = c_rect["y"] + c_rect["height"] + 120
        end_x = c_rect["x"] + 20
        end_y = c_rect["y"] + 20
        page.mouse.move(start_x, start_y)
        page.mouse.down()
        page.mouse.move(end_x, end_y, steps=6)
        self.assertTrue(page.locator("#marquee-box").is_visible())
        page.mouse.up()
        self.assertTrue(page.locator("#marquee-box").is_hidden())
        self.assertGreaterEqual(page.locator(".file-card.selected").count(), 2)
        page.click("#bulk-clear-btn")

        # Card Mode vertical scroll footer Showing X–Y of N parity
        page.set_viewport_size({"width": 1280, "height": 300})
        self._wait_raf(page, 3)
        self.assertRegex(page.locator("#footer-stats").text_content() or "", r"^Showing \d+\u2013\d+ of 4 items")
        page.set_viewport_size({"width": 1280, "height": 800})
        self._wait_raf(page, 2)

        # Toggle back via 'v' shortcut & verify reload persistence of card mode after pressing 'v' again
        page.keyboard.press("v")
        page.wait_for_selector("#file-table:not([hidden])")
        page.keyboard.press("v")
        page.wait_for_selector("#card-grid-view:not([hidden])")
        page.reload(wait_until="networkidle")
        page.wait_for_selector("#card-grid-view:not([hidden])")

        # Mobile 360x640 2-col card grid zero horizontal overflow + compact .sort-dir-label hidden + Dark mode
        for vp in ((680, 700), (480, 700), (360, 640)):
            page.set_viewport_size({"width": vp[0], "height": vp[1]})
            self._wait_raf(page, 2)
            ov = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            self.assertLessEqual(ov, 1, f"overflow at {vp}: {ov}")
        self.assertEqual(
            page.evaluate("() => getComputedStyle(document.querySelector('.sort-dir-label')).display"),
            "none",
        )
        page.click("#theme-btn")
        self.assertEqual(page.evaluate("() => document.documentElement.dataset.theme"), "dark")
        vt_dark = page.evaluate(
            """() => [getComputedStyle(document.getElementById('view-list-btn')).backgroundColor,
                      getComputedStyle(document.getElementById('view-card-btn')).backgroundColor]"""
        )
        self.assertNotEqual(vt_dark[0], vt_dark[1])

        # Read-only right-click on broken symlink never opens empty #row-menu
        (root / "broken_ro").symlink_to(root / "does_not_exist")
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800))
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        ro_page.locator('tr[data-path="/broken_ro"]').click(button="right")
        self.assertTrue(ro_page.locator("#row-menu").is_hidden())

        # Touch context opens on single tap with visible checkboxes
        touch = self._open_page(viewport=(390, 844), has_touch=True)
        touch.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(touch)
        touch.locator('.name-link:has-text("readme.txt")').tap()
        touch.wait_for_selector("#preview-dialog[open]")

    def test_v221_smooth_zoom_image_gallery_and_opt_in_hex_viewer(self) -> None:
        png_1x1 = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
            "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
        )
        root = self._make_temp_dir()
        (root / "img_1.png").write_bytes(png_1x1)
        (root / "img_2.png").write_bytes(png_1x1)
        (root / "img_3.png").write_bytes(png_1x1)
        (root / "blob.bin").write_bytes(bytes(range(256)) * 100)  # 25.6 KB (> 16 KB)
        (root / "empty.bin").write_bytes(b"")
        (root / "note.txt").write_text("Hello Hex!\n", encoding="utf-8")
        (root / "cert.pem").write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n", encoding="utf-8")
        (root / "id_ed25519").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaA==\n", encoding="utf-8")
        (root / "der.crt").write_bytes(b"\x30\x82\x01\x0a\x02\x82\x01\x01\xff\xfe")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        raw_reqs: list[tuple[str, str]] = []
        text_reqs: list[str] = []
        def _on_req(r) -> None:
            if "/_tfb/raw/" in r.url:
                raw_reqs.append((r.url, r.headers.get("range", "")))
            elif "/_tfb/api/text" in r.url:
                text_reqs.append(r.url)
        page.on("request", _on_req)
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Smooth trackpad/pinch zoom & Circular Image Gallery
        page.locator('.name-link:has-text("img_1.png")').dblclick()
        page.wait_for_selector("#preview-image")
        self.assertEqual(page.locator("#preview-img-counter").text_content(), "1 / 3")

        # Small trackpad micro-deltas should zoom gently (< 1.3x)
        page.evaluate(
            """() => {
                const st = document.querySelector('.preview-image-stage');
                for (let i = 0; i < 6; i++) {
                    st.dispatchEvent(new WheelEvent('wheel', { deltaY: -2, clientX: 640, clientY: 400, bubbles: true, cancelable: true }));
                }
            }"""
        )
        z_micro = int((page.locator("#preview-img-zoom-val").text_content() or "100%").rstrip("%"))
        self.assertGreater(z_micro, 100)
        self.assertLess(z_micro, 130)

        # Pinch ctrlKey zoom
        page.evaluate(
            """() => {
                const st = document.querySelector('.preview-image-stage');
                st.dispatchEvent(new WheelEvent('wheel', { deltaY: -20, ctrlKey: true, clientX: 640, clientY: 400, bubbles: true, cancelable: true }));
            }"""
        )
        z_pinch = int((page.locator("#preview-img-zoom-val").text_content() or "100%").rstrip("%"))
        self.assertGreater(z_pinch, z_micro)

        # Gallery wrap-around + preserve fullscreen & EXIF open state
        page.keyboard.press("f")
        page.click("#preview-exif-btn")
        page.wait_for_selector("#preview-exif-drawer:not([hidden])")
        page.keyboard.press("ArrowLeft")
        page.wait_for_function("() => document.getElementById('preview-title').textContent === 'img_3.png'")
        self.assertEqual(page.locator("#preview-img-counter").text_content(), "3 / 3")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').classList.contains('is-fullscreen')"))
        self.assertTrue(page.locator("#preview-exif-drawer").is_visible())
        page.click("#preview-img-next")
        page.wait_for_function("() => document.getElementById('preview-title').textContent === 'img_1.png'")
        page.keyboard.press("f")
        page.click("#preview-close-btn")

        # EXIF auto-widen (1440x800 -> ~1040px expands to ~1320px) + persistent Pin toggle
        page.set_viewport_size({"width": 1440, "height": 800})
        page.locator('.name-link:has-text("img_1.png")').dblclick()
        page.wait_for_selector("#preview-image")
        self._wait_animations(page)
        w_closed = page.locator("#preview-dialog").bounding_box()["width"]
        page.click("#preview-exif-btn")
        page.wait_for_selector("#preview-exif-drawer:not([hidden])")
        self._wait_animations(page)
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').classList.contains('has-exif-open')"))
        w_open = page.locator("#preview-dialog").bounding_box()["width"]
        self.assertGreater(w_open, w_closed + 180)
        self.assertAlmostEqual(w_open, 1320, delta=6)
        page.click("#preview-exif-pin-btn")
        self.assertTrue(page.locator("#preview-exif-pin-btn").evaluate("el => el.classList.contains('active')"))
        self.assertIn("Pinned", page.locator("#preview-exif-pin-btn").text_content() or "")
        self.assertEqual(page.evaluate("() => localStorage.getItem('tfb_exif_pin_v2')"), "1")
        page.click("#preview-close-btn")
        page.locator('.name-link:has-text("img_2.png")').dblclick()
        page.wait_for_selector("#preview-exif-drawer:not([hidden])")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').classList.contains('has-exif-open')"))
        w_pinned_init = page.locator("#preview-dialog").bounding_box()["width"]
        self.assertGreaterEqual(w_pinned_init, 1314)
        page.click('#preview-exif-drawer button[aria-label="Close metadata drawer"]')
        self.assertTrue(page.locator("#preview-exif-drawer").is_hidden())
        self.assertEqual(page.evaluate("() => localStorage.getItem('tfb_exif_pin_v2')"), "1")
        page.click("#preview-close-btn")
        page.locator('.name-link:has-text("img_1.png")').dblclick()
        page.wait_for_selector("#preview-exif-drawer:not([hidden])")
        page.click("#preview-exif-pin-btn")
        self.assertEqual(page.evaluate("() => localStorage.getItem('tfb_exif_pin_v2')"), "0")
        page.click("#preview-close-btn")
        page.locator('.name-link:has-text("img_1.png")').dblclick()
        page.wait_for_selector("#preview-image")
        self.assertTrue(page.locator("#preview-exif-drawer").is_hidden())
        page.click("#preview-close-btn")
        page.set_viewport_size({"width": 1280, "height": 800})

        # 2. Smart text vs binary detection (.pem & id_ed25519 -> text, DER .crt -> binary card, blob.bin -> 0 requests!)
        for txt_name in ("cert.pem", "id_ed25519"):
            page.locator(f'.name-link:has-text("{txt_name}")').dblclick()
            page.wait_for_selector("pre.preview-code")
            page.click("#preview-hex-btn")
            page.wait_for_selector(".hex-row")
            page.click("#preview-hex-btn")
            page.wait_for_selector("pre.preview-code")
            page.click("#preview-close-btn")

        raw_reqs.clear()
        text_reqs.clear()
        page.locator('.name-link:has-text("der.crt")').dblclick()
        page.wait_for_selector("#preview-binary-card")
        self.assertTrue(any("der.crt" in u for u in text_reqs))
        self.assertEqual([r for r in raw_reqs if "der.crt" in r[0]], [])
        page.click("#preview-close-btn")

        # 3. Strictly opt-in Hex Mode on known binary .bin (0 api/text AND 0 Range fetches before click!)
        raw_reqs.clear()
        text_reqs.clear()
        page.locator('.name-link:has-text("blob.bin")').dblclick()
        page.wait_for_selector("#preview-binary-card")
        self.assertEqual([u for u in text_reqs if "blob.bin" in u], [])
        self.assertEqual([r for r in raw_reqs if "blob.bin" in r[0]], [])
        page.click("#preview-open-hex-btn")
        page.wait_for_selector(".hex-row")
        self.assertTrue(any("blob.bin" in u and rng.startswith("bytes=0-") for u, rng in raw_reqs))

        # Synced hover & click/Shift+Click selection & Copy Hex
        page.locator('.hx[data-off="5"]').hover()
        self.assertTrue(page.locator('.ha[data-off="5"]').evaluate("el => el.classList.contains('is-hover')"))
        page.locator('.hx[data-off="0"]').click()
        page.locator('.hx[data-off="3"]').click(modifiers=["Shift"])
        self.assertEqual(page.locator(".hx.is-sel").count(), 4)
        page.locator('.hex-toolbar button:has-text("Copy Hex")').click()
        page.wait_for_selector('.hex-toolbar button.is-copied')

        # Go to offset & Prev/Next paging
        page.fill(".hex-goto-input", "0x4000")
        page.click('.hex-goto-form button[type="submit"]')
        page.wait_for_function("() => document.querySelector('.hex-range-info').textContent.startsWith('0x00004000')")
        page.locator('.hex-toolbar button:has-text("Prev")').click()
        page.wait_for_function("() => document.querySelector('.hex-range-info').textContent.startsWith('0x00000000')")
        page.click("#preview-hex-btn")  # returns to Summary card
        page.wait_for_selector("#preview-binary-card")
        page.click("#preview-close-btn")

        # 0 B empty file clean state
        page.locator('.name-link:has-text("empty.bin")').dblclick()
        page.wait_for_selector("#preview-open-hex-btn")
        page.click("#preview-open-hex-btn")
        page.wait_for_function("() => document.querySelector('.hex-range-info').textContent.includes('Empty file')")
        page.click("#preview-close-btn")

        # Text file Text <-> Hex toggle
        page.locator('.name-link:has-text("note.txt")').dblclick()
        page.wait_for_selector("#preview-hex-btn:not([hidden])")
        page.click("#preview-hex-btn")
        page.wait_for_selector(".hex-row")
        page.click("#preview-hex-btn")
        page.wait_for_selector("pre.preview-code")
        page.click("#preview-close-btn")

    def test_v221_online_diff_all_modes_controls_stale_and_mobile(self) -> None:
        png_1x1 = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
            "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
        )
        jpg_8x8 = bytes.fromhex(
            "ffd8ffe000104a46494600010100000100010000ffdb00430006040506050406060506070706080a"
            "100a0a09090a140e0f0c1017141818171416161a1d251f1a1b231c1616202c20232627292a29191f"
            "2d302d283025282928ffdb0043010707070a080a130a0a13281a161a282828282828282828282828"
            "2828282828282828282828282828282828282828282828282828282828282828282828282828ffc0"
            "0011080008000803012200021101031101ffc4001f00000105010101010101000000000000000001"
            "02030405060708090a0bffc400b5100002010303020403050504040000017d010203000411051221"
            "31410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a2526272829"
            "2a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a"
            "838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6"
            "c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffc4001f010003"
            "0101010101010101010000000000000102030405060708090a0bffc400b511000201020404030407"
            "05040400010277000102031104052131061241510761711322328108144291a1b1c109233352f015"
            "6272d10a162434e125f11718191a262728292a35363738393a434445464748494a53545556575859"
            "5a636465666768696a737475767778797a82838485868788898a92939495969798999aa2a3a4a5a6"
            "a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9ea"
            "f2f3f4f5f6f7f8f9faffda000c03010002110311003f006514515f7a7c61ffd9"
        )
        root = self._make_temp_dir()
        lines_a = [f"ctx {i:03d}" for i in range(45)]
        lines_b = list(lines_a)
        lines_b[0] = "ctx   000"
        lines_b[40] = "ctx 040 UPDATED"
        (root / "v1.txt").write_bytes(("\r\n".join(lines_a) + "\r\n").encode("utf-8"))
        (root / "v2.txt").write_bytes(("\n".join(lines_b) + "\n").encode("utf-8"))
        sub = root / "other"
        sub.mkdir()
        (sub / "v3.txt").write_text("\n".join(lines_a) + "\n", encoding="utf-8")
        (root / "bin_a.bin").write_bytes(b"\x00\x01\x02\x03")
        (root / "bin_b.bin").write_bytes(b"\x00\x01\x02\x09\x0a")
        os.utime(root / "bin_a.bin", (1700000000, 1700000000))
        os.utime(root / "bin_b.bin", (1710000000, 1710000000))
        (root / "pic_a.png").write_bytes(png_1x1)
        (root / "pic_b.jpg").write_bytes(jpg_8x8)
        os.utime(root / "pic_a.png", (1700000000, 1700000000))
        os.utime(root / "pic_b.jpg", (1710000000, 1710000000))

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Two-file #bulk-diff-btn -> unified header (#diff-summary-bar, Swap/Reload in .modal-header), grouped Split headers
        page.locator('input[aria-label="Select v1.txt"]').click()
        page.locator('input[aria-label="Select v2.txt"]').click()
        page.wait_for_selector("#bulk-diff-btn:not([hidden])")
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open]")
        page.wait_for_selector("#diff-summary-bar:not([hidden])")
        self.assertTrue(page.locator("#diff-toolbar").is_visible())
        self.assertTrue(page.locator("#diff-dialog .modal-header #diff-summary-bar").is_visible())
        self.assertTrue(page.locator("#diff-dialog .modal-header .modal-actions #diff-swap-btn").is_visible())
        self.assertTrue(page.locator("#diff-dialog .modal-header .modal-actions #diff-reload-btn").is_visible())
        sum_txt = page.locator("#diff-summary-bar").text_content() or ""
        self.assertIn("CRLF", sum_txt)
        self.assertEqual(page.locator("#diff-summary-bar .diff-stat-sq").count(), 5)
        split_geom = page.evaluate(
            """() => {
                const tbl = document.querySelector('.diff-table');
                const cols = tbl.querySelectorAll('colgroup col').length;
                const ths = Array.from(tbl.querySelectorAll('thead th'));
                const thA = tbl.querySelector('th.diff-pane-a');
                const thB = tbl.querySelector('th.diff-pane-b');
                const tdCodeA = tbl.querySelector('tbody td.diff-code-a');
                const tdLnB = tbl.querySelector('tbody td.diff-ln-b');
                const lnA = tbl.querySelector('tbody td.diff-ln');
                return {
                    cols,
                    thCount: ths.length,
                    colSpanA: thA.colSpan,
                    colSpanB: thB.colSpan,
                    badgeA: Boolean(thA.querySelector('.diff-side-badge.is-a')),
                    badgeB: Boolean(thB.querySelector('.diff-side-badge.is-b')),
                    thARight: thA.getBoundingClientRect().right,
                    thBLeft: thB.getBoundingClientRect().left,
                    codeARight: tdCodeA.getBoundingClientRect().right,
                    lnBLeft: tdLnB.getBoundingClientRect().left,
                    centerBw: parseFloat(getComputedStyle(thA).borderRightWidth),
                    innerBw: parseFloat(getComputedStyle(lnA).borderRightWidth),
                };
            }"""
        )
        self.assertEqual(split_geom["cols"], 4)
        self.assertEqual(split_geom["thCount"], 2)
        self.assertEqual(split_geom["colSpanA"], 2)
        self.assertEqual(split_geom["colSpanB"], 2)
        self.assertTrue(split_geom["badgeA"] and split_geom["badgeB"])
        self.assertLessEqual(abs(split_geom["thARight"] - split_geom["codeARight"]), 1.0)
        self.assertLessEqual(abs(split_geom["thBLeft"] - split_geom["lnBLeft"]), 1.0)
        self.assertLessEqual(abs(split_geom["thARight"] - split_geom["thBLeft"]), 1.0)
        self.assertGreater(split_geom["centerBw"], split_geom["innerBw"])

        # Expand collapsed gap via colon-delimited slice_a/slice_b
        gap_btn = page.locator(".diff-gap-btn").first
        gap_btn.click()
        page.wait_for_function("() => document.querySelectorAll('.diff-table tbody tr').length >= 30")

        # Ignore spaces, Wrap, Swap, Unified/Split, hunk jump, Copy patch, .patch download
        page.click("#diff-ws-btn")
        page.wait_for_selector('#diff-ws-btn.active')
        page.click("#diff-wrap-btn")
        self.assertEqual(page.locator("#diff-wrap-btn").text_content(), "Wrap: Off")
        page.click("#diff-swap-btn")
        page.wait_for_function("() => document.getElementById('diff-title').textContent.includes('v2.txt')")
        page.click("#diff-unified-btn")
        self.assertTrue(page.locator("#diff-unified-btn").evaluate("el => el.classList.contains('active')"))
        self.assertGreaterEqual(page.locator(".diff-table thead .diff-side-badge.is-a").count(), 1)
        self.assertGreaterEqual(page.locator(".diff-table thead .diff-side-badge.is-b").count(), 1)
        page.click("#diff-split-btn")
        page.locator(".diff-code-a").first.click()
        self.assertTrue(page.locator(".diff-table").evaluate("el => el.classList.contains('select-side-a')"))
        page.keyboard.press("]")
        self.assertTrue((page.locator("#diff-hunk-pos").text_content() or "").startswith("1/"))
        page.click("#diff-copy-patch-btn")
        page.wait_for_selector("#diff-copy-patch-btn.is-copied")
        with page.expect_download() as patch_dl:
            page.click("#diff-dl-patch-btn")
        self.assertTrue(patch_dl.value.suggested_filename.endswith(".patch"))

        # Live WebSocket stale banner + Reload diff
        (root / "v1.txt").write_bytes(("\r\n".join(lines_a) + "\r\nextra line\r\n").encode("utf-8"))
        page.wait_for_selector("#diff-stale-banner:not([hidden])", timeout=5000)
        page.click("#diff-stale-reload-btn")
        page.wait_for_selector("#diff-stale-banner[hidden]", state="attached")

        # Fullscreen + 2-stage Escape
        page.keyboard.press("f")
        self.assertTrue(page.evaluate("() => document.getElementById('diff-dialog').classList.contains('is-fullscreen')"))
        page.keyboard.press("Escape")
        self.assertTrue(page.evaluate("() => document.getElementById('diff-dialog').open"))
        self.assertFalse(page.evaluate("() => document.getElementById('diff-dialog').classList.contains('is-fullscreen')"))
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.getElementById('diff-dialog').open")
        page.click("#bulk-clear-btn")

        # 2. Cross-folder Compare with... via #picker-dialog mode="file"
        page.click('button[aria-label="Actions for v1.txt"]')
        page.locator('#row-menu .menu-item:has-text("Compare with...")').click()
        page.wait_for_selector("#picker-dialog[open]")
        page.locator('.picker-row:has-text("other")').click()
        page.wait_for_selector('.picker-row:has-text("v3.txt")')
        page.locator('.picker-row:has-text("v3.txt")').click()
        page.click("#picker-submit-btn")
        page.wait_for_selector("#diff-dialog[open]")
        page.wait_for_function("() => document.getElementById('diff-title').textContent.includes('v3.txt')")
        page.click("#diff-close-btn")

        # Dedicated context for intentional 404 reload error (keeps main page strict on console errors)
        err_page = self._open_page(viewport=(1280, 800), allow_console_errors=True)
        err_page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(err_page)
        err_page.click('button[aria-label="Actions for v1.txt"]')
        err_page.locator('#row-menu .menu-item:has-text("Compare with...")').click()
        err_page.wait_for_selector("#picker-dialog[open]")
        err_page.locator('.picker-row:has-text("other")').click()
        err_page.wait_for_selector('.picker-row:has-text("v3.txt")')
        err_page.locator('.picker-row:has-text("v3.txt")').click()
        err_page.click("#picker-submit-btn")
        err_page.wait_for_function("() => document.getElementById('diff-title').textContent.includes('v3.txt')")
        (sub / "v3.txt").unlink()
        err_page.click("#diff-reload-btn")
        err_page.wait_for_function("() => { const p = document.querySelector('#diff-body .muted-meta'); return p && !p.textContent.includes('Computing diff'); }")
        self.assertTrue(err_page.locator("#diff-toolbar").is_hidden())
        self.assertTrue(err_page.locator("#diff-summary-bar").is_hidden())
        err_page.click("#diff-close-btn")

        # 3. Binary diff single header bar (toolbar hidden), aligned .diff-meta-table, no View EXIF, SHA copy + Hex return
        page.locator('input[aria-label="Select bin_a.bin"]').click()
        page.locator('input[aria-label="Select bin_b.bin"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector(".diff-meta-table")
        self.assertTrue(page.locator("#diff-toolbar").is_hidden())
        self.assertIn("Files differ", page.locator("#diff-summary-bar").text_content() or "")
        self.assertIn("Binary comparison", page.locator("#diff-subtitle").text_content() or "")
        self.assertEqual(page.locator('.diff-meta-table button:has-text("View EXIF")').count(), 0)
        bin_rows = page.evaluate(
            """() => Array.from(document.querySelectorAll('.diff-meta-table tbody tr')).map(tr => ({
                prop: tr.querySelector('.diff-meta-prop').childNodes[0].textContent.trim(),
                diff: tr.classList.contains('is-diff-mismatch'),
                bg: getComputedStyle(tr.querySelector('td.diff-meta-val') || tr.firstElementChild).backgroundColor,
            }))"""
        )
        by_prop = {r["prop"]: r for r in bin_rows}
        for p in ("Filename", "Path", "Size", "SHA-256"):
            self.assertTrue(by_prop[p]["diff"], p)
            self.assertNotEqual(by_prop[p]["bg"], "rgb(255, 0, 0)")
        self.assertFalse(by_prop["Modified"]["diff"])
        page.locator('.diff-meta-hash button:has-text("Copy")').first.click()
        page.wait_for_selector('.diff-meta-hash button.is-copied')
        page.locator('.diff-meta-table button:has-text("Open in Hex Viewer")').first.click()
        page.wait_for_selector("#preview-dialog[open] .hex-row")
        page.click("#preview-hex-btn")
        page.wait_for_selector("#preview-binary-card")
        page.click("#preview-close-btn")
        page.click("#diff-close-btn")
        page.click("#bulk-clear-btn")

        # 4. Side-by-side image diff inside unified .diff-meta-table (0.5px aligned centerline), single header bar, View EXIF + Hex return
        page.locator('input[aria-label="Select pic_a.png"]').click()
        page.locator('input[aria-label="Select pic_b.jpg"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector(".diff-meta-table .diff-img-box.has-grid")
        self.assertTrue(page.locator("#diff-toolbar").is_hidden())
        self.assertIn("Image comparison", page.locator("#diff-subtitle").text_content() or "")
        img_align = page.evaluate(
            """() => {
                const pr = document.querySelector('.diff-meta-preview-row').querySelectorAll('td');
                const fr = Array.from(document.querySelectorAll('.diff-meta-table tbody tr'))
                    .find(tr => tr.querySelector('.diff-meta-prop').childNodes[0].textContent.trim() === 'Filename')
                    .querySelectorAll('td');
                return {
                    dA: Math.abs(pr[1].getBoundingClientRect().right - fr[1].getBoundingClientRect().right),
                    dB: Math.abs(pr[2].getBoundingClientRect().left - fr[2].getBoundingClientRect().left),
                };
            }"""
        )
        self.assertLessEqual(img_align["dA"], 0.5)
        self.assertLessEqual(img_align["dB"], 0.5)
        img_props = page.evaluate(
            """() => Object.fromEntries(Array.from(document.querySelectorAll('.diff-meta-table tbody tr'))
                .filter(tr => !tr.classList.contains('diff-meta-preview-row'))
                .map(tr => [
                    tr.querySelector('.diff-meta-prop').childNodes[0].textContent.trim(),
                    tr.classList.contains('is-diff-mismatch'),
                ]))"""
        )
        for p in ("Filename", "Path", "Size", "Format / MIME", "Dimensions", "SHA-256"):
            self.assertTrue(img_props[p], p)
        self.assertFalse(img_props["Modified"])
        page.locator('.diff-meta-table button:has-text("View EXIF")').first.click()
        page.wait_for_selector("#preview-dialog[open] #preview-exif-drawer:not([hidden])")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').classList.contains('has-exif-open')"))
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        self.assertTrue(page.evaluate("() => document.getElementById('diff-dialog').open"))
        page.locator('.diff-meta-table button:has-text("Open in Hex Viewer")').first.click()
        page.wait_for_selector("#preview-dialog[open] .hex-row")
        self.assertEqual(page.locator("#preview-hex-btn").text_content(), "Image")
        page.click("#preview-hex-btn")
        page.wait_for_selector("#preview-image")
        page.click("#preview-close-btn")
        page.click("#diff-close-btn")
        page.click("#bulk-clear-btn")

        # 5. Mobile 360x640 auto-Unified text + image .diff-meta-table zero horizontal overflow (Light & Dark)
        mob = self._open_page(viewport=(360, 640))
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('input[aria-label="Select v1.txt"]').click()
        mob.locator('input[aria-label="Select v2.txt"]').click()
        mob.click("#bulk-diff-btn")
        mob.wait_for_selector("#diff-unified-btn.active")
        self._wait_raf(mob, 2)
        ov = mob.evaluate("() => { const d = document.getElementById('diff-dialog'); return d.scrollWidth - d.clientWidth; }")
        self.assertLessEqual(ov, 1)
        mob.click("#diff-split-btn")
        mob.wait_for_selector("#diff-split-btn.active")
        self._wait_raf(mob, 2)
        col4 = mob.evaluate(
            """() => {
                const td = document.querySelector('.diff-table tbody td.diff-code-b');
                return td ? { display: getComputedStyle(td).display, width: td.getBoundingClientRect().width } : null;
            }"""
        )
        self.assertIsNotNone(col4)
        self.assertNotEqual(col4["display"], "none")
        self.assertGreater(col4["width"], 20)
        mob.click("#diff-close-btn")
        mob.click("#bulk-clear-btn")
        mob.locator('input[aria-label="Select pic_a.png"]').click()
        mob.locator('input[aria-label="Select pic_b.jpg"]').click()
        mob.click("#bulk-diff-btn")
        mob.wait_for_selector(".diff-meta-table")
        for dark in (False, True):
            if dark:
                mob.evaluate("() => document.documentElement.dataset.theme = 'dark'")
            self._wait_raf(mob, 2)
            ov2 = mob.evaluate("() => { const d = document.getElementById('diff-dialog'); return d.scrollWidth - d.clientWidth; }")
            self.assertLessEqual(ov2, 1)

    def test_v221_edit_mode_cancel_ctrl_s_and_dirty_guards(self) -> None:
        root = self._make_temp_dir()
        note = root / "note.txt"
        note.write_text("initial content\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        page.locator('.name-link:has-text("note.txt")').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-cancel-edit-btn:not([hidden])")
        self.assertTrue(page.locator("#preview-wrap-btn").is_hidden())
        self.assertTrue(page.locator("#preview-copy-btn").is_hidden())
        self.assertTrue(page.locator("#preview-dirty-badge").is_hidden())

        # Dirty text reveals Unsaved badge
        page.fill("#preview-editor-textarea", "dirty draft v1\n")
        page.wait_for_selector("#preview-dirty-badge:not([hidden])")

        # Cancel -> Keep editing preserves edits
        page.click("#preview-cancel-edit-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-cancel-btn")
        self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "dirty draft v1\n")

        # Fullscreen 1st Esc exits fullscreen WITHOUT prompting or losing dirty edits
        page.click("#preview-fullscreen-btn")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').classList.contains('is-fullscreen')"))
        page.keyboard.press("Escape")
        self.assertFalse(page.evaluate("() => document.getElementById('preview-dialog').classList.contains('is-fullscreen')"))
        self.assertFalse(page.evaluate("() => document.getElementById('confirm-dialog').open"))
        self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "dirty draft v1\n")

        # 2nd Esc opens 3-way modal -> Discard exits cleanly without modifying disk
        page.keyboard.press("Escape")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        self.assertEqual(note.read_text(encoding="utf-8"), "initial content\n")

        # Ctrl+S saves in place and clears dirty badge
        page.locator('.name-link:has-text("note.txt")').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "saved via ctrl-s\n")
        page.keyboard.press("Control+s")
        page.wait_for_selector("pre.preview-code")
        self.assertTrue(page.locator("#preview-dirty-badge").is_hidden())
        self.assertEqual(note.read_text(encoding="utf-8"), "saved via ctrl-s\n")

        # Switching to Hex with dirty edits prompts -> Discard opens Hex
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "discard for hex\n")
        page.click("#preview-hex-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector(".hex-row")
        self.assertEqual(note.read_text(encoding="utf-8"), "saved via ctrl-s\n")
        page.click("#preview-hex-btn")

        # Save & close persists changes and closes dialog
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "final saved close\n")
        page.click("#preview-close-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        self.assertEqual(note.read_text(encoding="utf-8"), "final saved close\n")

    def test_e2e_harness_keyword_only_open_page_and_zero_outbound_guard(self) -> None:
        with self.assertRaises(TypeError):
            self._open_page((1280, 800))  # type: ignore[misc]

        for allowed in (
            "http://127.0.0.1:8000/",
            "http://localhost:8000/_tfb/api/list",
            "http://[::1]:8000/",
            "ws://127.0.0.1:8000/_tfb/ws",
            "data:image/svg+xml,<svg></svg>",
            "blob:http://127.0.0.1:8000/abc",
            "about:blank",
        ):
            self.assertTrue(_is_allowed_browser_request_url(allowed), f"expected allowed URL: {allowed}")

        for blocked in (
            "https://cdn.example.com/a.js",
            "http://192.0.2.1/leak",
            "wss://evil.example/ws",
            "https://fonts.googleapis.com/css2",
        ):
            self.assertFalse(_is_allowed_browser_request_url(blocked), f"expected blocked URL: {blocked}")

        root = self._make_temp_dir()
        (root / "sample.txt").write_text("zero outbound check\n", encoding="utf-8")
        rw_srv = self._start_bundle_server(root)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])

        for srv, kwargs in (
            (rw_srv, {"viewport": (1280, 800), "color_scheme": "light"}),
            (rw_srv, {"viewport": (1280, 800), "color_scheme": "dark"}),
            (rw_srv, {"viewport": (360, 640), "color_scheme": "light"}),
            (rw_srv, {"viewport": (1280, 800), "reduced_motion": "reduce"}),
            (ro_srv, {"viewport": (1280, 800), "color_scheme": "light"}),
        ):
            page = self._open_page(**kwargs)
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)
            self.assertEqual(page.locator(".version-badge").inner_text().strip(), f"v{self._version}")
            overflow = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            self.assertLessEqual(overflow, 0, f"horizontal overflow detected for {kwargs}: {overflow}px")
