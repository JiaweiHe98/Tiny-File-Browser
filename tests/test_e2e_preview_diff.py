"""Playwright E2E tests for preview modal, toast/SHA/EXIF, FS sync, zoom/Gallery/Hex, Diff, Edit, and harness."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from urllib.parse import quote

from .e2e_harness import E2EBaseCase, _is_allowed_browser_request_url


class E2EPreviewDiffTests(E2EBaseCase):
    def test_preview_modal_long_filename_keeps_actions_aligned(self) -> None:
        long_txt = ("very_long_report_filename_with_descenders_gpqyj_" * 3)[:136] + ".txt"
        long_png = ("extremely_long_screenshot_image_filename_gpqyj__" * 3)[:136] + ".png"
        # Minimal valid 1x1 PNG
        tiny_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
            b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        tmp = self._make_temp_dir()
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
        tmp = self._make_temp_dir()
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

        tmp = self._make_temp_dir()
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

    def test_v224_e2e_witness01_witness02_bom_crlf_symlink_and_readonly(self) -> None:
        root = self._make_temp_dir()
        content_768k = "0123456789abcdef" * 49152  # 786,432 B
        (root / "log_768k.txt").write_bytes(content_768k.encode("utf-8"))
        (root / "huge_over_2m.txt").write_bytes(b"x" * (2 * 1024 * 1024 + 32))
        (root / "a%20b.txt").write_text("pct-original", encoding="utf-8")
        (root / "a b.txt").write_text("spc-original", encoding="utf-8")
        pct_dir = root / "dir%20one"
        spc_dir = root / "dir one"
        pct_dir.mkdir()
        spc_dir.mkdir()
        (pct_dir / "inside.txt").write_text("in-pct", encoding="utf-8")
        (spc_dir / "other.txt").write_text("in-spc", encoding="utf-8")
        (root / "bom_crlf.txt").write_bytes(b"\xef\xbb\xbfline1\r\nline2\r\n")
        (root / "mixed.txt").write_bytes(b"a\r\nb\nc\n")
        (root / "bad_utf8.txt").write_bytes((b"a" * 9000) + b"\xff\xfe")
        (root / "sym_note.txt").symlink_to(root / "bom_crlf.txt")
        (root / "preflight.txt").write_text("small", encoding="utf-8")

        rw_srv = self._start_bundle_server(root)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])

        page = self._open_page(viewport=(1280, 800))
        page.goto(f"{rw_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # Witness 01: 768 KiB truncated preview -> full load via ?mode=edit -> exact 786,433 B saved
        page.locator('.name-link:has-text("log_768k.txt")').dblclick()
        page.wait_for_selector("#preview-notice:not([hidden])")
        self.assertIn("Click Edit to load the full file.", page.locator("#preview-notice").text_content() or "")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        self.assertEqual(
            page.evaluate("() => document.getElementById('preview-editor-textarea').value.length"),
            786432,
        )
        page.evaluate("() => { const ta = document.getElementById('preview-editor-textarea'); ta.value += '!'; ta.dispatchEvent(new Event('input')); }")
        page.click("#preview-save-btn")
        page.wait_for_selector("pre.preview-code")
        self.assertEqual((root / "log_768k.txt").stat().st_size, 786433)
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # > 2 MiB file shows read-only notice with Edit hidden
        page.locator('.name-link:has-text("huge_over_2m.txt")').dblclick()
        page.wait_for_selector("#preview-notice:not([hidden])")
        self.assertIn("Exceeds edit limit (read-only).", page.locator("#preview-notice").text_content() or "")
        self.assertTrue(page.locator("#preview-edit-btn").is_hidden())
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Witness 02: literal %20 directory navigation, reload, edit, rename, delete without touching space sibling
        page.locator('.name-link[title="dir%20one"]').dblclick()
        page.wait_for_selector('.name-link[title="inside.txt"]')
        self.assertEqual(page.evaluate("() => window.location.pathname"), "/dir%2520one")
        page.reload(wait_until="networkidle")
        self._wait_ready(page)
        page.wait_for_selector('.name-link[title="inside.txt"]')
        page.click("#back-btn")
        page.wait_for_selector('.name-link[title="a%20b.txt"]')

        page.locator('.name-link[title="a%20b.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "pct-edited")
        page.click("#preview-save-btn")
        page.wait_for_selector("pre.preview-code")
        self.assertEqual((root / "a%20b.txt").read_text(encoding="utf-8"), "pct-edited")
        self.assertEqual((root / "a b.txt").read_text(encoding="utf-8"), "spc-original")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        page.click('button[aria-label="Actions for a%20b.txt"]')
        page.locator('#row-menu .menu-item:has-text("Rename")').click()
        page.fill("#prompt-input", "a%20b_renamed.txt")
        page.click("#prompt-submit-btn")
        page.wait_for_selector('.name-link[title="a%20b_renamed.txt"]')
        page.click('button[aria-label="Actions for a%20b_renamed.txt"]')
        page.locator('#row-menu .menu-item:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.querySelector('.name-link[title=\"a%20b_renamed.txt\"]')")
        self.assertFalse((root / "a%20b_renamed.txt").exists())
        self.assertEqual((root / "a b.txt").read_text(encoding="utf-8"), "spc-original")
        self.assertEqual((spc_dir / "other.txt").read_text(encoding="utf-8"), "in-spc")

        # Findings 07, 08, 40: BOM+CRLF round-trip without false dirty, mixed/bad_utf8/symlink read-only
        page.locator('.name-link[title="bom_crlf.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        self.assertTrue(page.locator("#preview-dirty-badge").is_hidden())
        page.evaluate("() => { const ta = document.getElementById('preview-editor-textarea'); ta.value += 'line3\\n'; ta.dispatchEvent(new Event('input')); }")
        page.click("#preview-save-btn")
        page.wait_for_selector("pre.preview-code")
        self.assertEqual((root / "bom_crlf.txt").read_bytes(), b"\xef\xbb\xbfline1\r\nline2\r\nline3\r\n")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        for fname, expected_fragment in (
            ("mixed.txt", "Mixed line endings"),
            ("bad_utf8.txt", "Invalid UTF-8 bytes"),
            ("sym_note.txt", "Read-only symlink"),
        ):
            page.locator(f'.name-link[title^="{fname}"]').dblclick()
            page.wait_for_selector("#preview-notice:not([hidden])")
            self.assertIn(expected_fragment, page.locator("#preview-notice").text_content() or "", fname)
            self.assertTrue(page.locator("#preview-edit-btn").is_hidden(), fname)
            page.click("#preview-close-btn")
            page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Finding 09: client-side > 2 MiB UTF-8 preflight toast preserves draft and sends zero save POST
        save_posts: list[str] = []
        page.on("request", lambda r: save_posts.append(r.url) if r.method == "POST" and "/_tfb/api/save" in r.url else None)
        page.locator('.name-link[title="preflight.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        page.evaluate("() => { const ta = document.getElementById('preview-editor-textarea'); ta.value = 'x'.repeat(2 * 1024 * 1024 + 5); ta.dispatchEvent(new Event('input')); }")
        page.click("#preview-save-btn")
        page.wait_for_selector("#toast-container.in-modal .toast")
        self.assertIn("exceeds inline edit limit", (page.locator("#toast-container.in-modal .toast").last.text_content() or "").lower())
        self.assertEqual(save_posts, [])
        self.assertEqual(
            page.evaluate("() => document.getElementById('preview-editor-textarea').value.length"),
            2 * 1024 * 1024 + 5,
        )
        page.click("#preview-cancel-edit-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector("pre.preview-code")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # --read-only + 360x640 mobile Dark + prefers-reduced-motion: reduce
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('.name-link[title="log_768k.txt"]').dblclick()
        mob.wait_for_selector("#preview-dialog[open]")
        self.assertTrue(mob.locator("#preview-edit-btn").is_hidden())
        ov = mob.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        self.assertLessEqual(ov, 0)
        dlg_ov = mob.evaluate("() => { const d = document.getElementById('preview-dialog'); return d.scrollWidth - d.clientWidth; }")
        self.assertLessEqual(dlg_ov, 1)

    def test_v224_e2e_conflict_modal_hardlink_delete_guard_and_save_queue(self) -> None:
        root = self._make_temp_dir()
        conflict_f = root / "conflict.txt"
        conflict_f.write_text("orig", encoding="utf-8")
        hl_a = root / "hl_a.txt"
        hl_b = root / "hl_b.txt"
        hl_a.write_text("shared", encoding="utf-8")
        os.link(hl_a, hl_b)
        victim = root / "victim"
        victim.write_text("file-before", encoding="utf-8")
        q_file = root / "q.txt"
        q_file.write_text("v0", encoding="utf-8")
        ht_file = root / "ht.txt"
        ht_file.write_text("HEAD_START\n" + ("m" * 600000) + "\nTAIL_END\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(409,))
        self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # Finding 04: Conflict recovery modal (Keep editing, Save as copy, Reload latest)
        page.locator('.name-link[title="conflict.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "my draft")
        conflict_f.write_text("external change", encoding="utf-8")
        page.click("#preview-save-btn")
        page.wait_for_selector('#confirm-dialog[open]')
        self.assertEqual(page.locator("#confirm-title").text_content(), "File changed on disk")
        page.click("#confirm-cancel-btn")
        self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "my draft")

        page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => document.querySelectorAll('#toast-container .toast').length > 0")
        page.wait_for_selector('.name-link[title="conflict (conflict copy).txt"]')
        self.assertEqual((root / "conflict (conflict copy).txt").read_text(encoding="utf-8"), "my draft")

        page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_function("() => document.querySelector('#preview-body pre.preview-code')?.textContent === 'external change'")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 360x640 Dark conflict modal zero horizontal overflow
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", expected_http_error_statuses=(409,))
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('.name-link[title="conflict.txt"]').dblclick()
        mob.wait_for_selector("#preview-edit-btn:not([hidden])")
        mob.click("#preview-edit-btn")
        mob.fill("#preview-editor-textarea", "mobile draft")
        conflict_f.write_text("external mobile change", encoding="utf-8")
        mob.click("#preview-save-btn")
        mob.wait_for_selector("#confirm-dialog[open]")
        self.assertLessEqual(
            mob.evaluate("() => { const d = document.getElementById('confirm-dialog'); return d.scrollWidth - d.clientWidth; }"),
            1,
        )
        mob.click("#confirm-cancel-btn")
        mob.click("#preview-close-btn")
        mob.wait_for_selector("#confirm-dialog[open]")
        mob.click("#confirm-alt-btn")
        mob.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Finding 03: Hard-linked file split confirmation
        page.locator('.name-link[title="hl_a.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "broken")
        page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertEqual(page.locator("#confirm-title").text_content(), "Hard-linked file")
        page.click("#confirm-cancel-btn")
        self.assertEqual(hl_a.stat().st_nlink, 2)
        self.assertEqual(hl_a.read_text(encoding="utf-8"), "shared")

        page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => document.querySelector('#preview-body pre.preview-code')?.textContent === 'broken'")
        self.assertEqual(hl_a.read_text(encoding="utf-8"), "broken")
        self.assertEqual(hl_b.read_text(encoding="utf-8"), "shared")
        self.assertEqual(hl_a.stat().st_nlink, 1)
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Witness 38: File replaced by directory after Delete dialog opened -> 409 preserves directory & child
        page.click('button[aria-label="Actions for victim"]')
        page.locator('#row-menu .menu-item:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        victim.unlink()
        victim.mkdir()
        (victim / "precious.txt").write_text("keep", encoding="utf-8")
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
        page.wait_for_selector("#toast-container .toast:has-text('changed on disk')")
        self.assertEqual((victim / "precious.txt").read_text(encoding="utf-8"), "keep")

        # Findings 05 & 06: held-route save snapshot dirty tracking and serialized queue
        held_saves: list[object] = []
        save_payloads: list[dict[str, object]] = []

        def _hold_save(route) -> None:
            if route.request.method == "POST":
                save_payloads.append(json.loads(route.request.post_data or "{}"))
                held_saves.append(route)
            else:
                route.continue_()

        page.route("**/_tfb/api/save", _hold_save)
        page.locator('.name-link[title="q.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "v1")
        page.click("#preview-save-btn")
        page.wait_for_function("() => document.getElementById('preview-save-btn').disabled")
        self.assertEqual(len(held_saves), 1)
        # Finding 05: typing while save #1 is in flight keeps dirty badge visible after save #1 resolves
        page.fill("#preview-editor-textarea", "v1+more")
        held_saves.pop(0).continue_()
        page.wait_for_function("() => !document.getElementById('preview-save-btn').disabled")
        self.assertTrue(page.locator("#preview-dirty-badge").is_visible())
        self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "v1+more")

        # Finding 06: queued save #2 fires strictly after save #1 finishes and carries save #1's new rev
        save_payloads.clear()
        page.fill("#preview-editor-textarea", "s1")
        page.keyboard.press("Control+s")
        page.wait_for_function("() => document.getElementById('preview-save-btn').disabled")
        self.assertEqual(len(held_saves), 1)
        page.fill("#preview-editor-textarea", "s2")
        page.keyboard.press("Control+s")
        self._wait_raf(page, 2)
        self.assertEqual(len(held_saves), 1)
        held_saves.pop(0).continue_()
        page.wait_for_function("() => document.getElementById('preview-save-btn').disabled")
        # Wait until queued #2 request hits our route handler
        deadline_count = 0
        while len(held_saves) < 1 and deadline_count < 40:
            page.wait_for_timeout(50)
            deadline_count += 1
        self.assertEqual(len(held_saves), 1)
        self.assertEqual(len(save_payloads), 2)
        self.assertEqual(save_payloads[0]["content"], "s1")
        self.assertEqual(save_payloads[1]["content"], "s2")
        self.assertNotEqual(save_payloads[0]["expected_rev"], save_payloads[1]["expected_rev"])
        held_saves.pop(0).continue_()
        page.wait_for_function("() => document.querySelector('#preview-body pre.preview-code')?.textContent === 's2'")
        self.assertEqual(q_file.read_text(encoding="utf-8"), "s2")
        page.unroute("**/_tfb/api/save", _hold_save)
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Finding 10: stale Head response released after Tail renders must not overwrite Tail
        page.locator('.name-link[title="ht.txt"]').dblclick()
        page.wait_for_selector("#preview-tail-btn:not([hidden])")
        held_head: list[object] = []

        def _hold_head(route) -> None:
            if "tail=0" in route.request.url:
                held_head.append(route)
            else:
                route.continue_()

        page.route("**/_tfb/api/text*", _hold_head)
        page.click("#preview-head-btn")
        ticks = 0
        while len(held_head) < 1 and ticks < 40:
            page.wait_for_timeout(25)
            ticks += 1
        self.assertEqual(len(held_head), 1)
        page.click("#preview-tail-btn")
        page.wait_for_function("() => (document.querySelector('#preview-body pre.preview-code')?.textContent || '').includes('TAIL_END')")
        held_head.pop(0).continue_()
        page.wait_for_load_state("networkidle")
        self._wait_raf(page, 3)
        self.assertIn("TAIL_END", page.locator("#preview-body pre.preview-code").text_content() or "")
        page.unroute("**/_tfb/api/text*", _hold_head)

    def test_v224_defect_editor_discard_during_inflight_save_isolates_session(self) -> None:
        # DEF-v2.2.4-01: discarding during an in-flight save must bump previewSessionId and reset
        # previewSaveInFlight so late save completion cannot overwrite Hex view or disable Save in a new edit.
        root = self._make_temp_dir()
        target = root / "discard_race.txt"
        target.write_text("v0", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        held_saves: list[object] = []

        def _hold_save(route) -> None:
            held_saves.append(route)

        page.route("**/_tfb/api/save", _hold_save)

        # Case 1: Discard -> switch to Hex while save is in flight -> late save must not wipe .hex-row
        page.locator('.name-link[title="discard_race.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "v1")
        page.click("#preview-save-btn")
        page.wait_for_function("() => document.getElementById('preview-save-btn').disabled")
        self.assertEqual(len(held_saves), 1)

        page.click("#preview-hex-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector(".hex-row")

        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.request.method == "POST"):
            held_saves.pop(0).continue_()
        self._wait_raf(page, 4)
        self.assertGreater(page.locator(".hex-row").count(), 0, "stale discarded save overwrote active Hex viewer")
        self.assertEqual(page.locator("pre.preview-code").count(), 0, "stale discarded save rendered preview-code over Hex")

        # Case 2: Cancel -> Discard during in-flight save -> re-entering Edit must leave Save enabled
        page.click("#preview-hex-btn")
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "v2")
        page.click("#preview-save-btn")
        page.wait_for_function("() => document.getElementById('preview-save-btn').disabled")
        self.assertEqual(len(held_saves), 1)

        page.click("#preview-cancel-edit-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector("pre.preview-code")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        self.assertFalse(
            page.locator("#preview-save-btn").is_disabled(),
            "Save button remained disabled in new edit session after discarding in-flight save",
        )
        page.fill("#preview-editor-textarea", "v3-fresh")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.request.method == "POST"):
            held_saves.pop(0).continue_()
        self._wait_raf(page, 4)
        self.assertTrue(page.locator("#preview-editor-textarea").is_visible())
        self.assertEqual(
            page.locator("#preview-editor-textarea").input_value(),
            "v3-fresh",
            "stale discarded save clobbered draft in new edit session",
        )
        self.assertFalse(
            page.locator("#preview-save-btn").is_disabled(),
            "Save button became disabled after stale discarded save completed",
        )
        self.assertTrue(
            page.locator("#preview-dirty-badge").is_visible(),
            "dirty badge cleared after stale discarded save completed",
        )
        self.assertEqual(target.read_text(encoding="utf-8"), "v2")
        page.unroute("**/_tfb/api/save", _hold_save)

