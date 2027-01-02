"""Playwright E2E tests for selection, 2-RTT/ZIP/menus, picker, Drag & Drop, Card Mode, marquee, and mobile."""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading

from .e2e_harness import E2EBaseCase
from .helpers import BUNDLE


class E2EViewsDndTests(E2EBaseCase):
    def test_select_all_indeterminate_shift_clamp_escape_and_honest_sizing(self) -> None:
        tmp = self._make_temp_dir()
        outside_tmp = self._make_temp_dir()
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

    def test_v220_cold_start_2rtt_smart_zip_toggle_and_context_menus(self) -> None:
        tmp = self._make_temp_dir()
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
        for expected in ("2 selected", "Download ZIP", "Move to...", "Copy to...", "Delete", "Clear selection"):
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
        for forbidden in ("Move to...", "Copy to...", "Move...", "Copy...", "Delete"):
            self.assertNotIn(forbidden, ro_text)

    def test_v220_interactive_picker_dialog_and_validation(self) -> None:
        tmp = self._make_temp_dir()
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
        page.locator('#row-menu .menu-item:has-text("Move to...")').click()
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
        page.locator('#row-menu .menu-item:has-text("Move to...")').click()
        page.wait_for_selector("#picker-dialog[open]")
        page.wait_for_selector('.picker-row[data-path="/src"]')
        self.assertIn("Selected", page.locator('.picker-row[data-path="/src"]').text_content() or "")
        self.assertTrue(page.locator('.picker-row[data-path="/src"]').evaluate("el => el.classList.contains('is-disabled')"))
        page.click("#picker-cancel-btn")

        page.locator('button[aria-label="Actions for note.txt"]').click()
        page.locator('#row-menu .menu-item:has-text("Copy to...")').click()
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
        mob.locator('#row-menu .menu-item:has-text("Copy to...")').click()
        mob.wait_for_selector("#picker-dialog[open]")
        ov = mob.evaluate("() => { const d = document.getElementById('picker-dialog'); return d.scrollWidth <= d.clientWidth + 1; }")
        self.assertTrue(ov, "picker overflowed horizontally at 360px")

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
        page.locator('#row-menu .menu-item:has-text("Move to...")').click()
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
        page.wait_for_selector('tr[data-path="/solo_card.txt"]', timeout=5000)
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

    def test_v224_wave2_e2e_bulk_zip_cancel_detached_click_and_readonly(self) -> None:
        root = self._make_temp_dir()
        (root / "z1.bin").write_bytes(b"A" * 4096)
        (root / "z2.bin").write_bytes(b"B" * 4096)
        srv = self._start_bundle_server(root)

        # 1. Desktop (1280x800, Light): Cancel ZIP via AbortController, normal ZIP download, detached click guard
        page = self._open_page(viewport=(1280, 800))
        page.add_init_script(
            """(() => {
                const origFetch = window.fetch.bind(window);
                window.__holdArchive = false;
                window.fetch = (input, init) => {
                    const url = typeof input === "string" ? input : (input && input.url) || "";
                    if (window.__holdArchive && url.includes("/_tfb/api/archive")) {
                        return new Promise((_resolve, reject) => {
                            const sig = init && init.signal;
                            if (sig && sig.aborted) {
                                reject(new DOMException("Aborted", "AbortError"));
                                return;
                            }
                            if (sig) {
                                sig.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
                            }
                        });
                    }
                    return origFetch(input, init);
                };
            })();"""
        )
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        page.locator('input[aria-label="Select z1.bin"]').click()
        page.locator('input[aria-label="Select z2.bin"]').click()
        page.evaluate("() => { window.__holdArchive = true; }")
        page.click("#bulk-zip-btn")
        page.wait_for_function("() => document.getElementById('bulk-zip-btn')?.textContent?.includes('Cancel ZIP')")
        page.wait_for_selector("#toast-container .toast:has-text('Preparing ZIP archive (click button to cancel)...')")
        page.click("#bulk-zip-btn")
        page.wait_for_selector("#toast-container .toast:has-text('ZIP download canceled')")
        page.wait_for_function("() => !document.getElementById('bulk-zip-btn')?.textContent?.includes('Cancel ZIP')")
        self.assertIn("ZIP", page.locator("#bulk-zip-btn").text_content() or "")

        # Normal multi-select ZIP download completes and restores #bulk-zip-btn
        page.evaluate("() => { window.__holdArchive = false; }")
        with page.expect_download() as dl_info:
            page.click("#bulk-zip-btn")
        self.assertTrue(dl_info.value.suggested_filename.endswith(".zip"))
        page.wait_for_function("() => !document.getElementById('bulk-zip-btn')?.textContent?.includes('Cancel ZIP')")

        # Detached click target guard (events-boot.js): removing clicked node before document bubble keeps selection
        page.evaluate(
            """() => {
                const btn = document.createElement("div");
                btn.id = "temp-detach";
                btn.textContent = "detach";
                btn.style.cssText = "position:fixed;left:4px;bottom:4px;width:40px;height:20px;z-index:9999;";
                btn.addEventListener("click", () => btn.remove());
                document.body.appendChild(btn);
            }"""
        )
        page.click("#temp-detach")
        self.assertTrue(page.locator("#bulk-bar").is_visible())
        self.assertIn("2 selected", page.locator("#bulk-summary").text_content() or "")

        # 2. Mobile (360x640, Dark, reduced_motion="reduce"): cancel ZIP + zero horizontal overflow
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.add_init_script(
            """(() => {
                const origFetch = window.fetch.bind(window);
                window.__holdArchive = true;
                window.fetch = (input, init) => {
                    const url = typeof input === "string" ? input : (input && input.url) || "";
                    if (window.__holdArchive && url.includes("/_tfb/api/archive")) {
                        return new Promise((_resolve, reject) => {
                            const sig = init && init.signal;
                            if (sig) sig.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
                        });
                    }
                    return origFetch(input, init);
                };
            })();"""
        )
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('input[aria-label="Select z1.bin"]').click()
        mob.locator('input[aria-label="Select z2.bin"]').click()
        mob.click("#bulk-zip-btn")
        mob.wait_for_function("() => document.getElementById('bulk-zip-btn')?.textContent?.includes('Cancel ZIP')")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        mob.click("#bulk-zip-btn")
        mob.wait_for_selector("#toast-container .toast:has-text('ZIP download canceled')")
        mob.wait_for_function("() => !document.getElementById('bulk-zip-btn')?.textContent?.includes('Cancel ZIP')")

        # 3. Read-only mode (1280x800, Dark): bulk ZIP cancel & normal download both work cleanly
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="dark")
        ro_page.add_init_script(
            """(() => {
                const origFetch = window.fetch.bind(window);
                window.__holdArchive = true;
                window.fetch = (input, init) => {
                    const url = typeof input === "string" ? input : (input && input.url) || "";
                    if (window.__holdArchive && url.includes("/_tfb/api/archive")) {
                        return new Promise((_resolve, reject) => {
                            const sig = init && init.signal;
                            if (sig) sig.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
                        });
                    }
                    return origFetch(input, init);
                };
            })();"""
        )
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        ro_page.locator('input[aria-label="Select z1.bin"]').click()
        ro_page.locator('input[aria-label="Select z2.bin"]').click()
        ro_page.click("#bulk-zip-btn")
        ro_page.wait_for_function("() => document.getElementById('bulk-zip-btn')?.textContent?.includes('Cancel ZIP')")
        ro_page.click("#bulk-zip-btn")
        ro_page.wait_for_selector("#toast-container .toast:has-text('ZIP download canceled')")
        ro_page.evaluate("() => { window.__holdArchive = false; }")
        with ro_page.expect_download() as ro_dl:
            ro_page.click("#bulk-zip-btn")
        self.assertTrue(ro_dl.value.suggested_filename.endswith(".zip"))
        ro_page.wait_for_function("() => !document.getElementById('bulk-zip-btn')?.textContent?.includes('Cancel ZIP')")

    def test_v224_wave3_e2e_recursive_search_race_refresh_hidden_pruning_and_selection_disclosure(self) -> None:
        root = self._make_temp_dir()
        (root / "alpha_hit.txt").write_text("alpha", encoding="utf-8")
        (root / "beta_hit.txt").write_text("beta", encoding="utf-8")
        sub = root / "sub"
        sub.mkdir()
        (sub / "beta_deep.txt").write_text("deep", encoding="utf-8")
        hidden_dir = root / ".hidden_dir"
        hidden_dir.mkdir()
        for idx in range(210):
            (hidden_dir / f"beta_hid_{idx:03d}.txt").write_text("hid", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))

        search_urls: list[str] = []
        hold_state = {"refresh": False}
        held_refresh: list[object] = []

        def _search_route(route) -> None:
            url = route.request.url
            search_urls.append(url)
            if hold_state["refresh"]:
                held_refresh.append(route)
                return
            route.continue_()

        page.add_init_script(
            """(() => {
                const origFetch = window.fetch.bind(window);
                window.__holdAlphaSearch = true;
                window.__alphaStarted = false;
                window.__abortedSearchUrls = [];
                window.fetch = (input, init) => {
                    const url = typeof input === "string" ? input : (input && input.url) || "";
                    if (url.includes("/_tfb/api/search")) {
                        const sig = init && init.signal;
                        if (sig) {
                            sig.addEventListener("abort", () => {
                                window.__abortedSearchUrls.push(url);
                            }, { once: true });
                        }
                        if (window.__holdAlphaSearch && url.includes("q=alpha")) {
                            window.__alphaStarted = true;
                            return new Promise((resolve, reject) => {
                                if (sig && sig.aborted) {
                                    reject(new DOMException("Aborted", "AbortError"));
                                    return;
                                }
                                if (sig) {
                                    sig.addEventListener("abort", () => {
                                        reject(new DOMException("Aborted", "AbortError"));
                                    }, { once: true });
                                }
                                window.__releaseAlpha = () => resolve(origFetch(input, init));
                            });
                        }
                    }
                    return origFetch(input, init);
                };
            })();"""
        )
        page.route("**/_tfb/api/search*", _search_route)
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # Finding 25: AbortController aborts stale q=alpha search when user types q=beta
        page.check("#recursive-toggle")
        page.fill("#filter-input", "alpha")
        page.wait_for_function("() => window.__alphaStarted === true")
        page.evaluate("() => { window.__holdAlphaSearch = false; }")
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=beta" in r.url and r.status == 200):
            page.fill("#filter-input", "beta")
        page.wait_for_selector('.name-link[title="beta_hit.txt"]')
        page.wait_for_selector('.name-link[title="beta_deep.txt"]')
        self.assertEqual(page.locator('.name-link[title="alpha_hit.txt"]').count(), 0)
        aborted_urls = page.evaluate("() => window.__abortedSearchUrls")
        self.assertTrue(any("q=alpha" in u for u in aborted_urls), f"expected q=alpha abort in {aborted_urls}")

        # Finding 27: Hidden-subtree pruning via include_hidden=0|1
        self.assertTrue(any("include_hidden=0" in u and "q=beta" in u for u in search_urls), search_urls)
        self.assertNotIn("search truncated", page.locator("#footer-stats").text_content() or "")
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "include_hidden=1" in r.url and r.status == 200):
            page.check("#hidden-toggle")
        page.wait_for_function("() => (document.getElementById('footer-stats')?.textContent || '').includes('search truncated')")
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "include_hidden=0" in r.url and r.status == 200):
            page.uncheck("#hidden-toggle")
        page.wait_for_function("() => !(document.getElementById('footer-stats')?.textContent || '').includes('search truncated')")
        page.wait_for_selector('.name-link[title="beta_deep.txt"]')

        # Finding 26: Recursive search refresh keeps stale dimming & reconciles selection
        page.locator('input[aria-label="Select beta_deep.txt"]').click()
        page.wait_for_selector("#bulk-bar:not([hidden])")
        hold_state["refresh"] = True
        with page.expect_request(lambda r: "/_tfb/api/search" in r.url and "q=beta" in r.url):
            page.click("#refresh-btn")
        page.wait_for_selector("#table-shell.is-search-stale")
        self.assertIn("refreshing...", page.locator("#footer-stats").text_content() or "")
        hold_state["refresh"] = False
        self.assertEqual(len(held_refresh), 1)
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=beta" in r.url and r.status == 200):
            held_refresh.pop(0).continue_()
        page.wait_for_selector("#table-shell:not(.is-search-stale)")
        self.assertTrue(page.locator('input[aria-label="Select beta_deep.txt"]').is_checked())

        # External create + delete under nested dir updates recursive search on refresh and prunes selection
        (sub / "beta_ws_new.txt").write_text("new", encoding="utf-8")
        (sub / "beta_deep.txt").unlink()
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=beta" in r.url and r.status == 200):
            page.click("#refresh-btn")
        page.wait_for_selector('.name-link[title="beta_ws_new.txt"]', timeout=5000)
        page.wait_for_function("() => !document.querySelector('.name-link[title=\"beta_deep.txt\"]')", timeout=5000)
        page.wait_for_selector("#bulk-bar[hidden]", state="attached", timeout=5000)
        page.unroute("**/_tfb/api/search*", _search_route)

        # Risk R4: Hidden-by-filter selection disclosure (Desktop, 360px Dark reduced_motion, --read-only)
        page.uncheck("#recursive-toggle")
        page.fill("#filter-input", "")
        page.wait_for_selector('.name-link[title="alpha_hit.txt"]')
        page.locator('input[aria-label="Select alpha_hit.txt"]').click()
        page.locator('input[aria-label="Select beta_hit.txt"]').click()
        page.fill("#filter-input", "alpha")
        page.wait_for_selector("#bulk-hidden-badge:not([hidden])")
        self.assertTrue((page.locator("#bulk-summary").text_content() or "").startswith("2 selected"))
        self.assertIn("1 hidden by filter", page.locator("#bulk-summary").get_attribute("title") or "")
        self.assertEqual(page.locator("#bulk-hidden-badge").text_content(), "1 hidden by filter")

        page.click("#bulk-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertIn(
            "Includes 1 item currently hidden by active filters or search.",
            page.locator("#confirm-dialog").text_content() or "",
        )
        page.click("#confirm-cancel-btn")

        page.click("#bulk-move-btn")
        page.wait_for_selector("#picker-dialog[open]")
        self.assertIn("(1 hidden by filter)", page.locator("#picker-subtitle").text_content() or "")
        page.click("#picker-cancel-btn")

        # 360px Dark reduced_motion: zero horizontal overflow + visible badge & dialog
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('input[aria-label="Select alpha_hit.txt"]').click()
        mob.locator('input[aria-label="Select beta_hit.txt"]').click()
        mob.fill("#filter-input", "alpha")
        mob.wait_for_selector("#bulk-hidden-badge:not([hidden])")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        mob.click("#bulk-delete-btn")
        mob.wait_for_selector("#confirm-dialog[open]")
        self.assertIn(
            "Includes 1 item currently hidden by active filters or search.",
            mob.locator("#confirm-dialog").text_content() or "",
        )
        mob.click("#confirm-cancel-btn")

        # --read-only compatibility
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="dark")
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        ro_page.locator('input[aria-label="Select alpha_hit.txt"]').click()
        ro_page.locator('input[aria-label="Select beta_hit.txt"]').click()
        ro_page.fill("#filter-input", "alpha")
        ro_page.wait_for_selector("#bulk-hidden-badge:not([hidden])")
        self.assertEqual(ro_page.locator("#bulk-hidden-badge").text_content(), "1 hidden by filter")
        ro_page.fill("#filter-input", "beta")
        with ro_page.expect_response(lambda r: "/_tfb/api/search" in r.url and "include_hidden=0" in r.url and r.status == 200):
            ro_page.check("#recursive-toggle")
        ro_page.wait_for_selector('.name-link[title="beta_ws_new.txt"]')

    def _start_polling_bundle_server(self, root: Path, *, poll_interval: float = 30.0) -> str:
        cfg = BUNDLE.ServerConfig(root=root, bind="127.0.0.1", port=0, ws_ping_interval=0.0)
        srv = BUNDLE.ReusableTCPServer(("127.0.0.1", 0), BUNDLE.FileBrowserHandler, config=cfg)
        srv.fs_watcher.stop()
        srv.fs_watcher = BUNDLE.DirectoryWatcher(
            root,
            srv._on_external_fs_change,
            poll_interval=poll_interval,
            force_polling=True,
        )
        srv.fs_watcher.start()
        host, port = srv.server_address[:2]
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()

        def _stop() -> None:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

        self.addCleanup(_stop)
        return f"http://{host}:{port}"

    def test_v224_wave3_e2e_ws_reconnect_reconcile_and_uncertain_freshness_ui(self) -> None:
        # Risk R4: WS disconnect -> reconnect triggers automatic directory reconciliation
        root = self._make_temp_dir()
        (root / "seed.txt").write_text("seed", encoding="utf-8")
        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800))
        page.add_init_script(
            """(() => {
                const OrigWS = window.WebSocket;
                window.__lastWs = null;
                window.WebSocket = function(url, protocols) {
                    const ws = protocols !== undefined ? new OrigWS(url, protocols) : new OrigWS(url);
                    window.__lastWs = ws;
                    return ws;
                };
                window.WebSocket.prototype = OrigWS.prototype;
                Object.assign(window.WebSocket, OrigWS);
            })();"""
        )
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)
        page.evaluate("() => window.__lastWs.close()")
        page.wait_for_selector("#sync-status.offline")
        self.assertEqual(page.locator("#sync-status .sync-label").text_content(), "Offline")
        (root / "created_during_outage.txt").write_text("offline-drop", encoding="utf-8")
        page.wait_for_selector("#sync-status.live", timeout=5000)
        page.wait_for_selector('.name-link[title="created_during_outage.txt"]', timeout=5000)

        # Finding 47: Polling >2,000 entries displays Uncertain badge, footer hint, and click-to-refresh
        big_root = self._make_temp_dir()
        big = big_root / "big"
        big.mkdir()
        for idx in range(2001):
            (big / f"f_{idx:04d}.txt").write_text("x", encoding="utf-8")
        poll_url = self._start_polling_bundle_server(big_root, poll_interval=30.0)

        pp = self._open_page(viewport=(1280, 800))
        pp.goto(f"{poll_url}/big", wait_until="networkidle")
        pp.wait_for_selector("#file-tbody tr")
        pp.wait_for_selector("#sync-status.uncertain", timeout=5000)
        self.assertEqual(pp.locator("#sync-status .sync-label").text_content(), "Manual")
        self.assertEqual(
            pp.locator("#sync-status").get_attribute("title"),
            "Auto-refresh paused for large folder (>2,000 items) \u2014 click to refresh",
        )
        self.assertIn("manual refresh (>2,000 items)", pp.locator("#footer-stats").text_content() or "")

        (big / "zz_after_click.txt").write_text("fresh", encoding="utf-8")
        with pp.expect_response(lambda r: "/_tfb/api/list" in r.url and r.status == 200):
            pp.click("#sync-status")
        pp.wait_for_selector('.name-link[title="zz_after_click.txt"]', timeout=5000)

        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{poll_url}/big", wait_until="networkidle")
        mob.wait_for_selector("#file-tbody tr")
        mob.wait_for_selector("#sync-status.uncertain", timeout=5000)
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)

    def test_v224_defect_e2e_polling_crossing_2000_keeps_uncertain_badge(self) -> None:
        # DEF-v2.2.4-17 (E2E): After a polled folder crosses from 2,000 to 2,002 entries and the
        # user clicks Refresh, the subsequent WS watch_status frame must not revert #sync-status
        # back from .uncertain to .live.
        big_root = self._make_temp_dir()
        grow = big_root / "grow"
        grow.mkdir()
        for idx in range(2000):
            (grow / f"f_{idx:04d}.txt").write_text("x", encoding="utf-8")
        poll_url = self._start_polling_bundle_server(big_root, poll_interval=30.0)

        page = self._open_page(viewport=(1280, 800))
        page.add_init_script(
            """(() => {
                const OrigWS = window.WebSocket;
                window.__wsStatusCount = 0;
                window.WebSocket = function(url, protocols) {
                    const ws = protocols !== undefined ? new OrigWS(url, protocols) : new OrigWS(url);
                    ws.addEventListener("message", (ev) => {
                        try {
                            const msg = JSON.parse(ev.data || "{}");
                            if (msg.type === "watch_status") window.__wsStatusCount += 1;
                        } catch (_) {}
                    });
                    return ws;
                };
                window.WebSocket.prototype = OrigWS.prototype;
                Object.assign(window.WebSocket, OrigWS);
            })();"""
        )
        page.goto(f"{poll_url}/grow", wait_until="networkidle")
        page.wait_for_selector("#file-tbody tr")
        page.wait_for_selector("#sync-status.live", timeout=5000)
        page.wait_for_function("() => window.__wsStatusCount >= 1")
        before_cnt = int(page.evaluate("() => window.__wsStatusCount"))

        (grow / "f_2000.txt").write_text("x", encoding="utf-8")
        (grow / "f_2001.txt").write_text("x", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/list" in r.url and r.status == 200):
            page.click("#refresh-btn")
        page.wait_for_function(f"() => window.__wsStatusCount > {before_cnt}", timeout=5000)
        self._wait_raf(page, 4)
        self.assertTrue(
            page.locator("#sync-status").evaluate("el => el.classList.contains('uncertain')"),
            f"WS watch_status reverted badge after crossing >2,000 entries: label={page.locator('#sync-status .sync-label').text_content()!r}, cls={page.locator('#sync-status').get_attribute('class')!r}",
        )
        self.assertEqual(page.locator("#sync-status .sync-label").text_content(), "Manual")

    def test_v225_wave1b_c05_c07_picker_and_dnd_source_and_dest_replacement(self) -> None:
        root = self._make_temp_dir()
        for fname in ("src_pick.txt", "src_dnd.txt", "m1.txt", "c1.txt", "drow.txt"):
            (root / fname).write_text(fname + "\n", encoding="utf-8")
        for dname in ("dest", "dest_m", "dest_c", "dest_row"):
            (root / dname).mkdir()
        aside = root / ".aside"
        aside.mkdir()
        (root / "parent_crumb" / "child_c").mkdir(parents=True)
        (root / "parent_crumb" / "child_c" / "bc.txt").write_text("crumb-move\n", encoding="utf-8")
        (aside / "rep_crumb" / "child_c").mkdir(parents=True)
        (root / "parent_back" / "child_b").mkdir(parents=True)
        (root / "parent_back" / "child_b" / "bb.txt").write_text("back-move\n", encoding="utf-8")
        (aside / "rep_back" / "child_b").mkdir(parents=True)
        big_coarse = root / "big_coarse.bin"
        big_coarse.write_bytes(b"C" * (2 * 1024 * 1024 + 64))

        srv = self._start_bundle_server(root)
        # Replacing an ancestor of the watched directory emits external_removed, so
        # recoverDeletedDirectory() may probe the swapped ancestor (404) before recovering.
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(404, 409))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        def _dispatch_drag(src_sel: str, dst_sel: str, *, copy: bool = False) -> None:
            page.evaluate(
                """([srcSel, dstSel, altKey]) => {
                    const src = document.querySelector(srcSel);
                    const dst = document.querySelector(dstSel);
                    if (!src || !dst) throw new Error("missing drag node: " + srcSel + " -> " + dstSel);
                    const dt = new DataTransfer();
                    src.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt, altKey }));
                    dst.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt, altKey }));
                    dst.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt, altKey }));
                    src.dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: dt }));
                }""",
                [src_sel, dst_sel, copy],
            )

        def _open_row_action(name: str, label: str) -> None:
            page.evaluate(
                """(n) => {
                    const b = document.querySelector('button[aria-label="Actions for ' + n + '"]');
                    if (b) b.scrollIntoView({ block: 'center' });
                }""",
                name,
            )
            self._wait_raf(page, 2)
            page.click(f'button[aria-label="Actions for {name}"]')
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator(f'#row-menu .menu-item:has-text("{label}")').click()

        # C05: Picker Copy rejects file->dir source replacement
        _open_row_action("src_pick.txt", "Copy to...")
        page.wait_for_selector("#picker-dialog[open]")
        page.locator('.picker-row[data-path="/dest"]').click()
        (root / "src_pick.txt").unlink()
        (root / "src_pick.txt").mkdir()
        (root / "src_pick.txt" / "secret.txt").write_text("keep-pick", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/copy" in r.url) as cp_resp:
            page.click("#picker-submit-btn")
        cp_req_body = json.loads(cp_resp.value.request.post_data or "{}")
        self.assertIn("expected", cp_req_body)
        self.assertIn("expected_dest_id", cp_req_body)
        self.assertEqual(cp_resp.value.status, 409)
        self.assertFalse((root / "dest" / "src_pick.txt").exists())
        self.assertEqual((root / "src_pick.txt" / "secret.txt").read_text(encoding="utf-8"), "keep-pick")
        page.click("#picker-cancel-btn")
        page.wait_for_selector("#picker-dialog", state="hidden")
        page.wait_for_selector('tr[data-path="/src_pick.txt"] .icon-dir')

        # C05: DnD Copy rejects file->dir source replacement
        (root / "src_dnd.txt").unlink()
        (root / "src_dnd.txt").mkdir()
        (root / "src_dnd.txt" / "secret.txt").write_text("keep-dnd", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/copy" in r.url) as dnd_cp_resp:
            _dispatch_drag('tr[data-path="/src_dnd.txt"]', 'tr[data-drop-dir="/dest"]', copy=True)
        self.assertEqual(dnd_cp_resp.value.status, 409)
        self.assertFalse((root / "dest" / "src_dnd.txt").exists())
        self.assertEqual((root / "src_dnd.txt" / "secret.txt").read_text(encoding="utf-8"), "keep-dnd")
        page.wait_for_selector('tr[data-path="/src_dnd.txt"] .icon-dir')

        # C07: Picker Move rejects destination replacement
        _open_row_action("m1.txt", "Move to...")
        page.wait_for_selector("#picker-dialog[open]")
        page.locator('.picker-row[data-path="/dest_m"]').click()
        (root / "dest_m").rename(aside / "dest_m_old")
        (root / "dest_m").mkdir()
        with page.expect_response(lambda r: "/_tfb/api/move" in r.url) as mv_resp:
            page.click("#picker-submit-btn")
        self.assertIn("expected_dest_id", json.loads(mv_resp.value.request.post_data or "{}"))
        self.assertEqual(mv_resp.value.status, 409)
        self.assertEqual(mv_resp.value.json().get("code"), "dest_changed")
        self.assertTrue((root / "m1.txt").is_file())
        self.assertEqual(list((root / "dest_m").iterdir()), [])
        page.click("#picker-cancel-btn")
        page.wait_for_selector("#picker-dialog", state="hidden")

        # C07: Picker Copy rejects destination replacement
        _open_row_action("c1.txt", "Copy to...")
        page.wait_for_selector("#picker-dialog[open]")
        page.locator('.picker-row[data-path="/dest_c"]').click()
        (root / "dest_c").rename(aside / "dest_c_old")
        (root / "dest_c").mkdir()
        with page.expect_response(lambda r: "/_tfb/api/copy" in r.url) as cp_d_resp:
            page.click("#picker-submit-btn")
        self.assertEqual(cp_d_resp.value.status, 409)
        self.assertEqual(cp_d_resp.value.json().get("code"), "dest_changed")
        self.assertEqual(list((root / "dest_c").iterdir()), [])
        page.click("#picker-cancel-btn")
        page.wait_for_selector("#picker-dialog", state="hidden")

        # C07: DnD Move onto folder row rejects destination replacement
        self.assertTrue(page.locator('tr[data-drop-dir="/dest_row"]').get_attribute("data-drop-dir-id"))
        (root / "dest_row").rename(aside / "dest_row_old")
        (root / "dest_row").mkdir()
        with page.expect_response(lambda r: "/_tfb/api/move" in r.url) as drow_resp:
            _dispatch_drag('tr[data-path="/drow.txt"]', 'tr[data-drop-dir="/dest_row"]')
        self.assertEqual(drow_resp.value.status, 409)
        self.assertEqual(drow_resp.value.json().get("code"), "dest_changed")
        self.assertTrue((root / "drow.txt").is_file())
        self.assertEqual(list((root / "dest_row").iterdir()), [])

        # C07: DnD Move onto breadcrumb rejects destination replacement
        page.goto(f"{srv.base_url}/parent_crumb/child_c", wait_until="networkidle")
        self._wait_ready(page)
        self.assertTrue(page.locator('.crumb-item[data-drop-dir="/parent_crumb"]').get_attribute("data-drop-dir-id"))
        (root / "parent_crumb").rename(aside / "parent_crumb_old")
        (aside / "rep_crumb").rename(root / "parent_crumb")
        with page.expect_response(lambda r: "/_tfb/api/move" in r.url) as cr_resp:
            _dispatch_drag('tr[data-path="/parent_crumb/child_c/bc.txt"]', '.crumb-item[data-drop-dir="/parent_crumb"]')
        self.assertEqual(cr_resp.value.status, 409)
        self.assertEqual(cr_resp.value.json().get("code"), "dest_changed")
        self.assertTrue((aside / "parent_crumb_old" / "child_c" / "bc.txt").is_file())
        self.assertFalse((root / "parent_crumb" / "bc.txt").exists())

        # C07: DnD Move onto #back-btn rejects destination replacement
        page.goto(f"{srv.base_url}/parent_back/child_b", wait_until="networkidle")
        self._wait_ready(page)
        self.assertEqual(page.locator("#back-btn").get_attribute("data-drop-dir"), "/parent_back")
        self.assertTrue(page.locator("#back-btn").get_attribute("data-drop-dir-id"))
        (root / "parent_back").rename(aside / "parent_back_old")
        (aside / "rep_back").rename(root / "parent_back")
        with page.expect_response(lambda r: "/_tfb/api/move" in r.url) as bk_resp:
            _dispatch_drag('tr[data-path="/parent_back/child_b/bb.txt"]', "#back-btn")
        self.assertEqual(bk_resp.value.status, 409)
        self.assertEqual(bk_resp.value.json().get("code"), "dest_changed")
        self.assertTrue((aside / "parent_back_old" / "child_b" / "bb.txt").is_file())
        self.assertFalse((root / "parent_back" / "bb.txt").exists())

        # v2.3.1: Coarse-timestamp > 2 MiB UI does NOT force /_tfb/api/checksum pre-hashing before Rename & Delete;
        # it submits the 6-colon metadata expected_rev directly.
        def _flag_coarse(route) -> None:
            resp = route.fetch()
            data = json.loads(resp.text())
            for ent in data.get("entries", []):
                if ent.get("name") in ("big_coarse.bin", "big_coarse_renamed.bin"):
                    ent["coarse_timestamp"] = True
            hdrs = {k: v for k, v in resp.headers.items() if k.lower() not in ("content-encoding", "content-length")}
            route.fulfill(
                status=resp.status,
                headers=hdrs,
                content_type="application/json; charset=utf-8",
                body=json.dumps(data),
            )

        checksum_reqs: list[str] = []
        page.on("request", lambda req: checksum_reqs.append(req.url) if "/_tfb/api/checksum" in req.url else None)
        page.route("**/_tfb/api/list*", _flag_coarse)
        try:
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)
            _open_row_action("big_coarse.bin", "Rename")
            page.wait_for_selector("#prompt-dialog[open]")
            self.assertEqual(checksum_reqs, [], f"unexpected /checksum pre-hash: {checksum_reqs}")
            page.fill("#prompt-input", "big_coarse_renamed.bin")
            with page.expect_response(lambda r: "/_tfb/api/rename" in r.url) as rn_resp:
                page.click("#prompt-submit-btn")
            self.assertEqual(rn_resp.value.status, 200)
            rn_body = json.loads(rn_resp.value.request.post_data or "{}")
            self.assertEqual(str(rn_body.get("expected_rev", "")).count(":"), 6, rn_body)

            page.wait_for_selector('tr[data-path="/big_coarse_renamed.bin"]')
            checksum_reqs.clear()
            _open_row_action("big_coarse_renamed.bin", "Delete")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(checksum_reqs, [], f"unexpected /checksum pre-hash: {checksum_reqs}")
            page.click("#confirm-cancel-btn")
        finally:
            page.unroute("**/_tfb/api/list*", _flag_coarse)

    def test_v230_d09_immutable_pinned_selection_refresh_search_409_overwrite_and_row_menu(self) -> None:
        root = self._make_temp_dir()
        aside = self._make_temp_dir()
        (root / "target_a.txt").write_bytes(b"ALPHA-17-BYTES!!!")
        (root / "unchanged.txt").write_bytes(b"UNCHANGED-KEEP-!!")
        (root / "ws_auto.txt").write_bytes(b"WS-AUTO-17-BYTE!!")
        (root / "hid_sub").mkdir()
        (root / "hid_sub" / "deep.txt").write_bytes(b"DEEP-FILE-BYTES!!")
        (root / "c05_file.txt").write_bytes(b"C05-ORIG-FILE!!!!")
        (root / "ow_file.txt").write_bytes(b"OW-OLD-CONTENT!!!")
        (root / "menu_row.txt").write_bytes(b"MENU-ORIG-FILE!!!")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)
        page.wait_for_selector("#sync-status.live", timeout=5000)

        # 0. Automatic WS sync: swap ws_auto.txt without manual refresh -> auto-deselected.
        page.locator('tr[data-path="/ws_auto.txt"] input[type="checkbox"]').check()
        (root / "ws_auto.txt").rename(aside / "ws_auto_orig.txt")
        (root / "ws_auto.txt").write_bytes(b"WS-SWAP-17-BYTE!!")
        page.wait_for_selector('#toast-container .toast:has-text("Deselected 1")', timeout=8000)
        self.assertIn("ws_auto.txt", page.locator("#toast-container").text_content() or "")
        self.assertFalse(page.locator('tr[data-path="/ws_auto.txt"] input[type="checkbox"]').is_checked())

        # 1. Manual refresh: select target_a + unchanged, swap target_a -> B (same length), refresh -> target_a auto-deselected, unchanged kept.
        page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")
        page.locator('tr[data-path="/target_a.txt"] input[type="checkbox"]').check()
        page.locator('tr[data-path="/unchanged.txt"] input[type="checkbox"]').check()
        (root / "target_a.txt").rename(aside / "target_a_orig.txt")
        (root / "target_a.txt").write_bytes(b"BETA!-17-BYTES!!!")
        with page.expect_response(lambda r: "/_tfb/api/list" in r.url):
            page.click("#refresh-btn")
        page.wait_for_selector('#toast-container .toast:has-text("Deselected 1")', timeout=5000)
        self.assertIn("target_a.txt", page.locator("#toast-container").text_content() or "")
        self.assertFalse(page.locator('tr[data-path="/target_a.txt"] input[type="checkbox"]').is_checked())
        self.assertTrue(page.locator('tr[data-path="/unchanged.txt"] input[type="checkbox"]').is_checked())

        # 2. Named bulk Delete modal shows exact file names + kind counts.
        page.locator('tr[data-path="/target_a.txt"] input[type="checkbox"]').check()
        page.click("#bulk-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        msg = page.locator("#confirm-message").text_content() or ""
        self.assertIn("target_a.txt", msg)
        self.assertIn("unchanged.txt", msg)
        self.assertIn("2 files", msg)
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        page.click("#bulk-clear-btn")

        # 3. File replaced by dir with child (C05) + post-409 Force dialog cancel + auto-deselect prevents retry retargeting.
        page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")
        page.locator('tr[data-path="/c05_file.txt"] input[type="checkbox"]').check()
        (root / "c05_file.txt").rename(aside / "c05_orig.txt")
        (root / "c05_file.txt").mkdir()
        (root / "c05_file.txt" / "child.txt").write_bytes(b"KEEP-CHILD")
        page.click("#bulk-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as del_resp:
            page.click("#confirm-submit-btn")
        self.assertEqual(del_resp.value.status, 409)
        page.wait_for_function(
            "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
        )
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        page.wait_for_selector('#toast-container .toast:has-text("Delete canceled")', timeout=5000)
        page.wait_for_selector('#toast-container .toast:has-text("Deselected")', timeout=5000)
        self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        self.assertTrue((root / "c05_file.txt" / "child.txt").exists())
        self.assertFalse(page.locator('tr[data-path="/c05_file.txt"] input[type="checkbox"]').is_checked())

        # 4. Same-tab Upload Overwrite silently auto-deselects overwritten selection while Rename leaves selection untouched.
        page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")
        page.locator('tr[data-path="/ow_file.txt"] input[type="checkbox"]').check()
        page.click("#conflict-trigger")
        page.locator('#conflict-panel [data-value="overwrite"]').click()
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200):
            page.set_input_files(
                "#file-input",
                [{"name": "ow_file.txt", "mimeType": "text/plain", "buffer": b"OW-NEW-CONTENT!!!"}],
            )
        page.wait_for_function("() => !document.querySelector('tr[data-path=\"/ow_file.txt\"] input[type=\"checkbox\"]')?.checked", timeout=5000)
        self._wait_raf(page, 2)
        self.assertNotIn("overwritten", page.locator("#toast-container").text_content() or "")
        self.assertEqual(page.locator("#toast-container .toast.warn").count(), 0)
        self.assertFalse(page.locator('tr[data-path="/ow_file.txt"] input[type="checkbox"]').is_checked())
        self.assertEqual((root / "ow_file.txt").read_bytes(), b"OW-NEW-CONTENT!!!")

        page.locator('tr[data-path="/ow_file.txt"] input[type="checkbox"]').check()
        page.click("#conflict-trigger")
        page.locator('#conflict-panel [data-value="rename"]').click()
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200):
            page.set_input_files(
                "#file-input",
                [{"name": "ow_file.txt", "mimeType": "text/plain", "buffer": b"OW-RENAMED-NEW"}],
            )
        page.wait_for_selector('tr[data-path="/ow_file (1).txt"]', timeout=5000)
        self.assertTrue(page.locator('tr[data-path="/ow_file.txt"] input[type="checkbox"]').is_checked())
        page.click("#bulk-clear-btn")

        # 5. openRowMenu() freezes snapshot: swap file after menu opens -> Delete fails 409 and replacement stays intact.
        row_more = page.locator('tr[data-path="/menu_row.txt"] .row-btn[aria-haspopup="menu"]')
        row_more.click()
        page.wait_for_selector("#row-menu:not([hidden])")
        (root / "menu_row.txt").rename(aside / "menu_orig.txt")
        (root / "menu_row.txt").write_bytes(b"MENU-REPLACED-B!!")
        page.locator('#row-menu button:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as mdel_resp:
            page.click("#confirm-submit-btn")
        self.assertEqual(mdel_resp.value.status, 409)
        page.wait_for_function(
            "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
        )
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#confirm-dialog", state="hidden")
        self.assertEqual((root / "menu_row.txt").read_bytes(), b"MENU-REPLACED-B!!")

        # 6. Recursive search refresh (via #refresh-btn): same-inode edit keeps selection (v2.3.1); inode swap deselects.
        page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")
        page.fill("#filter-input", "deep")
        page.locator("#recursive-toggle").check()
        page.wait_for_selector('tr[data-path="/hid_sub/deep.txt"]', timeout=5000)
        page.locator('tr[data-path="/hid_sub/deep.txt"] input[type="checkbox"]').check()
        (root / "hid_sub" / "deep.txt").write_bytes(b"DEEP-SAME-INODE-APPEND!!")
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url):
            page.click("#refresh-btn")
        self._wait_raf(page, 2)
        self.assertTrue(page.locator('tr[data-path="/hid_sub/deep.txt"] input[type="checkbox"]').is_checked())
        (root / "hid_sub" / "deep.txt").rename(aside / "deep_orig.txt")
        (root / "hid_sub" / "deep.txt").write_bytes(b"DEEP-NEW-INODE!!!")
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url):
            page.click("#refresh-btn")
        page.wait_for_selector('#toast-container .toast:has-text("Deselected")', timeout=5000)
        self.assertFalse(page.locator('tr[data-path="/hid_sub/deep.txt"] input[type="checkbox"]').is_checked())

        # 7. Hidden-by-filter row: same-inode edit keeps selection (v2.3.1); inode swap deselects on refresh.
        page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")
        page.locator("#recursive-toggle").uncheck()
        page.fill("#filter-input", "")
        page.wait_for_selector('tr[data-path="/unchanged.txt"]', timeout=5000)
        page.locator('tr[data-path="/unchanged.txt"] input[type="checkbox"]').check()
        page.fill("#filter-input", "menu_row")
        (root / "unchanged.txt").write_bytes(b"UNCHANGED-SAME-INODE-MOD")
        with page.expect_response(lambda r: "/_tfb/api/list" in r.url):
            page.click("#refresh-btn")
        self._wait_raf(page, 2)
        self.assertIn("1 selected", page.locator("#bulk-summary").text_content() or "")
        (root / "unchanged.txt").rename(aside / "unchanged_orig.txt")
        (root / "unchanged.txt").write_bytes(b"UNCHANGED-NEW-INO")
        with page.expect_response(lambda r: "/_tfb/api/list" in r.url):
            page.click("#refresh-btn")
        page.wait_for_selector('#toast-container .toast:has-text("Deselected")', timeout=5000)
        page.fill("#filter-input", "")

        mob_page = self._open_page(viewport=(360, 740), color_scheme="dark", reduced_motion="reduce")
        mob_page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob_page)
        self._wait_raf(mob_page)
        overflow = mob_page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
        self.assertFalse(overflow, "360px dark mobile view must have zero horizontal overflow")

    def test_v230_d01_coarse_continuity_sha_disclosure_dnd_and_forged_prefix_refusal(self) -> None:
        import json

        root = self._make_temp_dir()
        aside = self._make_temp_dir()
        big_a = b"A" * (2 * 1024 * 1024 + 1)
        big_b = b"B" * (2 * 1024 * 1024 + 1)
        (root / "c_big.bin").write_bytes(big_a)
        (root / "c_swap.bin").write_bytes(big_a)
        (root / "c_dnd.bin").write_bytes(big_a)
        (root / "m_17.bin").write_bytes(b"S" * 17)
        (root / "m_2m.bin").write_bytes(b"M" * (2 * 1024 * 1024))
        (root / "m_2m1.bin").write_bytes(b"L" * (2 * 1024 * 1024 + 1))
        (root / "dst").mkdir()

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))

        def _flag_all_coarse(route) -> None:
            resp = route.fetch()
            data = json.loads(resp.text())
            for ent in data.get("entries", []):
                if ent.get("kind") == "file":
                    ent["coarse_timestamp"] = True
            hdrs = {k: v for k, v in resp.headers.items() if k.lower() not in ("content-encoding", "content-length")}
            route.fulfill(status=resp.status, headers=hdrs, content_type="application/json; charset=utf-8", body=json.dumps(data))

        chk_urls: list[str] = []
        on_chk = lambda req: chk_urls.append(req.url) if "/_tfb/api/checksum" in req.url else None
        page.on("request", on_chk)
        page.route("**/_tfb/api/list*", _flag_all_coarse)
        try:
            page.goto(f"{proxy.base_url}/", wait_until="networkidle")
            self._wait_ready(page)

            # 1. v2.3.1: Stationary > 2 MiB coarse file Rename & Copy Picker open directly with zero /checksum calls.
            page.locator('tr[data-path="/c_big.bin"] .row-btn[aria-haspopup="menu"]').click()
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator('#row-menu button:has-text("Rename")').click()
            page.wait_for_selector("#prompt-dialog[open]")
            self.assertEqual(chk_urls, [], chk_urls)
            page.click("#prompt-cancel-btn")
            page.wait_for_selector("#prompt-dialog", state="hidden")

            page.locator('tr[data-path="/c_big.bin"] .row-btn[aria-haspopup="menu"]').click()
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator('#row-menu button:has-text("Copy to...")').click()
            page.wait_for_selector("#picker-dialog[open]")
            self.assertEqual(chk_urls, [], chk_urls)
            page.click("#picker-cancel-btn")
            page.wait_for_selector("#picker-dialog", state="hidden")

            # 2. Swap A -> B (different inode) before Delete -> 409 on both normal and Force Delete, B stays intact.
            page.locator('tr[data-path="/c_swap.bin"] input[type="checkbox"]').check()
            (root / "c_swap.bin").rename(aside / "c_swap_old.bin")
            (root / "c_swap.bin").write_bytes(big_b)
            page.click("#bulk-delete-btn")
            page.wait_for_selector("#confirm-dialog[open]", timeout=5000)
            with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as sw_resp:
                page.click("#confirm-submit-btn")
            self.assertEqual(sw_resp.value.status, 409)
            page.wait_for_function(
                "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
            )
            with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as fsw_resp:
                page.click("#confirm-submit-btn")
            self.assertEqual(fsw_resp.value.status, 409)
            page.wait_for_selector("#confirm-dialog", state="hidden")
            self.assertEqual((root / "c_swap.bin").read_bytes(), big_b)
            self.assertEqual(chk_urls, [], chk_urls)

            # 3. DnD on coarse > 2 MiB file moves directly using metadata rev without forced /checksum pre-hashing.
            dispatch_js = """([srcSel, dstSel]) => {
                const src = document.querySelector(srcSel);
                const dst = document.querySelector(dstSel);
                const dt = new DataTransfer();
                src.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt }));
                dst.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
                dst.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
                src.dispatchEvent(new DragEvent('dragend', { bubbles: true, cancelable: true, dataTransfer: dt }));
            }"""
            with page.expect_response(lambda r: "/_tfb/api/move" in r.url) as dnd_resp:
                page.evaluate(dispatch_js, ['tr[data-path="/c_dnd.bin"]', 'tr[data-drop-dir="/dst"]'])
            self.assertEqual(dnd_resp.value.status, 200)
            self.assertEqual(chk_urls, [], chk_urls)
            self.assertTrue((root / "dst" / "c_dnd.bin").exists())
            self.assertFalse((root / "c_dnd.bin").exists())

            # 4. Mixed-size batch (17 B, 2,097,152 B, 2,097,153 B): zero /checksum calls; post-confirm swap aborts whole batch.
            page.locator('tr[data-path="/m_17.bin"] input[type="checkbox"]').check()
            page.locator('tr[data-path="/m_2m.bin"] input[type="checkbox"]').check()
            page.locator('tr[data-path="/m_2m1.bin"] input[type="checkbox"]').check()
            page.click("#bulk-delete-btn")
            page.wait_for_selector("#confirm-dialog[open]", timeout=5000)
            self.assertEqual(chk_urls, [], chk_urls)
            (root / "m_2m1.bin").rename(aside / "m_2m1_old.bin")
            (root / "m_2m1.bin").write_bytes(big_b)
            with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as mb_resp:
                page.click("#confirm-submit-btn")
            self.assertEqual(mb_resp.value.status, 409)
            page.wait_for_function(
                "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
            )
            with page.expect_response(lambda r: "/_tfb/api/list" in r.url):
                page.click("#confirm-cancel-btn")
            page.wait_for_selector("#confirm-dialog", state="hidden")
            self.assertTrue((root / "m_17.bin").exists())
            self.assertTrue((root / "m_2m.bin").exists())
            self.assertEqual((root / "m_2m1.bin").read_bytes(), big_b)
        finally:
            page.remove_listener("request", on_chk)
            page.unroute_all(behavior="ignoreErrors")

    def test_v231_e2e_live_file_force_delete_and_inode_stable_selection(self) -> None:
        root = self._make_temp_dir()
        live = root / "live_app.log"
        live.write_text("boot\n", encoding="utf-8")
        stay = root / "stay.log"
        stay.write_text("v1\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Same-inode append + refresh keeps checkbox selected with zero Deselected toast.
        page.locator('tr[data-path="/stay.log"] input[type="checkbox"]').check()
        with stay.open("a", encoding="utf-8") as fh:
            fh.write("v2-same-inode-appended-line\n")
        with page.expect_response(lambda r: "/_tfb/api/list" in r.url):
            page.click("#refresh-btn")
        self._wait_raf(page, 2)
        self.assertTrue(page.locator('tr[data-path="/stay.log"] input[type="checkbox"]').is_checked())
        self.assertNotIn("Deselected", page.locator("#toast-container").text_content() or "")
        page.click("#bulk-clear-btn")

        # 2. Active log grows after Delete confirm opens -> 409 opens Force Delete dialog -> Force Delete succeeds (200).
        page.locator('tr[data-path="/live_app.log"] .row-btn[aria-haspopup="menu"]').click()
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu button:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        with live.open("a", encoding="utf-8") as fh:
            fh.write("new-live-log-entry-during-confirm\n")
        with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as del1:
            page.click("#confirm-submit-btn")
        self.assertEqual(del1.value.status, 409)
        page.wait_for_function(
            "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
        )
        self.assertIn("Force Delete", page.locator("#confirm-submit-btn").text_content() or "")
        with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as del2:
            page.click("#confirm-submit-btn")
        self.assertEqual(del2.value.status, 200)
        del2_body = json.loads(del2.value.request.post_data or "{}")
        self.assertTrue(del2_body.get("force"), del2_body)
        page.wait_for_selector("#confirm-dialog", state="hidden")
        page.wait_for_function("() => !document.querySelector('tr[data-path=\"/live_app.log\"]')")
        self.assertFalse(live.exists())

    def test_v234_issue48_select_all_list_card_alignment_all_states_viewports_and_themes(self) -> None:
        root = self._make_temp_dir()
        few = root / "few"
        few.mkdir()
        for i in range(1, 4):
            (few / f"small_{i}.txt").write_text(f"s{i}\n", encoding="utf-8")

        many = root / "many"
        many.mkdir()
        for i in range(1, 4):
            (many / f"folder_{i}").mkdir()
        for i in range(1, 46):
            (many / f"item_{i:02d}.txt").write_text(f"row {i}\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])

        def _rect(page, sel: str) -> dict[str, float]:
            return page.evaluate(
                """(s) => {
                    const el = document.querySelector(s);
                    if (!el) throw new Error('missing selector: ' + s);
                    const r = el.getBoundingClientRect();
                    return { x: r.x, y: r.y, width: r.width, height: r.height };
                }""",
                sel,
            )

        def _assert_select_all_aligned(page, label: str, *, expect_vscroll: bool | None = None) -> None:
            if page.locator("#file-table").is_hidden():
                page.click("#view-list-btn")
            page.wait_for_selector("#file-table:not([hidden])")
            self._wait_raf(page, 2)
            list_cb = _rect(page, "#select-all")
            th_rect = _rect(page, "th.check-cell")
            row_cb = _rect(page, "tbody td.check-cell input")
            list_overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            if expect_vscroll is True:
                has_vs = page.evaluate("() => { const w = document.getElementById('table-wrap'); return w.scrollHeight > w.clientHeight + 2; }")
                self.assertTrue(has_vs, f"{label}: expected vertical scrollbar in list view")
            elif expect_vscroll is False:
                has_vs = page.evaluate("() => { const w = document.getElementById('table-wrap'); return w.scrollHeight > w.clientHeight + 2; }")
                self.assertFalse(has_vs, f"{label}: expected no vertical scrollbar in list view")

            page.click("#view-card-btn")
            page.wait_for_selector("#card-grid-view:not([hidden])")
            self._wait_raf(page, 2)
            card_cb = _rect(page, "#card-select-all")
            card_bar = _rect(page, ".card-header-bar")
            card_slot = _rect(page, ".card-check-slot")
            card_overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")

            for key in ("x", "y", "width", "height"):
                self.assertLessEqual(
                    abs(list_cb[key] - card_cb[key]),
                    0.5,
                    f"{label}: {key} mismatch list={list_cb} card={card_cb}",
                )
            self.assertLessEqual(abs(th_rect["height"] - 39.0), 0.5, f"{label}: th height={th_rect['height']}")
            self.assertLessEqual(abs(card_bar["height"] - 39.0), 0.5, f"{label}: card bar height={card_bar['height']}")
            self.assertLessEqual(abs(th_rect["width"] - 38.0), 0.5, f"{label}: th width={th_rect['width']}")
            self.assertLessEqual(abs(card_slot["width"] - 38.0), 0.5, f"{label}: card slot width={card_slot['width']}")

            sa_cx = list_cb["x"] + list_cb["width"] / 2.0
            row_cx = row_cb["x"] + row_cb["width"] / 2.0
            self.assertLessEqual(abs(sa_cx - row_cx), 0.5, f"{label}: row checkbox center {row_cx} != select-all center {sa_cx}")
            self.assertLessEqual(list_overflow, 0, f"{label}: list horizontal overflow={list_overflow}")
            self.assertLessEqual(card_overflow, 0, f"{label}: card horizontal overflow={card_overflow}")

            page.click("#view-list-btn")
            page.wait_for_selector("#file-table:not([hidden])")
            self._wait_raf(page, 2)

        def _exercise_states(page, url: str, prefix: str, *, check_checked: bool = True, expect_vscroll: bool | None = None) -> None:
            page.goto(url, wait_until="networkidle")
            self._wait_ready(page)
            if page.locator("#file-table").is_hidden():
                page.click("#view-list-btn")
                page.wait_for_selector("#file-table:not([hidden])")
            _assert_select_all_aligned(page, f"{prefix}:unchecked", expect_vscroll=expect_vscroll)

            # Indeterminate state (1 item selected, #bulk-bar visible)
            page.locator("tbody td.check-cell input").first.check()
            page.wait_for_selector("#bulk-bar:not([hidden])")
            indet = page.evaluate("() => document.getElementById('select-all').indeterminate")
            self.assertTrue(indet, f"{prefix}: expected indeterminate state")
            _assert_select_all_aligned(page, f"{prefix}:indeterminate", expect_vscroll=expect_vscroll)

            if check_checked:
                page.click("#select-all")
                self.assertTrue(page.evaluate("() => document.getElementById('select-all').checked"))
                self.assertFalse(page.evaluate("() => document.getElementById('select-all').indeterminate"))
                _assert_select_all_aligned(page, f"{prefix}:checked", expect_vscroll=expect_vscroll)

            page.click("#bulk-clear-btn")
            page.wait_for_selector("#bulk-bar[hidden]", state="attached")

        # 1. Desktop 1280x800 Light: /few (no scrollbar) and /many (scrollbar)
        d_light = self._open_page(viewport=(1280, 800), color_scheme="light")
        _exercise_states(d_light, f"{srv.base_url}/few", "1280-light-few", expect_vscroll=False)
        _exercise_states(d_light, f"{srv.base_url}/many", "1280-light-many", expect_vscroll=True)

        # 2. Desktop 1280x800 Dark: /many
        d_dark = self._open_page(viewport=(1280, 800), color_scheme="dark")
        _exercise_states(d_dark, f"{srv.base_url}/many", "1280-dark-many", expect_vscroll=True)

        # 3. Breakpoint 680x800 Light: /many (unchecked, indeterminate)
        mid = self._open_page(viewport=(680, 800), color_scheme="light")
        _exercise_states(mid, f"{srv.base_url}/many", "680-light-many", check_checked=False, expect_vscroll=True)

        # 4. Mobile 360x740 Dark --read-only: /many
        mob = self._open_page(viewport=(360, 740), color_scheme="dark")
        _exercise_states(mob, f"{ro_srv.base_url}/many", "360-dark-ro-many", expect_vscroll=True)

    def test_v234_issue49_unified_file_type_icons_four_surfaces_themes_mobile_and_readonly(self) -> None:
        png_1x1 = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
            "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
        )
        root = self._make_temp_dir()
        outside = self._make_temp_dir()
        outside_file = outside / "outside_secret.txt"
        outside_file.write_text("outside\n", encoding="utf-8")

        sub_dir = root / "sub_dir"
        sub_dir.mkdir()
        (sub_dir / "nested.txt").write_text("inside\n", encoding="utf-8")

        # 12 semantic file types (binary bytes for non-text/non-image so .card-icon-well stays mounted)
        (root / "report.pdf").write_bytes(b"%PDF-1.4\n\x00\x01")
        (root / "notes.md").write_text("# Notes\n", encoding="utf-8")
        (root / "budget.xlsx").write_bytes(b"PK\x03\x04\x00\x01")
        (root / "deck.pptx").write_bytes(b"PK\x03\x04\x00\x02")
        (root / "photo.png").write_bytes(png_1x1)
        (root / "movie.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00")
        (root / "song.mp3").write_bytes(b"ID3\x03\x00\x00\x00\x00")
        (root / "bundle.tar.gz").write_bytes(b"\x1f\x8b\x08\x00\x00\x00")
        (root / "app.py").write_text("print('hi')\n", encoding="utf-8")
        (root / "settings.yaml").write_text("enabled: true\n", encoding="utf-8")
        (root / "store.sqlite3").write_bytes(b"SQLite format 3\x00\x00")
        (root / "firmware.bin").write_bytes(b"\x00\x01\x02\x03" * 8)

        # Special extensionless & dotfiles
        (root / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
        (root / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
        (root / "README").write_text("readme text\n", encoding="utf-8")
        (root / "LICENSE").write_text("MIT\n", encoding="utf-8")
        (root / ".gitignore").write_text("*.pyc\n", encoding="utf-8")
        (root / ".env").write_text("A=1\n", encoding="utf-8")
        (root / ".env.local").write_text("B=2\n", encoding="utf-8")

        # Compound & .ts disambiguation & generic fallback & special-char filename
        (root / "types.d.ts").write_text("export type Id = string;\n", encoding="utf-8")
        (root / "app.min.js").write_text("(()=>{})()\n", encoding="utf-8")
        (root / "index.ts").write_text("export const n: number = 1;\n", encoding="utf-8")
        (root / "mystery.unknownext").write_bytes(b"\x00\x01\x02\x03")
        special_name = 'weird<tag>"name.pdf'
        (root / special_name).write_bytes(b"%PDF-1.4\n\x00\x02")

        # Symlinks
        os.symlink("report.pdf", root / "sym_to_pdf.pdf")
        os.symlink("no_such_target", root / "sym_broken")
        os.symlink(str(outside_file), root / "sym_escaped")
        os.symlink("sub_dir", root / "sym_to_dir")

        expected_types = {
            "sub_dir": "dir",
            "sym_to_dir": "dir",
            "report.pdf": "pdf",
            "notes.md": "doc",
            "budget.xlsx": "sheet",
            "deck.pptx": "slide",
            "photo.png": "image",
            "movie.mp4": "video",
            "song.mp3": "audio",
            "bundle.tar.gz": "archive",
            "app.py": "code",
            "settings.yaml": "config",
            "store.sqlite3": "db",
            "firmware.bin": "binary",
            "Dockerfile": "code",
            "Makefile": "code",
            "README": "doc",
            "LICENSE": "doc",
            ".gitignore": "config",
            ".env": "config",
            ".env.local": "config",
            "types.d.ts": "code",
            "app.min.js": "code",
            "index.ts": "code",
            "mystery.unknownext": "file",
            special_name: "pdf",
            "sym_to_pdf.pdf": "symlink",
            "sym_broken": "symlink",
            "sym_escaped": "symlink",
        }
        expected_well_badges = {
            "report.pdf": ("pdf", "PDF"),
            "budget.xlsx": ("sheet", "XLSX"),
            "deck.pptx": ("slide", "PPTX"),
            "movie.mp4": ("video", "MP4"),
            "song.mp3": ("audio", "MP3"),
            "bundle.tar.gz": ("archive", "TAR.GZ"),
            "store.sqlite3": ("db", "SQLITE3"),
            "firmware.bin": ("binary", "BIN"),
            "sym_to_pdf.pdf": ("symlink", "LINK"),
            "sym_broken": ("symlink", "LINK"),
            "sym_escaped": ("symlink", "LINK"),
            "mystery.unknownext": ("file", "UNKNOWNE"),
            special_name: ("pdf", "PDF"),
        }
        token_names = ("pdf", "doc", "sheet", "slide", "image", "video", "audio", "archive", "code", "config", "db", "binary")

        def _expected_classes(ftype: str) -> list[str]:
            if ftype == "dir":
                return ["item-icon", "icon-dir"]
            if ftype == "symlink":
                return ["item-icon", "icon-symlink"]
            return ["item-icon", "icon-file", f"is-{ftype}"]

        def _token_colors(page) -> dict[str, str]:
            return page.evaluate(
                """(names) => {
                    const out = {};
                    const probe = document.createElement('span');
                    document.body.appendChild(probe);
                    for (const k of names) {
                        probe.style.color = 'var(' + k + ')';
                        out[k] = getComputedStyle(probe).color;
                    }
                    probe.remove();
                    return out;
                }""",
                [f"--icon-{t}" for t in token_names] + ["--folder-icon", "--symlink-icon", "--file-icon"],
            )

        def _inspect_list_icons(page) -> dict[str, dict]:
            return page.evaluate(
                """() => {
                    const out = {};
                    for (const tr of document.querySelectorAll('#file-tbody tr[data-path]')) {
                        const name = tr.dataset.path.replace(/^\\//, '');
                        const icon = tr.querySelector('.item-icon');
                        const svg = icon ? icon.querySelector('svg.entry-icon-svg') : null;
                        const r = svg ? svg.getBoundingClientRect() : { width: 0, height: 0 };
                        out[name] = {
                            fileType: icon ? icon.dataset.fileType : null,
                            classes: icon ? Array.from(icon.classList) : [],
                            color: icon ? getComputedStyle(icon).color : '',
                            hasSvg: Boolean(svg),
                            ariaHidden: svg ? svg.getAttribute('aria-hidden') : null,
                            w: r.width,
                            h: r.height,
                        };
                    }
                    return out;
                }"""
            )

        def _assert_surface_icons(actual: dict[str, dict], colors: dict[str, str], surface: str) -> None:
            for name, exp_type in expected_types.items():
                self.assertIn(name, actual, f"{surface}: missing {name}")
                info = actual[name]
                self.assertEqual(info["fileType"], exp_type, f"{surface} {name}: {info}")
                self.assertEqual(info["classes"], _expected_classes(exp_type), f"{surface} {name}: {info}")
                self.assertTrue(info["hasSvg"], f"{surface} {name}: missing .entry-icon-svg")
                self.assertEqual(info["ariaHidden"], "true", f"{surface} {name}: svg aria-hidden")
                self.assertLessEqual(abs(info["w"] - 16.0), 0.5, f"{surface} {name}: svg w={info['w']}")
                self.assertLessEqual(abs(info["h"] - 16.0), 0.5, f"{surface} {name}: svg h={info['h']}")
                tok = "--folder-icon" if exp_type == "dir" else ("--symlink-icon" if exp_type == "symlink" else ("--file-icon" if exp_type == "file" else f"--icon-{exp_type}"))
                self.assertEqual(info["color"], colors[tok], f"{surface} {name}: color {info['color']} != {tok} ({colors[tok]})")

        def _inspect_card_icons(page) -> tuple[dict[str, dict], dict[str, dict]]:
            return page.evaluate(
                """() => {
                    const titles = {};
                    const wells = {};
                    for (const card of document.querySelectorAll('#card-grid-view [data-path]')) {
                        const name = card.dataset.path.replace(/^\\//, '');
                        const icon = card.querySelector('.card-title-btn .item-icon');
                        const svg = icon ? icon.querySelector('svg.entry-icon-svg') : null;
                        const r = svg ? svg.getBoundingClientRect() : { width: 0, height: 0 };
                        titles[name] = {
                            fileType: icon ? icon.dataset.fileType : null,
                            classes: icon ? Array.from(icon.classList) : [],
                            color: icon ? getComputedStyle(icon).color : '',
                            hasSvg: Boolean(svg),
                            ariaHidden: svg ? svg.getAttribute('aria-hidden') : null,
                            w: r.width,
                            h: r.height,
                        };
                        const well = card.querySelector('.card-icon-well');
                        if (well) {
                            const wsvg = well.querySelector('svg.card-type-icon');
                            const wr = wsvg ? wsvg.getBoundingClientRect() : { width: 0, height: 0 };
                            const badge = well.querySelector('.card-type-badge');
                            wells[name] = {
                                fileType: well.dataset.fileType,
                                svgClasses: wsvg ? Array.from(wsvg.classList) : [],
                                w: wr.width,
                                h: wr.height,
                                badge: badge ? badge.textContent : '',
                            };
                        }
                    }
                    return [titles, wells];
                }"""
            )

        def _inspect_picker_icons(page) -> dict[str, dict]:
            return page.evaluate(
                """() => {
                    const out = {};
                    for (const row of document.querySelectorAll('#picker-list .picker-row[data-path]')) {
                        const name = row.dataset.path.replace(/^\\//, '');
                        const icon = row.querySelector('.item-icon');
                        const svg = icon ? icon.querySelector('svg.entry-icon-svg') : null;
                        const r = svg ? svg.getBoundingClientRect() : { width: 0, height: 0 };
                        const pills = Array.from(row.querySelectorAll('.tag-pill')).map((p) => p.textContent);
                        out[name] = {
                            fileType: icon ? icon.dataset.fileType : null,
                            classes: icon ? Array.from(icon.classList) : [],
                            hasSvg: Boolean(svg),
                            w: r.width,
                            h: r.height,
                            pills,
                        };
                    }
                    return out;
                }"""
            )

        srv = self._start_bundle_server(root)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)
        page.locator("#hidden-toggle").check()
        self._wait_raf(page, 2)

        # Surface 1: List view (Light)
        light_colors = _token_colors(page)
        list_light = _inspect_list_icons(page)
        _assert_surface_icons(list_light, light_colors, "list-light")

        # Toggle to Dark theme and verify all 12 --icon-* tokens differ from Light
        page.click("#theme-btn")
        page.wait_for_function("() => document.documentElement.dataset.theme === 'dark'")
        self._wait_raf(page, 2)
        dark_colors = _token_colors(page)
        for kind in token_names:
            tok = f"--icon-{kind}"
            self.assertNotEqual(light_colors[tok], dark_colors[tok], f"{tok} must differ between light and dark")
        list_dark = _inspect_list_icons(page)
        _assert_surface_icons(list_dark, dark_colors, "list-dark")

        # Surfaces 2 & 3: Card title bar & Card preview well (Dark)
        page.click("#view-card-btn")
        page.wait_for_selector("#card-grid-view:not([hidden])")
        self._wait_raf(page, 2)
        card_titles, card_wells = _inspect_card_icons(page)
        _assert_surface_icons(card_titles, dark_colors, "card-title-dark")
        for name, (exp_type, exp_badge) in expected_well_badges.items():
            self.assertIn(name, card_wells, f"card-well missing for {name}")
            well = card_wells[name]
            self.assertEqual(well["fileType"], exp_type, f"card-well {name}: {well}")
            self.assertEqual(well["svgClasses"], ["card-type-icon", f"is-{exp_type}"], f"card-well {name}: {well}")
            self.assertLessEqual(abs(well["w"] - 34.0), 0.5, f"card-well {name}: w={well['w']}")
            self.assertLessEqual(abs(well["h"] - 34.0), 0.5, f"card-well {name}: h={well['h']}")
            self.assertEqual(well["badge"], exp_badge, f"card-well {name}: badge={well['badge']!r}")

        # Toggle back to List view for Picker checks
        page.click("#view-list-btn")
        page.wait_for_selector("#file-table:not([hidden])")
        self._wait_raf(page, 2)

        # Surface 4a: Folder picker (mode: "folder") via Move
        page.locator('tr[data-path="/report.pdf"] input[type="checkbox"]').check()
        page.click("#bulk-move-btn")
        page.wait_for_selector("#picker-dialog[open] .picker-row")
        fp_rows = _inspect_picker_icons(page)
        for dname in ("sub_dir", "sym_to_dir"):
            self.assertIn(dname, fp_rows, f"folder picker missing {dname}")
            self.assertEqual(fp_rows[dname]["fileType"], "dir")
            self.assertEqual(fp_rows[dname]["classes"], ["item-icon", "icon-dir"])
            self.assertTrue(fp_rows[dname]["hasSvg"])
            self.assertLessEqual(abs(fp_rows[dname]["w"] - 16.0), 0.5)
            self.assertLessEqual(abs(fp_rows[dname]["h"] - 16.0), 0.5)
        self.assertIn("link", fp_rows["sym_to_dir"]["pills"])
        page.click("#picker-cancel-btn")
        page.wait_for_selector("#picker-dialog", state="hidden")
        page.click("#bulk-clear-btn")

        # Surface 4b: File picker (mode: "file") via Compare with...
        page.locator('tr[data-path="/report.pdf"] .row-btn[aria-haspopup="menu"]').click()
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu button:has-text("Compare with...")').click()
        page.wait_for_selector("#picker-dialog[open] .picker-row")
        file_picker_rows = _inspect_picker_icons(page)
        for fname in (
            "app.py",
            "bundle.tar.gz",
            "Dockerfile",
            "types.d.ts",
            "index.ts",
            "settings.yaml",
            "store.sqlite3",
            "firmware.bin",
            "sym_to_pdf.pdf",
            "mystery.unknownext",
        ):
            exp_t = expected_types[fname]
            self.assertIn(fname, file_picker_rows, f"file picker missing {fname}")
            info = file_picker_rows[fname]
            self.assertEqual(info["fileType"], exp_t, f"file picker {fname}: {info}")
            self.assertEqual(info["classes"], _expected_classes(exp_t), f"file picker {fname}: {info}")
            self.assertTrue(info["hasSvg"])
            self.assertLessEqual(abs(info["w"] - 16.0), 0.5)
            self.assertLessEqual(abs(info["h"] - 16.0), 0.5)
        self.assertIn("link", file_picker_rows["sym_to_pdf.pdf"]["pills"])
        page.click("#picker-cancel-btn")
        page.wait_for_selector("#picker-dialog", state="hidden")

        # Mobile 360x740 Dark + --read-only
        mob = self._open_page(viewport=(360, 740), color_scheme="dark")
        mob.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator("#hidden-toggle").check()
        self._wait_raf(mob, 2)
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        mob_colors = _token_colors(mob)
        _assert_surface_icons(_inspect_list_icons(mob), mob_colors, "mobile-list-dark-ro")
        mob.click("#view-card-btn")
        mob.wait_for_selector("#card-grid-view:not([hidden])")
        self._wait_raf(mob, 2)
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        mob_titles, _mob_wells = _inspect_card_icons(mob)
        _assert_surface_icons(mob_titles, mob_colors, "mobile-card-dark-ro")
        mob_btn = mob.locator('[data-path="/report.pdf"] .card-more-btn')
        mob_btn.scroll_into_view_if_needed()
        self._wait_raf(mob, 2)
        mob_btn.click()
        mob.wait_for_selector("#row-menu:not([hidden])")
        mob.locator('#row-menu button:has-text("Compare with...")').click()
        mob.wait_for_selector("#picker-dialog[open] .picker-row")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        mob_fp = _inspect_picker_icons(mob)
        self.assertEqual(mob_fp["bundle.tar.gz"]["fileType"], "archive")
        self.assertEqual(mob_fp["sym_to_pdf.pdf"]["fileType"], "symlink")

    def test_v234_defect_issue49_prototype_collision_filenames_render_plain_file_icon(self) -> None:
        root = self._make_temp_dir()
        (root / "constructor").write_bytes(b"\x00\x01\x02\x03")
        (root / "__proto__").write_bytes(b"\x00\x01\x02\x03")
        (root / "ref.txt").write_text("reference\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        targets = ("constructor", "__proto__")

        # 1. List view
        for fname in targets:
            info = page.evaluate(
                """(name) => {
                    const tr = Array.from(document.querySelectorAll('#file-tbody tr[data-path]')).find((r) => r.dataset.path === '/' + name);
                    if (!tr) return null;
                    const icon = tr.querySelector('.item-icon');
                    return { fileType: icon.dataset.fileType, classes: Array.from(icon.classList) };
                }""",
                fname,
            )
            self.assertIsNotNone(info, f"list missing {fname}")
            self.assertEqual(info["fileType"], "file", f"list {fname}: {info}")
            self.assertEqual(info["classes"], ["item-icon", "icon-file", "is-file"], f"list {fname}: {info}")

        # 2. Card view (title icon + preview well & badge)
        page.click("#view-card-btn")
        page.wait_for_selector("#card-grid-view:not([hidden])")
        self._wait_raf(page, 2)
        for fname in targets:
            info = page.evaluate(
                """(name) => {
                    const card = Array.from(document.querySelectorAll('#card-grid-view [data-path]')).find((c) => c.dataset.path === '/' + name);
                    if (!card) return null;
                    const icon = card.querySelector('.card-title-btn .item-icon');
                    const well = card.querySelector('.card-icon-well');
                    const wsvg = well ? well.querySelector('svg.card-type-icon') : null;
                    const badge = well ? well.querySelector('.card-type-badge') : null;
                    return {
                        titleType: icon ? icon.dataset.fileType : null,
                        titleClasses: icon ? Array.from(icon.classList) : [],
                        wellType: well ? well.dataset.fileType : null,
                        wellSvgClasses: wsvg ? Array.from(wsvg.classList) : [],
                        badge: badge ? badge.textContent : null,
                    };
                }""",
                fname,
            )
            self.assertIsNotNone(info, f"card missing {fname}")
            self.assertEqual(info["titleType"], "file", f"card title {fname}: {info}")
            self.assertEqual(info["titleClasses"], ["item-icon", "icon-file", "is-file"], f"card title {fname}: {info}")
            self.assertEqual(info["wellType"], "file", f"card well {fname}: {info}")
            self.assertEqual(info["wellSvgClasses"], ["card-type-icon", "is-file"], f"card well svg {fname}: {info}")
            self.assertEqual(info["badge"], "FILE", f"card badge {fname}: {info}")

        # 3. Diff Compare-with file picker
        page.locator('[data-path="/ref.txt"] .card-more-btn').click()
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu button:has-text("Compare with...")').click()
        page.wait_for_selector("#picker-dialog[open] .picker-row")
        for fname in targets:
            info = page.evaluate(
                """(name) => {
                    const row = Array.from(document.querySelectorAll('#picker-list .picker-row[data-path]')).find((r) => r.dataset.path === '/' + name);
                    if (!row) return null;
                    const icon = row.querySelector('.item-icon');
                    return { fileType: icon.dataset.fileType, classes: Array.from(icon.classList) };
                }""",
                fname,
            )
            self.assertIsNotNone(info, f"picker missing {fname}")
            self.assertEqual(info["fileType"], "file", f"picker {fname}: {info}")
            self.assertEqual(info["classes"], ["item-icon", "icon-file", "is-file"], f"picker {fname}: {info}")

    def test_v235_issue48_wide_dpr_resizer_poisoned_and_border_alignment(self) -> None:
        root = self._make_temp_dir()
        (root / "empty").mkdir()
        few = root / "few"
        few.mkdir()
        for i in range(1, 4):
            (few / f"small_{i}.txt").write_text(f"s{i}\n", encoding="utf-8")

        many = root / "many"
        many.mkdir()
        for i in range(1, 5):
            (many / f"folder_{i}").mkdir()
        for i in range(1, 46):
            (many / f"item_{i:02d}.txt").write_text(f"row {i}\n", encoding="utf-8")
        (many / "a.txt").write_text("line1\nline2\n", encoding="utf-8")
        (many / "b.txt").write_text("line1\nline3\n", encoding="utf-8")
        (many / "bin1.bin").write_bytes(b"\x00\x01\x02\x03")
        (many / "bin2.bin").write_bytes(b"\x00\x01\x02\x04")

        srv = self._start_bundle_server(root)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])

        def _rect(page, sel: str) -> dict[str, float]:
            return page.evaluate(
                """(s) => {
                    const el = document.querySelector(s);
                    if (!el) throw new Error('missing selector: ' + s);
                    const r = el.getBoundingClientRect();
                    return { x: r.x, y: r.y, width: r.width, height: r.height };
                }""",
                sel,
            )

        def _assert_exact_align(page, label: str, *, has_rows: bool = True) -> None:
            if page.locator("#file-table").is_hidden():
                page.click("#view-list-btn")
            page.wait_for_selector("#file-table:not([hidden])")
            self._wait_raf(page, 2)
            list_cb = _rect(page, "#select-all")
            th_rect = _rect(page, "th.check-cell")
            row_cb = _rect(page, "tbody td.check-cell input") if has_rows else None
            list_overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")

            page.click("#view-card-btn")
            page.wait_for_selector("#card-grid-view:not([hidden])")
            self._wait_raf(page, 2)
            card_cb = _rect(page, "#card-select-all")
            card_bar = _rect(page, ".card-header-bar")
            card_slot = _rect(page, ".card-check-slot")
            card_overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")

            for key in ("x", "y", "width", "height"):
                self.assertLessEqual(
                    abs(list_cb[key] - card_cb[key]),
                    0.01,
                    f"{label}: {key} mismatch list={list_cb} card={card_cb}",
                )
            self.assertLessEqual(abs(th_rect["width"] - 38.0), 0.05, f"{label}: th width={th_rect['width']}")
            self.assertLessEqual(abs(th_rect["height"] - 39.0), 0.05, f"{label}: th height={th_rect['height']}")
            self.assertLessEqual(abs(card_slot["width"] - 38.0), 0.05, f"{label}: card slot width={card_slot['width']}")
            self.assertLessEqual(abs(card_bar["height"] - 39.0), 0.05, f"{label}: card bar height={card_bar['height']}")
            if has_rows and row_cb is not None:
                sa_cx = list_cb["x"] + list_cb["width"] / 2.0
                row_cx = row_cb["x"] + row_cb["width"] / 2.0
                self.assertLessEqual(abs(sa_cx - row_cx), 0.01, f"{label}: row center {row_cx} != select-all {sa_cx}")
            self.assertLessEqual(list_overflow, 0, f"{label}: list overflow={list_overflow}")
            self.assertLessEqual(card_overflow, 0, f"{label}: card overflow={card_overflow}")

            page.click("#view-list-btn")
            page.wait_for_selector("#file-table:not([hidden])")
            self._wait_raf(page, 2)

        def _check_all_selection_states(page, label: str) -> None:
            _assert_exact_align(page, f"{label}:unchecked", has_rows=True)
            page.locator("tbody td.check-cell input").first.check()
            page.wait_for_selector("#bulk-bar:not([hidden])")
            self.assertTrue(page.evaluate("() => document.getElementById('select-all').indeterminate"))
            self.assertTrue(page.evaluate("() => document.getElementById('card-select-all').indeterminate"))
            _assert_exact_align(page, f"{label}:indeterminate", has_rows=True)
            page.click("#select-all")
            self.assertTrue(page.evaluate("() => document.getElementById('select-all').checked"))
            self.assertFalse(page.evaluate("() => document.getElementById('select-all').indeterminate"))
            self.assertTrue(page.evaluate("() => document.getElementById('card-select-all').checked"))
            _assert_exact_align(page, f"{label}:checked", has_rows=True)
            page.click("#bulk-clear-btn")
            page.wait_for_selector("#bulk-bar[hidden]", state="attached")

        # 1. Empty, few, wide/ultrawide viewports (1280px - 3440px)
        d_page = self._open_page(viewport=(1280, 800), color_scheme="light")
        d_page.goto(f"{srv.base_url}/empty", wait_until="networkidle")
        self._wait_ready(d_page)
        _assert_exact_align(d_page, "1280-light-empty", has_rows=False)
        d_page.set_viewport_size({"width": 1920, "height": 1080})
        self._wait_raf(d_page, 2)
        _assert_exact_align(d_page, "1920-light-empty", has_rows=False)

        d_page.set_viewport_size({"width": 1280, "height": 800})
        d_page.goto(f"{srv.base_url}/few", wait_until="networkidle")
        self._wait_ready(d_page)
        _check_all_selection_states(d_page, "1280-light-few")

        d_page.goto(f"{srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(d_page)
        for vp in ((1440, 900), (1728, 1000), (1920, 1080), (2560, 1440), (3440, 1440)):
            d_page.set_viewport_size({"width": vp[0], "height": vp[1]})
            self._wait_raf(d_page, 2)
            _check_all_selection_states(d_page, f"{vp[0]}x{vp[1]}-light-many")

        # 2. DPR 2 (Light 1280x800 and Dark 1920x1080)
        dpr_light = self._open_page(viewport=(1280, 800), color_scheme="light", device_scale_factor=2)
        dpr_light.goto(f"{srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(dpr_light)
        _check_all_selection_states(dpr_light, "1280-dpr2-light-many")

        dpr_dark = self._open_page(viewport=(1920, 1080), color_scheme="dark", device_scale_factor=2)
        dpr_dark.goto(f"{srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(dpr_dark)
        _check_all_selection_states(dpr_dark, "1920-dpr2-dark-many")

        # 3. Dark + prefers-reduced-motion: reduce & --read-only
        rm_dark = self._open_page(viewport=(1920, 1080), color_scheme="dark", reduced_motion="reduce")
        rm_dark.goto(f"{srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(rm_dark)
        _check_all_selection_states(rm_dark, "1920-dark-rm-many")

        ro_wide = self._open_page(viewport=(2560, 1440), color_scheme="dark")
        ro_wide.goto(f"{ro_srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(ro_wide)
        _check_all_selection_states(ro_wide, "2560-dark-ro-many")

        ro_mob = self._open_page(viewport=(360, 740), color_scheme="light")
        ro_mob.goto(f"{ro_srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(ro_mob)
        _check_all_selection_states(ro_mob, "360-light-ro-many")

        # 4. .file-table border model & focus accent bar (Light + Dark) vs diff tables
        for scheme in ("light", "dark"):
            b_page = self._open_page(viewport=(1280, 800), color_scheme=scheme)
            b_page.goto(f"{srv.base_url}/many", wait_until="networkidle")
            self._wait_ready(b_page)
            b_page.locator('tr[data-path="/many/a.txt"]').click()
            focused = b_page.evaluate(
                """() => {
                    const tbl = getComputedStyle(document.getElementById('file-table'));
                    const tr = document.querySelector('tr.focused');
                    const td0 = tr.querySelector('td:first-child');
                    return {
                        bc: tbl.borderCollapse,
                        bs: tbl.borderSpacing,
                        trShadow: getComputedStyle(tr).boxShadow,
                        td0Shadow: getComputedStyle(td0).boxShadow,
                    };
                }"""
            )
            self.assertEqual(focused["bc"], "separate", f"{scheme}: file-table border-collapse")
            self.assertTrue(focused["bs"].startswith("0px"), f"{scheme}: border-spacing={focused['bs']}")
            self.assertEqual(focused["trShadow"], "none", f"{scheme}: tr should not hold focus shadow")
            self.assertIn("inset", focused["td0Shadow"], f"{scheme}: td0 missing inset bar")
            self.assertIn("3px 0px 0px", focused["td0Shadow"], f"{scheme}: td0 missing 3px bar")

            b_page.locator('tr[data-path="/many/a.txt"] input').check()
            b_page.wait_for_selector("tr.selected")
            sel_focused = b_page.evaluate(
                """() => {
                    const tr = document.querySelector('tr.selected');
                    tr.classList.add('focused');
                    const out = {
                        trShadow: getComputedStyle(tr).boxShadow,
                        td0Shadow: getComputedStyle(tr.querySelector('td:first-child')).boxShadow,
                    };
                    tr.classList.remove('focused');
                    return out;
                }"""
            )
            self.assertEqual(sel_focused["trShadow"], "none")
            self.assertIn("inset", sel_focused["td0Shadow"])
            self.assertIn("3px 0px 0px", sel_focused["td0Shadow"])

            if scheme == "light":
                b_page.locator('tr[data-path="/many/b.txt"] input').check()
                b_page.click("#bulk-diff-btn")
                b_page.wait_for_selector("#diff-dialog[open] .diff-table")
                self.assertEqual(
                    b_page.evaluate("() => getComputedStyle(document.querySelector('.diff-table')).borderCollapse"),
                    "collapse",
                )
                b_page.click("#diff-close-btn")
                b_page.click("#bulk-clear-btn")
                b_page.locator('tr[data-path="/many/bin1.bin"] input').check()
                b_page.locator('tr[data-path="/many/bin2.bin"] input').check()
                b_page.click("#bulk-diff-btn")
                b_page.wait_for_selector("#diff-dialog[open] .diff-meta-table")
                self.assertEqual(
                    b_page.evaluate("() => getComputedStyle(document.querySelector('.diff-meta-table')).borderCollapse"),
                    "collapse",
                )
                b_page.click("#diff-close-btn")

        # 5. Real column-resizer drags persist [38, null, sizeW, modW, 112], stay aligned when widened, and reset <=680px
        drag_page = self._open_page(viewport=(1280, 800), color_scheme="light")
        drag_page.goto(f"{srv.base_url}/many", wait_until="networkidle")
        self._wait_ready(drag_page)

        h0 = drag_page.locator(".column-resizer").nth(0).bounding_box()
        assert h0 is not None
        drag_page.mouse.move(h0["x"] + h0["width"] / 2.0, h0["y"] + h0["height"] / 2.0)
        drag_page.mouse.down()
        drag_page.mouse.move(h0["x"] - 120, h0["y"] + h0["height"] / 2.0, steps=5)
        drag_page.mouse.up()

        h1 = drag_page.locator(".column-resizer").nth(1).bounding_box()
        assert h1 is not None
        drag_page.mouse.move(h1["x"] + h1["width"] / 2.0, h1["y"] + h1["height"] / 2.0)
        drag_page.mouse.down()
        drag_page.mouse.move(h1["x"] + 80, h1["y"] + h1["height"] / 2.0, steps=5)
        drag_page.mouse.up()

        saved_raw = drag_page.evaluate("() => localStorage.getItem('tfb_col_widths_v2')")
        self.assertIsNotNone(saved_raw)
        saved = json.loads(saved_raw or "[]")
        self.assertEqual(len(saved), 5)
        self.assertEqual(saved[0], 38)
        self.assertIsNone(saved[1])
        self.assertEqual(saved[4], 112)
        size_w, mod_w = saved[2], saved[3]
        self.assertGreaterEqual(size_w, 96)
        self.assertGreaterEqual(mod_w, 150)

        col_styles = drag_page.evaluate("() => Array.from(document.querySelectorAll('#file-table col')).map(c => c.style.width)")
        self.assertEqual(col_styles, ["38px", "auto", f"{size_w}px", f"{mod_w}px", "112px"])

        drag_page.set_viewport_size({"width": 2560, "height": 1440})
        self._wait_raf(drag_page, 2)
        _assert_exact_align(drag_page, "drag-widened-2560", has_rows=True)
        drag_page.reload(wait_until="networkidle")
        self._wait_ready(drag_page)
        _assert_exact_align(drag_page, "drag-reloaded-2560", has_rows=True)

        for narrow_vp in ((680, 800), (360, 740)):
            drag_page.set_viewport_size({"width": narrow_vp[0], "height": narrow_vp[1]})
            self._wait_raf(drag_page, 2)
            _assert_exact_align(drag_page, f"drag-narrow-{narrow_vp[0]}", has_rows=True)
            size_th_w = drag_page.evaluate("() => document.querySelectorAll('#file-table th')[2].getBoundingClientRect().width")
            self.assertLess(size_th_w, size_w, f"{narrow_vp}: .col-size did not reset from {size_w}px ({size_th_w}px)")

        # 6. Self-healing poisoned & malformed tfb_col_widths_v2 across List/Card boots and 2560px
        for vp, init_view, raw_val, lbl in (
            ((1280, 800), "list", json.dumps([65, 900, 1500, 1500, 180]), "poisoned-1280-list"),
            ((1280, 800), "card", json.dumps([65, 900, 1500, 1500, 180]), "poisoned-1280-card"),
            ((2560, 1440), "list", json.dumps([65, 900, 1500, 1500, 180]), "poisoned-2560-list"),
            ((1280, 800), "list", "not-json", "corrupt-json-1280"),
            ((1280, 800), "list", '[38, null, -50, "bad", 112]', "corrupt-types-1280"),
        ):
            p_page = self._open_page(viewport=vp, color_scheme="light")
            p_page.add_init_script(
                f"localStorage.setItem('tfb_col_widths_v2', {json.dumps(raw_val)});"
                f"localStorage.setItem('tfb_view_v2', {json.dumps(init_view)});"
            )
            p_page.goto(f"{srv.base_url}/many", wait_until="networkidle")
            if init_view == "card":
                p_page.wait_for_selector("#card-grid-view:not([hidden])")
                p_page.wait_for_selector("#sync-status.live", timeout=5000)
                p_page.click("#view-list-btn")
                p_page.wait_for_selector("#file-table:not([hidden])")
            self._wait_ready(p_page)
            self._wait_raf(p_page, 2)
            state_info = p_page.evaluate(
                """() => {
                    const cols = Array.from(document.querySelectorAll('#file-table col')).map(c => c.style.width);
                    const th1 = document.querySelectorAll('#file-table th')[1].getBoundingClientRect().width;
                    const tw = document.getElementById('table-wrap');
                    return { cols, th1, wrapCW: tw.clientWidth, wrapSW: tw.scrollWidth };
                }"""
            )
            self.assertEqual((state_info["cols"][0], state_info["cols"][1], state_info["cols"][4]), ("38px", "auto", "112px"), lbl)
            self.assertGreaterEqual(state_info["th1"], 220.0, f"{lbl}: Name col shrunk to {state_info['th1']}")
            self.assertLessEqual(state_info["wrapSW"], state_info["wrapCW"], f"{lbl}: table-wrap overflow {state_info}")
            _assert_exact_align(p_page, lbl, has_rows=True)

    def test_v235_card_sort_alignment_and_inline_dropdown_width_matching(self) -> None:
        root = self._make_temp_dir()
        (root / "empty").mkdir()
        few = root / "few"
        few.mkdir()
        for i in range(1, 4):
            (few / f"small_{i}.txt").write_text(f"s{i}\n", encoding="utf-8")

        many = root / "many"
        many.mkdir()
        for i in range(1, 5):
            (many / f"folder_{i}").mkdir()
        for i in range(1, 46):
            (many / f"item_{i:02d}.txt").write_text(f"row {i}\n", encoding="utf-8")

        deep = root / "alpha" / "beta" / "gamma" / "delta"
        deep.mkdir(parents=True)
        (deep / "leaf.txt").write_text("deep\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])

        # 1. Card Mode sort control & #sort-panel across viewports, folders, themes, and --read-only
        card_cases = (
            (srv.base_url, "/empty", (1280, 800), "light", False),
            (srv.base_url, "/few", (1280, 800), "light", False),
            (srv.base_url, "/many", (1280, 800), "light", False),
            (srv.base_url, "/many", (1280, 800), "dark", False),
            (srv.base_url, "/many", (1920, 1080), "light", False),
            (srv.base_url, "/many", (480, 800), "light", False),
            (ro_srv.base_url, "/many", (360, 740), "dark", True),
        )
        for base_url, sub, vp, scheme, is_ro in card_cases:
            lbl = f"card-{vp[0]}x{vp[1]}-{scheme}-ro{int(is_ro)}{sub}"
            page = self._open_page(viewport=vp, color_scheme=scheme)
            page.goto(f"{base_url}{sub}", wait_until="networkidle")
            self._wait_ready(page)
            if is_ro:
                self.assertTrue(page.locator("#write-controls").is_hidden(), lbl)
            page.click("#view-card-btn")
            page.wait_for_selector("#card-grid-view:not([hidden])")
            self._wait_raf(page, 2)

            for opt in ("name", "size", "mtime"):
                page.click("#sort-trigger")
                page.wait_for_selector("#sort-panel:not([hidden])")
                page.locator(f'#sort-panel [data-value="{opt}"]').click()
                page.click("#sort-trigger")
                page.wait_for_selector("#sort-panel:not([hidden])")
                self._wait_raf(page, 2)
                m = page.evaluate(
                    """() => {
                        const bar = document.querySelector('.card-header-bar');
                        const grp = document.querySelector('.sort-control-group').getBoundingClientRect();
                        const trig = document.getElementById('sort-trigger').getBoundingClientRect();
                        const dir = document.getElementById('sort-dir-btn').getBoundingClientRect();
                        const panel = document.getElementById('sort-panel').getBoundingClientRect();
                        const wrapEl = document.getElementById('table-wrap');
                        const wrap = wrapEl.getBoundingClientRect();
                        const grid = document.getElementById('card-grid-view');
                        const gridR = grid.getBoundingClientRect();
                        const gridPR = parseFloat(getComputedStyle(grid).paddingRight);
                        const tCS = getComputedStyle(document.getElementById('sort-trigger'));
                        const dCS = getComputedStyle(document.getElementById('sort-dir-btn'));
                        const dirLabel = document.querySelector('.sort-dir-label');
                        const items = Array.from(document.querySelectorAll('#sort-panel .menu-item')).map((el) => ({
                            fs: getComputedStyle(el).fontSize,
                            ws: getComputedStyle(el).whiteSpace,
                        }));
                        return {
                            barPR: getComputedStyle(bar).paddingRight,
                            grpRightDiff: Math.abs(grp.right - (gridR.right - gridPR)),
                            panelDiff: Math.abs(panel.width - trig.width),
                            panelRightDiff: Math.abs(panel.right - trig.right),
                            panelInWrap: panel.left >= wrap.left - 0.5 && panel.right <= wrap.right + 0.5,
                            panelInVP: panel.left >= 0 && panel.right <= window.innerWidth,
                            seamGap: Math.abs(dir.left - trig.right),
                            tFS: tCS.fontSize,
                            dFS: dCS.fontSize,
                            tPad: tCS.padding,
                            dPad: dCS.padding,
                            dirLabelDisplay: getComputedStyle(dirLabel).display,
                            ov: document.documentElement.scrollWidth - window.innerWidth,
                            wrapHOv: wrapEl.scrollWidth - wrapEl.clientWidth,
                            items,
                        };
                    }"""
                )
                case_lbl = f"{lbl} sort={opt}"
                expected_pr = "10px" if vp[0] <= 480 else "14px"
                self.assertEqual(m["barPR"], expected_pr, case_lbl)
                self.assertLessEqual(m["grpRightDiff"], 0.5, f"{case_lbl}: grpRightDiff={m['grpRightDiff']}")
                self.assertLessEqual(m["panelRightDiff"], 0.5, f"{case_lbl}: panelRightDiff={m['panelRightDiff']}")
                if vp[0] >= 1280:
                    self.assertLessEqual(m["panelDiff"], 0.5, f"{case_lbl}: panelDiff={m['panelDiff']}")
                    self.assertEqual(m["tPad"], "0px 9px", case_lbl)
                    self.assertEqual(m["dPad"], "0px 9px", case_lbl)
                else:
                    self.assertEqual(m["dirLabelDisplay"], "none", case_lbl)
                self.assertEqual(m["tFS"], "12px", case_lbl)
                self.assertEqual(m["dFS"], "12px", case_lbl)
                self.assertLessEqual(m["seamGap"], 2.0, f"{case_lbl}: seamGap={m['seamGap']}")
                self.assertTrue(m["panelInWrap"], f"{case_lbl}: #sort-panel escaped #table-wrap")
                self.assertTrue(m["panelInVP"], f"{case_lbl}: #sort-panel escaped viewport")
                self.assertLessEqual(m["ov"], 0, f"{case_lbl}: doc overflow={m['ov']}")
                self.assertLessEqual(m["wrapHOv"], 0, f"{case_lbl}: wrap overflow={m['wrapHOv']}")
                for it in m["items"]:
                    self.assertEqual(it["fs"], "12px", case_lbl)
                    self.assertEqual(it["ws"], "nowrap", case_lbl)
                page.keyboard.press("Escape")
                self.assertTrue(page.locator("#sort-panel").is_hidden(), case_lbl)

            if sub == "/many" and vp == (1280, 800) and scheme == "light":
                # Scroll Card grid vertically and confirm #sort-panel remains visible inside #table-wrap.
                page.evaluate("() => { document.getElementById('table-wrap').scrollTop = 300; }")
                self._wait_raf(page, 2)
                page.click("#sort-trigger")
                page.wait_for_selector("#sort-panel:not([hidden])")
                sc_ok = page.evaluate(
                    """() => {
                        const p = document.getElementById('sort-panel').getBoundingClientRect();
                        const w = document.getElementById('table-wrap').getBoundingClientRect();
                        return p.left >= w.left - 0.5 && p.right <= w.right + 0.5 && p.top >= 0 && p.bottom <= window.innerHeight;
                    }"""
                )
                self.assertTrue(sc_ok, "scrolled #sort-panel must stay inside #table-wrap and viewport")
                page.keyboard.press("Escape")

                # Keyboard ArrowDown + Escape on #sort-trigger.
                page.locator("#sort-trigger").focus()
                page.keyboard.press("ArrowDown")
                page.wait_for_selector("#sort-panel:not([hidden])")
                page.keyboard.press("Escape")
                self.assertTrue(page.locator("#sort-panel").is_hidden())

                # Selection hides .sort-control-group with 0px shift on #card-grid-view.
                page.evaluate("() => { document.getElementById('table-wrap').scrollTop = 0; }")
                self._wait_raf(page, 2)
                grid_y_before = page.evaluate("() => document.getElementById('card-grid-view').getBoundingClientRect().y")
                page.locator("#card-grid-view .file-card .card-check").first.check(force=True)
                page.wait_for_selector("#bulk-bar:not([hidden])")
                self.assertEqual(
                    page.evaluate("() => getComputedStyle(document.querySelector('.sort-control-group')).visibility"),
                    "hidden",
                )
                grid_y_after = page.evaluate("() => document.getElementById('card-grid-view').getBoundingClientRect().y")
                self.assertLessEqual(abs(grid_y_after - grid_y_before), 0.5)
                self.assertLessEqual(page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)

        # 2. Inline dropdowns (#upload-more-panel, #conflict-panel) and mobile toolbar layout
        for vp, scheme in (((1280, 800), "light"), ((1280, 800), "dark"), ((1920, 1080), "light"), ((480, 800), "light"), ((360, 740), "dark")):
            lbl = f"toolbar-{vp[0]}x{vp[1]}-{scheme}"
            page = self._open_page(viewport=vp, color_scheme=scheme)
            page.goto(f"{srv.base_url}/few", wait_until="networkidle")
            self._wait_ready(page)

            page.click("#upload-more-btn")
            page.wait_for_selector("#upload-more-panel:not([hidden])")
            self._wait_raf(page, 2)
            um = page.evaluate(
                """() => {
                    const grp = document.getElementById('upload-dropdown').getBoundingClientRect();
                    const pan = document.getElementById('upload-more-panel').getBoundingClientRect();
                    const it = document.querySelector('#upload-more-panel .menu-item');
                    const itCS = getComputedStyle(it);
                    return {
                        diff: Math.abs(pan.width - grp.width),
                        inVP: pan.left >= 0 && pan.right <= window.innerWidth,
                        fs: itCS.fontSize,
                        jc: itCS.justifyContent,
                        ws: itCS.whiteSpace,
                        h: it.getBoundingClientRect().height,
                        ov: document.documentElement.scrollWidth - window.innerWidth,
                    };
                }"""
            )
            page.keyboard.press("Escape")
            self.assertEqual(um["fs"], "13px", lbl)
            self.assertEqual(um["jc"], "center", lbl)
            self.assertEqual(um["ws"], "nowrap", lbl)
            self.assertTrue(um["inVP"], f"{lbl}: #upload-more-panel escaped viewport")
            self.assertLessEqual(um["ov"], 0, f"{lbl}: upload overflow={um['ov']}")
            if vp[0] >= 1280:
                self.assertLessEqual(um["diff"], 0.5, f"{lbl}: upload panel diff={um['diff']}")

            for pol in ("rename", "overwrite", "skip"):
                page.click("#conflict-trigger")
                page.wait_for_selector("#conflict-panel:not([hidden])")
                page.locator(f'#conflict-panel [data-value="{pol}"]').click()
                page.click("#conflict-trigger")
                page.wait_for_selector("#conflict-panel:not([hidden])")
                self._wait_raf(page, 2)
                cm = page.evaluate(
                    """() => {
                        const tlCS = getComputedStyle(document.querySelector('.toolbar-left'));
                        const up = document.getElementById('upload-dropdown').getBoundingClientRect();
                        const trig = document.getElementById('conflict-trigger').getBoundingClientRect();
                        const nf = document.getElementById('new-folder-btn').getBoundingClientRect();
                        const pan = document.getElementById('conflict-panel').getBoundingClientRect();
                        const items = Array.from(document.querySelectorAll('#conflict-panel .menu-item')).map((el) => ({
                            fs: getComputedStyle(el).fontSize,
                            ws: getComputedStyle(el).whiteSpace,
                            h: el.getBoundingClientRect().height,
                        }));
                        return {
                            tlGap: tlCS.gap,
                            singleRow: Math.abs(up.top - trig.top) < 2 && Math.abs(up.top - nf.top) < 2,
                            diff: Math.abs(pan.width - trig.width),
                            inVP: pan.left >= 0 && pan.right <= window.innerWidth,
                            ov: document.documentElement.scrollWidth - window.innerWidth,
                            items,
                        };
                    }"""
                )
                page.keyboard.press("Escape")
                pol_lbl = f"{lbl} conflict={pol}"
                self.assertTrue(cm["inVP"], f"{pol_lbl}: #conflict-panel escaped viewport")
                self.assertLessEqual(cm["ov"], 0, f"{pol_lbl}: overflow={cm['ov']}")
                for it in cm["items"]:
                    self.assertEqual(it["fs"], "13px", pol_lbl)
                    self.assertEqual(it["ws"], "nowrap", pol_lbl)
                if vp[0] >= 1280:
                    self.assertLessEqual(cm["diff"], 0.5, f"{pol_lbl}: conflict panel diff={cm['diff']}")
                    self.assertLessEqual(abs(um["h"] - cm["items"][0]["h"]), 0.5, pol_lbl)
                else:
                    self.assertIn(cm["tlGap"], ("6px", "6px 6px"), pol_lbl)
                    if pol in ("rename", "skip"):
                        self.assertTrue(cm["singleRow"], f"{pol_lbl}: toolbar wrapped unexpectedly")

            if vp == (1280, 800) and scheme == "light":
                page.locator("#conflict-trigger").focus()
                page.keyboard.press("ArrowDown")
                page.wait_for_selector("#conflict-panel:not([hidden])")
                page.keyboard.press("Escape")
                self.assertTrue(page.locator("#conflict-panel").is_hidden())

        # 3. Fixed .menu-popover menus (#row-menu and #crumb-menu) keep min-width: 164px untouched
        pop_page = self._open_page(viewport=(1280, 800), color_scheme="light")
        pop_page.goto(f"{srv.base_url}/few", wait_until="networkidle")
        self._wait_ready(pop_page)

        # Single-row context menu
        pop_page.locator('tr[data-path="/few/small_1.txt"]').click(button="right")
        pop_page.wait_for_selector("#row-menu:not([hidden])")
        rm_single = pop_page.evaluate("() => ({ minW: getComputedStyle(document.getElementById('row-menu')).minWidth, w: document.getElementById('row-menu').getBoundingClientRect().width })")
        self.assertEqual(rm_single["minW"], "164px")
        self.assertGreaterEqual(rm_single["w"], 164.0)
        pop_page.keyboard.press("Escape")

        # Bulk selection context menu
        pop_page.locator('tr[data-path="/few/small_1.txt"] input').check()
        pop_page.locator('tr[data-path="/few/small_2.txt"] input').check()
        pop_page.locator('tr[data-path="/few/small_1.txt"]').click(button="right")
        pop_page.wait_for_selector("#row-menu:not([hidden])")
        rm_bulk = pop_page.evaluate("() => ({ minW: getComputedStyle(document.getElementById('row-menu')).minWidth, w: document.getElementById('row-menu').getBoundingClientRect().width })")
        self.assertEqual(rm_bulk["minW"], "164px")
        self.assertGreaterEqual(rm_bulk["w"], 164.0)
        pop_page.keyboard.press("Escape")
        pop_page.click("#bulk-clear-btn")

        # Blank-canvas context menu
        pop_page.locator("#table-wrap").click(button="right", position={"x": 400, "y": 500})
        pop_page.wait_for_selector("#row-menu:not([hidden])")
        rm_canvas = pop_page.evaluate("() => ({ minW: getComputedStyle(document.getElementById('row-menu')).minWidth, w: document.getElementById('row-menu').getBoundingClientRect().width })")
        self.assertEqual(rm_canvas["minW"], "164px")
        self.assertGreaterEqual(rm_canvas["w"], 164.0)
        pop_page.keyboard.press("Escape")

        # Breadcrumb overflow #crumb-menu at 360x740
        crumb_page = self._open_page(viewport=(360, 740), color_scheme="light")
        crumb_page.goto(f"{srv.base_url}/alpha/beta/gamma/delta", wait_until="networkidle")
        self._wait_ready(crumb_page)
        crumb_page.wait_for_selector(".crumb-ellipsis")
        crumb_page.click(".crumb-ellipsis")
        crumb_page.wait_for_selector("#crumb-menu:not([hidden])")
        cm_info = crumb_page.evaluate(
            """() => {
                const el = document.getElementById('crumb-menu');
                const r = el.getBoundingClientRect();
                return {
                    minW: getComputedStyle(el).minWidth,
                    w: r.width,
                    inVP: r.left >= 0 && r.right <= window.innerWidth,
                    ov: document.documentElement.scrollWidth - window.innerWidth,
                };
            }"""
        )
        self.assertEqual(cm_info["minW"], "164px")
        self.assertGreaterEqual(cm_info["w"], 164.0)
        self.assertTrue(cm_info["inVP"])
        self.assertLessEqual(cm_info["ov"], 0)

    def test_v235_defect_01_col_name_must_not_collapse_to_zero_on_narrow_desktop_or_resize(self) -> None:
        root = self._make_temp_dir()
        for i in range(10):
            (root / f"item_{i:02d}.txt").write_text(f"row {i}\n", encoding="utf-8")
        srv = self._start_bundle_server(root)

        def _measure(page) -> dict[str, object]:
            return page.evaluate(
                """() => {
                    const ths = Array.from(document.querySelectorAll('#file-table th')).map((h) => h.getBoundingClientRect().width);
                    const lcb = document.getElementById('select-all').getBoundingClientRect();
                    return { ths, cbX: lcb.x, cbY: lcb.y };
                }"""
            )

        def _assert_readable_and_aligned(page, label: str) -> None:
            m = _measure(page)
            ths = m["ths"]
            self.assertAlmostEqual(ths[0], 38.0, delta=0.05, msg=f"{label}: col-check={ths[0]}")
            self.assertAlmostEqual(ths[4], 112.0, delta=0.05, msg=f"{label}: col-actions={ths[4]}")
            self.assertGreaterEqual(ths[1], 220.0, msg=f"{label}: col-name collapsed to {ths[1]:.1f}px (ths={ths})")
            page.click("#view-card-btn")
            page.wait_for_selector("#card-grid-view:not([hidden])")
            self._wait_raf(page, 2)
            ccb = page.evaluate("() => { const r = document.getElementById('card-select-all').getBoundingClientRect(); return { x: r.x, y: r.y }; }")
            self.assertLessEqual(abs(m["cbX"] - ccb["x"]), 0.01, f"{label}: dx mismatch")
            self.assertLessEqual(abs(m["cbY"] - ccb["y"]), 0.01, f"{label}: dy mismatch")
            page.click("#view-list-btn")
            page.wait_for_selector("#file-table:not([hidden])")
            self._wait_raf(page, 2)

        # Scenario A: Half-screen desktop (720x800, 700x800) reload with saved wide / poisoned widths
        for vp in ((720, 800), (700, 800)):
            for saved in ([38, None, 1400, 200, 112], [65, 900, 1500, 1500, 180]):
                pg = self._open_page(viewport=vp, color_scheme="light")
                pg.add_init_script(f"localStorage.setItem('tfb_col_widths_v2', {json.dumps(json.dumps(saved))});")
                pg.goto(f"{srv.base_url}/", wait_until="networkidle")
                self._wait_ready(pg)
                self._wait_raf(pg, 2)
                _assert_readable_and_aligned(pg, f"ScenarioA-{vp[0]}x{vp[1]}-{saved}")

        # Scenario B: Mobile/narrow (360x740) boot with wide saved widths -> widen to 1280x800
        mob = self._open_page(viewport=(360, 740), color_scheme="light")
        mob.add_init_script(f"localStorage.setItem('tfb_col_widths_v2', {json.dumps(json.dumps([38, None, 1500, 1500, 112]))});")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.set_viewport_size({"width": 1280, "height": 800})
        self._wait_raf(mob, 2)
        _assert_readable_and_aligned(mob, "ScenarioB-360to1280")

        # Scenario C: Live drag on 2560x1440 -> shrink window without reload to 1280x800 and 720x800
        wide = self._open_page(viewport=(2560, 1440), color_scheme="light")
        wide.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(wide)
        h0 = wide.locator(".column-resizer").nth(0).bounding_box()
        assert h0 is not None
        wide.mouse.move(h0["x"] + h0["width"] / 2.0, h0["y"] + h0["height"] / 2.0)
        wide.mouse.down()
        wide.mouse.move(h0["x"] - 1100, h0["y"] + h0["height"] / 2.0, steps=5)
        wide.mouse.up()
        for shrink_vp in ((1280, 800), (720, 800)):
            wide.set_viewport_size({"width": shrink_vp[0], "height": shrink_vp[1]})
            self._wait_raf(wide, 2)
            _assert_readable_and_aligned(wide, f"ScenarioC-2560drag-to-{shrink_vp[0]}x{shrink_vp[1]}")
        wide.set_viewport_size({"width": 2560, "height": 1440})
        self._wait_raf(wide, 2)
        _assert_readable_and_aligned(wide, "ScenarioC-2560drag-widen-back-2560")
        restored_ths = _measure(wide)["ths"]
        self.assertGreater(restored_ths[2], 800.0, f"ScenarioC: Size column did not restore after widen-back ({restored_ths})")

    def test_v240_wave1_issue58_truncated_search_banner_limit_timeout_views_scroll_and_mobile_e2e(self) -> None:
        root = self._make_temp_dir()
        for idx in range(201):
            (root / f"tfbmatch-{idx + 1:03d}.txt").write_bytes(b"0123456789")
        small_dir = root / "small"
        small_dir.mkdir()
        (small_dir / "tfbmatch-only.txt").write_bytes(b"s")

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        ro_srv = self._start_bundle_server(root, ["--read-only"])
        ro_proxy = self._start_delaying_proxy(ro_srv.port)

        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # A. Real 201-file limit truncation (unmodified server)
        page.check("#recursive-toggle")
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=tfbmatch" in r.url and r.status == 200):
            page.fill("#filter-input", "tfbmatch")
        page.wait_for_selector("#search-truncated-banner:not([hidden])")
        self.assertEqual(page.locator("#search-truncated-banner").get_attribute("data-reason"), "limit")
        self.assertEqual(
            page.locator("#search-truncated-text").text_content(),
            "Showing first 200 matches. Additional results may exist. Refine your search.",
        )
        self.assertTrue(page.locator("#search-retry-btn").is_hidden())
        footer_lim = page.locator("#footer-stats").text_content() or ""
        self.assertIn("200+ matches (partial:", footer_lim)
        self.assertIn("search truncated", footer_lim)
        self.assertIn("Showing 1\u2013", footer_lim)
        self.assertNotIn("200 items", footer_lim)

        # Scroll persistence and #bulk-bar separation in List View
        list_banner_before = page.locator("#search-truncated-banner").bounding_box()
        list_sa_box = page.locator("#select-all").bounding_box()
        self.assertIsNotNone(list_banner_before)
        self.assertIsNotNone(list_sa_box)
        page.evaluate("() => { const w = document.getElementById('table-wrap'); w.scrollTop = w.scrollHeight; }")
        self._wait_raf(page, 2)
        list_banner_after = page.locator("#search-truncated-banner").bounding_box()
        self.assertIsNotNone(list_banner_after)
        self.assertLessEqual(abs(list_banner_after["y"] - list_banner_before["y"]), 1.0)
        self.assertGreaterEqual(list_banner_after["y"], 0.0)
        self.assertLessEqual(list_banner_after["y"] + list_banner_after["height"], 800.0)

        page.locator("#file-tbody input[type='checkbox']").first.click()
        page.wait_for_selector("#bulk-bar:not([hidden])")
        bulk_box = page.locator("#bulk-bar").bounding_box()
        self.assertIsNotNone(bulk_box)
        self.assertGreaterEqual(bulk_box["y"], list_banner_after["y"] + list_banner_after["height"] - 1.0)
        page.click("#bulk-clear-btn")
        page.wait_for_selector("#bulk-bar[hidden]", state="attached")

        # Card View parity, alignment, and scroll persistence
        page.click("#view-card-btn")
        page.wait_for_selector("#card-grid-view:not([hidden])")
        self._wait_raf(page, 2)
        self.assertTrue(page.locator("#search-truncated-banner").is_visible())
        self.assertEqual(page.locator("#search-truncated-banner").get_attribute("data-reason"), "limit")
        card_sa_box = page.locator("#card-select-all").bounding_box()
        self.assertIsNotNone(card_sa_box)
        self.assertLessEqual(abs((card_sa_box["x"] + card_sa_box["width"] / 2.0) - (list_sa_box["x"] + list_sa_box["width"] / 2.0)), 1.0)
        card_banner_before = page.locator("#search-truncated-banner").bounding_box()
        page.evaluate("() => { const w = document.getElementById('table-wrap'); w.scrollTop = w.scrollHeight; }")
        self._wait_raf(page, 2)
        card_banner_after = page.locator("#search-truncated-banner").bounding_box()
        self.assertLessEqual(abs(card_banner_after["y"] - card_banner_before["y"]), 1.0)
        page.click("#view-list-btn")
        page.wait_for_selector("#file-table:not([hidden])")

        # B. Refining search clears banner and partial footer
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=tfbmatch-001" in r.url and r.status == 200):
            page.fill("#filter-input", "tfbmatch-001")
        page.wait_for_selector("#search-truncated-banner[hidden]", state="attached")
        self.assertEqual(page.locator("#search-truncated-banner").get_attribute("data-reason"), "")
        self.assertTrue(page.locator("#search-retry-btn").is_hidden())
        footer_ref = page.locator("#footer-stats").text_content() or ""
        self.assertIn("1 item (", footer_ref)
        self.assertNotIn("search truncated", footer_ref)
        self.assertNotIn("partial", footer_ref)

        # C. Timeout truncation (0 matches and 1 partial match) + Retry clears banner
        timeout_step = [0]

        def _timeout_hook(method, target, req_body, status, resp_body):
            if "q=raretimeout" not in target:
                return None
            timeout_step[0] += 1
            if timeout_step[0] == 1:
                payload = {
                    "ok": True,
                    "query": "raretimeout",
                    "path": "/",
                    "entries": [],
                    "truncated": True,
                    "truncation_reason": "timeout",
                    "result_limit": 200,
                    "include_hidden": False,
                }
                return {"action": "replace", "status": 200, "body": json.dumps(payload).encode("utf-8")}
            if timeout_step[0] == 2:
                entry = BUNDLE.inspect_entry(root, small_dir / "tfbmatch-only.txt", follow_symlinks=False, allow_probe=False)
                payload = {
                    "ok": True,
                    "query": "raretimeout",
                    "path": "/",
                    "entries": [entry],
                    "truncated": True,
                    "truncation_reason": "timeout",
                    "result_limit": 200,
                    "include_hidden": False,
                }
                return {"action": "replace", "status": 200, "body": json.dumps(payload).encode("utf-8")}
            return None

        proxy.add_rule("GET", "/_tfb/api/search", hook=_timeout_hook)
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=raretimeout" in r.url and r.status == 200):
            page.fill("#filter-input", "raretimeout")
        page.wait_for_selector('#search-truncated-banner[data-reason="timeout"]:not([hidden])')
        self.assertEqual(
            page.locator("#search-truncated-text").text_content(),
            "Search time limit reached. Some directories were not scanned.",
        )
        self.assertTrue(page.locator("#search-retry-btn").is_visible())
        self.assertEqual(page.locator("#footer-stats").text_content(), "0+ matches (partial) \u2014 search truncated")

        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=raretimeout" in r.url and r.status == 200):
            page.click("#search-retry-btn")
        page.wait_for_function("() => (document.getElementById('footer-stats')?.textContent || '').includes('1+ match (partial: 1 file:')")
        self.assertIn("search truncated", page.locator("#footer-stats").text_content() or "")
        self.assertEqual(page.locator("#search-truncated-banner").get_attribute("data-reason"), "timeout")
        self.assertTrue(page.locator("#search-retry-btn").is_visible())

        proxy.clear_rules()
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=raretimeout" in r.url and r.status == 200):
            page.click("#search-retry-btn")
        page.wait_for_selector("#search-truncated-banner[hidden]", state="attached")
        self.assertTrue(page.locator("#search-retry-btn").is_hidden())
        self.assertEqual(page.locator("#footer-stats").text_content(), "0 items")

        # D. Uncheck Recursive, clear input, navigate into /small, and stale out-of-order response race
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=tfbmatch" in r.url and r.status == 200):
            page.fill("#filter-input", "tfbmatch")
        page.wait_for_selector("#search-truncated-banner:not([hidden])")
        page.uncheck("#recursive-toggle")
        page.wait_for_selector("#search-truncated-banner[hidden]", state="attached")

        page.check("#recursive-toggle")
        page.wait_for_selector("#search-truncated-banner:not([hidden])")
        page.fill("#filter-input", "")
        page.wait_for_selector("#search-truncated-banner[hidden]", state="attached")

        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=tfbmatch" in r.url and r.status == 200):
            page.fill("#filter-input", "tfbmatch")
        page.wait_for_selector("#search-truncated-banner:not([hidden])")
        page.keyboard.press("Control+l")
        page.wait_for_selector("#path-edit-input:visible")
        with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "path=%2Fsmall" in r.url and r.status == 200):
            page.fill("#path-edit-input", "/small")
            page.press("#path-edit-input", "Enter")
        page.wait_for_selector("#search-truncated-banner[hidden]", state="attached")
        page.wait_for_selector('.name-link[title="tfbmatch-only.txt"]')

        page.locator("#breadcrumbs .crumb-root").click()
        page.wait_for_selector("#search-truncated-banner:not([hidden])")
        page.fill("#filter-input", "")
        page.wait_for_selector("#search-truncated-banner[hidden]", state="attached")

        held_stale = []

        def _stale_route(route) -> None:
            if "q=tfbmatch" in route.request.url and "q=tfbmatch-001" not in route.request.url:
                held_stale.append(route)
                return
            route.continue_()

        page.route("**/_tfb/api/search*", _stale_route)
        try:
            with page.expect_request(lambda r: "/_tfb/api/search" in r.url and "q=tfbmatch" in r.url and "q=tfbmatch-001" not in r.url):
                page.fill("#filter-input", "tfbmatch")
            with page.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=tfbmatch-001" in r.url and r.status == 200):
                page.fill("#filter-input", "tfbmatch-001")
            page.wait_for_selector('#file-tbody .name-link[title="tfbmatch-001.txt"]')
            self.assertTrue(page.locator("#search-truncated-banner").is_hidden())
            self.assertEqual(len(held_stale), 1)
            try:
                held_stale.pop(0).continue_()
            except Exception as exc:
                self.assertIn("aborted", str(exc).lower())
            self._wait_raf(page, 3)
            self.assertTrue(page.locator("#search-truncated-banner").is_hidden())
            self.assertEqual(page.locator("#file-tbody tr").count(), 1)
            self.assertTrue(page.locator('#file-tbody .name-link[title="tfbmatch-001.txt"]').is_visible())
        finally:
            page.unroute("**/_tfb/api/search*", _stale_route)

        # Light theme banner contrast check
        light_colors = page.evaluate(
            """() => {
                const b = document.getElementById('search-truncated-banner');
                const cs = getComputedStyle(b);
                return { bg: cs.backgroundColor, fg: cs.color };
            }"""
        )
        self.assertNotEqual(light_colors["bg"], "rgba(0, 0, 0, 0)")
        self.assertNotEqual(light_colors["bg"], light_colors["fg"])

        # E. Mobile 360x740 Dark reduced-motion --read-only (limit and timeout)
        def _mob_timeout(method, target, req_body, status, resp_body):
            if "q=mobtimeout" not in target:
                return None
            payload = {
                "ok": True,
                "query": "mobtimeout",
                "path": "/",
                "entries": [],
                "truncated": True,
                "truncation_reason": "timeout",
                "result_limit": 200,
                "include_hidden": False,
            }
            return {"action": "replace", "status": 200, "body": json.dumps(payload).encode("utf-8")}

        ro_proxy.add_rule("GET", "/_tfb/api/search", hook=_mob_timeout)
        mob = self._open_page(viewport=(360, 740), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{ro_proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.check("#recursive-toggle")
        with mob.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=tfbmatch" in r.url and r.status == 200):
            mob.fill("#filter-input", "tfbmatch")
        mob.wait_for_selector('#search-truncated-banner[data-reason="limit"]:not([hidden])')
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        mob_colors = mob.evaluate(
            """() => {
                const b = document.getElementById('search-truncated-banner');
                const cs = getComputedStyle(b);
                return { bg: cs.backgroundColor, fg: cs.color };
            }"""
        )
        self.assertNotEqual(mob_colors["bg"], "rgba(0, 0, 0, 0)")
        self.assertNotEqual(mob_colors["bg"], mob_colors["fg"])

        mob_b_before = mob.locator("#search-truncated-banner").bounding_box()
        self.assertGreaterEqual(mob_b_before["x"], 0.0)
        self.assertLessEqual(mob_b_before["x"] + mob_b_before["width"], 360.0)
        mob.evaluate("() => { const w = document.getElementById('table-wrap'); w.scrollTop = w.scrollHeight; }")
        self._wait_raf(mob, 2)
        mob_b_after = mob.locator("#search-truncated-banner").bounding_box()
        self.assertLessEqual(abs(mob_b_after["y"] - mob_b_before["y"]), 1.0)

        mob.click("#view-card-btn")
        mob.wait_for_selector("#card-grid-view:not([hidden])")
        self.assertTrue(mob.locator("#search-truncated-banner").is_visible())
        mob.evaluate("() => { const w = document.getElementById('table-wrap'); w.scrollTop = w.scrollHeight; }")
        self._wait_raf(mob, 2)
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        self.assertTrue(mob.locator("#search-truncated-banner").is_visible())

        with mob.expect_response(lambda r: "/_tfb/api/search" in r.url and "q=mobtimeout" in r.url and r.status == 200):
            mob.fill("#filter-input", "mobtimeout")
        mob.wait_for_selector('#search-truncated-banner[data-reason="timeout"]:not([hidden])')
        retry_box = mob.locator("#search-retry-btn").bounding_box()
        self.assertIsNotNone(retry_box)
        self.assertGreaterEqual(retry_box["x"], 0.0)
        self.assertLessEqual(retry_box["x"] + retry_box["width"], 360.0)
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        self.assertEqual(proxy.hook_errors, [])
        self.assertEqual(ro_proxy.hook_errors, [])

