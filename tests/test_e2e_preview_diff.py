"""Playwright E2E tests for preview modal, toast/SHA/EXIF, FS sync, zoom/Gallery/Hex, Diff, Edit, and harness."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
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

        # Lazy SHA-256 bar -> 0 reqs on open, Copy computes & emits Top-Layer toast via elementFromPoint, .is-copied, cache hit
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        self.assertEqual(page.locator("#preview-sha-btn").get_attribute("aria-pressed"), "true")
        self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute SHA-256")
        self.assertEqual(len(checksum_reqs), 0)
        page.click("#preview-sha-copy-btn")
        page.wait_for_selector("#toast-container.in-modal .toast")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=expected_sha)
        self.assertTrue(page.locator("#preview-sha-copy-btn").evaluate("el => el.classList.contains('is-copied')"))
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
        self.assertEqual(page.locator("#preview-sha-value").text_content(), expected_sha)
        self.assertEqual(len(checksum_reqs), 1, "re-clicking SHA-256 should hit cache")
        page.click("#preview-sha-copy-btn")
        page.wait_for_selector("#toast-container.in-modal .toast")
        self.assertEqual(len(checksum_reqs), 1, "re-copying cached SHA-256 should hit cache")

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

        # 2. Cross-folder Compare with... via #picker-dialog mode="file" (matching LF pair v2.txt vs other/v3.txt)
        page.click('button[aria-label="Actions for v2.txt"]')
        page.locator('#row-menu .menu-item:has-text("Compare with...")').click()
        page.wait_for_selector("#picker-dialog[open]")
        page.locator('.picker-row:has-text("other")').click()
        page.wait_for_selector('.picker-row:has-text("v3.txt")')
        page.locator('.picker-row:has-text("v3.txt")').click()
        page.click("#picker-submit-btn")
        page.wait_for_selector("#diff-dialog[open]")
        page.wait_for_function("() => document.getElementById('diff-title').textContent.includes('v3.txt')")
        if page.locator("#diff-ws-btn.active").count() > 0:
            page.click("#diff-ws-btn")
            page.wait_for_selector("#diff-ws-btn:not(.active)")
        page.click("#diff-copy-patch-btn")
        page.wait_for_selector("#diff-copy-patch-btn.is-copied")
        with page.expect_download() as patch_dl:
            page.click("#diff-dl-patch-btn")
        self.assertTrue(patch_dl.value.suggested_filename.endswith(".patch"))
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
            ("mixed.txt", "Mixed line endings \u2014 read-only preview."),
            ("bad_utf8.txt", "Non-UTF-8 file \u2014 read-only preview."),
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

        # Witness 38: File replaced by directory after Delete dialog opened -> 409 opens Force Delete dialog,
        # and even Force Delete still rejects 409 (replaced on disk) preserving directory & child.
        page.click('button[aria-label="Actions for victim"]')
        page.locator('#row-menu .menu-item:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        victim.unlink()
        victim.mkdir()
        (victim / "precious.txt").write_text("keep", encoding="utf-8")
        page.click("#confirm-submit-btn")
        page.wait_for_function(
            "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
        )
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

    def _apply_patch_binary(self, a_bytes: bytes, patch_bytes: bytes, name: str) -> tuple[int, bytes, str]:
        tmp = self._make_temp_dir()
        target = tmp / name
        target.write_bytes(a_bytes)
        patch_file = tmp / "change.patch"
        patch_file.write_bytes(patch_bytes)
        proc = subprocess.run(
            ["patch", "--binary", "-u", "-f", str(target), str(patch_file)],
            capture_output=True,
            check=False,
        )
        out_bytes = target.read_bytes()
        diag = (proc.stdout + proc.stderr).decode("utf-8", "replace")
        return proc.returncode, out_bytes, diag

    def _open_diff_pair(self, page, name_a: str, name_b: str) -> None:
        if page.locator("#diff-dialog[open]").count() > 0:
            page.click("#diff-close-btn")
            page.wait_for_function("() => !document.getElementById('diff-dialog').open")
        if page.locator("#bulk-bar:not([hidden])").count() > 0:
            page.click("#bulk-clear-btn")
            page.wait_for_selector("#bulk-bar[hidden]", state="attached")
        page.locator(f'input[aria-label="Select {name_a}"]').click()
        page.locator(f'input[aria-label="Select {name_b}"]').click()
        page.wait_for_selector("#bulk-diff-btn:not([hidden])")
        with page.expect_response(lambda r: "/_tfb/api/diff" in r.url and r.status == 200):
            page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open]")
        page.wait_for_selector("#diff-summary-bar:not([hidden])")

    def _download_patch_bytes(self, page) -> bytes:
        with page.expect_download() as dl_info:
            page.click("#diff-dl-patch-btn")
        p_path = dl_info.value.path()
        self.assertIsNotNone(p_path)
        return Path(p_path).read_bytes()

    def test_v224_wave3_e2e_diff_verdicts_emoji_marks_patch_roundtrip_and_rev_409(self) -> None:
        root = self._make_temp_dir()
        (root / "eq_a.txt").write_bytes(b"same\ntext\n")
        (root / "eq_b.txt").write_bytes(b"same\ntext\n")
        (root / "ws_a.txt").write_bytes(b"foo  bar\n")
        (root / "ws_b.txt").write_bytes(b"foo bar\n")
        (root / "bom_a.txt").write_bytes(b"\xef\xbb\xbfhello\n")
        (root / "bom_b.txt").write_bytes(b"hello\n")
        (root / "lossy_a.txt").write_bytes(b"line\n" * 2000 + b"\xff\xfe\n")
        (root / "lossy_b.txt").write_bytes(b"line\n" * 2000 + b"\xff\xfd\n")
        (root / "emo_a.txt").write_text("\U0001f680\U0001f9ea prefix old_token suffix\n", encoding="utf-8")
        (root / "emo_b.txt").write_text("\U0001f680\U0001f9ea prefix new_token suffix\n", encoding="utf-8")

        # Patch round-trip fixtures
        sp_lines_a = [f"s{i:02d}" for i in range(25)]
        sp_lines_b = list(sp_lines_a)
        sp_lines_b[1] = "s01 MOD"
        sp_lines_b[22] = "s22 MOD"
        sp_a = ("\n".join(sp_lines_a) + "\n").encode("utf-8")
        sp_b = ("\n".join(sp_lines_b) + "\n").encode("utf-8")
        (root / "my file a.txt").write_bytes(sp_a)
        (root / "my file b.txt").write_bytes(sp_b)

        tnl_yes = b"alpha\nbeta\n"
        tnl_no = b"alpha\nbeta"
        (root / "tnl_yes.txt").write_bytes(tnl_yes)
        (root / "tnl_no.txt").write_bytes(tnl_no)

        eq_eof_a = b"a\nb\nc\n"
        eq_eof_b = b"aX\nb\nc"
        (root / "eqeof_a.txt").write_bytes(eq_eof_a)
        (root / "eqeof_b.txt").write_bytes(eq_eof_b)

        both_nonl_a = b"a\nb"
        both_nonl_b = b"aX\nb"
        (root / "bnl_a.txt").write_bytes(both_nonl_a)
        (root / "bnl_b.txt").write_bytes(both_nonl_b)

        crlf_a = b"one\r\ntwo\r\n"
        crlf_b = b"oneX\r\ntwo\r\n"
        (root / "crlf_a.txt").write_bytes(crlf_a)
        (root / "crlf_b.txt").write_bytes(crlf_b)

        gap_lines = [f"g{i:02d}" for i in range(40)]
        gap_b = list(gap_lines)
        gap_b[0] = "g00 A"
        gap_b[39] = "g39 Z"
        (root / "gap_a.txt").write_bytes(("\n".join(gap_lines) + "\n").encode("utf-8"))
        (root / "gap_b.txt").write_bytes(("\n".join(gap_b) + "\n").encode("utf-8"))

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(409,))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # Identical LF
        self._open_diff_pair(page, "eq_a.txt", "eq_b.txt")
        self.assertIn("Identical", page.locator("#diff-summary-bar").text_content() or "")
        self.assertIn("Files are identical.", page.locator("#diff-body").text_content() or "")

        # Whitespace-only diff with ignore_ws ON
        self._open_diff_pair(page, "ws_a.txt", "ws_b.txt")
        with page.expect_response(lambda r: "/_tfb/api/diff" in r.url and "ignore_ws=1" in r.url):
            page.click("#diff-ws-btn")
        page.wait_for_function("() => (document.getElementById('diff-summary-bar')?.textContent || '').includes('Equivalent')")
        ws_sum = page.locator("#diff-summary-bar").text_content() or ""
        self.assertIn("Equivalent (whitespace ignored)", ws_sum)
        self.assertNotIn("\u2713 Identical", ws_sum)
        self.assertIn("No differences when ignoring whitespace (bytes differ).", page.locator("#diff-body").text_content() or "")
        with page.expect_response(lambda r: "/_tfb/api/diff" in r.url and "ignore_ws=0" in r.url):
            page.click("#diff-ws-btn")

        # BOM-only diff -> warning + patch buttons disabled
        self._open_diff_pair(page, "bom_a.txt", "bom_b.txt")
        bom_sum = page.locator("#diff-summary-bar").text_content() or ""
        self.assertIn("Text identical (bytes differ)", bom_sum)
        self.assertIn("BOM differs", bom_sum)
        self.assertTrue(page.locator("#diff-copy-patch-btn").is_disabled())
        self.assertTrue(page.locator("#diff-dl-patch-btn").is_disabled())

        # Invalid UTF-8 (lossy decode) -> warning + patch buttons disabled
        self._open_diff_pair(page, "lossy_a.txt", "lossy_b.txt")
        self.assertIn("Invalid UTF-8 (lossy)", page.locator("#diff-summary-bar").text_content() or "")
        self.assertTrue(page.locator("#diff-copy-patch-btn").is_disabled())
        self.assertTrue(page.locator("#diff-dl-patch-btn").is_disabled())

        # Emoji code-point highlight marks (Finding 33)
        self._open_diff_pair(page, "emo_a.txt", "emo_b.txt")
        del_mark = page.locator(".diff-mark-del").first.text_content() or ""
        add_mark = page.locator(".diff-mark-add").first.text_content() or ""
        self.assertIn(del_mark, ("old", "old_token"))
        self.assertIn(add_mark, ("new", "new_token"))
        self.assertIn("\U0001f680\U0001f9ea", page.locator(".diff-code-a").first.text_content() or "")
        self.assertIn("\U0001f680\U0001f9ea", page.locator(".diff-code-b").first.text_content() or "")
        has_lone_surrogate = page.evaluate(
            """() => {
                const txt = document.getElementById('diff-body').textContent || '';
                for (let i = 0; i < txt.length; i += 1) {
                    const c = txt.charCodeAt(i);
                    if (c >= 0xD800 && c <= 0xDBFF) {
                        const n = txt.charCodeAt(i + 1);
                        if (!(n >= 0xDC00 && n <= 0xDFFF)) return true;
                        i += 1;
                    } else if (c >= 0xDC00 && c <= 0xDFFF) return true;
                }
                return false;
            }"""
        )
        self.assertFalse(has_lone_surrogate)

        # Real patch --binary round-trips (Finding 31)
        self._open_diff_pair(page, "my file a.txt", "my file b.txt")
        sp_patch = self._download_patch_bytes(page)
        self.assertIn(b"--- a/my file a.txt\t\n", sp_patch)
        self.assertIn(b"+++ b/my file b.txt\t\n", sp_patch)
        rc, out, diag = self._apply_patch_binary(sp_a, sp_patch, "my file a.txt")
        self.assertEqual(rc, 0, diag)
        self.assertEqual(out, sp_b)

        for name_a, data_a, name_b, data_b, expect_marker, expect_crlf in (
            ("tnl_yes.txt", tnl_yes, "tnl_no.txt", tnl_no, True, False),
            ("tnl_no.txt", tnl_no, "tnl_yes.txt", tnl_yes, True, False),
            ("eqeof_a.txt", eq_eof_a, "eqeof_b.txt", eq_eof_b, True, False),
            ("bnl_a.txt", both_nonl_a, "bnl_b.txt", both_nonl_b, True, False),
            ("crlf_a.txt", crlf_a, "crlf_b.txt", crlf_b, False, True),
        ):
            self._open_diff_pair(page, name_a, name_b)
            patch_bytes = self._download_patch_bytes(page)
            if expect_marker:
                self.assertIn(b"\\ No newline at end of file", patch_bytes, (name_a, name_b))
            if expect_crlf:
                self.assertIn(b"\r\n", patch_bytes, (name_a, name_b))
            rc, out, diag = self._apply_patch_binary(data_a, patch_bytes, name_a)
            self.assertEqual(rc, 0, f"{name_a}->{name_b}: {diag}")
            self.assertEqual(out, data_b, f"{name_a}->{name_b}")

        # Revision-bound gap expansion 409 (Risk R6)
        self._open_diff_pair(page, "gap_a.txt", "gap_b.txt")
        page.wait_for_selector(".diff-gap-btn")
        (root / "gap_a.txt").write_bytes(("MUTATED\n" + "\n".join(gap_lines[1:]) + "\n").encode("utf-8"))
        with page.expect_response(lambda r: "/_tfb/api/diff" in r.url and "slice_a=" in r.url and r.status == 409):
            page.locator(".diff-gap-btn").first.click()
        page.wait_for_selector("#diff-stale-banner:not([hidden])")
        self.assertTrue(page.locator("#diff-copy-patch-btn").is_disabled())
        self.assertTrue(page.locator("#diff-dl-patch-btn").is_disabled())
        self.assertTrue(page.locator("#diff-dialog #toast-container.in-modal .toast.error").is_visible())
        with page.expect_response(lambda r: "/_tfb/api/diff" in r.url and r.status == 200):
            page.click("#diff-stale-reload-btn")
        page.wait_for_selector("#diff-stale-banner[hidden]", state="attached")
        self.assertFalse(page.locator("#diff-copy-patch-btn").is_disabled())
        self.assertFalse(page.locator("#diff-dl-patch-btn").is_disabled())

        # 360px Dark reduced_motion + --read-only zero horizontal overflow
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        self._open_diff_pair(mob, "gap_a.txt", "gap_b.txt")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)

        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="dark")
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        self._open_diff_pair(ro_page, "gap_a.txt", "gap_b.txt")
        self.assertFalse(ro_page.locator("#diff-copy-patch-btn").is_disabled())

    def test_v224_wave3_e2e_hex_53bit_sparse_4gib_and_if_match_412_reload(self) -> None:
        root = self._make_temp_dir()
        huge = root / "huge_5g.bin"
        with huge.open("wb") as f:
            f.write(b"HEAD0123")
            f.seek(0x100000000)
            f.write(b"OVER4GIB_MARK!!")
            f.seek(5 * 1024**3 + 48)
            f.write(b"TAIL_5GIB_END!\x00\x01")
        mut = root / "mut.bin"
        mut.write_bytes(b"A" * 16384 + b"B" * 16384)

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(412,))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # Finding 46: 53-bit safe Hex offsets above 4 GiB + BigInt Go-to validation
        page.locator('.name-link[title="huge_5g.bin"]').dblclick()
        page.wait_for_selector("#preview-open-hex-btn")
        page.click("#preview-open-hex-btn")
        page.wait_for_selector(".hex-row")
        self.assertEqual(page.locator(".hex-off").first.text_content(), "00000000")
        self.assertIn("HEAD0123", page.locator(".hex-ascii").first.text_content() or "")

        page.fill(".hex-goto-input", "0x100000000")
        with page.expect_response(lambda r: "/_tfb/raw/" in r.url and r.status == 206):
            page.click('.hex-goto-form button[type="submit"]')
        page.wait_for_function("() => document.querySelector('.hex-off')?.textContent === '100000000'")
        self.assertTrue((page.locator(".hex-range-info").text_content() or "").startswith("0x100000000"))
        self.assertIn("OVER4GIB_MARK!!", page.locator(".hex-ascii").first.text_content() or "")

        with page.expect_response(lambda r: "/_tfb/raw/" in r.url and r.status == 206):
            page.click('#preview-dialog .hex-toolbar button:has-text("Last")')
        page.wait_for_function("() => (document.querySelector('.hex-off')?.textContent || '').startsWith('14000')")
        self.assertEqual(len(page.locator(".hex-off").first.text_content() or ""), 9)
        self.assertIn("TAIL_5GIB_END!", page.locator(".hex-view-wrap").text_content() or "")
        saved_off = page.locator(".hex-off").first.text_content()

        for bad_off in ("-1", "0xZZ", "9007199254740992", "0x20000000000000"):
            page.fill(".hex-goto-input", bad_off)
            page.click('.hex-goto-form button[type="submit"]')
            page.wait_for_selector("#preview-dialog #toast-container.in-modal .toast.error")
            self.assertIn("Invalid byte offset", page.locator("#preview-dialog #toast-container.in-modal").text_content() or "")
            self.assertEqual(page.locator(".hex-off").first.text_content(), saved_off)

        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Risk R6: If-Match / ETag pinning 412 stale state + Reload button
        page.locator('.name-link[title="mut.bin"]').dblclick()
        page.wait_for_selector("#preview-open-hex-btn")
        page.click("#preview-open-hex-btn")
        page.wait_for_selector(".hex-row")
        self.assertEqual(page.locator(".hx").first.text_content(), "41")

        mut.write_bytes(b"C" * 32768)
        with page.expect_response(lambda r: "/_tfb/raw/" in r.url and r.status == 412):
            page.click('#preview-dialog .hex-toolbar button:has-text("Next")')
        page.wait_for_selector("#preview-notice:not([hidden])")
        self.assertIn("File changed on disk \u2014 click Reload to refresh.", page.locator("#preview-notice").text_content() or "")
        self.assertEqual(page.locator(".hex-range-info").text_content(), "Revision changed")
        self.assertTrue(
            page.locator('#preview-dialog #toast-container.in-modal .toast.error:has-text("File changed on disk")').is_visible()
        )
        self.assertEqual(page.locator(".hx").first.text_content(), "41")

        with page.expect_response(lambda r: "/_tfb/raw/" in r.url and r.status == 206):
            page.click('#preview-dialog .hex-toolbar button:has-text("Reload")')
        page.wait_for_selector("#preview-notice[hidden]", state="attached")
        page.wait_for_function("() => document.querySelector('.hx')?.textContent === '43'")
        with page.expect_response(lambda r: "/_tfb/raw/" in r.url and r.status == 206):
            page.click('#preview-dialog .hex-toolbar button:has-text("Next")')
        page.wait_for_function("() => document.querySelector('.hex-off')?.textContent === '00004000'")
        self.assertEqual(page.locator(".hx").first.text_content(), "43")

        # 360px Dark reduced_motion + --read-only zero horizontal overflow
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('.name-link[title="mut.bin"]').dblclick()
        mob.wait_for_selector("#preview-open-hex-btn")
        mob.click("#preview-open-hex-btn")
        mob.wait_for_selector(".hex-row")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)

        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="dark")
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        ro_page.locator('.name-link[title="huge_5g.bin"]').dblclick()
        ro_page.wait_for_selector("#preview-open-hex-btn")
        ro_page.click("#preview-open-hex-btn")
        ro_page.wait_for_selector(".hex-row")
        self.assertEqual(ro_page.locator(".hex-off").first.text_content(), "00000000")

    def test_v224_defect_e2e_patch_buttons_must_disable_on_ignore_ws_eol_cr_mixed(self) -> None:
        # DEF-v2.2.4-14: UI _getPatchUiBlockReason() must honor backend patch_exportable/patch_block_reason
        # and disable Copy/Download Patch for ignore_ws, mismatched line endings, bare CR, and Mixed EOL.
        root = self._make_temp_dir()
        (root / "lf_a.txt").write_bytes(b"hello\nworld\n")
        (root / "lf_b.txt").write_bytes(b"hello\nWORLD\n")
        (root / "crlf_b.txt").write_bytes(b"hello\r\nWORLD\r\n")
        (root / "cr_a.txt").write_bytes(b"a\rb\r")
        (root / "cr_b.txt").write_bytes(b"a\rc\r")
        (root / "mix_a.txt").write_bytes(b"a\r\nb\nc\n")
        (root / "mix_b.txt").write_bytes(b"a\r\nB\nc\n")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        failures: list[str] = []

        self._open_diff_pair(page, "lf_a.txt", "lf_b.txt")
        with page.expect_response(lambda r: "/_tfb/api/diff" in r.url and "ignore_ws=1" in r.url):
            page.click("#diff-ws-btn")
        page.wait_for_selector("#diff-ws-btn.active")
        if not (page.locator("#diff-copy-patch-btn").is_disabled() and page.locator("#diff-dl-patch-btn").is_disabled()):
            failures.append("ignore_ws=1")
        with page.expect_response(lambda r: "/_tfb/api/diff" in r.url and "ignore_ws=0" in r.url):
            page.click("#diff-ws-btn")

        for label, a_name, b_name in (
            ("LF_vs_CRLF", "lf_a.txt", "crlf_b.txt"),
            ("bare_CR", "cr_a.txt", "cr_b.txt"),
            ("Mixed_EOL", "mix_a.txt", "mix_b.txt"),
        ):
            self._open_diff_pair(page, a_name, b_name)
            copy_dis = page.locator("#diff-copy-patch-btn").is_disabled()
            dl_dis = page.locator("#diff-dl-patch-btn").is_disabled()
            if not (copy_dis and dl_dis):
                failures.append(label)
            else:
                self.assertTrue(page.locator("#diff-copy-patch-btn").get_attribute("title"))
                self.assertTrue(page.locator("#diff-dl-patch-btn").get_attribute("title"))

        self.assertEqual(failures, [], f"Patch buttons remained enabled for non-exportable cases: {failures}")

    def test_v224_defect_e2e_unified_patch_roundtrip_gap_trailing_nl_and_crlf_none(self) -> None:
        # DEF-v2.2.4-15 (E2E): Unified patch export must round-trip exact bytes via `patch --binary -u`
        # when (A) EOF trailing-newline change is in gap_after while line 1 changed (equal and
        # asymmetric line counts), and (B) comparing eol="None" against eol="CRLF" in both directions.
        root = self._make_temp_dir()
        lines = [f"line {i:02d}" for i in range(1, 21)]
        gap_nl_a = ("\n".join(lines) + "\n").encode("utf-8")
        lines_b = list(lines)
        lines_b[0] = "line 01 MOD"
        gap_nl_b = ("\n".join(lines_b)).encode("utf-8")
        (root / "gap_nl_a.txt").write_bytes(gap_nl_a)
        (root / "gap_nl_b.txt").write_bytes(gap_nl_b)

        asym_b_lines = [lines[0], "inserted 1", "inserted 2"] + lines[1:]
        asym_nl_b = ("\n".join(asym_b_lines)).encode("utf-8")
        (root / "asym_nl_b.txt").write_bytes(asym_nl_b)

        none_a = b"hello"
        crlf_b = b"hello\r\n"
        (root / "none_a.txt").write_bytes(none_a)
        (root / "crlf_b.txt").write_bytes(crlf_b)

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        self._open_diff_pair(page, "gap_nl_a.txt", "gap_nl_b.txt")
        patch_a = self._download_patch_bytes(page)
        rc_a, out_a, diag_a = self._apply_patch_binary(gap_nl_a, patch_a, "gap_nl_a.txt")
        self.assertEqual(rc_a, 0, diag_a)
        self.assertEqual(out_a, gap_nl_b, "gap_after trailing NL change was silently dropped from exported patch")

        self._open_diff_pair(page, "gap_nl_a.txt", "asym_nl_b.txt")
        patch_asym = self._download_patch_bytes(page)
        rc_as, out_as, diag_as = self._apply_patch_binary(gap_nl_a, patch_asym, "gap_nl_a.txt")
        self.assertEqual(rc_as, 0, diag_as)
        self.assertEqual(out_as, asym_nl_b, "asymmetric gap_after trailing NL change failed exact round-trip")

        self._open_diff_pair(page, "none_a.txt", "crlf_b.txt")
        if not page.locator("#diff-dl-patch-btn").is_disabled():
            patch_b = self._download_patch_bytes(page)
            rc_b, out_b, diag_b = self._apply_patch_binary(none_a, patch_b, "none_a.txt")
            self.assertEqual(rc_b, 0, diag_b)
            self.assertEqual(out_b, crlf_b, "None -> CRLF patch did not reproduce exact CRLF bytes")

        self._open_diff_pair(page, "crlf_b.txt", "none_a.txt")
        if not page.locator("#diff-dl-patch-btn").is_disabled():
            patch_r = self._download_patch_bytes(page)
            rc_r, out_r, diag_r = self._apply_patch_binary(crlf_b, patch_r, "crlf_b.txt")
            self.assertEqual(rc_r, 0, diag_r)
            self.assertEqual(out_r, none_a, "CRLF -> None patch did not reproduce exact None bytes")

    def test_v224_defect_e2e_truncated_diff_must_not_render_text_identical(self) -> None:
        # DEF-v2.2.4-16 (E2E): Truncated diff whose lines 1..15,000 match while lines 15,001..15,010
        # differ must display "Window matches (files differ)" and not "Text identical" or
        # "Equivalent (whitespace ignored)".
        root = self._make_temp_dir()
        prefix = "".join(["same line\n"] * 15000)
        (root / "trunc_a.txt").write_text(prefix + "".join(["tail A\n"] * 10), encoding="utf-8")
        (root / "trunc_b.txt").write_text(prefix + "".join(["tail B\n"] * 10), encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        self._open_diff_pair(page, "trunc_a.txt", "trunc_b.txt")
        sum_txt = page.locator("#diff-summary-bar").text_content() or ""
        body_txt = page.locator("#diff-body").text_content() or ""
        self.assertIn("Window matches (files differ)", sum_txt)
        self.assertNotIn("Text identical", sum_txt, f"misleading summary on truncated diff: {sum_txt!r}")
        self.assertNotIn("Text lines match, but file bytes differ", body_txt)

        with page.expect_response(lambda r: "/_tfb/api/diff" in r.url and "ignore_ws=1" in r.url):
            page.click("#diff-ws-btn")
        page.wait_for_selector("#diff-ws-btn.active")
        sum_ws = page.locator("#diff-summary-bar").text_content() or ""
        self.assertIn("Window matches (files differ)", sum_ws)
        self.assertNotIn("Equivalent (whitespace ignored)", sum_ws, f"misleading ignore_ws summary on truncated diff: {sum_ws!r}")

    def test_v224_defect_e2e_bom_both_sides_patch_must_apply_or_block(self) -> None:
        # DEF-v2.2.4-18: When both sides carry a UTF-8 BOM and text differs on line 1, the patch
        # exporter strips the BOM from hunk text, so patch export must either be disabled or apply
        # cleanly via `patch --binary -u` preserving the BOM.
        root = self._make_temp_dir()
        bom_a = b"\xef\xbb\xbfline1\nline2\n"
        bom_b = b"\xef\xbb\xbfline1_mod\nline2\n"
        (root / "boma.txt").write_bytes(bom_a)
        (root / "bomb.txt").write_bytes(bom_b)

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        self._open_diff_pair(page, "boma.txt", "bomb.txt")
        if not page.locator("#diff-dl-patch-btn").is_disabled():
            patch_bytes = self._download_patch_bytes(page)
            rc, out, diag = self._apply_patch_binary(bom_a, patch_bytes, "boma.txt")
            self.assertEqual(rc, 0, f"BOM patch failed to apply cleanly: {diag}")
            self.assertEqual(out, bom_b, "BOM patch did not preserve exact File B bytes")

    def test_v224_defect_e2e_diff_gap_expand_over_1mb_unchanged_must_succeed(self) -> None:
        # DEF-v2.2.4-19 (E2E): Expanding a collapsed gap on unchanged >1 MB files fails with 409
        # file_changed because slice_diff_gap() checks startswith("v1:content:") instead of "v1:file:".
        root = self._make_temp_dir()
        lines = [f"row {i:06d} " + ("x" * 100) for i in range(10000)]
        lines_b = list(lines)
        lines_b[0] = "row 000000 CHANGED " + ("x" * 100)
        lines_b[50] = "row 000050 CHANGED " + ("x" * 100)
        (root / "big_a.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (root / "big_b.txt").write_text("\n".join(lines_b) + "\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(409,))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        self._open_diff_pair(page, "big_a.txt", "big_b.txt")
        page.wait_for_selector(".diff-gap-btn")
        with page.expect_response(lambda r: "/_tfb/api/diff" in r.url and "slice_a=" in r.url) as resp_info:
            page.locator(".diff-gap-btn").first.click()
        resp = resp_info.value
        self.assertEqual(resp.status, 200, f"unchanged >1 MB gap expansion returned HTTP {resp.status}")
        self.assertTrue(page.locator("#diff-stale-banner").is_hidden())

    def test_v225_wave1b_a06_queued_save_snapshot_via_delayed_proxy(self) -> None:
        root = self._make_temp_dir()
        draft = root / "draft.txt"
        draft.write_text("init\n", encoding="utf-8")
        other = root / "other.txt"
        other.write_text("other\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(409,))
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        def _save_contents_since(start_idx: int) -> list[str]:
            items: list[str] = []
            for entry in proxy.log[start_idx:]:
                if entry["method"] == "POST" and str(entry["path"]).startswith("/_tfb/api/save"):
                    payload = json.loads(bytes(entry["req_body"]).decode("utf-8"))
                    items.append(str(payload.get("content", "")))
            return items

        def _open_edit(name: str) -> None:
            page.locator(f'.name-link[title="{name}"]').dblclick()
            page.wait_for_selector("#preview-dialog[open]")
            page.wait_for_selector("#preview-edit-btn:not([hidden])")
            page.click("#preview-edit-btn")
            page.wait_for_selector("#preview-editor-textarea")

        # Sub-scenario 1: save A (held in flight), queue B, type C unsaved -> saves [A, B], C stays dirty
        s1_hit = threading.Event()
        s1_release = threading.Event()
        s2_hit = threading.Event()

        def _hook_s1(method, target, req_body, status, resp_body) -> None:
            body = json.loads(req_body.decode("utf-8"))
            if body.get("content") == "A":
                s1_hit.set()
                s1_release.wait(timeout=10.0)
            elif body.get("content") == "B":
                s2_hit.set()

        log_s1 = len(proxy.log)
        proxy.add_rule("POST", "/_tfb/api/save", hook=_hook_s1)
        _open_edit("draft.txt")
        page.fill("#preview-editor-textarea", "A")
        page.keyboard.press("Control+s")
        self.assertTrue(s1_hit.wait(timeout=5.0), "save A did not reach proxy")
        page.fill("#preview-editor-textarea", "B")
        page.keyboard.press("Control+s")
        page.fill("#preview-editor-textarea", "C")
        s1_release.set()
        self.assertTrue(s2_hit.wait(timeout=5.0), "queued save B did not reach proxy")
        page.wait_for_selector('#toast-container .toast:has-text("Saved \u2014 you have newer unsaved edits")', timeout=5000)
        self.assertEqual(_save_contents_since(log_s1), ["A", "B"])
        self.assertEqual(draft.read_text(encoding="utf-8"), "B")
        self.assertTrue(page.locator("#preview-editor-textarea").is_visible())
        self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "C")
        self.assertTrue(page.locator("#preview-dirty-badge").is_visible())

        # Sub-scenario 2: undo back to in-flight A2 clears queued B2 and exits edit cleanly
        proxy.clear_rules()
        a2_hit = threading.Event()
        a2_release = threading.Event()

        def _hook_s2(method, target, req_body, status, resp_body) -> None:
            body = json.loads(req_body.decode("utf-8"))
            if body.get("content") == "A2":
                a2_hit.set()
                a2_release.wait(timeout=10.0)

        log_s2 = len(proxy.log)
        proxy.add_rule("POST", "/_tfb/api/save", hook=_hook_s2)
        page.fill("#preview-editor-textarea", "A2")
        page.keyboard.press("Control+s")
        self.assertTrue(a2_hit.wait(timeout=5.0), "save A2 did not reach proxy")
        page.fill("#preview-editor-textarea", "B2")
        page.keyboard.press("Control+s")
        page.fill("#preview-editor-textarea", "A2")
        page.keyboard.press("Control+s")
        a2_release.set()
        page.wait_for_selector("#preview-editor-textarea", state="detached", timeout=5000)
        self.assertEqual(_save_contents_since(log_s2), ["A2"])
        self.assertEqual(draft.read_text(encoding="utf-8"), "A2")

        # Sub-scenario 3: Save & close while D1 is in flight queues D2 and closes after D2 commits
        proxy.clear_rules()
        d1_hit = threading.Event()
        d1_release = threading.Event()
        d2_hit = threading.Event()

        def _hook_s3(method, target, req_body, status, resp_body) -> None:
            body = json.loads(req_body.decode("utf-8"))
            if body.get("content") == "D1":
                d1_hit.set()
                d1_release.wait(timeout=10.0)
            elif body.get("content") == "D2":
                d2_hit.set()

        proxy.add_rule("POST", "/_tfb/api/save", hook=_hook_s3)
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        page.fill("#preview-editor-textarea", "D1")
        page.keyboard.press("Control+s")
        self.assertTrue(d1_hit.wait(timeout=5.0), "save D1 did not reach proxy")
        page.fill("#preview-editor-textarea", "D2")
        page.click("#preview-close-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertIn("Save in progress", page.locator("#confirm-title").text_content() or "")
        page.click("#confirm-submit-btn")
        d1_release.set()
        self.assertTrue(d2_hit.wait(timeout=5.0), "queued save D2 did not reach proxy")
        page.wait_for_selector("#preview-dialog", state="hidden", timeout=5000)
        self.assertEqual(draft.read_text(encoding="utf-8"), "D2")

        # Sub-scenario 4: 409 conflict on queued E2 preserves newer unsaved E3
        proxy.clear_rules()
        e1_hit = threading.Event()
        e1_release = threading.Event()
        e2_hit = threading.Event()

        def _hook_s4(method, target, req_body, status, resp_body) -> None:
            body = json.loads(req_body.decode("utf-8"))
            if body.get("content") == "E1":
                e1_hit.set()
                e1_release.wait(timeout=10.0)
            elif body.get("content") == "E2":
                e2_hit.set()

        proxy.add_rule("POST", "/_tfb/api/save", hook=_hook_s4)
        _open_edit("draft.txt")
        page.fill("#preview-editor-textarea", "E1")
        page.keyboard.press("Control+s")
        self.assertTrue(e1_hit.wait(timeout=5.0), "save E1 did not reach proxy")
        page.fill("#preview-editor-textarea", "E2")
        page.keyboard.press("Control+s")
        page.fill("#preview-editor-textarea", "E3")
        draft.write_text("EXTERNAL", encoding="utf-8")
        e1_release.set()
        self.assertTrue(e2_hit.wait(timeout=5.0), "queued save E2 did not reach proxy")
        page.wait_for_selector("#confirm-dialog[open]", timeout=5000)
        self.assertIn("File changed on disk", page.locator("#confirm-title").text_content() or "")
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "E3")
        self.assertTrue(page.locator("#preview-dirty-badge").is_visible())
        self.assertEqual(draft.read_text(encoding="utf-8"), "EXTERNAL")

        # Sub-scenario 5: Discard while delayed F1 save is in flight stays isolated across sessions
        page.click("#preview-close-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        proxy.clear_rules()
        f1_hit = threading.Event()
        f1_release = threading.Event()

        def _hook_s5(method, target, req_body, status, resp_body) -> None:
            body = json.loads(req_body.decode("utf-8"))
            if body.get("content") == "F1":
                f1_hit.set()
                f1_release.wait(timeout=10.0)

        proxy.add_rule("POST", "/_tfb/api/save", hook=_hook_s5)
        _open_edit("other.txt")
        page.fill("#preview-editor-textarea", "F1")
        page.keyboard.press("Control+s")
        self.assertTrue(f1_hit.wait(timeout=5.0), "save F1 did not reach proxy")
        page.click("#preview-close-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")
        f1_release.set()
        self.assertEqual(other.read_text(encoding="utf-8"), "F1")

        page.locator('.name-link[title="draft.txt"]').dblclick()
        page.wait_for_selector("#preview-dialog[open]")
        page.wait_for_selector("#preview-body pre.preview-code")
        self.assertEqual(page.locator("#preview-body pre.preview-code").text_content(), "EXTERNAL")
        self.assertEqual(proxy.hook_errors, [])

    def test_v225_wave1b_a10_failed_conflict_reload_404_preserves_draft(self) -> None:
        root = self._make_temp_dir()
        notes = root / "notes.txt"
        notes.write_text("v1\n", encoding="utf-8")
        srv = self._start_bundle_server(root)

        page = self._open_page(viewport=(1280, 800), color_scheme="dark", expected_http_error_statuses=(404, 409))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        page.locator('.name-link[title="notes.txt"]').dblclick()
        page.wait_for_selector("#preview-dialog[open]")
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        page.fill("#preview-editor-textarea", "my precious draft\n")

        notes.write_text("external v2\n", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertIn("File changed on disk", page.locator("#confirm-title").text_content() or "")

        moved = root / "notes_moved.txt"
        notes.rename(moved)
        with page.expect_response(lambda r: "/_tfb/api/text" in r.url and r.status == 404):
            page.click("#confirm-alt-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        self.assertTrue(page.locator("#preview-editor-textarea").is_visible())
        self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "my precious draft\n")
        self.assertTrue(page.locator("#preview-dirty-badge").is_visible())
        notice_txt = page.locator("#preview-notice").text_content() or ""
        self.assertTrue(page.locator("#preview-notice").is_visible())
        self.assertIn("your unsaved changes are still here.", notice_txt)
        self.assertGreater(page.locator("#preview-dialog #toast-container.in-modal").count(), 0)

        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 404):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertIn("File no longer exists on disk", page.locator("#confirm-title").text_content() or "")
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200):
            page.click("#confirm-submit-btn")
        page.wait_for_selector('#toast-container .toast:has-text("Saved draft copy")')
        self.assertEqual((root / "notes (conflict copy).txt").read_text(encoding="utf-8"), "my precious draft\n")

        # Mobile 360x640 dark mode + reduced motion check with conflict dialog open
        mob = self._open_page(
            viewport=(360, 640),
            color_scheme="dark",
            reduced_motion="reduce",
            expected_http_error_statuses=(404, 409),
        )
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('.name-link[title="notes_moved.txt"]').dblclick()
        mob.wait_for_selector("#preview-dialog[open]")
        mob.wait_for_selector("#preview-edit-btn:not([hidden])")
        mob.click("#preview-edit-btn")
        mob.wait_for_selector("#preview-editor-textarea")
        mob.fill("#preview-editor-textarea", "mobile draft\n")
        moved.write_text("mobile external\n", encoding="utf-8")
        with mob.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            mob.click("#preview-save-btn")
        mob.wait_for_selector("#confirm-dialog[open]")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        box = mob.locator("#confirm-dialog").bounding_box()
        self.assertIsNotNone(box)
        assert box is not None
        self.assertGreaterEqual(box["x"], -1)
        self.assertLessEqual(box["x"] + box["width"], 361)

    def test_v225_wave1d_e2e_save_as_copy_dest_id_fallbacks_and_strict_lock(self) -> None:
        from .helpers import BUNDLE

        root = self._make_temp_dir()
        nested = root / "deep" / "nested"
        nested.mkdir(parents=True)
        target = nested / "target.txt"
        target.write_text("initial\n", encoding="utf-8")
        top = root / "top.txt"
        top.write_text("top-v1\n", encoding="utf-8")
        srv = self._start_bundle_server(root)

        # 1. Desktop Light (1280x800): recursive search conflict triggers lazy /_tfb/api/list fallback in _saveDraftAsCopy
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)
        page.check("#recursive-toggle")
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and r.status == 200):
            page.fill("#filter-input", "target.txt")
        page.wait_for_selector('.name-link[title="target.txt"]')
        page.locator('.name-link[title="target.txt"]').dblclick()
        page.wait_for_selector("#preview-dialog[open]")
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        page.fill("#preview-editor-textarea", "search-conflict-draft\n")

        target.write_text("ext-v2\n", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")

        with page.expect_response(
            lambda r: "/_tfb/api/list" in r.url and "deep" in r.url and "nested" in r.url and r.status == 200
        ) as list_resp, page.expect_response(
            lambda r: "/_tfb/api/upload" in r.url and r.status == 200
        ) as up_resp:
            page.click("#confirm-submit-btn")
        self.assertEqual(list_resp.value.status, 200)
        self.assertEqual(up_resp.value.request.headers.get("x-tfb-dest-id"), BUNDLE.make_dir_id(nested))
        page.wait_for_selector('#preview-dialog #toast-container.in-modal .toast:has-text("Saved draft copy")')
        self.assertEqual((nested / "target (conflict copy).txt").read_text(encoding="utf-8"), "search-conflict-draft\n")

        # 2. Mobile 360x640 Light + reduced motion: currentDirId path sends X-TFB-Dest-Id with zero horizontal overflow
        mob = self._open_page(
            viewport=(360, 640),
            color_scheme="light",
            reduced_motion="reduce",
            expected_http_error_statuses=(409,),
        )
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('.name-link[title="top.txt"]').dblclick()
        mob.wait_for_selector("#preview-dialog[open]")
        mob.wait_for_selector("#preview-edit-btn:not([hidden])")
        mob.click("#preview-edit-btn")
        mob.wait_for_selector("#preview-editor-textarea")
        mob.fill("#preview-editor-textarea", "mobile-conflict-draft\n")

        top.write_text("top-ext-v2\n", encoding="utf-8")
        with mob.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            mob.click("#preview-save-btn")
        mob.wait_for_selector("#confirm-dialog[open]")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        with mob.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200) as mob_up:
            mob.click("#confirm-submit-btn")
        self.assertEqual(mob_up.value.request.headers.get("x-tfb-dest-id"), BUNDLE.make_dir_id(root))
        mob.wait_for_selector('#preview-dialog #toast-container.in-modal .toast:has-text("Saved draft copy")')
        self.assertEqual((root / "top (conflict copy).txt").read_text(encoding="utf-8"), "mobile-conflict-draft\n")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)

        # 3. --read-only control: edit button remains hidden
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="light")
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        ro_page.locator('.name-link[title="top.txt"]').dblclick()
        ro_page.wait_for_selector("#preview-dialog[open]")
        ro_page.wait_for_selector("#preview-body .preview-code")
        self.assertTrue(ro_page.locator("#preview-edit-btn").is_hidden())

    def test_v225_wave3_a15_e2e_unicode_separators_clipboard_and_download_git_apply(self) -> None:
        import shutil
        import subprocess
        import tempfile

        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin, "git binary is required for A15 E2E git apply verification")

        root = self._make_temp_dir()
        cases = [
            ("u2028_lf", "\u2028", "\n"),
            ("u2029_lf", "\u2029", "\n"),
            ("nel_lf", "\u0085", "\n"),
            ("ff_lf", "\x0c", "\n"),
            ("u2028_nonl", "\u2028", ""),
        ]
        for label, sep, nl in cases:
            (root / f"{label}_a.txt").write_bytes(f"abc{sep}def{nl}".encode("utf-8"))
            (root / f"{label}_b.txt").write_bytes(f"abc{sep}xyz{nl}".encode("utf-8"))

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.add_init_script(
            """(() => {
                window.__copiedPatch = null;
                const fake = { writeText: async (t) => { window.__copiedPatch = String(t); } };
                Object.defineProperty(navigator, 'clipboard', { value: fake, configurable: true });
            })();"""
        )
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        for label, sep, nl in cases:
            bytes_a = f"abc{sep}def{nl}".encode("utf-8")
            bytes_b = f"abc{sep}xyz{nl}".encode("utf-8")
            a_name = f"{label}_a.txt"
            b_name = f"{label}_b.txt"
            page.evaluate("() => { window.__copiedPatch = null; }")
            page.locator(f'input[aria-label="Select {a_name}"]').click()
            page.locator(f'input[aria-label="Select {b_name}"]').click()
            page.wait_for_selector("#bulk-diff-btn:not([hidden])")
            page.click("#bulk-diff-btn")
            page.wait_for_selector("#diff-dialog[open]")
            page.wait_for_function(
                f"() => (document.getElementById('diff-title')?.textContent || '').includes('{b_name}')"
            )
            subtitle = page.locator("#diff-subtitle").text_content() or ""
            self.assertIn("(1L)", subtitle, (label, subtitle))
            self.assertTrue(page.locator("#diff-copy-patch-btn").is_enabled(), label)
            self.assertTrue(page.locator("#diff-dl-patch-btn").is_enabled(), label)

            page.click("#diff-copy-patch-btn")
            page.wait_for_function("() => window.__copiedPatch !== null")
            copied = page.evaluate("() => window.__copiedPatch")

            with page.expect_download() as dl_info:
                page.click("#diff-dl-patch-btn")
            dl_bytes = Path(dl_info.value.path()).read_bytes()
            self.assertEqual(dl_bytes, copied.encode("utf-8"), label)

            with tempfile.TemporaryDirectory() as gtd:
                gdir = Path(gtd).resolve()
                tgt = gdir / b_name
                tgt.write_bytes(bytes_a)
                pf = gdir / "ui.patch"
                pf.write_bytes(dl_bytes)
                chk = subprocess.run([git_bin, "apply", "--check", "-p1", str(pf)], cwd=str(gdir), capture_output=True, check=False)
                self.assertEqual(chk.returncode, 0, f"{label} git apply --check failed: {chk.stderr.decode('utf-8', 'replace')}")
                app = subprocess.run([git_bin, "apply", "-p1", str(pf)], cwd=str(gdir), capture_output=True, check=False)
                self.assertEqual(app.returncode, 0, f"{label} git apply failed: {app.stderr.decode('utf-8', 'replace')}")
                self.assertEqual(tgt.read_bytes(), bytes_b, label)
            page.click("#diff-close-btn")
            page.wait_for_selector("#diff-dialog", state="hidden")
            page.keyboard.press("Escape")
            page.wait_for_selector("#bulk-diff-btn", state="hidden")

        # --read-only mode: Diff + patch download still work
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="light")
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        ro_page.locator('input[aria-label="Select u2028_lf_a.txt"]').click()
        ro_page.locator('input[aria-label="Select u2028_lf_b.txt"]').click()
        ro_page.wait_for_selector("#bulk-diff-btn:not([hidden])")
        ro_page.click("#bulk-diff-btn")
        ro_page.wait_for_selector("#diff-dialog[open]")
        ro_page.wait_for_function("() => (document.getElementById('diff-title')?.textContent || '').includes('u2028_lf_b.txt')")
        with ro_page.expect_download() as ro_dl:
            ro_page.click("#diff-dl-patch-btn")
        self.assertTrue(len(Path(ro_dl.value.path()).read_bytes()) > 0)

        # 360px mobile Dark theme zero horizontal overflow
        mob = self._open_page(viewport=(360, 740), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('input[aria-label="Select u2028_lf_a.txt"]').click()
        mob.locator('input[aria-label="Select u2028_lf_b.txt"]').click()
        mob.wait_for_selector("#bulk-diff-btn:not([hidden])")
        mob.click("#bulk-diff-btn")
        mob.wait_for_selector("#diff-dialog[open]")
        mob.wait_for_function("() => (document.getElementById('diff-title')?.textContent || '').includes('u2028_lf_b.txt')")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)

    def test_v225_wave3_a08_e2e_hex_weak_etag_over_2mib_and_4gib_sparse(self) -> None:
        root = self._make_temp_dir()
        over_p = root / "over_2m.bin"
        over_p.write_bytes(bytes(range(256)) * (12 * 1024))  # 3 MiB

        sparse_p = root / "sparse_4g.bin"
        with sparse_p.open("wb") as fh:
            fh.seek(0x100000000)
            fh.write(b"SPARSE4G")
            fh.truncate(0x100000000 + 65536)

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. 3 MiB binary file -> Hex viewer opens cleanly with no weak-validator banner; Next/Prev/Last succeed
        page.locator('.name-link[title="over_2m.bin"]').dblclick()
        page.wait_for_selector("#preview-open-hex-btn")
        page.click("#preview-open-hex-btn")
        page.wait_for_selector(".hex-row")
        self.assertTrue(page.locator("#preview-notice").is_hidden())
        page.locator('.hex-toolbar button:has-text("Next")').click()
        page.wait_for_function("() => (document.querySelector('.hex-range-info')?.textContent || '').includes('00004000')")
        page.locator('.hex-toolbar button:has-text("Prev")').click()
        page.wait_for_function("() => (document.querySelector('.hex-range-info')?.textContent || '').includes('00000000')")
        page.locator('.hex-toolbar button:has-text("Last")').click()
        page.wait_for_function("() => (document.querySelector('.hex-range-info')?.textContent || '').includes('002FC000')")
        self.assertTrue(page.locator("#preview-notice").is_hidden())
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 2. > 4 GiB sparse file -> no weak-validator banner + Go to 0x100000000 displays sentinel ASCII
        page.locator('.name-link[title="sparse_4g.bin"]').dblclick()
        page.wait_for_selector("#preview-open-hex-btn")
        page.click("#preview-open-hex-btn")
        page.wait_for_selector(".hex-row")
        self.assertTrue(page.locator("#preview-notice").is_hidden())
        page.fill(".hex-goto-input", "0x100000000")
        page.click('.hex-goto-form button[type="submit"]')
        page.wait_for_function("() => (document.querySelector('.hex-view-wrap')?.textContent || '').includes('SPARSE4G')")
        page.wait_for_function("() => (document.querySelector('.hex-range-info')?.textContent || '').includes('100000000')")
        self.assertTrue(page.locator("#preview-notice").is_hidden())

    def test_v225_wave3_combined_a06_a10_a11_delayed_save_failed_reload_and_dropped_ack_e2e(self) -> None:
        root = self._make_temp_dir()
        doc = root / "combo.txt"
        doc.write_text("init\n", encoding="utf-8")
        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)

        page = self._open_page(
            viewport=(1280, 800),
            color_scheme="light",
            expected_http_error_statuses=(404, 409),
            expected_net_errors=("net::ERR_EMPTY_RESPONSE", "net::ERR_CONNECTION_RESET", "net::ERR_CONNECTION_CLOSED"),
        )
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. A06: Hold Save A, queue Save B, type unsaved C, release -> disk holds B, editor open & dirty with C
        a_hit = threading.Event()
        a_rel = threading.Event()
        b_hit = threading.Event()

        def _hold_save_a(method, target, req_body, status, resp_body):
            body = json.loads(req_body.decode("utf-8"))
            if body.get("content") == "A":
                a_hit.set()
                a_rel.wait(timeout=10.0)
            elif body.get("content") == "B":
                b_hit.set()
            return None

        proxy.add_rule("POST", "/_tfb/api/save", hook=_hold_save_a)
        page.locator('.name-link[title="combo.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        page.fill("#preview-editor-textarea", "A")
        page.keyboard.press("Control+s")
        self.assertTrue(a_hit.wait(timeout=5.0), "save A did not reach proxy")
        page.fill("#preview-editor-textarea", "B")
        page.keyboard.press("Control+s")
        page.fill("#preview-editor-textarea", "C")
        a_rel.set()
        self.assertTrue(b_hit.wait(timeout=5.0), "queued save B did not reach proxy")
        page.wait_for_selector('#toast-container .toast:has-text("Saved \u2014 you have newer unsaved edits")', timeout=5000)
        self.assertEqual(doc.read_text(encoding="utf-8"), "B")
        self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "C")
        self.assertTrue(page.locator("#preview-dirty-badge").is_visible())

        # 2. A10: Externally overwrite -> 409 conflict dialog -> rename away -> Reload latest 404 keeps draft C -> Save as copy
        proxy.clear_rules()
        doc.write_text("external-v2", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        doc.rename(root / "combo_moved.txt")
        with page.expect_response(lambda r: "/_tfb/api/text" in r.url and r.status == 404):
            page.click("#confirm-alt-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        self.assertTrue(page.locator("#preview-editor-textarea").is_visible())
        self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "C")
        self.assertTrue(page.locator("#preview-dirty-badge").is_visible())
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 404):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200):
            page.click("#confirm-submit-btn")
        page.wait_for_selector('#toast-container .toast:has-text("Saved draft copy")', timeout=5000)
        self.assertEqual((root / "combo (conflict copy).txt").read_text(encoding="utf-8"), "C")
        page.click("#preview-cancel-edit-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector("#preview-editor-textarea", state="detached", timeout=5000)
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 3. A11: Upload with proxy dropping post-commit TCP ACK -> outcome_unknown + warn + reconciled
        def _drop_combo_up(method, target, req_body, status, resp_body):
            if status == 200 and (root / "combo_ack.txt").exists():
                return {"action": "drop"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_drop_combo_up)
        page.set_input_files(
            "#file-input",
            [{"name": "combo_ack.txt", "mimeType": "text/plain", "buffer": b"COMBO-ACK-BYTES"}],
        )
        page.wait_for_selector('#upload-status[data-outcome="outcome_unknown"][data-state="warn"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((root / "combo_ack.txt").read_bytes(), b"COMBO-ACK-BYTES")
        page.wait_for_selector('.name-link[title="combo_ack.txt"]', timeout=5000)
        row_txt = page.locator("#upload-results li").first.text_content() or ""
        self.assertIn("Unconfirmed \u2014 check server", row_txt)
        self.assertNotIn("Saved on server", row_txt)
        self.assertNotIn("Saved as ", row_txt)
        self.assertEqual(proxy.hook_errors, [])

    def test_v230_d05_editor_fsm_locked_reload_delayed_proxy_and_combined_a06_a10(self) -> None:
        root = self._make_temp_dir()
        doc = root / "d05_doc.txt"
        doc.write_text("v1-initial\n", encoding="utf-8")
        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(404, 409, 500))
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        for delay_ms in (250, 800, 950):
            proxy.clear_rules()
            doc.write_text(f"base-{delay_ms}\n", encoding="utf-8")
            page.goto(f"{proxy.base_url}/", wait_until="networkidle")
            self._wait_ready(page)
            page.locator('tr[data-path="/d05_doc.txt"] .name-link').dblclick()
            page.wait_for_selector("#preview-dialog[open]")
            page.wait_for_selector("#preview-edit-btn:not([hidden])")
            page.click("#preview-edit-btn")
            ta = page.locator("#preview-editor-textarea")
            ta.wait_for(state="visible")
            ta.fill(f"draft-{delay_ms}\n")
            doc.write_text(f"external-{delay_ms}\n", encoding="utf-8")

            with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
                page.click("#preview-save-btn")
            page.wait_for_selector("#confirm-dialog[open]")

            save_requests: list[str] = []
            on_save = lambda req: save_requests.append(req.url) if "/_tfb/api/save" in req.url else None
            page.on("request", on_save)
            try:
                proxy.add_rule("GET", "/_tfb/api/text", delay=delay_ms / 1000.0)
                with page.expect_response(lambda r: "/_tfb/api/text" in r.url and r.status == 200):
                    page.click("#confirm-alt-btn")
                    page.wait_for_selector('#preview-editor-textarea[readonly][aria-busy="true"].is-reloading', timeout=2000)
                    self.assertTrue(page.locator("#preview-save-btn").is_disabled())
                    self.assertTrue(page.locator("#preview-cancel-edit-btn").is_disabled())
                    # Attempting keyboard input or Ctrl+S while reloading must NOT mutate draft or save.
                    ta.focus()
                    page.keyboard.type("SHOULD-NOT-APPEAR")
                    page.keyboard.press("Control+s")
                    cur_val = ta.input_value()
                    self.assertEqual(cur_val, f"draft-{delay_ms}\n")
                page.wait_for_selector("#preview-editor-textarea", state="detached", timeout=5000)
                self.assertEqual(save_requests, [], f"unexpected save emitted during reload at delay={delay_ms}ms")
            finally:
                page.remove_listener("request", on_save)
            self.assertIn(f"external-{delay_ms}", page.locator("#preview-body").text_content() or "")
            self.assertEqual(doc.read_text(encoding="utf-8"), f"external-{delay_ms}\n")
            page.click("#preview-close-btn")
            page.wait_for_selector("#preview-dialog", state="hidden")

        # Defense-in-depth: programmatic draft mutation mid-reload triggers "Draft changed during reload" re-prompt.
        proxy.clear_rules()
        doc.write_text("epoch-base\n", encoding="utf-8")
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)
        page.locator('tr[data-path="/d05_doc.txt"] .name-link').dblclick()
        page.wait_for_selector("#preview-dialog[open]")
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        ta = page.locator("#preview-editor-textarea")
        ta.wait_for(state="visible")
        ta.fill("epoch-draft\n")
        doc.write_text("epoch-ext\n", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        proxy.add_rule("GET", "/_tfb/api/text", delay=0.4)
        with page.expect_response(lambda r: "/_tfb/api/text" in r.url and r.status == 200):
            page.click("#confirm-alt-btn")
            page.wait_for_selector('#preview-editor-textarea[readonly][aria-busy="true"].is-reloading', timeout=2000)
            page.evaluate("() => { const el = document.querySelector('#preview-editor-textarea'); if (el) el.value = 'mutated-mid-reload'; }")
        page.wait_for_selector('#confirm-dialog[open]:has-text("Draft changed during reload")', timeout=3000)
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        page.wait_for_function(
            "() => { const el = document.querySelector('#preview-editor-textarea'); return Boolean(el && !el.readOnly && el.getAttribute('aria-busy') === 'false'); }",
            timeout=5000,
        )
        self.assertEqual(ta.input_value(), "mutated-mid-reload")

        # Failed reload (500 and 404) restores editable state with draft intact and reparents toast into #preview-dialog (.in-modal).
        proxy.clear_rules()
        ta.fill("keep-my-draft\n")
        doc.write_text("a10-ext\n", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        proxy.add_rule(
            "GET",
            "/_tfb/api/text",
            delay=0.15,
            hook=lambda m, t, rb, st, rbody: {"action": "replace", "status": 500, "body": b'{"ok": false, "error": "boom"}', "content_type": "application/json"},
        )
        with page.expect_response(lambda r: "/_tfb/api/text" in r.url and r.status == 500):
            page.click("#confirm-alt-btn")
        page.wait_for_function(
            "() => { const el = document.querySelector('#preview-editor-textarea'); return Boolean(el && !el.readOnly && el.getAttribute('aria-busy') === 'false'); }",
            timeout=5000,
        )
        page.wait_for_selector("#preview-dialog #toast-container.in-modal .toast", timeout=5000)
        self.assertEqual(ta.input_value(), "keep-my-draft\n")
        self.assertFalse(page.locator("#preview-save-btn").is_disabled())

        proxy.clear_rules()
        aside = self._make_temp_dir()
        doc.rename(aside / "d05_moved.txt")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 404):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        with page.expect_response(lambda r: "/_tfb/api/text" in r.url and r.status == 404):
            page.click("#confirm-alt-btn")
        page.wait_for_function(
            "() => { const el = document.querySelector('#preview-editor-textarea'); return Boolean(el && !el.readOnly && el.getAttribute('aria-busy') === 'false'); }",
            timeout=5000,
        )
        page.wait_for_selector("#preview-dialog #toast-container.in-modal .toast", timeout=5000)
        self.assertEqual(ta.input_value(), "keep-my-draft\n")
        (aside / "d05_moved.txt").rename(doc)

        # Reload-in-progress close guard opens confirm modal ("Reload in progress").
        proxy.clear_rules()
        proxy.add_rule("GET", "/_tfb/api/text", delay=0.6)
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector('#preview-editor-textarea[readonly][aria-busy="true"]', timeout=2000)
        page.click("#preview-close-btn")
        page.wait_for_selector('#confirm-dialog[open]:has-text("Reload in progress")', timeout=2000)
        page.click("#confirm-submit-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")
        self.assertEqual(proxy.hook_errors, [])

        # 360px Dark mobile with reduced motion while editor is open: zero horizontal overflow.
        mob = self._open_page(viewport=(360, 740), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('tr[data-path="/d05_doc.txt"] .name-link').dblclick()
        mob.wait_for_selector("#preview-dialog[open]")
        mob.wait_for_selector("#preview-edit-btn:not([hidden])")
        mob.click("#preview-edit-btn")
        mob.wait_for_selector("#preview-editor-textarea", state="visible")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)

    def test_v233_issue23_issue26_image_drag_cancel_and_neutral_modal_focus(self) -> None:
        png_1x1 = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
            "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
        )
        root = self._make_temp_dir()
        (root / "drag_1.png").write_bytes(png_1x1)
        (root / "drag_2.png").write_bytes(png_1x1)
        (root / "note.txt").write_text("alpha\nbeta\n", encoding="utf-8")
        (root / "other.txt").write_text("alpha\ngamma\n", encoding="utf-8")
        (root / "blob.bin").write_bytes(b"\x00\x01\x02\x03" * 256)
        (root / "sample.pdf").write_bytes(
            b"%PDF-1.4\n"
            b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
            b"3 0 obj<</Type/Page/MediaBox[0 0 200 200]/Parent 2 0 R>>endobj\n"
            b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000052 00000 n \n0000000101 00000 n \n"
            b"trailer<</Size 4/Root 1 0 R>>\nstartxref\n170\n%%EOF\n"
        )
        big_bin = root / "big_3m.bin"
        big_bin.write_bytes(b"A" * (3 * 1024 * 1024))
        hl_a = root / "hl_a.txt"
        hl_b = root / "hl_b.txt"
        hl_a.write_text("shared\n", encoding="utf-8")
        os.link(hl_a, hl_b)
        ext_f = root / "ext_mod.txt"
        ext_f.write_text("v1\n", encoding="utf-8")
        inflight_f = root / "inflight.txt"
        inflight_f.write_text("base\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # #26: Neutral modal focus target on #preview-dialog (text, image, binary, PDF), #diff-dialog, and #help-dialog.
        for fname, ready_sel in (
            ("note.txt", "pre.preview-code"),
            ("drag_1.png", "#preview-image"),
            ("blob.bin", "#preview-binary-card"),
            ("sample.pdf", "iframe.preview-iframe"),
        ):
            page.locator(f'.name-link[title="{fname}"]').dblclick()
            page.wait_for_selector(f"#preview-dialog[open] {ready_sel}")
            active = page.evaluate(
                """() => ({
                    id: document.activeElement?.id || '',
                    outline: getComputedStyle(document.activeElement).outlineStyle,
                    shaFocusVis: Boolean(document.getElementById('preview-sha-btn')?.matches(':focus-visible')),
                })"""
            )
            self.assertEqual(active["id"], "preview-dialog", fname)
            self.assertEqual(active["outline"], "none", fname)
            self.assertFalse(active["shaFocusVis"], fname)
            page.keyboard.press("Space")
            page.keyboard.press("Enter")
            self._wait_raf(page, 2)
            self.assertEqual(page.locator("#toast-container .toast").count(), 0, fname)
            after_blur = page.evaluate(
                """() => {
                    window.dispatchEvent(new Event('blur'));
                    window.dispatchEvent(new Event('focus'));
                    return {
                        id: document.activeElement?.id || '',
                        shaFocusVis: Boolean(document.getElementById('preview-sha-btn')?.matches(':focus-visible')),
                    };
                }"""
            )
            self.assertEqual(after_blur["id"], "preview-dialog", fname)
            self.assertFalse(after_blur["shaFocusVis"], fname)
            page.keyboard.press("Tab")
            after_tab_id = page.evaluate("() => document.activeElement?.id || ''")
            self.assertNotEqual(after_tab_id, "preview-dialog", fname)
            self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').contains(document.activeElement)"), fname)
            page.click("#preview-close-btn")
            page.wait_for_selector("#preview-dialog", state="hidden")

        # #diff-dialog neutral focus
        page.locator('input[aria-label="Select note.txt"]').click()
        page.locator('input[aria-label="Select other.txt"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        diff_active = page.evaluate(
            "() => ({ id: document.activeElement?.id || '', outline: getComputedStyle(document.activeElement).outlineStyle })"
        )
        self.assertEqual(diff_active["id"], "diff-dialog")
        self.assertEqual(diff_active["outline"], "none")
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate("() => document.getElementById('diff-dialog').contains(document.activeElement) && document.activeElement.id !== 'diff-dialog'"))
        page.click("#diff-close-btn")
        page.wait_for_selector("#diff-dialog", state="hidden")
        page.click("#bulk-clear-btn")

        # #help-dialog neutral focus (via '?' and '#help-btn')
        page.keyboard.press("?")
        page.wait_for_selector("#help-dialog[open]")
        self.assertEqual(page.evaluate("() => document.activeElement?.id"), "help-dialog")
        self.assertEqual(page.evaluate("() => getComputedStyle(document.activeElement).outlineStyle"), "none")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate("() => document.activeElement?.id"), "help-close-btn")
        page.keyboard.press("Escape")
        page.wait_for_selector("#help-dialog", state="hidden")

        page.click("#help-btn")
        page.wait_for_selector("#help-dialog[open]")
        self.assertEqual(page.evaluate("() => document.activeElement?.id"), "help-dialog")
        page.keyboard.press("Escape")
        page.wait_for_selector("#help-dialog", state="hidden")

        # Existing purposeful focus preserved on #prompt-dialog and #confirm-dialog
        page.click("#new-folder-btn")
        page.wait_for_selector("#prompt-dialog[open]")
        self.assertEqual(page.evaluate("() => document.activeElement?.id"), "prompt-input")
        page.click("#prompt-cancel-btn")
        page.wait_for_selector("#prompt-dialog", state="hidden")

        page.click('button[aria-label="Actions for note.txt"]')
        page.locator('#row-menu .menu-item:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertEqual(page.evaluate("() => document.activeElement?.id"), "confirm-cancel-btn")
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")

        # #23: Image Viewer drag cancel across window blur, buttons===0, lostpointercapture, window pointerup, & touch cancel.
        page.locator('.name-link[title="drag_1.png"]').dblclick()
        page.wait_for_selector("#preview-image")
        page.click("#preview-img-zoom-in")
        page.click("#preview-img-zoom-in")

        def _check_cancel_vector(label: str, cancel_js: str) -> None:
            res = page.evaluate(
                f"""() => {{
                    const st = document.querySelector('.preview-image-stage');
                    const img = document.getElementById('preview-image');
                    st.dispatchEvent(new PointerEvent('pointerdown', {{ pointerId: 1, pointerType: 'mouse', button: 0, buttons: 1, clientX: 400, clientY: 300, bubbles: true, cancelable: true }}));
                    const started = st.classList.contains('is-dragging');
                    st.dispatchEvent(new PointerEvent('pointermove', {{ pointerId: 1, pointerType: 'mouse', buttons: 1, clientX: 420, clientY: 310, bubbles: true, cancelable: true }}));
                    const beforeCancel = img.style.transform;
                    {cancel_js}
                    const afterCancelDragging = st.classList.contains('is-dragging');
                    st.dispatchEvent(new PointerEvent('pointermove', {{ pointerId: 1, pointerType: 'mouse', buttons: 1, clientX: 520, clientY: 390, bubbles: true, cancelable: true }}));
                    const afterMove = img.style.transform;
                    return {{ started, afterCancelDragging, beforeCancel, afterMove }};
                }}"""
            )
            self.assertTrue(res["started"], label)
            self.assertFalse(res["afterCancelDragging"], label)
            self.assertEqual(res["beforeCancel"], res["afterMove"], label)

        _check_cancel_vector("window-blur", "window.dispatchEvent(new Event('blur'));")
        _check_cancel_vector(
            "mouse-buttons-zero",
            "st.dispatchEvent(new PointerEvent('pointermove', { pointerId: 1, pointerType: 'mouse', buttons: 0, clientX: 430, clientY: 320, bubbles: true, cancelable: true }));",
        )
        _check_cancel_vector(
            "lostpointercapture",
            "st.dispatchEvent(new PointerEvent('lostpointercapture', { pointerId: 1, pointerType: 'mouse', bubbles: true }));",
        )
        _check_cancel_vector(
            "window-pointerup",
            "window.dispatchEvent(new PointerEvent('pointerup', { pointerId: 1, pointerType: 'mouse', button: 0, buttons: 0, bubbles: true }));",
        )

        # Touch cancel / blur in Fit mode with large dx=-150 must NOT fire Gallery swipe; normal swipe DOES advance.
        page.click("#preview-img-fit-btn")
        for label, cancel_js in (
            ("touch-pointercancel", "st.dispatchEvent(new PointerEvent('pointercancel', { pointerId: 2, pointerType: 'touch', clientX: 250, clientY: 300, bubbles: true }));"),
            ("touch-window-blur", "window.dispatchEvent(new Event('blur'));"),
        ):
            page.evaluate(
                f"""() => {{
                    const st = document.querySelector('.preview-image-stage');
                    st.dispatchEvent(new PointerEvent('pointerdown', {{ pointerId: 2, pointerType: 'touch', button: 0, buttons: 1, clientX: 400, clientY: 300, bubbles: true, cancelable: true }}));
                    {cancel_js}
                }}"""
            )
            self.assertEqual(page.locator("#preview-title").text_content(), "drag_1.png", label)

        page.evaluate(
            """() => {
                const st = document.querySelector('.preview-image-stage');
                st.dispatchEvent(new PointerEvent('pointerdown', { pointerId: 3, pointerType: 'touch', button: 0, buttons: 1, clientX: 400, clientY: 300, bubbles: true, cancelable: true }));
                st.dispatchEvent(new PointerEvent('pointerup', { pointerId: 3, pointerType: 'touch', button: 0, buttons: 0, clientX: 250, clientY: 300, bubbles: true, cancelable: true }));
            }"""
        )
        page.wait_for_function("() => document.getElementById('preview-title')?.textContent === 'drag_2.png'")

        # Close and reopen -> teardownImageViewer() cleans up listeners without breaking drag-pan.
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")
        page.locator('.name-link[title="drag_1.png"]').dblclick()
        page.wait_for_selector("#preview-image")
        pan_ok = page.evaluate(
            """() => {
                const st = document.querySelector('.preview-image-stage');
                const img = document.getElementById('preview-image');
                const t0 = img.style.transform;
                st.dispatchEvent(new PointerEvent('pointerdown', { pointerId: 4, pointerType: 'mouse', button: 0, buttons: 1, clientX: 400, clientY: 300, bubbles: true }));
                st.dispatchEvent(new PointerEvent('pointermove', { pointerId: 4, pointerType: 'mouse', buttons: 1, clientX: 440, clientY: 320, bubbles: true }));
                const t1 = img.style.transform;
                window.dispatchEvent(new PointerEvent('pointerup', { pointerId: 4, pointerType: 'mouse', button: 0, buttons: 0, bubbles: true }));
                return t0 !== t1 && !st.classList.contains('is-dragging');
            }"""
        )
        self.assertTrue(pan_ok)
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        # Part B.6: > 2 MiB Hex viewer hides weak-validator notice on open, still detects real ETag change on paging.
        page.locator('.name-link[title="big_3m.bin"]').dblclick()
        page.wait_for_selector("#preview-open-hex-btn")
        page.click("#preview-open-hex-btn")
        page.wait_for_selector(".hex-row")
        self.assertTrue(page.locator("#preview-notice").is_hidden())
        page.locator('.hex-toolbar button:has-text("Next")').click()
        page.wait_for_function("() => (document.querySelector('.hex-range-info')?.textContent || '').includes('00004000')")
        big_bin.write_bytes(b"Z" * (3 * 1024 * 1024 + 123))
        page.locator('.hex-toolbar button:has-text("Next")').click()
        page.wait_for_selector("#preview-notice:not([hidden])")
        self.assertIn("File changed on disk \u2014 click Reload to refresh.", page.locator("#preview-notice").text_content() or "")
        page.locator('.hex-toolbar button:has-text("Reload")').click()
        page.wait_for_selector("#preview-notice[hidden]", state="attached")
        page.wait_for_function("() => document.querySelector('.hx')?.textContent === '5A'")
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        # Part B.9: Concise Preview / Editor notices.
        page.locator('.name-link[title="ext_mod.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        ext_f.write_text("v2-external\n", encoding="utf-8")
        page.wait_for_selector("#preview-notice:not([hidden])", timeout=5000)
        self.assertEqual(page.locator("#preview-notice").text_content(), "File was modified externally.")
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        page.locator('.name-link[title="hl_a.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "unlinked\n")
        page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertIn("unlink it so other hard links keep the old content.", page.locator("#confirm-message").text_content() or "")
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        page.click("#preview-cancel-edit-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector("#preview-editor-textarea", state="detached")
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        # In-flight save + clean editor (!isPreviewDirty) close prompt copy.
        save_hit = threading.Event()
        save_rel = threading.Event()

        def _hold_save(method, target, req_body, status, resp_body):
            save_hit.set()
            save_rel.wait(timeout=10.0)
            return None

        proxy.add_rule("POST", "/_tfb/api/save", hook=_hold_save)
        try:
            page.locator('.name-link[title="inflight.txt"]').dblclick()
            page.wait_for_selector("#preview-edit-btn:not([hidden])")
            page.click("#preview-edit-btn")
            page.fill("#preview-editor-textarea", "edited\n")
            page.keyboard.press("Control+s")
            self.assertTrue(save_hit.wait(timeout=5.0))
            page.fill("#preview-editor-textarea", "base\n")
            page.click("#preview-close-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(
                page.locator("#confirm-message").text_content(),
                'Saving "inflight.txt" is still in progress. Close anyway?',
            )
            page.click("#confirm-cancel-btn")
            save_rel.set()
            page.wait_for_selector('#toast-container .toast:has-text("Saved \u2014 you have newer unsaved edits")', timeout=5000)
            self.assertEqual(page.locator("#preview-editor-textarea").input_value(), "base\n")
        finally:
            save_rel.set()
            proxy.clear_rules()
        page.click("#preview-cancel-edit-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector("#preview-editor-textarea", state="detached")
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 360x640 Dark reduced motion + --read-only parity.
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('.name-link[title="drag_1.png"]').dblclick()
        mob.wait_for_selector("#preview-dialog[open] #preview-image")
        self.assertEqual(mob.evaluate("() => document.activeElement?.id"), "preview-dialog")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)

        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="dark")
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        ro_page.locator('.name-link[title="note.txt"]').dblclick()
        ro_page.wait_for_selector("#preview-dialog[open] pre.preview-code")
        self.assertEqual(ro_page.evaluate("() => document.activeElement?.id"), "preview-dialog")
        self.assertTrue(ro_page.locator("#preview-edit-btn").is_hidden())

    def test_v233_issue25_diff_change_block_navigation_and_disabled_controls(self) -> None:
        root = self._make_temp_dir()
        base_lines = [f"line {i:02d}" for i in range(1, 19)]
        mod_lines = list(base_lines)
        mod_lines[2] = "line 03 CHANGED_A"
        mod_lines[7] = "line 08 CHANGED_B"
        mod_lines[12] = "line 13 CHANGED_C"
        (root / "one_hunk_a.txt").write_text("\n".join(base_lines) + "\n", encoding="utf-8")
        (root / "one_hunk_b.txt").write_text("\n".join(mod_lines) + "\n", encoding="utf-8")
        (root / "same_a.txt").write_text("identical\ncontent\n", encoding="utf-8")
        (root / "same_b.txt").write_text("identical\ncontent\n", encoding="utf-8")

        single_a = [f"srow {i:03d}" for i in range(1, 61)]
        single_b = list(single_a)
        single_b[44] = "srow 045 SINGLE_EDIT"
        (root / "single_a.txt").write_text("\n".join(single_a) + "\n", encoding="utf-8")
        (root / "single_b.txt").write_text("\n".join(single_b) + "\n", encoding="utf-8")

        long_a = [f"row {i:04d}" for i in range(1, 601)]
        long_b = list(long_a)
        long_b[4] = "row 0005 EDIT_START"
        long_b[579] = "row 0580 EDIT_END"
        (root / "long_a.txt").write_text("\n".join(long_a) + "\n", encoding="utf-8")
        (root / "long_b.txt").write_text("\n".join(long_b) + "\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Single-hunk multi-edit diff (3 separated edits within 18 lines).
        page.locator('input[aria-label="Select one_hunk_a.txt"]').click()
        page.locator('input[aria-label="Select one_hunk_b.txt"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        self.assertEqual(page.locator(".diff-hunk-row").count(), 1)
        self.assertEqual(page.locator('tr[data-change-block="1"]').count(), 3)
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/3")
        self.assertFalse(page.locator("#diff-prev-btn").is_disabled())
        self.assertFalse(page.locator("#diff-next-btn").is_disabled())

        # Step Next across all 3 blocks and wrap back to 1/3; Prev steps backward.
        for expected_pos in ("1/3", "2/3", "3/3", "1/3"):
            page.click("#diff-next-btn")
            self.assertEqual(page.locator("#diff-hunk-pos").text_content(), expected_pos)
        page.click("#diff-prev-btn")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "3/3")
        page.click("#diff-prev-btn")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "2/3")

        # Full mode: still 3 change blocks (NOT stuck at 1/1).
        page.click("#diff-context-btn")
        page.wait_for_function("() => document.getElementById('diff-context-btn')?.textContent === 'Full'")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        page.wait_for_selector("#diff-next-btn:not([disabled])")
        self.assertEqual(page.locator('tr[data-change-block="1"]').count(), 3)
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/3")
        for expected_pos in ("1/3", "2/3", "3/3"):
            page.click("#diff-next-btn")
            self.assertEqual(page.locator("#diff-hunk-pos").text_content(), expected_pos)

        # Unified mode: still 3 change blocks anchored on the first <tr> of each block.
        page.click("#diff-unified-btn")
        page.wait_for_selector("#diff-unified-btn.active")
        self.assertEqual(page.locator('tr[data-change-block="1"]').count(), 3)
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/3")
        for expected_pos in ("1/3", "2/3", "3/3"):
            page.click("#diff-next-btn")
            self.assertEqual(page.locator("#diff-hunk-pos").text_content(), expected_pos)

        # Switch back to Context and verify .patch download keeps @@ header and passes git apply --check.
        page.click("#diff-context-btn")
        page.wait_for_function("() => document.getElementById('diff-context-btn')?.textContent === 'Context'")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        page.wait_for_selector("#diff-next-btn:not([disabled])")
        page.wait_for_selector("#diff-dl-patch-btn:not([disabled])")
        with page.expect_download() as dl_info:
            page.click("#diff-dl-patch-btn")
        patch_path = Path(self._make_temp_dir()) / "one_hunk.patch"
        dl_info.value.save_as(str(patch_path))
        patch_text = patch_path.read_text(encoding="utf-8")
        self.assertIn("@@ ", patch_text)
        apply_dir = Path(self._make_temp_dir())
        (apply_dir / "one_hunk_b.txt").write_bytes((root / "one_hunk_a.txt").read_bytes())
        chk = subprocess.run(["git", "apply", "--check", "-p1", str(patch_path)], cwd=str(apply_dir), capture_output=True, text=True, check=False)
        self.assertEqual(chk.returncode, 0, chk.stderr)
        page.click("#diff-close-btn")
        page.wait_for_selector("#diff-dialog", state="hidden")
        page.click("#bulk-clear-btn")

        # 2. Identical files (total === 0): prev/next buttons disabled and label shows 0/0.
        page.locator('input[aria-label="Select same_a.txt"]').click()
        page.locator('input[aria-label="Select same_b.txt"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open] .card-empty")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/0")
        self.assertTrue(page.locator("#diff-prev-btn").is_disabled())
        self.assertTrue(page.locator("#diff-next-btn").is_disabled())
        page.click("#diff-close-btn")
        page.wait_for_selector("#diff-dialog", state="hidden")
        page.click("#bulk-clear-btn")

        # 2b. Single-change diff in Full mode (total === 1): buttons remain enabled and scroll to the sole block.
        page.locator('input[aria-label="Select single_a.txt"]').click()
        page.locator('input[aria-label="Select single_b.txt"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        page.click("#diff-context-btn")
        page.wait_for_function("() => document.getElementById('diff-context-btn')?.textContent === 'Full'")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        page.wait_for_selector("#diff-next-btn:not([disabled])")
        self.assertEqual(page.locator('tr[data-change-block="1"]').count(), 1)
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/1")
        self.assertFalse(page.locator("#diff-prev-btn").is_disabled())
        self.assertFalse(page.locator("#diff-next-btn").is_disabled())
        page.click("#diff-next-btn")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "1/1")
        self.assertGreater(page.evaluate("() => document.getElementById('diff-body').scrollTop"), 0)
        page.click("#diff-next-btn")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "1/1")
        page.click("#diff-context-btn")
        page.wait_for_function("() => document.getElementById('diff-context-btn')?.textContent === 'Context'")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        page.wait_for_selector("#diff-next-btn:not([disabled])")
        page.click("#diff-close-btn")
        page.wait_for_selector("#diff-dialog", state="hidden")
        page.click("#bulk-clear-btn")

        # 3. Progressive > 500 rows in Full mode: jumping to block 2 auto-renders remaining rows.
        page.locator('input[aria-label="Select long_a.txt"]').click()
        page.locator('input[aria-label="Select long_b.txt"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        page.click("#diff-context-btn")
        page.wait_for_function("() => document.getElementById('diff-context-btn')?.textContent === 'Full'")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        page.wait_for_selector("#diff-next-btn:not([disabled])")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/2")
        self.assertEqual(page.locator('tr[data-change-block="1"]').count(), 1)
        page.click("#diff-next-btn")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "1/2")
        page.click("#diff-next-btn")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "2/2")
        self.assertEqual(page.locator('tr[data-change-block="1"]').count(), 2)
        page.click("#diff-close-btn")
        page.wait_for_selector("#diff-dialog", state="hidden")

        # 4. 360x640 Dark mobile reduced motion + --read-only: auto-Unified, 3 navigable blocks, zero overflow.
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('input[aria-label="Select one_hunk_a.txt"]').click()
        mob.locator('input[aria-label="Select one_hunk_b.txt"]').click()
        mob.click("#bulk-diff-btn")
        mob.wait_for_selector("#diff-dialog[open] .diff-table")
        self.assertTrue(mob.locator("#diff-unified-btn").evaluate("el => el.classList.contains('active')"))
        self.assertEqual(mob.locator('tr[data-change-block="1"]').count(), 3)
        mob.click("#diff-next-btn")
        self.assertEqual(mob.locator("#diff-hunk-pos").text_content(), "1/3")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        self.assertLessEqual(mob.evaluate("() => { const d = document.getElementById('diff-dialog'); return d.scrollWidth - d.clientWidth; }"), 1)

    def test_v233_issue25_diff_loading_and_error_navigation_guard(self) -> None:
        root = self._make_temp_dir()
        lines_a = [f"line {i:03d}" for i in range(1, 61)]
        lines_b3 = list(lines_a)
        lines_b3[4] = "line 005 CHANGED"
        lines_b3[29] = "line 030 CHANGED"
        lines_b3[54] = "line 055 CHANGED"
        lines_b1 = list(lines_a)
        lines_b1[30] = "line 031 CHANGED"
        (root / "da.txt").write_text("\n".join(lines_a) + "\n", encoding="utf-8")
        (root / "db3.txt").write_text("\n".join(lines_b3) + "\n", encoding="utf-8")
        (root / "db1.txt").write_text("\n".join(lines_b1) + "\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(404,))
        self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # Check A: Loading-state '[' / ']' guard while switching Context -> Full.
        page.locator('input[aria-label="Select da.txt"]').click()
        page.locator('input[aria-label="Select db3.txt"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        page.wait_for_function("() => document.getElementById('diff-hunk-pos')?.textContent === '0/3'")
        page.keyboard.press("]")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "1/3")

        held_routes: list = []

        def _hold_full(route) -> None:
            if "context=-1" in route.request.url:
                held_routes.append(route)
            else:
                route.continue_()

        page.route("**/_tfb/api/diff*", _hold_full)
        try:
            page.click("#diff-context-btn")
            page.wait_for_selector("#diff-next-btn[disabled]")
            self.assertFalse(page.locator("#diff-toolbar").is_hidden())
            self.assertTrue(page.locator("#diff-prev-btn").is_disabled())
            self.assertTrue(page.locator("#diff-next-btn").is_disabled())
            page.keyboard.press("]")
            pos_after_next = page.locator("#diff-hunk-pos").text_content()
            page.keyboard.press("[")
            pos_after_prev = page.locator("#diff-hunk-pos").text_content()
            self.assertEqual(pos_after_next, "1/3", "']' must not advance stale diff blocks while loading")
            self.assertEqual(pos_after_prev, "1/3", "'[' must not step stale diff blocks while loading")
        finally:
            for route in held_routes:
                route.continue_()
            held_routes.clear()
            page.unroute("**/_tfb/api/diff*", _hold_full)
        page.wait_for_selector("#diff-next-btn:not([disabled])")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/3")

        # Check B: 404 error-state cleanup resets changedHunks/activeHunkIdx and blocks '[' / ']'.
        page.click("#diff-close-btn")
        page.wait_for_selector("#diff-dialog", state="hidden")
        page.click("#bulk-clear-btn")
        page.locator('input[aria-label="Select da.txt"]').click()
        page.locator('input[aria-label="Select db1.txt"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        page.wait_for_function("() => document.getElementById('diff-hunk-pos')?.textContent === '0/1'")
        page.click("#diff-next-btn")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "1/1")

        (root / "db1.txt").unlink()
        page.click("#diff-reload-btn")
        page.wait_for_selector("#diff-toolbar[hidden]", state="attached")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/0")
        self.assertTrue(page.locator("#diff-prev-btn").is_disabled())
        self.assertTrue(page.locator("#diff-next-btn").is_disabled())
        page.keyboard.press("]")
        self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/0")

        # Check C: Close cleanup prevents stale changedHunks from surviving into the next openDiff().
        page.click("#diff-close-btn")
        page.wait_for_selector("#diff-dialog", state="hidden")
        page.click("#bulk-clear-btn")

        held_init: list = []

        def _hold_init(route) -> None:
            held_init.append(route)

        page.route("**/_tfb/api/diff*", _hold_init)
        try:
            page.locator('input[aria-label="Select da.txt"]').click()
            page.locator('input[aria-label="Select db3.txt"]').click()
            page.click("#bulk-diff-btn")
            page.wait_for_selector("#diff-dialog[open]")
            self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/0")
            page.keyboard.press("]")
            self.assertEqual(page.locator("#diff-hunk-pos").text_content(), "0/0")
        finally:
            for route in held_init:
                route.continue_()
            held_init.clear()
            page.unroute("**/_tfb/api/diff*", _hold_init)
        page.wait_for_function("() => document.getElementById('diff-hunk-pos')?.textContent === '0/3'")

    def test_v234_issue39_backdrop_click_dismissal_clean_protected_dragout_nested_and_reduced_motion(self) -> None:
        png_1x1 = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
            "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
        )
        root = self._make_temp_dir()
        (root / "note.txt").write_text("alpha line\nbeta line\n", encoding="utf-8")
        (root / "other.txt").write_text("alpha line\ngamma line\n", encoding="utf-8")
        (root / "photo.png").write_bytes(png_1x1)
        (root / "blob.bin").write_bytes(b"\x00\x01\x02\x03" * 128)
        (root / "editable.txt").write_text("initial text\n", encoding="utf-8")
        reload_file = root / "reload_me.txt"
        reload_file.write_text("base v1\n", encoding="utf-8")
        (root / "sub_dir").mkdir()

        srv = self._start_bundle_server(root)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        proxy = self._start_delaying_proxy(srv.port)

        def _outside_point(page, dialog_id: str) -> tuple[float, float]:
            rect = page.evaluate(
                """(id) => {
                    const r = document.getElementById(id).getBoundingClientRect();
                    return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, w: r.width, h: r.height };
                }""",
                dialog_id,
            )
            px = max(1.0, rect["left"] / 2.0) if rect["left"] >= 4 else max(1.0, rect["top"] / 2.0)
            py = max(1.0, rect["top"] / 2.0) if rect["top"] >= 4 else max(1.0, rect["left"] / 2.0)
            is_out = (
                px < rect["left"]
                or px > rect["right"]
                or py < rect["top"]
                or py > rect["bottom"]
            )
            self.assertTrue(is_out, f"computed point ({px},{py}) not outside {dialog_id} rect={rect}")
            return (px, py)

        def _center_point(page, selector: str) -> tuple[float, float]:
            rect = page.evaluate(
                """(sel) => {
                    const r = document.querySelector(sel).getBoundingClientRect();
                    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
                }""",
                selector,
            )
            return (rect["x"], rect["y"])

        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Clean text preview -> backdrop click closes
        page.locator('.name-link[title="note.txt"]').dblclick()
        page.wait_for_selector("#preview-dialog[open] pre.preview-code")
        ox, oy = _outside_point(page, "preview-dialog")
        page.mouse.click(ox, oy)
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 2. Image drag-out guard (#23) -> stays open; clean backdrop click -> closes
        page.locator('.name-link[title="photo.png"]').dblclick()
        page.wait_for_selector("#preview-dialog[open] #preview-image")
        page.keyboard.press("+")
        page.keyboard.press("+")
        ix, iy = _center_point(page, ".preview-image-stage")
        iox, ioy = _outside_point(page, "preview-dialog")
        page.mouse.move(ix, iy)
        page.mouse.down()
        page.mouse.move(iox, ioy, steps=4)
        page.mouse.up()
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))
        page.mouse.click(iox, ioy)
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 3. Binary card & Hex mode -> clean backdrop click closes
        page.locator('.name-link[title="blob.bin"]').dblclick()
        page.wait_for_selector("#preview-dialog[open] #preview-binary-card")
        bx, by = _outside_point(page, "preview-dialog")
        page.mouse.click(bx, by)
        page.wait_for_selector("#preview-dialog", state="hidden")

        page.locator('.name-link[title="blob.bin"]').dblclick()
        page.wait_for_selector("#preview-dialog[open] #preview-binary-card")
        page.click("#preview-hex-btn")
        page.wait_for_selector("#preview-dialog[open] .hex-row")
        hx, hy = _outside_point(page, "preview-dialog")
        page.mouse.click(hx, hy)
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 4. Clean Edit mode (zero unsaved edits) -> closes immediately without #confirm-dialog
        page.locator('.name-link[title="note.txt"]').dblclick()
        page.wait_for_selector("#preview-dialog[open] #preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea", state="visible")
        ex, ey = _outside_point(page, "preview-dialog")
        page.mouse.click(ex, ey)
        page.wait_for_selector("#preview-dialog", state="hidden")
        self.assertFalse(page.evaluate("() => document.getElementById('confirm-dialog').open"))

        # 5. Fullscreen skip, non-primary buttons, text drag-out, reverse drag-in, .in-modal toast click, pointercancel
        page.locator('.name-link[title="note.txt"]').dblclick()
        page.wait_for_selector("#preview-dialog[open] pre.preview-code")
        page.keyboard.press("f")
        page.wait_for_selector("#preview-dialog.is-fullscreen")
        page.evaluate(
            """() => {
                const dlg = document.getElementById('preview-dialog');
                for (const [cx, cy] of [[-5, -5], [2, 2]]) {
                    dlg.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, clientX: cx, clientY: cy, pointerType: 'mouse' }));
                    dlg.dispatchEvent(new MouseEvent('click', { bubbles: true, button: 0, clientX: cx, clientY: cy }));
                }
            }"""
        )
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))
        page.keyboard.press("f")
        page.wait_for_function("() => !document.getElementById('preview-dialog').classList.contains('is-fullscreen')")
        self._wait_raf(page, 2)

        nx, ny = _outside_point(page, "preview-dialog")
        page.mouse.click(nx, ny, button="right")
        page.mouse.click(nx, ny, button="middle")
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))

        tx, ty = _center_point(page, "pre.preview-code")
        page.mouse.move(tx, ty)
        page.mouse.down()
        page.mouse.move(nx, ny, steps=3)
        page.mouse.up()
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))

        # Reverse drag-in
        page.mouse.move(nx, ny)
        page.mouse.down()
        page.mouse.move(tx, ty, steps=3)
        page.mouse.up()
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))

        # .in-modal toast click does not close
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        page.click("#preview-sha-copy-btn")
        page.wait_for_selector("#toast-container.in-modal .toast")
        mx, my = _center_point(page, "#toast-container.in-modal .toast")
        page.mouse.click(mx, my)
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))

        # pointercancel resets armed state
        page.evaluate(
            """([cx, cy]) => {
                const dlg = document.getElementById('preview-dialog');
                dlg.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, clientX: cx, clientY: cy, pointerType: 'mouse' }));
                dlg.dispatchEvent(new PointerEvent('pointercancel', { bubbles: true, pointerType: 'mouse' }));
                dlg.dispatchEvent(new MouseEvent('click', { bubbles: true, button: 0, clientX: cx, clientY: cy }));
            }""",
            [nx, ny],
        )
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))

        # Now clean backdrop click closes
        page.mouse.click(nx, ny)
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 6. Protected state: Dirty editor -> shake + badge flash + deduplicated .in-modal warn toast + focus kept
        page.locator('.name-link[title="editable.txt"]').dblclick()
        page.wait_for_selector("#preview-dialog[open] #preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        ta = page.locator("#preview-editor-textarea")
        ta.wait_for(state="visible")
        ta.fill("unsaved draft text\n")
        dx, dy = _outside_point(page, "preview-dialog")
        page.mouse.click(dx, dy)
        page.wait_for_selector("#preview-dialog.is-shaking")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))
        self.assertFalse(page.evaluate("() => document.getElementById('confirm-dialog').open"))
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dirty-badge').classList.contains('is-attention')"))
        toast_check = page.evaluate(
            """() => {
                const tc = document.getElementById('toast-container');
                const warns = Array.from(tc.querySelectorAll('.toast.warn')).map((t) => t.textContent);
                return {
                    inModal: tc.classList.contains('in-modal'),
                    parentId: tc.parentElement ? tc.parentElement.id : '',
                    warns,
                    activeId: document.activeElement ? document.activeElement.id : '',
                };
            }"""
        )
        self.assertTrue(toast_check["inModal"])
        self.assertEqual(toast_check["parentId"], "preview-dialog")
        self.assertEqual(toast_check["warns"], ["Unsaved changes \u2014 save or discard before closing"])
        self.assertEqual(toast_check["activeId"], "preview-editor-textarea")
        self.assertEqual(ta.input_value(), "unsaved draft text\n")

        # Rapid repeated backdrop clicks keep warn toast deduplicated at count === 1
        page.mouse.click(dx, dy)
        page.mouse.click(dx, dy)
        self._wait_raf(page, 2)
        self.assertEqual(page.locator("#toast-container.in-modal .toast.warn").count(), 1)

        # Shake and dirty badge attention auto-clear
        page.wait_for_function("() => !document.getElementById('preview-dialog').classList.contains('is-shaking')", timeout=3000)
        page.wait_for_function("() => !document.getElementById('preview-dirty-badge').classList.contains('is-attention')", timeout=3000)

        # Explicit Close (X) and Escape still route through 3-way #confirm-dialog, and nested confirm ignores backdrop click
        page.click("#preview-close-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.mouse.click(dx, dy)
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('confirm-dialog').open"))
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        # Wait for the queued <dialog> close event (pre-existing openConfirmChoice race in core.js) before reopening.
        self._wait_raf(page, 2)
        page.keyboard.press("Escape")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        self._wait_raf(page, 2)

        # 7. Protected state: Save in flight via _DelayingHttpProxy
        save_started = threading.Event()
        save_release = threading.Event()

        def _hold_save(_m, _t, _rb, _st, _resp):
            save_started.set()
            save_release.wait(timeout=10.0)
            return None

        proxy.clear_rules()
        proxy.add_rule("POST", "/_tfb/api/save", hook=_hold_save)
        try:
            page.click("#preview-save-btn")
            self.assertTrue(save_started.wait(timeout=5.0), "save request did not reach proxy")
            page.wait_for_selector("#preview-save-btn[disabled]")
            page.mouse.click(dx, dy)
            page.wait_for_selector("#preview-dialog.is-shaking")
            self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))
            self.assertFalse(page.evaluate("() => document.getElementById('confirm-dialog').open"))
            warns = page.evaluate("() => Array.from(document.querySelectorAll('#toast-container.in-modal .toast.warn')).map(t => t.textContent)")
            self.assertEqual(warns, ["Save in progress \u2014 please wait"])
            self.assertEqual(page.evaluate("() => document.activeElement?.id || ''"), "preview-editor-textarea")
        finally:
            save_release.set()
            proxy.clear_rules()
        page.wait_for_selector("#preview-editor-textarea", state="detached", timeout=5000)
        page.mouse.click(dx, dy)
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 8. Protected state: Reload in progress via _DelayingHttpProxy
        page.locator('.name-link[title="reload_me.txt"]').dblclick()
        page.wait_for_selector("#preview-dialog[open] #preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        rta = page.locator("#preview-editor-textarea")
        rta.wait_for(state="visible")
        rta.fill("local draft\n")
        reload_file.write_text("external v2\n", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")

        rel_started = threading.Event()
        rel_release = threading.Event()

        def _hold_reload(_m, _t, _rb, _st, _resp):
            rel_started.set()
            rel_release.wait(timeout=10.0)
            return None

        proxy.add_rule("GET", "/_tfb/api/text", hook=_hold_reload)
        try:
            page.click("#confirm-alt-btn")
            self.assertTrue(rel_started.wait(timeout=5.0), "reload request did not reach proxy")
            page.wait_for_selector("#preview-editor-textarea.is-reloading", timeout=3000)
            rx, ry = _outside_point(page, "preview-dialog")
            page.mouse.click(rx, ry)
            page.wait_for_selector("#preview-dialog.is-shaking")
            self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))
            self.assertFalse(page.evaluate("() => document.getElementById('confirm-dialog').open"))
            self.assertTrue(page.evaluate("() => document.getElementById('preview-editor-textarea').readOnly"))
            warns = page.evaluate("() => Array.from(document.querySelectorAll('#toast-container.in-modal .toast.warn')).map(t => t.textContent)")
            self.assertEqual(warns, ["Reload in progress \u2014 wait or click Close"])
        finally:
            rel_release.set()
            proxy.clear_rules()
        page.wait_for_selector("#preview-editor-textarea", state="detached", timeout=5000)
        page.mouse.click(rx, ry)
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 9. #diff-dialog backdrop click (drag-out & fullscreen guarded)
        page.locator('input[aria-label="Select note.txt"]').click()
        page.locator('input[aria-label="Select other.txt"]').click()
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open] .diff-table")
        dfx, dfy = _outside_point(page, "diff-dialog")
        dcx, dcy = _center_point(page, "#diff-body")
        page.mouse.move(dcx, dcy)
        page.mouse.down()
        page.mouse.move(dfx, dfy, steps=3)
        page.mouse.up()
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('diff-dialog').open"))
        page.keyboard.press("f")
        page.wait_for_selector("#diff-dialog.is-fullscreen")
        page.evaluate(
            """() => {
                const dlg = document.getElementById('diff-dialog');
                dlg.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, clientX: -5, clientY: -5, pointerType: 'mouse' }));
                dlg.dispatchEvent(new MouseEvent('click', { bubbles: true, button: 0, clientX: -5, clientY: -5 }));
            }"""
        )
        self.assertTrue(page.evaluate("() => document.getElementById('diff-dialog').open"))
        page.keyboard.press("f")
        page.wait_for_function("() => !document.getElementById('diff-dialog').classList.contains('is-fullscreen')")
        self._wait_raf(page, 2)
        dfx, dfy = _outside_point(page, "diff-dialog")
        page.mouse.click(dfx, dfy)
        page.wait_for_selector("#diff-dialog", state="hidden")
        page.click("#bulk-clear-btn")

        # 10. #help-dialog backdrop click (inside click & drag-out guarded)
        page.click("#help-btn")
        page.wait_for_selector("#help-dialog[open]")
        hcx, hcy = _center_point(page, "#help-dialog .modal-body")
        hox, hoy = _outside_point(page, "help-dialog")
        page.mouse.click(hcx, hcy)
        self.assertTrue(page.evaluate("() => document.getElementById('help-dialog').open"))
        page.mouse.move(hcx, hcy)
        page.mouse.down()
        page.mouse.move(hox, hoy, steps=3)
        page.mouse.up()
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('help-dialog').open"))
        page.mouse.click(hox, hoy)
        page.wait_for_selector("#help-dialog", state="hidden")

        # 11. #prompt-dialog, #picker-dialog, and #confirm-dialog remain immune to backdrop clicks
        page.click("#new-folder-btn")
        page.wait_for_selector("#prompt-dialog[open]")
        px, py = _outside_point(page, "prompt-dialog")
        page.mouse.click(px, py)
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('prompt-dialog').open"))
        page.click("#prompt-cancel-btn")
        page.wait_for_selector("#prompt-dialog", state="hidden")

        page.locator('input[aria-label="Select note.txt"]').click()
        page.click("#bulk-move-btn")
        page.wait_for_selector("#picker-dialog[open]")
        pkx, pky = _outside_point(page, "picker-dialog")
        page.mouse.click(pkx, pky)
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('picker-dialog').open"))
        page.click("#picker-cancel-btn")
        page.wait_for_selector("#picker-dialog", state="hidden")

        page.click("#bulk-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        cfx, cfy = _outside_point(page, "confirm-dialog")
        page.mouse.click(cfx, cfy)
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('confirm-dialog').open"))
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        page.click("#bulk-clear-btn")

        # 12. Reduced motion + Dark theme static var(--warn) ring
        rm_page = self._open_page(viewport=(1280, 800), color_scheme="dark", reduced_motion="reduce")
        rm_page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(rm_page)
        rm_page.locator('.name-link[title="editable.txt"]').dblclick()
        rm_page.wait_for_selector("#preview-dialog[open] #preview-edit-btn:not([hidden])")
        rm_page.click("#preview-edit-btn")
        rm_ta = rm_page.locator("#preview-editor-textarea")
        rm_ta.wait_for(state="visible")
        rm_ta.fill("reduced motion dirty\n")
        rmx, rmy = _outside_point(rm_page, "preview-dialog")
        rm_page.mouse.click(rmx, rmy)
        rm_page.wait_for_selector("#preview-dialog.is-shaking")
        rm_style = rm_page.evaluate(
            """() => {
                const dlg = document.getElementById('preview-dialog');
                const probe = document.createElement('span');
                probe.style.color = 'var(--warn)';
                document.body.appendChild(probe);
                const warnRgb = getComputedStyle(probe).color;
                probe.remove();
                const cs = getComputedStyle(dlg);
                return { anim: cs.animationName, borderColor: cs.borderColor, boxShadow: cs.boxShadow, warnRgb };
            }"""
        )
        self.assertEqual(rm_style["anim"], "none")
        self.assertEqual(rm_style["borderColor"], rm_style["warnRgb"])
        self.assertNotEqual(rm_style["boxShadow"], "none")
        self.assertEqual(rm_page.locator("#toast-container.in-modal .toast.warn").count(), 1)
        rm_page.wait_for_function("() => !document.getElementById('preview-dialog').classList.contains('is-shaking')", timeout=3000)

        # 13. Mobile 360x740 Dark --read-only
        mob = self._open_page(viewport=(360, 740), color_scheme="dark")
        mob.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('.name-link[title="note.txt"]').dblclick()
        mob.wait_for_selector("#preview-dialog[open] pre.preview-code")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        mpx, mpy = _outside_point(mob, "preview-dialog")
        mob.mouse.click(mpx, mpy)
        mob.wait_for_selector("#preview-dialog", state="hidden")

        mob.locator('input[aria-label="Select note.txt"]').click()
        mob.locator('input[aria-label="Select other.txt"]').click()
        mob.click("#bulk-diff-btn")
        mob.wait_for_selector("#diff-dialog[open] .diff-table")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        mdx, mdy = _outside_point(mob, "diff-dialog")
        mob.mouse.click(mdx, mdy)
        mob.wait_for_selector("#diff-dialog", state="hidden")

        mob.click("#help-btn")
        mob.wait_for_selector("#help-dialog[open]")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        mhx, mhy = _outside_point(mob, "help-dialog")
        mob.mouse.click(mhx, mhy)
        mob.wait_for_selector("#help-dialog", state="hidden")

    def test_v234_issue40_diff_toolbar_zero_horizontal_shift_desktop_mobile_and_themes(self) -> None:
        root = self._make_temp_dir()
        base = [f"line {i:02d}" for i in range(1, 31)]
        mod = list(base)
        mod[2] = "line 03 CHANGED_A"
        mod[14] = "line 15 CHANGED_B"
        mod[26] = "line 27 CHANGED_C"
        (root / "a.txt").write_text("\n".join(base) + "\n", encoding="utf-8")
        (root / "b.txt").write_text("\n".join(mod) + "\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        controls = (
            "#diff-split-btn",
            "#diff-unified-btn",
            "#diff-context-btn",
            "#diff-wrap-btn",
            "#diff-ws-btn",
            "#diff-prev-btn",
            "#diff-hunk-pos",
            "#diff-next-btn",
            "#diff-copy-patch-btn",
            "#diff-dl-patch-btn",
        )

        def _snapshot(page) -> dict[str, dict[str, float]]:
            return page.evaluate(
                """(sels) => {
                    const out = {};
                    for (const s of sels) {
                        const el = document.querySelector(s);
                        if (!el || el.hidden) continue;
                        const r = el.getBoundingClientRect();
                        out[s] = { x: r.x, y: r.y, width: r.width };
                    }
                    return out;
                }""",
                list(controls),
            )

        def _assert_no_shift(before: dict, after: dict, keys, ctx: str) -> None:
            for k in keys:
                self.assertIn(k, before, f"{ctx}: missing before {k}")
                self.assertIn(k, after, f"{ctx}: missing after {k}")
                for field in ("x", "y", "width"):
                    self.assertLessEqual(
                        abs(before[k][field] - after[k][field]),
                        0.5,
                        f"{ctx} {k}.{field}: {before[k]} -> {after[k]}",
                    )

        for label, url, vp, scheme, is_mobile in (
            ("1280-light", srv.base_url, (1280, 800), "light", False),
            ("1280-dark", srv.base_url, (1280, 800), "dark", False),
            ("360-dark-ro", ro_srv.base_url, (360, 740), "dark", True),
        ):
            with self.subTest(env=label):
                page = self._open_page(viewport=vp, color_scheme=scheme)
                page.goto(f"{url}/", wait_until="networkidle")
                self._wait_ready(page)
                page.locator('input[aria-label="Select a.txt"]').click()
                page.locator('input[aria-label="Select b.txt"]').click()
                page.click("#bulk-diff-btn")
                page.wait_for_selector("#diff-dialog[open] .diff-table")
                page.wait_for_selector("#diff-next-btn:not([disabled])")
                self._wait_raf(page, 2)

                css_info = page.evaluate(
                    """() => ({
                        ctxMin: getComputedStyle(document.getElementById('diff-context-btn')).minWidth,
                        wrapMin: getComputedStyle(document.getElementById('diff-wrap-btn')).minWidth,
                        hunkFvn: getComputedStyle(document.getElementById('diff-hunk-pos')).fontVariantNumeric,
                    })"""
                )
                self.assertEqual(css_info["ctxMin"], "76px")
                self.assertEqual(css_info["wrapMin"], "96px")
                self.assertIn("tabular-nums", css_info["hunkFvn"])

                snap0 = _snapshot(page)

                # Toggle Context -> Full -> Context
                page.click("#diff-context-btn")
                page.wait_for_function("() => document.getElementById('diff-context-btn')?.textContent === 'Full'")
                page.wait_for_selector("#diff-next-btn:not([disabled])")
                self._wait_raf(page, 2)
                _assert_no_shift(snap0, _snapshot(page), controls, f"{label}:Full")

                page.click("#diff-context-btn")
                page.wait_for_function("() => document.getElementById('diff-context-btn')?.textContent === 'Context'")
                page.wait_for_selector("#diff-next-btn:not([disabled])")
                self._wait_raf(page, 2)
                _assert_no_shift(snap0, _snapshot(page), controls, f"{label}:Context-back")

                # Toggle Wrap: On -> Off -> On
                page.click("#diff-wrap-btn")
                page.wait_for_function("() => document.getElementById('diff-wrap-btn')?.textContent === 'Wrap: Off'")
                self._wait_raf(page, 2)
                _assert_no_shift(snap0, _snapshot(page), controls, f"{label}:Wrap-Off")

                page.click("#diff-wrap-btn")
                page.wait_for_function("() => document.getElementById('diff-wrap-btn')?.textContent === 'Wrap: On'")
                self._wait_raf(page, 2)
                _assert_no_shift(snap0, _snapshot(page), controls, f"{label}:Wrap-On-back")

                # Step hunk counter 0/3 -> 1/3 -> 2/3 -> 3/3
                for exp_pos in ("1/3", "2/3", "3/3"):
                    page.click("#diff-next-btn")
                    self.assertEqual(page.locator("#diff-hunk-pos").text_content(), exp_pos)
                    self._wait_raf(page, 2)
                    _assert_no_shift(
                        snap0,
                        _snapshot(page),
                        ("#diff-next-btn", "#diff-copy-patch-btn", "#diff-dl-patch-btn"),
                        f"{label}:pos-{exp_pos}",
                    )

                if is_mobile:
                    self.assertLessEqual(page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
                    self.assertLessEqual(
                        page.evaluate("() => { const d = document.getElementById('diff-dialog'); return d.scrollWidth - d.clientWidth; }"),
                        1,
                    )

    def test_v240_wave2_issue44_issue45_checksums_get_info_files_folders_and_readonly(self) -> None:
        import hashlib

        root = self._make_temp_dir()
        hello_bytes = b"hello wave2 checksums\n"
        hello_p = root / "hello.txt"
        hello_p.write_bytes(hello_bytes)
        pic_p = root / "pic.gif"
        pic_p.write_bytes(b"GIF89a\x04\x00\x03\x00" + b"\x00" * 8)
        nested = root / "nested"
        nested.mkdir()
        (nested / "one.bin").write_bytes(b"1234")
        (nested / "sub").mkdir()
        (nested / "sub" / "two.bin").write_bytes(b"567890")
        (nested / "link.txt").symlink_to(hello_p)
        (root / "in_link.txt").symlink_to(hello_p)

        outside_dir = self._make_temp_dir()
        outside_file = outside_dir / "ext_secret.txt"
        outside_file.write_bytes(b"do-not-leak")
        (root / "esc_link.txt").symlink_to(outside_file)

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")

        chk_requests: list[str] = []
        ds_requests: list[str] = []
        legacy_requests: list[str] = []
        page.on("request", lambda req: (
            chk_requests.append(req.url) if "/_tfb/api/checksum" in req.url else None,
            ds_requests.append(req.url) if "/_tfb/api/directory-summary" in req.url else None,
            legacy_requests.append(req.url) if ("/_tfb/api/stat" in req.url or "/_tfb/api/dir-stats" in req.url) else None,
        ))

        page.goto(proxy.base_url + "/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Preview #preview-sha-bar (#44): shared icon toggle + lazy open (0 reqs) + 0px shift + compute-on-copy + cache
        page.dblclick('tr[data-path="/hello.txt"]')
        page.wait_for_selector("#preview-dialog[open]")
        page.wait_for_selector("#preview-body pre, #preview-body code")
        self._wait_raf(page, 2)
        sha_btn_meta = page.evaluate(
            """() => {
                const b = document.getElementById('preview-sha-btn');
                return {
                    pressed: b.getAttribute('aria-pressed'),
                    ariaLabel: b.getAttribute('aria-label'),
                    hasSvg: Boolean(b.querySelector('svg')),
                    text: (b.textContent || '').trim(),
                };
            }"""
        )
        self.assertEqual(sha_btn_meta, {"pressed": "false", "ariaLabel": "Show checksum", "hasSvg": True, "text": ""})
        body_rect_before = page.evaluate(
            "() => { const r = document.getElementById('preview-body').getBoundingClientRect(); return { y: r.y, h: r.height }; }"
        )

        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        self._wait_raf(page, 2)
        self.assertEqual(page.locator("#preview-sha-btn").get_attribute("aria-pressed"), "true")
        self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute SHA-256")
        self.assertEqual(len(chk_requests), 0)
        body_rect_after = page.evaluate(
            "() => { const r = document.getElementById('preview-body').getBoundingClientRect(); return { y: r.y, h: r.height }; }"
        )
        self.assertEqual(body_rect_before, body_rect_after)

        copy_w_before = page.locator("#preview-sha-copy-btn").bounding_box()["width"]
        exp_sha256 = hashlib.sha256(hello_bytes).hexdigest()
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha256)
        page.wait_for_selector("#preview-dialog #toast-container.in-modal .toast")
        self.assertTrue(page.locator("#preview-sha-copy-btn").evaluate("el => el.classList.contains('is-copied')"))
        copy_w_after = page.locator("#preview-sha-copy-btn").bounding_box()["width"]
        self.assertEqual(copy_w_before, copy_w_after)
        self.assertEqual(len(chk_requests), 1)

        # Switch to MD5 (lazy 0 reqs -> Copy 1 req) -> BLAKE2b (lazy 0 reqs -> Copy 1 req) -> back to MD5 & SHA-256 (cache hit!)
        exp_md5 = hashlib.md5(hello_bytes).hexdigest()
        exp_b2b = hashlib.blake2b(hello_bytes).hexdigest()
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="md5"]')
        self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute MD5")
        self.assertEqual(len(chk_requests), 1)
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_md5)
        self.assertEqual(len(chk_requests), 2)

        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="blake2b"]')
        self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute BLAKE2b")
        self.assertEqual(len(chk_requests), 2)
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_b2b)
        self.assertEqual(len(chk_requests), 3)

        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="md5"]')
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_md5)
        self.assertEqual(len(chk_requests), 3)

        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="sha256"]')
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha256)
        self.assertEqual(len(chk_requests), 3)

        # Copy button emits .in-modal toast inside #preview-dialog
        page.click("#preview-sha-copy-btn")
        page.wait_for_selector("#preview-dialog #toast-container.in-modal .toast")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 2. Context menu labels & Checksum flyout submenu (menuitemradio, default checked) copies from cache without opening Get Info
        chk_before_sub = len(chk_requests)
        page.click('tr[data-path="/hello.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        menu_texts = page.evaluate(
            "() => Array.from(document.querySelectorAll('#row-menu > button, #row-menu > a')).map(el => el.textContent.trim())"
        )
        self.assertIn("Checksum", menu_texts)
        self.assertIn("Get Info", menu_texts)
        self.assertNotIn("SHA-256 checksum", menu_texts)
        self.assertEqual(menu_texts.index("Checksum"), menu_texts.index("Get Info") + 1)

        page.locator("#row-checksum-trigger").hover()
        page.wait_for_selector("#row-submenu:not([hidden])")
        sub_roles = page.evaluate(
            """() => Array.from(document.querySelectorAll('#row-submenu [data-algo]')).map(el => ({
                algo: el.dataset.algo,
                role: el.getAttribute('role'),
                checked: el.getAttribute('aria-checked'),
            }))"""
        )
        self.assertEqual(len(sub_roles), 7)
        self.assertTrue(all(r["role"] == "menuitemradio" for r in sub_roles), sub_roles)
        self.assertEqual([r["algo"] for r in sub_roles if r["checked"] == "true"], ["sha256"])
        page.click('#row-submenu [data-algo="sha256"]')
        page.wait_for_function(
            "(prefix) => (document.getElementById('toast-container')?.textContent || '').includes(prefix)",
            arg=f"SHA-256 copied: {exp_sha256[:16]}",
        )
        self.assertFalse(page.evaluate("() => document.getElementById('preview-dialog').open"))
        chk_after_sub1 = len(chk_requests)
        self.assertEqual(chk_after_sub1, chk_before_sub)
        page.click('tr[data-path="/hello.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator("#row-checksum-trigger").hover()
        page.wait_for_selector("#row-submenu:not([hidden])")
        page.click('#row-submenu [data-algo="sha256"]')
        page.wait_for_function(
            "(prefix) => (document.getElementById('toast-container')?.textContent || '').includes(prefix)",
            arg=f"SHA-256 copied: {exp_sha256[:16]}",
        )
        self.assertEqual(len(chk_requests), chk_after_sub1)
        self.assertFalse(page.evaluate("() => document.getElementById('preview-dialog').open"))

        # 3. Get Info on pic.gif (shared #preview-sha-btn visible, no bottom checksum section, lazy bar offset, SHA-512, lazy Preview tab)
        chk_before_pic = len(chk_requests)
        page.click('tr[data-path="/pic.gif"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #info-refresh-btn")
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => !document.getElementById('preview-sha-btn').hidden"))
        self.assertEqual(page.locator("#info-checksum-calc-btn").count(), 0)
        self.assertEqual(len(chk_requests), chk_before_pic)
        pic_info_text = page.locator("#preview-info-body").text_content() or ""
        self.assertIn("4 \u00d7 3 px", pic_info_text)
        self.assertIn("UTC", pic_info_text)
        self.assertIn("Permissions", pic_info_text)

        page.locator('#preview-info-body button[aria-label="Copy Name"]').click()
        page.wait_for_selector("#preview-dialog #toast-container.in-modal .toast")

        exp_sha512 = hashlib.sha512(pic_p.read_bytes()).hexdigest()
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        self._wait_raf(page, 2)
        self.assertEqual(len(chk_requests), chk_before_pic)
        offset_ok = page.evaluate(
            """() => {
                const dlg = document.getElementById('preview-dialog');
                const bar = document.getElementById('preview-sha-bar').getBoundingClientRect();
                const head = document.querySelector('#preview-info-body .info-header-bar').getBoundingClientRect();
                return { hasCls: dlg.classList.contains('has-sha-bar'), barBottom: bar.bottom, headTop: head.top };
            }"""
        )
        self.assertTrue(offset_ok["hasCls"], offset_ok)
        self.assertLessEqual(offset_ok["barBottom"], offset_ok["headTop"] + 1, offset_ok)
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="sha512"]')
        self.assertEqual(len(chk_requests), chk_before_pic)
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha512)
        page.wait_for_selector("#preview-dialog #toast-container.in-modal .toast")

        # Switch to Preview tab lazily mounts image
        page.click("#preview-tab-preview")
        page.wait_for_selector("#preview-body img")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 4. External edit + #info-refresh-btn refreshes metadata and keeps #preview-sha-bar open lazily
        page.click('tr[data-path="/hello.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #info-refresh-btn")
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha256)
        chk_before_refresh = len(chk_requests)
        updated_bytes = b"hello wave2 checksums UPDATED!\n"
        hello_p.write_bytes(updated_bytes)
        page.click("#info-refresh-btn")
        page.wait_for_function(
            "(expSize) => (document.getElementById('preview-info-body')?.textContent || '').includes(expSize)",
            arg=f"{len(updated_bytes)} bytes",
        )
        self.assertFalse(page.evaluate("() => document.getElementById('preview-sha-bar').hidden"))
        self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute SHA-256")
        self.assertEqual(len(chk_requests), chk_before_refresh)
        page.click("#preview-sha-copy-btn")
        page.wait_for_function(
            "(exp) => document.getElementById('preview-sha-value')?.textContent === exp",
            arg=hashlib.sha256(updated_bytes).hexdigest(),
        )
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 5. In-root symlink shows relative target; escaped symlink hides host path and omits Get Info in menu
        page.click('tr[data-path="/in_link.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #info-refresh-btn")
        self.assertIn("/hello.txt", page.locator("#preview-info-body").text_content() or "")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        import json as _json
        esc_stat_raw = page.evaluate("() => fetch('/_tfb/api/entry-info?path=/esc_link.txt').then(r => r.text())")
        self.assertNotIn(str(outside_dir), esc_stat_raw)
        self.assertNotIn("ext_secret.txt", esc_stat_raw)
        esc_stat_obj = _json.loads(esc_stat_raw)
        self.assertIs(esc_stat_obj["escaped"], True)
        self.assertIsNone(esc_stat_obj["symlink_target"])
        page.click('tr[data-path="/esc_link.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        esc_menu = page.evaluate(
            "() => Array.from(document.querySelectorAll('#row-menu > button, #row-menu > a')).map(el => el.textContent.trim())"
        )
        for hidden_action in ("Get Info", "Preview", "Checksum"):
            self.assertNotIn(hidden_action, esc_menu, esc_menu)
        page.keyboard.press("Escape")
        page.wait_for_function("() => document.getElementById('row-menu').hidden")

        # 6. Folder Get Info & cancellable directory-summary via _DelayingHttpProxy
        page.click('tr[data-path="/nested"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #info-dirstats-calc-btn")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-tab-preview').hidden"))
        self.assertTrue(page.evaluate("() => document.getElementById('preview-sha-btn').hidden"))
        dl_meta = page.evaluate(
            """() => {
                const a = document.getElementById('preview-download-link');
                const more = document.getElementById('preview-download-more-btn');
                return {
                    isPrimary: a.classList.contains('primary'),
                    ariaLabel: a.getAttribute('aria-label'),
                    href: a.getAttribute('href'),
                    moreHidden: more.hidden,
                };
            }"""
        )
        self.assertFalse(dl_meta["isPrimary"])
        self.assertEqual(dl_meta["ariaLabel"], "Download folder as ZIP")
        self.assertTrue(str(dl_meta["href"]).endswith("?format=zip"), dl_meta)
        self.assertFalse(dl_meta["moreHidden"])
        self.assertEqual(len(ds_requests), 0)

        proxy.add_rule("GET", "/_tfb/api/directory-summary", delay=2.5)
        page.click("#info-dirstats-calc-btn")
        page.wait_for_selector("#info-dirstats-cancel-btn:not([hidden])")
        page.click("#info-dirstats-cancel-btn")
        page.wait_for_function(
            "() => (document.getElementById('preview-info-body')?.textContent || '').includes('Calculation canceled.')"
        )
        proxy.clear_rules()

        page.click("#info-dirstats-calc-btn")
        page.wait_for_selector("#info-dirstats-result")
        ds_text = page.locator("#info-dirstats-result").text_content() or ""
        self.assertIn("10 B", ds_text)
        self.assertIn("2", ds_text)
        self.assertIn("1", ds_text)
        self.assertEqual(legacy_requests, [], f"unexpected legacy route requests: {legacy_requests}")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 7. --read-only + 360x740 mobile + Dark + prefers-reduced-motion (folder + file with #preview-sha-bar open)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        mob = self._open_page(viewport=(360, 740), color_scheme="dark", reduced_motion="reduce")
        mob.goto(ro_srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.click('tr[data-path="/nested"] .row-btn[aria-haspopup="menu"]')
        mob.wait_for_selector("#row-menu:not([hidden])")
        mob.locator('#row-menu > button:has-text("Get Info")').click()
        mob.wait_for_selector("#preview-dialog[open] #info-dirstats-calc-btn")
        self.assertTrue(mob.evaluate("() => document.getElementById('preview-delete-btn').hidden"))
        mob.click("#info-dirstats-calc-btn")
        mob.wait_for_selector("#info-dirstats-result")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        self.assertLessEqual(
            mob.evaluate("() => { const d = document.getElementById('preview-dialog'); return d.scrollWidth - d.clientWidth; }"),
            1,
        )
        mob.click("#preview-close-btn")
        mob.wait_for_function("() => !document.getElementById('preview-dialog').open")

        mob.click('tr[data-path="/hello.txt"] .row-btn[aria-haspopup="menu"]')
        mob.wait_for_selector("#row-menu:not([hidden])")
        mob.locator('#row-menu > button:has-text("Get Info")').click()
        mob.wait_for_selector("#preview-dialog[open] #info-refresh-btn")
        self.assertTrue(mob.evaluate("() => document.getElementById('preview-delete-btn').hidden"))
        mob.click("#preview-sha-btn")
        mob.wait_for_selector("#preview-sha-bar:not([hidden])")
        self._wait_raf(mob, 2)
        mob_offset = mob.evaluate(
            """() => {
                const bar = document.getElementById('preview-sha-bar').getBoundingClientRect();
                const head = document.querySelector('#preview-info-body .info-header-bar').getBoundingClientRect();
                const ref = document.getElementById('info-refresh-btn').getBoundingClientRect();
                return {
                    overflow: document.documentElement.scrollWidth - window.innerWidth,
                    dlgOverflow: document.getElementById('preview-dialog').scrollWidth - document.getElementById('preview-dialog').clientWidth,
                    barBottom: bar.bottom,
                    headTop: head.top,
                    refTop: ref.top,
                };
            }"""
        )
        self.assertLessEqual(mob_offset["overflow"], 0, mob_offset)
        self.assertLessEqual(mob_offset["dlgOverflow"], 1, mob_offset)
        self.assertLessEqual(mob_offset["barBottom"], mob_offset["headTop"] + 1, mob_offset)
        self.assertLessEqual(mob_offset["barBottom"], mob_offset["refTop"] + 1, mob_offset)
        mob.mouse.move(10, 10)
        mob.mouse.down()
        mob.mouse.up()
        mob.wait_for_function("() => !document.getElementById('preview-dialog').open")

    def test_v240_wave2_defect_get_info_stale_after_gallery_switch_and_editor_save(self) -> None:
        import hashlib

        root = self._make_temp_dir()
        (root / "a_first.gif").write_bytes(b"GIF89a\x02\x00\x02\x00" + b"\x00" * 8)
        (root / "b_second.gif").write_bytes(b"GIF89a\x06\x00\x04\x00" + b"\x00" * 8)
        before_bytes = b"before-save\n"
        after_bytes = b"after-save-longer-content\n"
        (root / "editable.txt").write_bytes(before_bytes)

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(page)

        # Part A: Gallery switch must reset Get Info state for the new image
        page.dblclick('tr[data-path="/a_first.gif"]')
        page.wait_for_selector("#preview-dialog[open] #preview-img-next")
        page.click("#preview-tab-info")
        page.wait_for_function(
            "() => (document.getElementById('preview-info-body')?.textContent || '').includes('2 \u00d7 2 px')"
        )
        page.click("#preview-tab-preview")
        page.wait_for_selector("#preview-img-next")
        page.click("#preview-img-next")
        page.wait_for_function(
            "() => (document.getElementById('preview-title')?.textContent || '') === 'b_second.gif'"
        )
        page.click("#preview-tab-info")
        page.wait_for_selector("#preview-info-body .info-header-name")
        self._wait_raf(page, 4)
        info_after_gallery = page.locator("#preview-info-body").text_content() or ""
        info_name = page.locator("#preview-info-body .info-header-name").text_content() or ""
        self.assertEqual(
            info_name,
            "b_second.gif",
            f"DEF-v2.4.0-01 Part A: Get Info stayed stale after Gallery switch (got {info_name!r}): {info_after_gallery!r}",
        )
        self.assertIn("6 \u00d7 4 px", info_after_gallery)
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Part B: In-modal editor Save must invalidate cached Get Info stat & shared checksum
        page.dblclick('tr[data-path="/editable.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-edit-btn:not([hidden])")
        page.click("#preview-tab-info")
        page.wait_for_selector("#preview-sha-btn:not([hidden])")
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        page.click("#preview-sha-copy-btn")
        before_sha = hashlib.sha256(before_bytes).hexdigest()
        after_sha = hashlib.sha256(after_bytes).hexdigest()
        page.wait_for_function(
            "(exp) => document.getElementById('preview-sha-value')?.textContent === exp",
            arg=before_sha,
        )
        page.click("#preview-tab-preview")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        page.fill("#preview-editor-textarea", after_bytes.decode("utf-8"))
        page.click("#preview-save-btn")
        page.wait_for_function(
            "() => (document.getElementById('toast-container')?.textContent || '').includes('Saved editable.txt')"
        )
        self.assertTrue(page.evaluate("() => document.getElementById('preview-sha-bar').hidden"))
        page.click("#preview-tab-info")
        page.wait_for_selector("#preview-info-body .info-header-name")
        self._wait_raf(page, 4)
        info_after_save = page.locator("#preview-info-body").text_content() or ""
        self.assertIn(
            f"{len(after_bytes)} bytes",
            info_after_save,
            f"DEF-v2.4.0-01 Part B: Get Info stayed stale after editor Save: {info_after_save!r}",
        )
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        stale_sha = page.locator("#preview-sha-value").text_content() or ""
        self.assertNotEqual(stale_sha, before_sha)
        self.assertEqual(stale_sha, "Click Copy to compute SHA-256")
        page.click("#preview-sha-copy-btn")
        page.wait_for_function(
            "(exp) => document.getElementById('preview-sha-value')?.textContent === exp",
            arg=after_sha,
        )

    def test_v240_wave2_defect_preview_notice_preserved_across_get_info_tab_switch(self) -> None:
        root = self._make_temp_dir()
        (root / "mixed.txt").write_bytes(b"line1\r\nline2\n")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(page)

        page.dblclick('tr[data-path="/mixed.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-notice:not([hidden])")
        self.assertIn("Mixed line endings", page.locator("#preview-notice").text_content() or "")

        page.click("#preview-tab-info")
        page.wait_for_selector("#preview-info-body .info-header-name")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-notice').hidden"))

        page.click("#preview-tab-preview")
        self._wait_raf(page, 3)
        notice_hidden = page.evaluate("() => document.getElementById('preview-notice').hidden")
        notice_text = page.locator("#preview-notice").text_content() or ""
        self.assertFalse(
            notice_hidden,
            f"DEF-v2.4.0-03: #preview-notice stayed hidden after switching Get Info -> Preview (text={notice_text!r})",
        )
        self.assertIn("Mixed line endings", notice_text)

    def test_v240_wave2_fix_post_save_meta_sha_reset_and_idempotent_notice_tabs(self) -> None:
        import hashlib

        root = self._make_temp_dir()
        before_bytes = b"short\n"
        after_text = "updated-longer-text-body\n"
        after_bytes = after_text.encode("utf-8")
        (root / "doc.txt").write_bytes(before_bytes)
        (root / "mixed.txt").write_bytes(b"a\r\nb\n")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(page)

        # Part A: post-save #preview-meta update, #preview-sha-bar hide/algo reset, and cache invalidation
        page.dblclick('tr[data-path="/doc.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn")
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-algo-trigger")
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="md5"]')
        self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute MD5")
        page.click("#preview-sha-copy-btn")
        page.wait_for_function(
            "(exp) => document.getElementById('preview-sha-value')?.textContent === exp",
            arg=hashlib.md5(before_bytes).hexdigest(),
        )

        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        page.fill("#preview-editor-textarea", after_text)
        page.click("#preview-save-btn")
        page.wait_for_function(
            "() => (document.getElementById('toast-container')?.textContent || '').includes('Saved doc.txt')"
        )
        self._wait_raf(page, 2)
        preview_meta = page.locator("#preview-meta").text_content() or ""
        self.assertIn("25 B", preview_meta, preview_meta)
        self.assertNotIn("6 B", preview_meta, preview_meta)
        self.assertTrue(page.evaluate("() => document.getElementById('preview-sha-bar').hidden"))
        self.assertEqual(
            page.evaluate("() => document.getElementById('preview-sha-algo-dropdown').dataset.value"),
            "sha256",
        )

        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute SHA-256")
        page.click("#preview-sha-copy-btn")
        page.wait_for_function(
            "(exp) => document.getElementById('preview-sha-value')?.textContent === exp",
            arg=hashlib.sha256(after_bytes).hexdigest(),
        )
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="md5"]')
        self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute MD5")
        page.click("#preview-sha-copy-btn")
        page.wait_for_function(
            "(exp) => document.getElementById('preview-sha-value')?.textContent === exp",
            arg=hashlib.md5(after_bytes).hexdigest(),
        )
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Part B: repeated Get Info tab click preserves #preview-notice across round-trips
        page.dblclick('tr[data-path="/mixed.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-notice:not([hidden])")
        self.assertIn("Mixed line endings", page.locator("#preview-notice").text_content() or "")

        page.click("#preview-tab-info")
        page.wait_for_selector("#preview-info-body .info-header-name")
        self.assertEqual(
            page.evaluate("() => getComputedStyle(document.getElementById('preview-notice')).display"),
            "none",
        )
        page.click("#preview-tab-info")
        self._wait_raf(page, 2)
        page.click("#preview-tab-preview")
        self._wait_raf(page, 2)
        self.assertFalse(page.evaluate("() => document.getElementById('preview-notice').hidden"))
        self.assertIn("Mixed line endings", page.locator("#preview-notice").text_content() or "")

        page.click("#preview-tab-info")
        page.wait_for_selector("#preview-info-body .info-header-name")
        page.click("#preview-tab-preview")
        self._wait_raf(page, 2)
        self.assertFalse(page.evaluate("() => document.getElementById('preview-notice').hidden"))
        self.assertIn("Mixed line endings", page.locator("#preview-notice").text_content() or "")

    def test_v240_wave2_checksum_submenus_split_button_auto_dropup_and_network_error_e2e(self) -> None:
        import hashlib
        import os

        root = self._make_temp_dir()
        alpha_bytes = b"alpha submenu split-button payload\n"
        alpha_p = root / "alpha.txt"
        alpha_p.write_bytes(alpha_bytes)
        (root / "sym_alpha.txt").symlink_to(alpha_p)
        (root / "img1.gif").write_bytes(b"GIF89a\x03\x00\x02\x00" + b"\x00" * 8)
        (root / "img2.gif").write_bytes(b"GIF89a\x05\x00\x04\x00" + b"\x00" * 8)
        (root / "folder").mkdir()
        (root / "folder" / "inner.txt").write_bytes(b"hi")

        direct_fifo = root / "direct.fifo"
        os.mkfifo(direct_fifo)
        link_fifo = root / "link_fifo.txt"
        link_fifo.symlink_to(direct_fifo)

        def _unblock_fifo() -> None:
            try:
                wfd = os.open(str(direct_fifo), os.O_WRONLY | os.O_NONBLOCK)
            except OSError as exc:
                _ = exc
                return
            os.close(wfd)

        self.addCleanup(_unblock_fifo)

        (root / "broken_link").symlink_to("/nonexistent/wave2_missing_target")
        outside_dir = self._make_temp_dir()
        outside_file = outside_dir / "outside_secret.txt"
        outside_file.write_bytes(b"secret")
        (root / "esc_link").symlink_to(outside_file)

        exp_blake2s = hashlib.blake2s(alpha_bytes).hexdigest()
        exp_sha1 = hashlib.sha1(alpha_bytes).hexdigest()
        exp_sha256 = hashlib.sha256(alpha_bytes).hexdigest()
        exp_sha384 = hashlib.sha384((root / "img1.gif").read_bytes()).hexdigest()

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")

        chk_reqs: list[str] = []
        page.on("request", lambda req: chk_reqs.append(req.url) if "/_tfb/api/checksum" in req.url else None)

        page.goto(proxy.base_url + "/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Checksum submenu gating: regular file & symlink-to-regular include it directly below Get Info
        for reg_path in ("/alpha.txt", "/sym_alpha.txt"):
            page.click(f'tr[data-path="{reg_path}"] .row-btn[aria-haspopup="menu"]')
            page.wait_for_selector("#row-menu:not([hidden])")
            items = page.evaluate(
                "() => Array.from(document.querySelectorAll('#row-menu > button, #row-menu > a')).map(el => el.textContent.trim())"
            )
            self.assertIn("Get Info", items, reg_path)
            self.assertIn("Checksum", items, reg_path)
            self.assertEqual(items.index("Checksum"), items.index("Get Info") + 1, (reg_path, items))
            self.assertEqual(page.locator("#row-checksum-trigger").count(), 1, reg_path)
            page.keyboard.press("Escape")
            page.wait_for_function("() => document.getElementById('row-menu').hidden")

        # Non-regular / inaccessible entries omit #row-checksum-trigger
        for skip_path in ("/folder", "/direct.fifo", "/link_fifo.txt", "/broken_link", "/esc_link"):
            page.click(f'tr[data-path="{skip_path}"] .row-btn[aria-haspopup="menu"]')
            page.wait_for_selector("#row-menu:not([hidden])")
            self.assertEqual(page.locator("#row-checksum-trigger").count(), 0, skip_path)
            page.keyboard.press("Escape")
            page.wait_for_function("() => document.getElementById('row-menu').hidden")

        # Symlink to FIFO Get Info hides shared #preview-sha-btn and has no bottom Checksum section
        page.click('tr[data-path="/link_fifo.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #info-refresh-btn")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-sha-btn').hidden"))
        self.assertEqual(page.locator("#info-checksum-calc-btn").count(), 0)
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 2. Desktop flyout: hover, 500ms hover-open click guard, z-index/fixed/bounds, menuitemradio, keyboard, selection retention, cache
        page.click('tr[data-path="/alpha.txt"] input[type="checkbox"]')
        page.wait_for_function("() => document.querySelectorAll('tr.selected').length === 1")

        page.click('tr[data-path="/alpha.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator("#row-checksum-trigger").hover()
        page.wait_for_selector("#row-submenu:not([hidden])")
        sub_meta = page.evaluate(
            """() => {
                const el = document.getElementById('row-submenu');
                const cs = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                const items = Array.from(el.querySelectorAll('[data-algo]'));
                return {
                    role: el.getAttribute('role'),
                    position: cs.position,
                    zIndex: cs.zIndex,
                    count: items.length,
                    algos: items.map(b => b.dataset.algo),
                    roles: items.map(b => b.getAttribute('role')),
                    checkedAlgos: items.filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.dataset.algo),
                    left: r.left,
                    right: r.right,
                    innerW: window.innerWidth,
                    overflow: document.documentElement.scrollWidth - window.innerWidth,
                };
            }"""
        )
        self.assertEqual(sub_meta["role"], "menu")
        self.assertEqual(sub_meta["position"], "fixed")
        self.assertEqual(sub_meta["zIndex"], "41")
        self.assertEqual(sub_meta["count"], 7)
        self.assertEqual(
            set(sub_meta["algos"]),
            {"sha256", "sha512", "sha384", "sha1", "md5", "blake2b", "blake2s"},
        )
        self.assertEqual(set(sub_meta["roles"]), {"menuitemradio"})
        self.assertEqual(sub_meta["checkedAlgos"], ["sha256"])
        self.assertGreaterEqual(sub_meta["left"], 8)
        self.assertLessEqual(sub_meta["right"], sub_meta["innerW"] - 8)
        self.assertLessEqual(sub_meta["overflow"], 0)

        # Immediate click within 500ms hover-open guard keeps #row-submenu open
        page.click("#row-checksum-trigger")
        self._wait_raf(page, 2)
        self.assertFalse(page.evaluate("() => document.getElementById('row-submenu').hidden"))

        # Keyboard: ArrowLeft closes submenu & restores focus; ArrowRight opens & focuses first; ArrowDown moves; 2-stage Escape
        page.focus("#row-checksum-trigger")
        page.keyboard.press("ArrowLeft")
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('row-submenu').hidden"))
        self.assertEqual(page.evaluate("() => document.activeElement?.id"), "row-checksum-trigger")

        page.keyboard.press("ArrowRight")
        page.wait_for_selector("#row-submenu:not([hidden])")
        first_algo = page.evaluate("() => document.activeElement?.dataset?.algo || ''")
        self.assertEqual(first_algo, "sha256")
        page.keyboard.press("ArrowDown")
        second_algo = page.evaluate("() => document.activeElement?.dataset?.algo || ''")
        self.assertEqual(second_algo, "sha512")

        page.keyboard.press("Escape")
        self._wait_raf(page, 2)
        self.assertTrue(page.evaluate("() => document.getElementById('row-submenu').hidden"))
        self.assertFalse(page.evaluate("() => document.getElementById('row-menu').hidden"))
        self.assertEqual(page.evaluate("() => document.activeElement?.id"), "row-checksum-trigger")

        page.keyboard.press("Escape")
        page.wait_for_function("() => document.getElementById('row-menu').hidden")

        # Clicking #row-submenu item keeps active selection, computes + copies blake2s without opening Get Info
        page.click('tr[data-path="/alpha.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator("#row-checksum-trigger").hover()
        page.wait_for_selector("#row-submenu:not([hidden])")
        page.click('#row-submenu [data-algo="blake2s"]')
        page.wait_for_function(
            "(prefix) => (document.getElementById('toast-container')?.textContent || '').includes(prefix)",
            arg=f"BLAKE2s copied: {exp_blake2s[:16]}",
        )
        self.assertFalse(page.evaluate("() => document.getElementById('preview-dialog').open"))
        self.assertEqual(page.evaluate("() => document.querySelectorAll('tr.selected').length"), 1)
        self.assertEqual(len(chk_reqs), 1)

        # Re-clicking blake2s from submenu hits shared state.checksumCache (0 new requests)
        page.click('tr[data-path="/alpha.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator("#row-checksum-trigger").hover()
        page.wait_for_selector("#row-submenu:not([hidden])")
        page.click('#row-submenu [data-algo="blake2s"]')
        page.wait_for_function(
            "(prefix) => (document.getElementById('toast-container')?.textContent || '').includes(prefix)",
            arg=f"BLAKE2s copied: {exp_blake2s[:16]}",
        )
        self.assertEqual(len(chk_reqs), 1)

        # Shared lazy #preview-sha-bar hits cache for blake2s immediately (0 new requests)
        page.dblclick('tr[data-path="/alpha.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn")
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-algo-trigger:visible")
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        self.assertEqual(page.locator("#preview-sha-algo-panel [role='option']").count(), 7)
        page.click('#preview-sha-algo-panel [data-value="blake2s"]')
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_blake2s)
        self.assertEqual(len(chk_reqs), 1)
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 3. Unified #preview-sha-btn on img1.gif + Gallery switch reset + remains visible on Get Info
        page.dblclick('tr[data-path="/img1.gif"]')
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn")
        self.assertEqual(page.locator("#preview-sha-btn").get_attribute("aria-pressed"), "false")
        self.assertEqual((page.locator("#preview-sha-btn").text_content() or "").strip(), "")
        self._wait_raf(page, 2)
        body_before = page.evaluate("() => document.getElementById('preview-body').getBoundingClientRect().y")

        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="sha384"]')
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha384)
        body_after = page.evaluate("() => document.getElementById('preview-body').getBoundingClientRect().y")
        self.assertEqual(body_before, body_after)
        self.assertEqual(page.evaluate("() => document.getElementById('preview-sha-algo-dropdown').dataset.value"), "sha384")
        self.assertFalse(page.evaluate("() => document.getElementById('preview-sha-btn').disabled"))

        page.click("#preview-img-next")
        page.wait_for_function("() => document.getElementById('preview-title')?.textContent === 'img2.gif'")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-sha-bar').hidden"))
        self.assertEqual(page.evaluate("() => document.getElementById('preview-sha-algo-dropdown').dataset.value"), "sha256")
        self.assertEqual(page.locator("#preview-sha-btn").get_attribute("aria-pressed"), "false")
        self.assertFalse(page.evaluate("() => document.getElementById('preview-sha-btn').disabled"))
        page.click("#preview-tab-info")
        page.wait_for_selector("#preview-info-body .info-header-name")
        self.assertTrue(page.evaluate("() => !document.getElementById('preview-sha-btn').hidden"))
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 4. Get Info icon-only copy buttons (CHECK_ICON_SVG flash) + #preview-sha-algo-panel bounds/clamping & reset
        page.set_viewport_size({"width": 1280, "height": 520})
        page.click('tr[data-path="/alpha.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #info-refresh-btn")
        self.assertEqual(page.locator("#info-checksum-calc-btn").count(), 0)

        copy_btn_meta = page.evaluate(
            """() => {
                const btn = document.querySelector('#preview-info-body .info-copy-btn');
                const r = btn.getBoundingClientRect();
                return { w: r.width, h: r.height, text: (btn.textContent || '').trim(), hasSvg: Boolean(btn.querySelector('svg')) };
            }"""
        )
        self.assertEqual(copy_btn_meta["w"], 26, copy_btn_meta)
        self.assertEqual(copy_btn_meta["h"], 26, copy_btn_meta)
        self.assertEqual(copy_btn_meta["text"], "")
        self.assertTrue(copy_btn_meta["hasSvg"])
        page.locator("#preview-info-body .info-copy-btn").first.click()
        page.wait_for_selector("#preview-info-body .info-copy-btn.is-copied")
        self.assertEqual(page.locator("#preview-info-body .info-copy-btn.is-copied").first.bounding_box()["width"], 26)
        self.assertIn("M3 8.5l3.2 3.2L13 4.8", page.locator("#preview-info-body .info-copy-btn.is-copied").first.inner_html())

        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        drop_meta = page.evaluate(
            """() => {
                const p = document.getElementById('preview-sha-algo-panel');
                const pr = p.getBoundingClientRect();
                return { top: pr.top, bottom: pr.bottom, innerH: window.innerHeight };
            }"""
        )
        self.assertGreaterEqual(drop_meta["top"], 7, drop_meta)
        self.assertLessEqual(drop_meta["bottom"], drop_meta["innerH"] + 1, drop_meta)

        # Closing resets direction classes and inline maxHeight/overflowY
        page.click("#preview-sha-algo-trigger")
        page.wait_for_function("() => document.getElementById('preview-sha-algo-panel').hidden")
        reset_meta = page.evaluate(
            """() => {
                const p = document.getElementById('preview-sha-algo-panel');
                return {
                    classes: Array.from(p.classList),
                    maxHeight: p.style.maxHeight,
                    overflowY: p.style.overflowY,
                };
            }"""
        )
        for cls in ("is-dropup", "is-align-right", "is-align-left"):
            self.assertNotIn(cls, reset_meta["classes"], reset_meta)
        self.assertEqual(reset_meta["maxHeight"], "")
        self.assertEqual(reset_meta["overflowY"], "")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        page.set_viewport_size({"width": 1280, "height": 800})

        # 5. formatApiError() network/content-blocker error text + HTTP 404 preservation (zero console errors)
        expected_net_err = "Network request failed \u2014 check server connection or browser content blockers."
        try:
            page.evaluate(
                """() => {
                    window.__origFetch = window.fetch;
                    window.fetch = (input, init) => {
                        const url = typeof input === 'string' ? input : (input && input.url) || '';
                        if (url.includes('/_tfb/api/entry-info')) {
                            return Promise.reject(new TypeError('Failed to fetch'));
                        }
                        return window.__origFetch(input, init);
                    };
                }"""
            )
            page.click('tr[data-path="/alpha.txt"] .row-btn[aria-haspopup="menu"]')
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator('#row-menu > button:has-text("Get Info")').click()
            page.wait_for_function(
                "(msg) => (document.getElementById('preview-info-body')?.textContent || '').includes(msg)",
                arg=expected_net_err,
            )
            page.click("#preview-close-btn")
            page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        finally:
            page.evaluate("() => { if (window.__origFetch) { window.fetch = window.__origFetch; delete window.__origFetch; } }")

        # HTTP 404 preserves server error text rather than network-blocker hint
        try:
            page.evaluate(
                """() => {
                    window.__origFetch = window.fetch;
                    window.fetch = (input, init) => {
                        const url = typeof input === 'string' ? input : (input && input.url) || '';
                        if (url.includes('/_tfb/api/entry-info')) {
                            return Promise.resolve(new Response(JSON.stringify({ ok: false, error: 'Entry vanished from disk' }), {
                                status: 404,
                                headers: { 'Content-Type': 'application/json' },
                            }));
                        }
                        return window.__origFetch(input, init);
                    };
                }"""
            )
            page.click('tr[data-path="/alpha.txt"] .row-btn[aria-haspopup="menu"]')
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator('#row-menu > button:has-text("Get Info")').click()
            page.wait_for_function(
                "() => (document.getElementById('preview-info-body')?.textContent || '').includes('Entry vanished from disk')"
            )
            self.assertNotIn(expected_net_err, page.locator("#preview-info-body").text_content() or "")
            page.click("#preview-close-btn")
            page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        finally:
            page.evaluate("() => { if (window.__origFetch) { window.fetch = window.__origFetch; delete window.__origFetch; } }")

        # directory-summary network error shows blocker hint; canceling directory-summary (AbortError) does not
        page.click('tr[data-path="/folder"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #info-dirstats-calc-btn")
        try:
            page.evaluate(
                """() => {
                    window.__origFetch = window.fetch;
                    window.fetch = (input, init) => {
                        const url = typeof input === 'string' ? input : (input && input.url) || '';
                        if (url.includes('/_tfb/api/directory-summary')) {
                            return Promise.reject(new TypeError('Failed to fetch'));
                        }
                        return window.__origFetch(input, init);
                    };
                }"""
            )
            page.click("#info-dirstats-calc-btn")
            page.wait_for_function(
                "(msg) => (document.getElementById('preview-info-body')?.textContent || '').includes(msg)",
                arg=expected_net_err,
            )
        finally:
            page.evaluate("() => { if (window.__origFetch) { window.fetch = window.__origFetch; delete window.__origFetch; } }")

        proxy.add_rule("GET", "/_tfb/api/directory-summary", delay=2.5)
        page.click("#info-dirstats-calc-btn")
        page.wait_for_selector("#info-dirstats-cancel-btn:not([hidden])")
        page.click("#info-dirstats-cancel-btn")
        page.wait_for_function(
            "() => (document.getElementById('preview-info-body')?.textContent || '').includes('Calculation canceled.')"
        )
        self.assertNotIn(expected_net_err, page.locator("#preview-info-body").text_content() or "")
        proxy.clear_rules()

        # 6. Mobile 360x740 + --read-only + Dark + prefers-reduced-motion inline accordion & animation none
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        mob = self._open_page(viewport=(360, 740), color_scheme="dark", reduced_motion="reduce")
        mob.goto(ro_srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.click('tr[data-path="/alpha.txt"] .row-btn[aria-haspopup="menu"]')
        mob.wait_for_selector("#row-menu:not([hidden])")
        mob.click("#row-checksum-trigger")
        mob.wait_for_selector("#row-checksum-inline:not([hidden])")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        inline_roles = mob.evaluate(
            """() => Array.from(document.querySelectorAll('#row-checksum-inline [data-algo]')).map(el => ({
                algo: el.dataset.algo,
                role: el.getAttribute('role'),
                checked: el.getAttribute('aria-checked'),
            }))"""
        )
        self.assertEqual(len(inline_roles), 7)
        self.assertTrue(all(r["role"] == "menuitemradio" for r in inline_roles), inline_roles)
        self.assertEqual([r["algo"] for r in inline_roles if r["checked"] == "true"], ["sha256"])
        anim_names = mob.evaluate(
            """() => {
                const m = document.getElementById('row-menu');
                const normal = getComputedStyle(m).animationName;
                m.classList.add('is-dropup');
                const dropup = getComputedStyle(m).animationName;
                m.classList.remove('is-dropup');
                const info = document.getElementById('preview-info-body');
                info.classList.add('tab-enter-right');
                const tabEnter = getComputedStyle(info).animationName;
                info.classList.remove('tab-enter-right');
                const ref = document.getElementById('refresh-btn');
                ref.classList.add('is-spinning');
                const spinIcon = getComputedStyle(ref.querySelector('.ui-icon')).animationName;
                ref.classList.remove('is-spinning');
                return { normal, dropup, tabEnter, spinIcon };
            }"""
        )
        self.assertEqual(anim_names, {"normal": "none", "dropup": "none", "tabEnter": "none", "spinIcon": "none"})
        mob.click('#row-checksum-inline [data-algo="sha1"]')
        mob.wait_for_function(
            "(prefix) => (document.getElementById('toast-container')?.textContent || '').includes(prefix)",
            arg=f"SHA-1 copied: {exp_sha1[:16]}",
        )
        self.assertFalse(mob.evaluate("() => document.getElementById('preview-dialog').open"))

    def test_v240_wave2_defect_preview_checksum_cache_hit_and_algo_switch_race(self) -> None:
        import hashlib

        root = self._make_temp_dir()
        hello_bytes = b"race checksum cache hit payload\n"
        (root / "hello.txt").write_bytes(hello_bytes)
        exp_sha256 = hashlib.sha256(hello_bytes).hexdigest()
        exp_md5 = hashlib.md5(hello_bytes).hexdigest()

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")

        chk_done: list[str] = []
        page.on("response", lambda resp: chk_done.append(resp.url) if "/_tfb/api/checksum" in resp.url else None)

        page.goto(proxy.base_url + "/", wait_until="networkidle")
        self._wait_ready(page)

        page.dblclick('tr[data-path="/hello.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn")

        # Prime SHA-256 in state.checksumCache
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        self.assertEqual(len(chk_done), 0)
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha256)
        self.assertEqual(len(chk_done), 1)

        # Part A: In-flight SHA-512 -> switch dropdown to cached SHA-256 while delayed SHA-512 is in flight
        proxy.add_rule("GET", "/_tfb/api/checksum", delay=1.2)
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="sha512"]')
        page.click("#preview-sha-copy-btn")
        page.wait_for_function(
            "() => document.getElementById('preview-sha-btn').classList.contains('is-busy') && document.getElementById('preview-sha-copy-btn').disabled && document.getElementById('preview-sha-value').textContent === 'Computing...'"
        )
        self.assertFalse(page.evaluate("() => document.getElementById('preview-sha-btn').disabled"))

        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="sha256"]')
        self._wait_raf(page, 2)
        state_after_cache_pick = page.evaluate(
            """() => ({
                busy: document.getElementById('preview-sha-btn').classList.contains('is-busy'),
                btnDisabled: document.getElementById('preview-sha-btn').disabled,
                copyDisabled: document.getElementById('preview-sha-copy-btn').disabled,
                val: document.getElementById('preview-sha-value').textContent,
                algo: document.getElementById('preview-sha-algo-dropdown').dataset.value,
            })"""
        )

        # Wait for delayed SHA-512 response to arrive so stale overwrite is observed if unguarded
        page.wait_for_function(
            "() => performance.getEntriesByType('resource').filter(e => e.name.includes('/_tfb/api/checksum')).length >= 2",
            timeout=5000,
        )
        self._wait_raf(page, 3)
        after_stale = page.evaluate(
            """() => ({
                busy: document.getElementById('preview-sha-btn').classList.contains('is-busy'),
                copyDisabled: document.getElementById('preview-sha-copy-btn').disabled,
                val: document.getElementById('preview-sha-value').textContent,
                algo: document.getElementById('preview-sha-algo-dropdown').dataset.value,
            })"""
        )
        proxy.clear_rules()

        failures: list[str] = []
        if state_after_cache_pick["busy"] or state_after_cache_pick["btnDisabled"] or state_after_cache_pick["copyDisabled"]:
            failures.append(
                f"DEF-v2.4.0-05 Part A: cached algo switch left busy/disabled state ({state_after_cache_pick!r})"
            )
        if (after_stale["algo"], after_stale["val"]) != ("sha256", exp_sha256):
            failures.append(
                f"DEF-v2.4.0-05 Part A: stale in-flight SHA-512 overwrote cached SHA-256 ({after_stale!r})"
            )

        # Part B: Start delayed BLAKE2b -> switch to uncached MD5 -> compute MD5 -> delayed BLAKE2b must NOT overwrite
        proxy.add_rule("GET", "/_tfb/api/checksum", delay=1.2)
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="blake2b"]')
        page.click("#preview-sha-copy-btn")
        page.wait_for_function(
            "() => document.getElementById('preview-sha-btn').classList.contains('is-busy') && document.getElementById('preview-sha-copy-btn').disabled"
        )
        proxy.clear_rules()
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="md5"]')
        self._wait_raf(page, 2)
        md5_lazy = page.evaluate(
            """() => ({
                busy: document.getElementById('preview-sha-btn').classList.contains('is-busy'),
                copyDisabled: document.getElementById('preview-sha-copy-btn').disabled,
                val: document.getElementById('preview-sha-value').textContent,
            })"""
        )
        if md5_lazy != {"busy": False, "copyDisabled": False, "val": "Click Copy to compute MD5"}:
            failures.append(f"DEF-v2.4.0-05 Part B: switching to uncached MD5 did not reset lazy bar ({md5_lazy!r})")
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_md5)
        page.wait_for_function(
            "() => performance.getEntriesByType('resource').filter(e => e.name.includes('/_tfb/api/checksum')).length >= 4",
            timeout=5000,
        )
        self._wait_raf(page, 3)
        part_b = page.evaluate(
            """() => ({
                busy: document.getElementById('preview-sha-btn').classList.contains('is-busy'),
                algo: document.getElementById('preview-sha-algo-dropdown').dataset.value,
                val: document.getElementById('preview-sha-value').textContent,
            })"""
        )
        if part_b != {"busy": False, "algo": "md5", "val": exp_md5}:
            failures.append(
                f"DEF-v2.4.0-05 Part B: stale in-flight BLAKE2b overwrote MD5 or left busy ({part_b!r})"
            )

        # Part C: Start delayed SHA-384 -> close #preview-sha-bar -> delayed response must keep bar hidden & clean
        proxy.add_rule("GET", "/_tfb/api/checksum", delay=1.2)
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="sha384"]')
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("() => document.getElementById('preview-sha-btn').classList.contains('is-busy')")
        page.click("#preview-sha-close-btn")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-sha-bar').hidden"))
        page.wait_for_function(
            "() => performance.getEntriesByType('resource').filter(e => e.name.includes('/_tfb/api/checksum')).length >= 5",
            timeout=5000,
        )
        self._wait_raf(page, 3)
        proxy.clear_rules()
        part_c = page.evaluate(
            """() => ({
                hidden: document.getElementById('preview-sha-bar').hidden,
                busy: document.getElementById('preview-sha-btn').classList.contains('is-busy'),
                val: document.getElementById('preview-sha-value').textContent,
            })"""
        )
        if part_c != {"hidden": True, "busy": False, "val": ""}:
            failures.append(f"DEF-v2.4.0-05 Part C: closing bar during in-flight SHA-384 leaked stale state ({part_c!r})")
        self.assertEqual(failures, [], "\n".join(failures))

    def test_v240_wave2_defect_checksum_cache_shared_across_preview_submenu_and_get_info(self) -> None:
        import hashlib

        root = self._make_temp_dir()
        hello_bytes = b"shared checksum cache payload\n"
        (root / "hello.txt").write_bytes(hello_bytes)
        exp_sha256 = hashlib.sha256(hello_bytes).hexdigest()
        exp_blake2s = hashlib.blake2s(hello_bytes).hexdigest()

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")

        chk_reqs: list[str] = []
        page.on("request", lambda req: chk_reqs.append(req.url) if "/_tfb/api/checksum" in req.url else None)

        page.goto(srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(page)

        mismatches: list[str] = []

        # Direction A: Preview (7-colon content rev) -> #row-submenu (6-colon metadata rev) -> Get Info (6-colon entry-info rev)
        page.dblclick('tr[data-path="/hello.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn")
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha256)
        count_after_preview = len(chk_reqs)
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        page.click('tr[data-path="/hello.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator("#row-checksum-trigger").hover()
        page.wait_for_selector("#row-submenu:not([hidden])")
        page.click('#row-submenu [data-algo="sha256"]')
        page.wait_for_function(
            "(prefix) => (document.getElementById('toast-container')?.textContent || '').includes(prefix)",
            arg=f"SHA-256 copied: {exp_sha256[:16]}",
        )
        if len(chk_reqs) != count_after_preview:
            mismatches.append(
                f"DEF-v2.4.0-07 Dir A (Preview -> #row-submenu SHA-256): expected {count_after_preview} reqs, got {len(chk_reqs)} (7-colon vs 6-colon rev mismatch)"
            )

        count_before_info = len(chk_reqs)
        page.click('tr[data-path="/hello.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn:not([hidden])")
        page.click("#preview-sha-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha256)
        page.click("#preview-sha-copy-btn")
        page.wait_for_function(
            "(prefix) => (document.getElementById('toast-container')?.textContent || '').includes(prefix)",
            arg=f"SHA-256 copied: {exp_sha256[:16]}",
        )
        if len(chk_reqs) != count_before_info:
            mismatches.append(
                f"DEF-v2.4.0-07 Dir A (Preview/#row-submenu -> Get Info SHA-256): expected {count_before_info} reqs, got {len(chk_reqs)}"
            )
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Direction B: #row-submenu (6-colon metadata rev) -> Preview (7-colon content rev)
        count_before_b = len(chk_reqs)
        page.click('tr[data-path="/hello.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator("#row-checksum-trigger").hover()
        page.wait_for_selector("#row-submenu:not([hidden])")
        page.click('#row-submenu [data-algo="blake2s"]')
        page.wait_for_function(
            "(prefix) => (document.getElementById('toast-container')?.textContent || '').includes(prefix)",
            arg=f"BLAKE2s copied: {exp_blake2s[:16]}",
        )
        count_after_sub_b = len(chk_reqs)
        self.assertEqual(count_after_sub_b, count_before_b + 1)

        page.dblclick('tr[data-path="/hello.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn")
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-algo-trigger:visible")
        page.click("#preview-sha-algo-trigger")
        page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
        page.click('#preview-sha-algo-panel [data-value="blake2s"]')
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_blake2s)
        page.click("#preview-sha-copy-btn")
        page.wait_for_function(
            "(prefix) => (document.getElementById('toast-container')?.textContent || '').includes(prefix)",
            arg=f"BLAKE2s copied: {exp_blake2s[:16]}",
        )
        if len(chk_reqs) != count_after_sub_b:
            mismatches.append(
                f"DEF-v2.4.0-07 Dir B (#row-submenu -> Preview BLAKE2s): expected {count_after_sub_b} reqs, got {len(chk_reqs)} (6-colon vs 7-colon rev mismatch)"
            )

        self.assertEqual(mismatches, [], "\n".join(mismatches))

    def test_v240_wave2_lazy_checksum_default_algo_and_row_submenu_single_highlight_e2e(self) -> None:
        import hashlib

        root = self._make_temp_dir()
        payload = b"lazy checksum default algo single highlight\n"
        doc_p = root / "doc.txt"
        doc_p.write_bytes(payload)
        exp_sha512 = hashlib.sha512(payload).hexdigest()
        exp_sha256 = hashlib.sha256(payload).hexdigest()

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")

        chk_reqs: list[str] = []
        page.on("request", lambda req: chk_reqs.append(req.url) if "/_tfb/api/checksum" in req.url else None)

        page.goto(srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Set defaultChecksumAlgo = sha512 in #prefs-dialog
        page.click("#prefs-btn")
        page.wait_for_selector("#prefs-dialog[open]")
        page.click("#prefs-checksum-trigger")
        page.wait_for_selector("#prefs-checksum-panel:not([hidden])")
        page.click('#prefs-checksum-panel [data-value="sha512"]')
        page.click("#prefs-done-btn")
        page.wait_for_function("() => !document.getElementById('prefs-dialog').open")

        # 2. Desktop #row-menu Checksum submenu: menuitemradio marks sha512 + single-highlight hover behavior
        page.click('tr[data-path="/doc.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator("#row-checksum-trigger").hover()
        page.wait_for_selector("#row-submenu:not([hidden])")
        trig_cls_open = page.evaluate("() => Array.from(document.getElementById('row-checksum-trigger').classList)")
        self.assertIn("is-submenu-hovered", trig_cls_open)
        checked = page.evaluate(
            """() => Array.from(document.querySelectorAll('#row-submenu [data-algo]')).filter(el => el.getAttribute('aria-checked') === 'true').map(el => el.dataset.algo)"""
        )
        self.assertEqual(checked, ["sha512"])
        self.assertTrue(
            page.evaluate(
                "() => document.querySelector('#row-submenu [data-algo=\"sha512\"] .menu-check')?.textContent === '\\u2713'"
            )
        )

        # Move pointer into #row-submenu -> keeps .is-submenu-hovered on trigger
        page.locator('#row-submenu [data-algo="sha256"]').hover()
        self.assertTrue(
            page.evaluate("() => document.getElementById('row-checksum-trigger').classList.contains('is-submenu-hovered')")
        )

        # Move pointer directly to sibling menu item (Get Info) -> immediate un-highlight while #row-submenu closes after delay
        page.locator('#row-menu > button:has-text("Get Info")').hover()
        after_sibling_hover = page.evaluate(
            """() => ({
                hovered: document.getElementById('row-checksum-trigger').classList.contains('is-submenu-hovered'),
                submenuHidden: document.getElementById('row-submenu').hidden,
            })"""
        )
        self.assertFalse(after_sibling_hover["hovered"], after_sibling_hover)
        self.assertFalse(after_sibling_hover["submenuHidden"], after_sibling_hover)
        page.wait_for_function("() => document.getElementById('row-submenu').hidden")
        page.keyboard.press("Escape")
        page.wait_for_function("() => document.getElementById('row-menu').hidden")

        # 3. Preview lazy #preview-sha-bar auto-selects defaultChecksumAlgo (sha512), 0 requests across switches until Copy
        page.dblclick('tr[data-path="/doc.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn")
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        self.assertEqual(page.evaluate("() => document.getElementById('preview-sha-algo-dropdown').dataset.value"), "sha512")
        self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute SHA-512")
        self.assertEqual(len(chk_reqs), 0)

        for next_algo, next_lbl in (("md5", "MD5"), ("blake2b", "BLAKE2b"), ("sha512", "SHA-512")):
            page.click("#preview-sha-algo-trigger")
            page.wait_for_selector("#preview-sha-algo-panel:not([hidden])")
            page.click(f'#preview-sha-algo-panel [data-value="{next_algo}"]')
            self.assertEqual(page.locator("#preview-sha-value").text_content(), f"Click Copy to compute {next_lbl}")
            self.assertEqual(len(chk_reqs), 0)

        copy_w_before = page.locator("#preview-sha-copy-btn").bounding_box()["width"]
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha512)
        page.wait_for_selector("#preview-dialog #toast-container.in-modal .toast")
        copy_btn = page.locator("#preview-sha-copy-btn")
        self.assertTrue(copy_btn.evaluate("el => el.classList.contains('is-copied')"))
        self.assertIn("M3 8.5l3.2 3.2L13 4.8", copy_btn.inner_html())
        self.assertEqual(copy_btn.bounding_box()["width"], copy_w_before)
        self.assertEqual(len(chk_reqs), 1)

        # 4. #info-refresh-btn keeps #preview-sha-bar open lazily (0 auto-hash requests)
        page.click("#preview-tab-info")
        page.wait_for_selector("#preview-info-body #info-refresh-btn")
        self.assertFalse(page.evaluate("() => document.getElementById('preview-sha-bar').hidden"))
        page.click("#info-refresh-btn")
        page.wait_for_function(
            "() => document.getElementById('preview-sha-value')?.textContent === 'Click Copy to compute SHA-512'"
        )
        self.assertEqual(len(chk_reqs), 1)

        # 5. Simulated checksum fetch failure restores placeholder & re-enables #preview-sha-copy-btn with error toast
        try:
            page.evaluate(
                """() => {
                    window.__origFetch = window.fetch;
                    window.fetch = (input, init) => {
                        const url = typeof input === 'string' ? input : (input && input.url) || '';
                        if (url.includes('/_tfb/api/checksum')) {
                            return Promise.reject(new TypeError('Failed to fetch'));
                        }
                        return window.__origFetch(input, init);
                    };
                }"""
            )
            page.click("#preview-sha-copy-btn")
            page.wait_for_function(
                "() => (document.getElementById('toast-container')?.textContent || '').includes('Network request failed')"
            )
            self.assertEqual(page.locator("#preview-sha-value").text_content(), "Click Copy to compute SHA-512")
            self.assertFalse(page.evaluate("() => document.getElementById('preview-sha-copy-btn').disabled"))
            self.assertFalse(page.evaluate("() => document.getElementById('preview-sha-btn').classList.contains('is-busy')"))
        finally:
            page.evaluate("() => { if (window.__origFetch) { window.fetch = window.__origFetch; delete window.__origFetch; } }")

        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 6. Mobile 360x740 inline accordion also marks sha512 as menuitemradio checked
        mob = self._open_page(viewport=(360, 740), color_scheme="dark", reduced_motion="reduce")
        mob.add_init_script("localStorage.setItem('tfb_prefs_v1', JSON.stringify({dateFormat:'iso',timeFormat:'24h',showSeconds:false,defaultChecksumAlgo:'sha512'}));")
        mob.goto(srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.click('tr[data-path="/doc.txt"] .row-btn[aria-haspopup="menu"]')
        mob.wait_for_selector("#row-menu:not([hidden])")
        mob.click("#row-checksum-trigger")
        mob.wait_for_selector("#row-checksum-inline:not([hidden])")
        mob_checked = mob.evaluate(
            """() => Array.from(document.querySelectorAll('#row-checksum-inline [data-algo]')).filter(el => el.getAttribute('aria-checked') === 'true').map(el => el.dataset.algo)"""
        )
        self.assertEqual(mob_checked, ["sha512"])
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)

        # 7. Reset defaults restores sha256 across Prefs, Preview bar, and #row-submenu
        page.click("#prefs-btn")
        page.wait_for_selector("#prefs-dialog[open]")
        page.click("#prefs-reset-btn")
        self._wait_raf(page, 2)
        self.assertEqual(page.evaluate("() => document.getElementById('prefs-checksum-dropdown').dataset.value"), "sha256")
        page.click("#prefs-done-btn")
        page.wait_for_function("() => !document.getElementById('prefs-dialog').open")

        page.click('tr[data-path="/doc.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator("#row-checksum-trigger").hover()
        page.wait_for_selector("#row-submenu:not([hidden])")
        reset_checked = page.evaluate(
            """() => Array.from(document.querySelectorAll('#row-submenu [data-algo]')).filter(el => el.getAttribute('aria-checked') === 'true').map(el => el.dataset.algo)"""
        )
        self.assertEqual(reset_checked, ["sha256"])
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        page.dblclick('tr[data-path="/doc.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn")
        page.click("#preview-sha-btn")
        page.wait_for_selector("#preview-sha-bar:not([hidden])")
        self.assertEqual(page.evaluate("() => document.getElementById('preview-sha-algo-dropdown').dataset.value"), "sha256")
        page.click("#preview-sha-copy-btn")
        page.wait_for_function("(exp) => document.getElementById('preview-sha-value')?.textContent === exp", arg=exp_sha256)

    def test_v240_wave2_download_split_buttons_preview_delete_tooltips_and_tab_transitions_e2e(self) -> None:
        import base64
        import io
        import tarfile
        import zipfile

        root = self._make_temp_dir()
        folder = root / "bundle_dir"
        folder.mkdir()
        (folder / "inside.txt").write_bytes(b"inside archive\n")
        (root / "del_me.txt").write_bytes(b"delete me\n")
        (root / "save_del.txt").write_bytes(b"before save\n")
        ext_mod_p = root / "ext_mod.txt"
        ext_mod_p.write_bytes(b"initial rev\n")
        (root / "sym_in.txt").symlink_to(root / "del_me.txt")
        (root / "broken_sym").symlink_to("/nonexistent/wave2_broken_dl_test")
        outside = self._make_temp_dir()
        out_file = outside / "outside.txt"
        out_file.write_bytes(b"nope")
        (root / "esc_sym").symlink_to(out_file)
        (root / "long_filename_for_tooltip_check_abcdefghijklmnopqrstuvwxyz_0123456789.txt").write_bytes(b"long\n")
        # Valid 1x1 PNG for EXIF drawer + zoom/pan tab transition test
        png_1x1 = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        (root / "sample.png").write_bytes(png_1x1)

        def _fetch_archive(pg, href: str) -> tuple[int, bytes]:
            res = pg.evaluate(
                """async (url) => {
                    const r = await fetch(url);
                    const buf = new Uint8Array(await r.arrayBuffer());
                    let bin = '';
                    for (let i = 0; i < buf.length; i++) bin += String.fromCharCode(buf[i]);
                    return { status: r.status, b64: btoa(bin) };
                }""",
                href,
            )
            return int(res["status"]), base64.b64decode(res["b64"])

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))
        arch_reqs: list[str] = []
        page.on("request", lambda req: arch_reqs.append(req.url) if "/_tfb/archive" in req.url else None)

        page.goto(srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Header #download-dir-dropdown: neutral, updates href/title/aria-label with 0 archive requests, persists across navigation
        self.assertFalse(page.evaluate("() => document.getElementById('download-dir-btn').classList.contains('primary')"))
        for fmt, suffix, lbl in (
            ("tar.gz", "?format=tar&compress=1", "TAR.GZ"),
            ("tar", "?format=tar&compress=0", "TAR"),
            ("zip", "?format=zip", "ZIP"),
        ):
            page.click("#download-dir-more-btn")
            page.wait_for_selector("#download-dir-panel:not([hidden])")
            page.click(f'#download-dir-panel [data-value="{fmt}"]')
            self.assertEqual(page.locator("#download-dir-btn").get_attribute("href"), f"/_tfb/archive/{suffix}")
            self.assertEqual(page.locator("#download-dir-btn").get_attribute("aria-label"), f"Download current folder as {lbl}")
            self.assertEqual(page.locator("#download-dir-more-btn").get_attribute("title"), f"Archive format: {lbl}")
        self.assertEqual(len(arch_reqs), 0)

        # Select tar.gz, navigate into subfolder -> persists format & serves valid gzipped TAR
        page.click("#download-dir-more-btn")
        page.wait_for_selector("#download-dir-panel:not([hidden])")
        page.click('#download-dir-panel [data-value="tar.gz"]')
        page.dblclick('tr[data-path="/bundle_dir"]')
        page.wait_for_function("() => location.hash.includes('bundle_dir') || document.getElementById('download-dir-btn').getAttribute('href').includes('bundle_dir')")
        sub_href = page.locator("#download-dir-btn").get_attribute("href") or ""
        self.assertEqual(sub_href, "/_tfb/archive/bundle_dir?format=tar&compress=1")
        st_tgz, tgz_bytes = _fetch_archive(page, sub_href)
        self.assertEqual(st_tgz, 200)
        with tarfile.open(fileobj=io.BytesIO(tgz_bytes), mode="r:gz") as tf:
            self.assertIn("bundle_dir/inside.txt", tf.getnames())
        page.click("#back-btn")
        page.wait_for_selector('tr[data-path="/del_me.txt"]')

        # Also validate header tar & zip payloads
        page.click("#download-dir-more-btn")
        page.wait_for_selector("#download-dir-panel:not([hidden])")
        page.click('#download-dir-panel [data-value="tar"]')
        st_tar, tar_bytes = _fetch_archive(page, page.locator("#download-dir-btn").get_attribute("href") or "")
        self.assertEqual(st_tar, 200)
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
            self.assertIn(f"{root.name}/bundle_dir/inside.txt", tf.getnames())

        page.click("#download-dir-more-btn")
        page.wait_for_selector("#download-dir-panel:not([hidden])")
        page.click('#download-dir-panel [data-value="zip"]')
        st_zip, zip_bytes = _fetch_archive(page, page.locator("#download-dir-btn").get_attribute("href") or "")
        self.assertEqual(st_zip, 200)
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            self.assertIn(f"{root.name}/bundle_dir/inside.txt", zf.namelist())

        # 2. Preview #preview-download-dropdown: single file hides chevron, folder shows chevron & resets to zip on reopen
        page.dblclick('tr[data-path="/del_me.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-download-link")
        self.assertFalse(page.evaluate("() => document.getElementById('preview-download-link').classList.contains('primary')"))
        self.assertTrue(page.evaluate("() => document.getElementById('preview-download-more-btn').hidden"))
        self.assertFalse(page.evaluate("() => document.getElementById('preview-delete-btn').hidden"))
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        arch_before_folder = len(arch_reqs)
        page.click('tr[data-path="/bundle_dir"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #preview-download-more-btn:not([hidden])")
        page.click("#preview-download-more-btn")
        page.wait_for_selector("#preview-download-panel:not([hidden])")
        page.click('#preview-download-panel [data-value="tar.gz"]')
        tgz_href = page.locator("#preview-download-link").get_attribute("href") or ""
        self.assertEqual(tgz_href, "/_tfb/archive/bundle_dir?format=tar&compress=1")
        self.assertEqual(len(arch_reqs), arch_before_folder)
        st_f_tgz, f_tgz_bytes = _fetch_archive(page, tgz_href)
        self.assertEqual(st_f_tgz, 200)
        with tarfile.open(fileobj=io.BytesIO(f_tgz_bytes), mode="r:gz") as tf:
            self.assertIn("bundle_dir/inside.txt", tf.getnames())
        page.click("#preview-download-more-btn")
        page.wait_for_selector("#preview-download-panel:not([hidden])")
        page.click('#preview-download-panel [data-value="tar"]')
        tar_href = page.locator("#preview-download-link").get_attribute("href") or ""
        st_f_tar, f_tar_bytes = _fetch_archive(page, tar_href)
        self.assertEqual(st_f_tar, 200)
        with tarfile.open(fileobj=io.BytesIO(f_tar_bytes), mode="r:") as tf:
            self.assertIn("bundle_dir/inside.txt", tf.getnames())
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Reopen folder Get Info -> format resets to zip
        page.click('tr[data-path="/bundle_dir"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #preview-download-more-btn:not([hidden])")
        self.assertTrue((page.locator("#preview-download-link").get_attribute("href") or "").endswith("?format=zip"))
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Broken / escaped symlinks omit Get Info, Preview, Checksum, and Download in #row-menu; valid symlink shows single-file Get Info
        for bad_sym in ("/broken_sym", "/esc_sym"):
            page.click(f'tr[data-path="{bad_sym}"] .row-btn[aria-haspopup="menu"]')
            page.wait_for_selector("#row-menu:not([hidden])")
            menu_labels = page.evaluate(
                "() => Array.from(document.querySelectorAll('#row-menu > button, #row-menu > a')).map(el => el.textContent.trim())"
            )
            for forbidden_act in ("Get Info", "Preview", "Checksum", "Download"):
                self.assertNotIn(forbidden_act, menu_labels, (bad_sym, menu_labels))
            page.keyboard.press("Escape")
            page.wait_for_function("() => document.getElementById('row-menu').hidden")

        page.click('tr[data-path="/sym_in.txt"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #info-refresh-btn")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-download-more-btn').hidden"))
        self.assertFalse(page.evaluate("() => document.getElementById('preview-delete-btn').hidden"))
        self.assertEqual(page.locator("#preview-delete-btn").get_attribute("aria-label"), "Delete symlink")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 3. Delegated Action Tooltips (#name-tooltip.is-action-tip) + non-clobbering restoreSavedTitle() + Escape cleanup
        page.locator("#prefs-btn").hover()
        page.wait_for_selector("#name-tooltip.is-action-tip:not([hidden])")
        tip_prefs = page.evaluate(
            "() => ({ text: document.querySelector('.name-tooltip-main')?.textContent, fs: parseFloat(getComputedStyle(document.querySelector('.name-tooltip-main')).fontSize), inModal: document.getElementById('name-tooltip').classList.contains('in-modal') })"
        )
        self.assertEqual(tip_prefs["text"], "Preferences")
        self.assertEqual(tip_prefs["fs"], 12.0)
        self.assertFalse(tip_prefs["inModal"])
        page.mouse.move(10, 10)
        page.wait_for_selector("#name-tooltip[hidden]", state="attached")

        # Truncated filename tooltip stays >= 13.0px
        long_link = page.locator('tr[data-path="/long_filename_for_tooltip_check_abcdefghijklmnopqrstuvwxyz_0123456789.txt"] .name-link')
        long_link.hover()
        page.wait_for_selector("#name-tooltip:not([hidden])")
        self.assertGreaterEqual(
            page.evaluate("() => parseFloat(getComputedStyle(document.querySelector('.name-tooltip-main')).fontSize)"),
            13.0,
        )
        page.mouse.move(10, 10)
        page.wait_for_selector("#name-tooltip[hidden]", state="attached")

        # Modal action tooltip (.in-modal), close button title="Close", non-clobbering restoreSavedTitle(), Escape cleanup
        page.dblclick('tr[data-path="/del_me.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-sha-btn")
        page.locator("#preview-close-btn").hover()
        page.wait_for_selector("#name-tooltip.in-modal.is-action-tip:not([hidden])")
        self.assertEqual(page.locator("#name-tooltip .name-tooltip-main").text_content(), "Close")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').contains(document.getElementById('name-tooltip'))"))

        page.locator("#preview-sha-btn").hover()
        page.wait_for_function("() => document.querySelector('#name-tooltip .name-tooltip-main')?.textContent === 'Show checksum'")
        page.evaluate("() => document.getElementById('preview-sha-btn').setAttribute('title', 'Hide checksum')")
        page.mouse.move(10, 10)
        page.wait_for_selector("#name-tooltip[hidden]", state="attached")
        self.assertEqual(page.locator("#preview-sha-btn").get_attribute("title"), "Hide checksum")
        self.assertIsNone(page.locator("#preview-sha-btn").get_attribute("data-saved-title"))
        # Restore real title & verify :focus-visible tooltip + Escape hides and reparents back to body
        page.evaluate("() => document.getElementById('preview-sha-btn').setAttribute('title', 'Show checksum')")
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")
        page.wait_for_selector("#name-tooltip.in-modal.is-action-tip:not([hidden])")
        self.assertTrue(
            page.evaluate(
                "() => Boolean(document.activeElement && document.activeElement.matches(':focus-visible'))"
            )
        )
        page.locator("#preview-close-btn").hover()
        page.wait_for_function("() => document.querySelector('#name-tooltip .name-tooltip-main')?.textContent === 'Close'")
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        self.assertTrue(page.evaluate("() => document.getElementById('name-tooltip').hidden && document.getElementById('name-tooltip').parentElement === document.body"))

        # 4. #preview-delete-btn: Edit mode hides/restores, Cancel keeps open, Confirm closes, Save->Delete succeeds, 409 Force Delete
        page.dblclick('tr[data-path="/del_me.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-delete-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.wait_for_selector("#preview-editor-textarea")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-delete-btn').hidden"))
        page.click("#preview-cancel-edit-btn")
        page.wait_for_selector("#preview-delete-btn:not([hidden])")

        # Cancel delete keeps modal open & file intact
        page.click("#preview-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-cancel-btn")
        page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))
        self.assertTrue((root / "del_me.txt").exists())

        # Confirm delete removes file, closes modal, moves toast back to #floating-dock
        page.click("#preview-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        page.wait_for_function("() => (document.getElementById('toast-container')?.textContent || '').includes('Deleted 1 item')")
        self.assertTrue(page.evaluate("() => document.getElementById('floating-dock').contains(document.getElementById('toast-container'))"))
        self.assertFalse((root / "del_me.txt").exists())

        # Save -> immediate Delete succeeds with updated rev
        page.dblclick('tr[data-path="/save_del.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "updated before delete\n")
        page.click("#preview-save-btn")
        page.wait_for_function("() => (document.getElementById('toast-container')?.textContent || '').includes('Saved save_del.txt')")
        page.click("#preview-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        self.assertFalse((root / "save_del.txt").exists())

        # External modification -> 409 Force Delete confirm: Cancel keeps open, Confirm deletes & closes
        page.dblclick('tr[data-path="/ext_mod.txt"]')
        page.wait_for_selector("#preview-dialog[open] #preview-delete-btn:not([hidden])")
        page.click("#preview-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        ext_mod_p.write_bytes(b"externally modified payload v2\n")
        page.click("#confirm-submit-btn")
        page.wait_for_function(
            "() => document.getElementById('confirm-dialog').open && (document.getElementById('confirm-title')?.textContent || '') === 'File Modified' && (document.getElementById('confirm-submit-btn')?.textContent || '') === 'Force Delete'"
        )
        page.click("#confirm-cancel-btn")
        page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
        self.assertTrue(page.evaluate("() => document.getElementById('preview-dialog').open"))
        self.assertTrue(ext_mod_p.exists())

        page.click("#preview-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        ext_mod_p.write_bytes(b"externally modified payload v3 much longer\n")
        page.click("#confirm-submit-btn")
        page.wait_for_function(
            "() => document.getElementById('confirm-dialog').open && (document.getElementById('confirm-title')?.textContent || '') === 'File Modified' && (document.getElementById('confirm-submit-btn')?.textContent || '') === 'Force Delete'"
        )
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        self.assertFalse(ext_mod_p.exists())

        # 5. Tab transitions (#87): stable .has-exif-open width, no transform on #preview-dialog, preserved image zoom/pan & EXIF drawer
        page.dblclick('tr[data-path="/sample.png"]')
        page.wait_for_selector("#preview-dialog[open] #preview-image")
        page.click("#preview-exif-btn")
        page.wait_for_selector("#preview-dialog.has-exif-open #preview-exif-drawer:not([hidden])")
        page.click("#preview-img-zoom-in")
        page.click("#preview-img-zoom-in")
        self._wait_raf(page, 3)
        before_tab = page.evaluate(
            """() => {
                const dlg = document.getElementById('preview-dialog');
                const img = document.getElementById('preview-image');
                return {
                    width: dlg.getBoundingClientRect().width,
                    dlgTransform: getComputedStyle(dlg).transform,
                    imgTransform: img.style.transform,
                    zoomVal: document.getElementById('preview-img-zoom-val').textContent,
                    exifOpen: !document.getElementById('preview-exif-drawer').hidden,
                };
            }"""
        )
        page.click("#preview-tab-info")
        page.wait_for_selector("#preview-info-body .info-header-name")
        self._wait_raf(page, 3)
        mid_tab = page.evaluate(
            """() => {
                const dlg = document.getElementById('preview-dialog');
                return {
                    width: dlg.getBoundingClientRect().width,
                    dlgTransform: getComputedStyle(dlg).transform,
                    hasExifOpen: dlg.classList.contains('has-exif-open'),
                };
            }"""
        )
        self.assertLessEqual(abs(before_tab["width"] - mid_tab["width"]), 1.5, (before_tab, mid_tab))
        self.assertEqual(mid_tab["dlgTransform"], "none")
        self.assertTrue(mid_tab["hasExifOpen"])

        page.click("#preview-tab-preview")
        page.wait_for_selector("#preview-body #preview-image")
        self._wait_raf(page, 3)
        after_tab = page.evaluate(
            """() => {
                const dlg = document.getElementById('preview-dialog');
                const img = document.getElementById('preview-image');
                return {
                    width: dlg.getBoundingClientRect().width,
                    dlgTransform: getComputedStyle(dlg).transform,
                    imgTransform: img.style.transform,
                    zoomVal: document.getElementById('preview-img-zoom-val').textContent,
                    exifOpen: !document.getElementById('preview-exif-drawer').hidden,
                };
            }"""
        )
        self.assertLessEqual(abs(before_tab["width"] - after_tab["width"]), 1.5, (before_tab, after_tab))
        self.assertEqual(after_tab["dlgTransform"], "none")
        self.assertEqual(after_tab["imgTransform"], before_tab["imgTransform"])
        self.assertEqual(after_tab["zoomVal"], before_tab["zoomVal"])
        self.assertTrue(after_tab["exifOpen"])
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 6. Mobile 360x740 Dark + --read-only + prefers-reduced-motion: 0px overflow, archive works, delete hidden, sha bar clear
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        mob = self._open_page(viewport=(360, 740), color_scheme="dark", reduced_motion="reduce")
        mob.goto(ro_srv.base_url + "/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.click("#download-dir-more-btn")
        mob.wait_for_selector("#download-dir-panel:not([hidden])")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        mob.click('#download-dir-panel [data-value="tar.gz"]')
        ro_st, ro_bytes = _fetch_archive(mob, mob.locator("#download-dir-btn").get_attribute("href") or "")
        self.assertEqual(ro_st, 200)
        with tarfile.open(fileobj=io.BytesIO(ro_bytes), mode="r:gz") as tf:
            self.assertIn(f"{root.name}/bundle_dir/inside.txt", tf.getnames())

        mob.click('tr[data-path="/bundle_dir"] .row-btn[aria-haspopup="menu"]')
        mob.wait_for_selector("#row-menu:not([hidden])")
        mob.locator('#row-menu > button:has-text("Get Info")').click()
        mob.wait_for_selector("#preview-dialog[open] #preview-download-more-btn:not([hidden])")
        self.assertTrue(mob.evaluate("() => document.getElementById('preview-delete-btn').hidden"))
        mob.click("#preview-download-more-btn")
        mob.wait_for_selector("#preview-download-panel:not([hidden])")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        mob.keyboard.press("Escape")
        mob.click("#preview-close-btn")
        mob.wait_for_function("() => !document.getElementById('preview-dialog').open")
        mob.click('tr[data-path="/sample.png"] .row-btn[aria-haspopup="menu"]')
        mob.wait_for_selector("#row-menu:not([hidden])")
        mob.locator('#row-menu > button:has-text("Get Info")').click()
        mob.wait_for_selector("#preview-dialog[open] #info-refresh-btn")
        mob.click("#preview-sha-btn")
        mob.wait_for_selector("#preview-sha-bar:not([hidden])")
        self._wait_raf(mob, 2)
        mob_sha_meta = mob.evaluate(
            """() => {
                const bar = document.getElementById('preview-sha-bar').getBoundingClientRect();
                const head = document.querySelector('#preview-info-body .info-header-bar').getBoundingClientRect();
                const ref = document.getElementById('info-refresh-btn').getBoundingClientRect();
                return {
                    overflow: document.documentElement.scrollWidth - window.innerWidth,
                    barBottom: bar.bottom,
                    headTop: head.top,
                    refTop: ref.top,
                };
            }"""
        )
        self.assertLessEqual(mob_sha_meta["overflow"], 0, mob_sha_meta)
        self.assertLessEqual(mob_sha_meta["barBottom"], mob_sha_meta["headTop"] + 1, mob_sha_meta)
        self.assertLessEqual(mob_sha_meta["barBottom"], mob_sha_meta["refTop"] + 1, mob_sha_meta)
        mob.click("#preview-close-btn")
        mob.wait_for_function("() => !document.getElementById('preview-dialog').open")
        # Writable folder Get Info exposes Delete folder button; root blank-canvas menu omits Delete
        page.click('tr[data-path="/bundle_dir"] .row-btn[aria-haspopup="menu"]')
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu > button:has-text("Get Info")').click()
        page.wait_for_selector("#preview-dialog[open] #preview-delete-btn:not([hidden])")
        self.assertEqual(page.locator("#preview-delete-btn").get_attribute("aria-label"), "Delete folder")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")
        page.locator("#table-wrap").click(button="right", position={"x": 200, "y": 420})
        page.wait_for_selector("#row-menu:not([hidden])")
        root_menu = page.evaluate(
            "() => Array.from(document.querySelectorAll('#row-menu > button, #row-menu > a')).map(el => el.textContent.trim())"
        )
        self.assertNotIn("Delete", root_menu, root_menu)
        page.keyboard.press("Escape")
        page.wait_for_function("() => document.getElementById('row-menu').hidden")
        # Verify reduced-motion disables tab/icon animations cleanly
        rm_anims = mob.evaluate(
            """() => {
                const body = document.getElementById('preview-info-body');
                body.classList.add('tab-enter-left');
                const tabAnim = getComputedStyle(body).animationName;
                body.classList.remove('tab-enter-left');
                const dl = document.getElementById('download-dir-btn');
                dl.classList.add('is-pulsing');
                const pulseAnim = getComputedStyle(dl.querySelector('.ui-icon')).animationName;
                dl.classList.remove('is-pulsing');
                return { tabAnim, pulseAnim };
            }"""
        )
        self.assertEqual(rm_anims, {"tabAnim": "none", "pulseAnim": "none"})
