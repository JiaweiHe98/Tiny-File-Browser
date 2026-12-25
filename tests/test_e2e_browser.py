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
    except Exception:
        pass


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


@unittest.skipUnless(sync_playwright is not None, "playwright is not installed")
class BrowserE2EAndIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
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

    def _open_page(self, viewport: tuple[int, int] = (1280, 800), color_scheme: str = "light"):
        ctx = self._browser.new_context(
            viewport={"width": viewport[0], "height": viewport[1]},
            color_scheme=color_scheme,
        )
        page = ctx.new_page()
        page_errors: list[str] = []
        console_errors: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        def _cleanup() -> None:
            ctx.close()
            self.assertEqual(page_errors, [], f"Uncaught page errors: {page_errors}")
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
                page.locator(f'.name-link:has-text("{folder}")').click()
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
                page.click("#close-upload-status")
                page.set_input_files("#file-input", str(stage_file))
                page.wait_for_function(
                    "() => document.querySelectorAll('#file-tbody .name-link').length >= 6 && document.getElementById('upload-label').textContent.includes('1 uploaded')"
                )
                note_files = sorted(p.name for p in root.glob("note*.txt"))
                self.assertEqual(len(note_files), 2, note_files)

                # Switch conflict policy to Skip and re-upload
                page.click("#conflict-trigger")
                page.click('#conflict-panel [data-value="skip"]')
                page.set_input_files("#file-input", str(stage_file))
                page.wait_for_function(
                    "() => document.getElementById('upload-results').textContent.includes('Skipped')"
                )
                page.click("#close-upload-status")

                # Preview & inline edit
                page.locator('.name-link:has-text("hello.txt")').click()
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

                # Delete via row menu (confirm dialog)
                page.click('button[aria-label="Actions for hello-renamed.txt"]')
                page.once("dialog", lambda d: d.accept())
                page.locator('#row-menu .menu-item:has-text("Delete")').click()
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
                        const closeEl = document.getElementById('preview-close-btn');
                        const cRect = closeEl.getBoundingClientRect();
                        const centers = btns.concat([closeEl]).map(el => {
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

                for fname, wait_sel in ((long_txt, "#preview-edit-btn:not([hidden])"), (long_png, ".preview-media-wrap img")):
                    page.locator(f'.name-link[title="{fname}"]').click()
                    page.wait_for_selector("#preview-dialog[open]")
                    page.wait_for_selector(wait_sel)
                    self._wait_raf(page, 2)
                    m = _metrics(page)
                    self.assertEqual(m["titleAttr"], fname)
                    self.assertGreater(m["titleScrollW"], m["titleClientW"], f"expected ellipsis at {vp} for {fname}")
                    self.assertLess(m["titleH"], 28, f"expected single-line title at {vp}: {m}")
                    self.assertLess(m["titleRight"], m["actionsLeft"], f"title overlapped actions at {vp}: {m}")
                    self.assertLessEqual(m["maxCenterDiff"], 4.0, f"header buttons wrapped at {vp} for {fname}: {m}")
                    self.assertLessEqual(m["closeRight"], m["dlgRight"] + 1, f"close btn overflowed at {vp}: {m}")
                    self.assertLessEqual(m["dlgScrollW"], m["dlgClientW"] + 1, f"dialog overflowed at {vp}: {m}")
                    page.click("#preview-close-btn")
                    page.wait_for_function("() => !document.getElementById('preview-dialog').open")

            # Mobile check: 360x640 -> close stays top-right on Row 1, actions below Row 1, no overflow
            mob = self._open_page(viewport=(360, 640))
            mob.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(mob)
            mob.locator(f'.name-link[title="{long_txt}"]').click()
            mob.wait_for_selector("#preview-dialog[open]")
            mob.wait_for_selector("#preview-edit-btn:not([hidden])")
            self._wait_raf(mob, 2)
            mm = _metrics(mob)
            self.assertEqual(mm["titleAttr"], long_txt)
            self.assertLessEqual(mm["closeTop"], mm["titleGroupBottom"], f"close dropped below title group on mobile: {mm}")
            self.assertLessEqual(mm["closeRight"], mm["dlgRight"] + 1, f"close overflowed on mobile: {mm}")
            self.assertGreaterEqual(mm["actionsTop"], mm["titleGroupBottom"] - 1, f"actions overlapped row 1 on mobile: {mm}")
            self.assertLessEqual(mm["dlgScrollW"], mm["dlgClientW"] + 1, f"mobile dialog overflowed: {mm}")

