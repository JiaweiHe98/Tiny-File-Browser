"""Playwright E2E tests for boot parity, theme, toolbar, scroll cues, breadcrumbs, and layout shift."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys

from .e2e_harness import E2EBaseCase
from .helpers import REPO_ROOT


class E2ECoreLayoutTests(E2EBaseCase):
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

        tmp = self._make_temp_dir()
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
        tmp = self._make_temp_dir()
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
        tmp = self._make_temp_dir()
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
        tmp = self._make_temp_dir()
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
        tmp = self._make_temp_dir()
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

    def test_zero_layout_shift_multi_viewport_collision_scroll_dark_and_reduced_motion(self) -> None:
        tmp = self._make_temp_dir()
        stage_tmp = self._make_temp_dir()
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

    def test_v233_issue24_footer_tabular_nums_scroll_clamp_card_overscroll_and_no_flash(self) -> None:
        root = Path(self._make_temp_dir())
        fit_only = root / "fit_only"
        fit_only.mkdir()
        for i in range(1, 4):
            (fit_only / f"small_{i}.txt").write_text(f"s{i}\n", encoding="utf-8")

        many = root / "many"
        many.mkdir()
        for i in range(1, 36):
            (many / f"item_{i:02d}.txt").write_text("row\n" * i, encoding="utf-8")

        nearfit = root / "nearfit"
        nearfit.mkdir()
        for i in range(1, 16):
            (nearfit / f"nf_{i:02d}.txt").write_text(f"nearfit {i}\n", encoding="utf-8")

        srv = self._start_bundle_server(root)

        # 1. Fit-only folder (1280x800 Light): hides "Showing " in both List & Card modes, tabular-nums enabled.
        lg = self._open_page(viewport=(1280, 800), color_scheme="light")
        lg.goto(f"{srv.base_url}/fit_only", wait_until="networkidle")
        self._wait_ready(lg)
        self._wait_raf(lg, 3)
        fvn_light = lg.evaluate("() => getComputedStyle(document.getElementById('footer-stats')).fontVariantNumeric")
        self.assertIn("tabular-nums", fvn_light)
        self.assertNotIn("Showing ", lg.locator("#footer-stats").text_content() or "")
        lg.click("#view-toggle")
        lg.wait_for_selector("#card-grid-view:not([hidden])")
        self._wait_raf(lg, 3)
        self.assertNotIn("Showing ", lg.locator("#footer-stats").text_content() or "")

        # 2. Scrollable folder (800x400 Light): List Mode zero 1-frame flash on Refresh & clamped overscroll.
        sm = self._open_page(viewport=(800, 400), color_scheme="light")
        sm.goto(f"{srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(sm)
        self._wait_raf(sm, 3)
        initial_footer = sm.locator("#footer-stats").text_content() or ""
        self.assertRegex(initial_footer, r"^Showing 1\u2013\d+ of 35 items(?:\s|\(|$)")

        # Attach MutationObserver to catch any transient non-"Showing " flash during refresh or scroll.
        sm.evaluate(
            """() => {
                const el = document.getElementById('footer-stats');
                window.__footerLog = [el.textContent || ''];
                window.__footerObs = new MutationObserver(() => {
                    window.__footerLog.push(el.textContent || '');
                });
                window.__footerObs.observe(el, { childList: true, characterData: true, subtree: true });
            }"""
        )
        with sm.expect_response(lambda r: "/_tfb/api/list" in r.url and r.status == 200):
            sm.click("#refresh-btn")
        self._wait_raf(sm, 3)
        refresh_log = sm.evaluate("() => window.__footerLog.slice()")
        non_empty_refresh = [s for s in refresh_log if s]
        self.assertGreater(len(non_empty_refresh), 0)
        for entry_txt in non_empty_refresh:
            self.assertTrue(entry_txt.startswith("Showing "), f"1-frame footer flash detected on refresh: {refresh_log!r}")

        def _assert_range_valid(text: str, ctx: str) -> tuple[int, int]:
            m = re.match(r"^Showing (\d+)\u2013(\d+) of 35 items(?:\s|\(|$)", text)
            self.assertIsNotNone(m, f"{ctx}: unexpected footer {text!r}")
            assert m is not None
            lo, hi = int(m.group(1)), int(m.group(2))
            self.assertGreaterEqual(lo, 1, f"{ctx}: {text!r}")
            self.assertLessEqual(lo, hi, f"{ctx}: {text!r}")
            self.assertLessEqual(hi, 35, f"{ctx}: {text!r}")
            return lo, hi

        # Scroll top -> mid -> bottom -> top
        sm.evaluate("() => { window.__footerLog = []; }")
        for target_expr in ("0", "350", "wrap.scrollHeight", "0"):
            sm.evaluate(f"() => {{ const wrap = document.getElementById('table-wrap'); wrap.scrollTop = {target_expr}; }}")
            self._wait_raf(sm, 3)
            _assert_range_valid(sm.locator("#footer-stats").text_content() or "", f"list scroll {target_expr}")
        scroll_log = sm.evaluate("() => window.__footerLog.slice()")
        for entry_txt in scroll_log:
            if entry_txt:
                _assert_range_valid(entry_txt, "list scroll observer")

        # Simulate elastic negative (-60) and past-max (+60) scrollTop overscroll in List Mode.
        for label, expr in (("list-neg-overscroll", "-60"), ("list-pos-overscroll", "Math.max(0, wrap.scrollHeight - wrap.clientHeight) + 60")):
            txt = sm.evaluate(
                f"""() => {{
                    const wrap = document.getElementById('table-wrap');
                    const val = {expr};
                    wrap.scrollTop = val < 0 ? 0 : Math.max(0, wrap.scrollHeight - wrap.clientHeight);
                    Object.defineProperty(wrap, 'scrollTop', {{ configurable: true, get: () => val, set: () => {{}} }});
                    try {{
                        wrap.dispatchEvent(new Event('scroll'));
                    }} finally {{
                        delete wrap.scrollTop;
                    }}
                    return null;
                }}"""
            )
            self._wait_raf(sm, 3)
            txt = sm.locator("#footer-stats").text_content() or ""
            _assert_range_valid(txt, label)

        # 3. Card Mode: scrollable range stays visible across top/mid/bottom and elastic overscroll, hides when filtered.
        sm.click("#view-toggle")
        sm.wait_for_selector("#card-grid-view:not([hidden])")
        self._wait_raf(sm, 4)
        _assert_range_valid(sm.locator("#footer-stats").text_content() or "", "card initial")

        sm.evaluate("() => { window.__footerLog = []; }")
        for target_expr in ("0", "250", "wrap.scrollHeight", "0"):
            sm.evaluate(f"() => {{ const wrap = document.getElementById('table-wrap'); wrap.scrollTop = {target_expr}; }}")
            self._wait_raf(sm, 3)
            _assert_range_valid(sm.locator("#footer-stats").text_content() or "", f"card scroll {target_expr}")
        for entry_txt in sm.evaluate("() => window.__footerLog.slice()"):
            if entry_txt:
                _assert_range_valid(entry_txt, "card scroll observer")

        for label, expr in (("card-neg-overscroll", "-60"), ("card-pos-overscroll", "Math.max(0, wrap.scrollHeight - wrap.clientHeight) + 60")):
            sm.evaluate(
                f"""() => {{
                    const wrap = document.getElementById('table-wrap');
                    const val = {expr};
                    wrap.scrollTop = val < 0 ? 0 : Math.max(0, wrap.scrollHeight - wrap.clientHeight);
                    Object.defineProperty(wrap, 'scrollTop', {{ configurable: true, get: () => val, set: () => {{}} }});
                    try {{
                        wrap.dispatchEvent(new Event('scroll'));
                    }} finally {{
                        delete wrap.scrollTop;
                    }}
                }}"""
            )
            self._wait_raf(sm, 3)
            _assert_range_valid(sm.locator("#footer-stats").text_content() or "", label)

        # Filter down to 1 item: at 800x400 a single card (39px header + 244px card > 182px wrap) still scrolls,
        # so "Showing " remains visible; at 1280x800 it fits cleanly and "Showing " hides.
        sm.evaluate("() => { window.__footerObs.disconnect(); }")
        sm.fill("#filter-input", "item_01")
        self._wait_raf(sm, 3)
        self.assertRegex(sm.locator("#footer-stats").text_content() or "", r"^Showing 1\u20131 of 1 item(?:\s|\(|$)")
        sm.set_viewport_size({"width": 1280, "height": 800})
        self._wait_raf(sm, 3)
        self.assertNotIn("Showing ", sm.locator("#footer-stats").text_content() or "")

        # 3b. Near-fit overflow (0 < sh - ch < itemHeight) in List & Card modes: "Showing " never disappears mid-scroll.
        def _assert_nearfit_valid(text: str, ctx: str) -> None:
            m = re.match(r"^Showing (\d+)\u2013(\d+) of 15 items(?:\s|\(|$)", text)
            self.assertIsNotNone(m, f"{ctx}: unexpected footer {text!r}")
            assert m is not None
            lo, hi = int(m.group(1)), int(m.group(2))
            self.assertGreaterEqual(lo, 1, f"{ctx}: {text!r}")
            self.assertLessEqual(lo, hi, f"{ctx}: {text!r}")
            self.assertLessEqual(hi, 15, f"{ctx}: {text!r}")

        nf = self._open_page(viewport=(1000, 900), color_scheme="light")
        nf.goto(f"{srv.base_url}/nearfit", wait_until="networkidle")
        self._wait_ready(nf)
        self._wait_raf(nf, 3)

        list_m = nf.evaluate(
            """() => {
                const w = document.getElementById('table-wrap');
                const t = document.getElementById('file-table');
                const rowH = document.querySelector('tbody tr').offsetHeight;
                return { winH: window.innerHeight, ch: w.clientHeight, tableH: Math.ceil(t.getBoundingClientRect().height), rowH };
            }"""
        )
        list_win_h = int((list_m["winH"] - list_m["ch"]) + list_m["tableH"] - int(list_m["rowH"] * 0.65))
        nf.set_viewport_size({"width": 1000, "height": list_win_h})
        self._wait_raf(nf, 3)
        list_info = nf.evaluate(
            "() => { const w = document.getElementById('table-wrap'); return { maxS: w.scrollHeight - w.clientHeight }; }"
        )
        self.assertGreater(list_info["maxS"], 2)
        self.assertLess(list_info["maxS"], list_m["rowH"])
        for s in list(range(0, list_info["maxS"] + 1, 2)) + [list_info["maxS"]]:
            nf.evaluate("(y) => { const w = document.getElementById('table-wrap'); w.scrollTop = y; w.dispatchEvent(new Event('scroll')); }", s)
            self._wait_raf(nf, 2)
            _assert_nearfit_valid(nf.locator("#footer-stats").text_content() or "", f"list near-fit scroll={s}")

        nf.click("#view-card-btn")
        nf.wait_for_selector("#card-grid-view:not([hidden])")
        nf.set_viewport_size({"width": 1000, "height": 900})
        self._wait_raf(nf, 3)
        card_m = nf.evaluate(
            """() => {
                const w = document.getElementById('table-wrap');
                const cardH = document.querySelector('.file-card').offsetHeight;
                return { winH: window.innerHeight, ch: w.clientHeight, sh: w.scrollHeight, cardH };
            }"""
        )
        card_win_h = int((card_m["winH"] - card_m["ch"]) + card_m["sh"] - int(card_m["cardH"] * 0.5))
        nf.set_viewport_size({"width": 1000, "height": card_win_h})
        self._wait_raf(nf, 3)
        card_info = nf.evaluate(
            "() => { const w = document.getElementById('table-wrap'); return { maxS: w.scrollHeight - w.clientHeight }; }"
        )
        self.assertGreater(card_info["maxS"], 2)
        self.assertLess(card_info["maxS"], card_m["cardH"])
        card_step = max(1, card_info["maxS"] // 10)
        for s in list(range(0, card_info["maxS"] + 1, card_step)) + [card_info["maxS"]]:
            nf.evaluate("(y) => { const w = document.getElementById('table-wrap'); w.scrollTop = y; w.dispatchEvent(new Event('scroll')); }", s)
            self._wait_raf(nf, 2)
            _assert_nearfit_valid(nf.locator("#footer-stats").text_content() or "", f"card near-fit scroll={s}")

        # 4. 360x640 Dark + prefers-reduced-motion: reduce and --read-only parity.
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(mob)
        self._wait_raf(mob, 3)
        self.assertIn("tabular-nums", mob.evaluate("() => getComputedStyle(document.getElementById('footer-stats')).fontVariantNumeric"))
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)

        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(800, 400), color_scheme="dark")
        ro_page.goto(f"{ro_srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(ro_page)
        self._wait_raf(ro_page, 3)
        self.assertIn("tabular-nums", ro_page.evaluate("() => getComputedStyle(document.getElementById('footer-stats')).fontVariantNumeric"))
        _assert_range_valid(ro_page.locator("#footer-stats").text_content() or "", "read-only initial")

