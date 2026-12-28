"""Playwright E2E tests for CRUD, WebSocket sync, readonly/token auth, upload dock, and confirm/copy."""

from __future__ import annotations

import os
from pathlib import Path
import time
import urllib.error
import urllib.request

from .e2e_harness import E2EBaseCase


class E2ECrudUploadTests(E2EBaseCase):
    def test_file_crud_upload_preview_edit_bulk_and_shortcuts(self) -> None:
        tmp = self._make_temp_dir()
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
        stage_tmp = self._make_temp_dir()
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
        tmp = self._make_temp_dir()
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
        tmp = self._make_temp_dir()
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

    def test_upload_dock_lifecycle_fifo_queue_empty_dirs_and_error_state(self) -> None:
        tmp = self._make_temp_dir()
        stage_tmp = self._make_temp_dir()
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
        tmp = self._make_temp_dir()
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

    def test_v224_wave1d_e2e_strict_428_ui_workflows_witness38_and_backslash_upload(self) -> None:
        root = self._make_temp_dir()
        (root / "doc.txt").write_text("initial-doc", encoding="utf-8")
        (root / "to_rename.txt").write_text("rename-me", encoding="utf-8")
        (root / "to_move.txt").write_text("move-me", encoding="utf-8")
        (root / "to_del.txt").write_text("del-me", encoding="utf-8")
        w38_desk = root / "w38_desk"
        w38_desk.write_text("file-desk", encoding="utf-8")
        w38_mob = root / "w38_mob"
        w38_mob.write_text("file-mob", encoding="utf-8")
        ren_victim = root / "ren_victim"
        ren_victim.write_text("ren-file", encoding="utf-8")
        (root / "dest").mkdir()

        srv = self._start_bundle_server(root)

        # 1. Desktop (1280x800, Light): normal CRUD succeeds under strict 428 lock, Witness 38, rename conflict, backslash upload.
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(400, 409))
        self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))
        captured_upload_names: list[str] = []

        def _capture_upload(route) -> None:
            hdr = route.request.headers.get("x-tfb-filename")
            if hdr is not None:
                captured_upload_names.append(hdr)
            route.continue_()

        page.route("**/_tfb/api/upload*", _capture_upload)
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # Edit + Save doc.txt
        page.locator('.name-link[title="doc.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "updated-doc")
        page.click("#preview-save-btn")
        page.wait_for_function("() => document.querySelector('#preview-body pre.preview-code')?.textContent === 'updated-doc'")
        self.assertEqual((root / "doc.txt").read_text(encoding="utf-8"), "updated-doc")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # Rename to_rename.txt -> renamed_ok.txt
        page.click('button[aria-label="Actions for to_rename.txt"]')
        page.locator('#row-menu .menu-item:has-text("Rename")').click()
        page.wait_for_selector("#prompt-dialog[open]")
        page.fill("#prompt-input", "renamed_ok.txt")
        page.click("#prompt-submit-btn")
        page.wait_for_selector('.name-link[title="renamed_ok.txt"]')
        self.assertTrue((root / "renamed_ok.txt").exists())
        self.assertFalse((root / "to_rename.txt").exists())

        # Move to_move.txt -> dest/ via #picker-dialog
        page.click('button[aria-label="Actions for to_move.txt"]')
        page.locator('#row-menu .menu-item:has-text("Move...")').click()
        page.wait_for_selector("#picker-dialog[open]")
        page.locator('.picker-row[data-path="/dest"]').click()
        page.click("#picker-submit-btn")
        page.wait_for_function("() => !document.getElementById('picker-dialog').open")
        page.wait_for_function("() => !document.querySelector('.name-link[title=\"to_move.txt\"]')")
        self.assertTrue((root / "dest" / "to_move.txt").exists())

        # Delete to_del.txt via #confirm-dialog
        page.click('button[aria-label="Actions for to_del.txt"]')
        page.locator('#row-menu .menu-item:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
        page.wait_for_function("() => !document.querySelector('.name-link[title=\"to_del.txt\"]')")
        self.assertFalse((root / "to_del.txt").exists())

        # Witness 38 on Desktop: file replaced by directory before confirm submit -> 409 preserves directory & child
        page.click('button[aria-label="Actions for w38_desk"]')
        page.locator('#row-menu .menu-item:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        w38_desk.unlink()
        w38_desk.mkdir()
        (w38_desk / "precious.txt").write_text("keep-desk", encoding="utf-8")
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
        page.wait_for_selector("#toast-container .toast:has-text('changed on disk')")
        self.assertEqual((w38_desk / "precious.txt").read_text(encoding="utf-8"), "keep-desk")

        # Rename conflict on Desktop: file replaced by directory before prompt submit -> 409 preserves directory & child
        page.click('button[aria-label="Actions for ren_victim"]')
        page.locator('#row-menu .menu-item:has-text("Rename")').click()
        page.wait_for_selector("#prompt-dialog[open]")
        ren_victim.unlink()
        ren_victim.mkdir()
        (ren_victim / "keep.txt").write_text("keep-ren", encoding="utf-8")
        page.fill("#prompt-input", "ren_after.txt")
        page.click("#prompt-submit-btn")
        page.wait_for_function("() => !document.getElementById('prompt-dialog').open")
        page.wait_for_selector("#toast-container .toast:has-text('changed on disk')")
        self.assertEqual((ren_victim / "keep.txt").read_text(encoding="utf-8"), "keep-ren")
        self.assertFalse((root / "ren_after.txt").exists())

        # Backslash upload (Finding 36): synthetic drop keeps literal backslash (%5C) in X-TFB-Filename -> 400
        page.evaluate(
            """() => {
                const dt = new DataTransfer();
                dt.items.add(new File(["bad"], "bad\\\\name.txt", { type: "text/plain" }));
                const ev = new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true });
                document.dispatchEvent(ev);
            }"""
        )
        page.wait_for_selector('#upload-status[data-state="error"]')
        page.wait_for_selector('#upload-results:has-text("backslashes are not allowed in upload paths")')
        self.assertTrue(
            any("%5c" in name.lower() for name in captured_upload_names),
            f"expected %5C in X-TFB-Filename header, got {captured_upload_names}",
        )
        self.assertFalse((root / "bad").exists())
        self.assertFalse((root / "bad\\name.txt").exists())
        page.unroute("**/_tfb/api/upload*", _capture_upload)

        # 2. Mobile (360x640, Dark, reduced_motion="reduce"): Witness 38 + zero horizontal overflow
        mob = self._open_page(
            viewport=(360, 640),
            color_scheme="dark",
            reduced_motion="reduce",
            expected_http_error_statuses=(400, 409),
        )
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.click('button[aria-label="Actions for w38_mob"]')
        mob.locator('#row-menu .menu-item:has-text("Delete")').click()
        mob.wait_for_selector("#confirm-dialog[open]")
        w38_mob.unlink()
        w38_mob.mkdir()
        (w38_mob / "mob_keep.txt").write_text("keep-mob", encoding="utf-8")
        mob.click("#confirm-submit-btn")
        mob.wait_for_function("() => !document.getElementById('confirm-dialog').open")
        mob.wait_for_selector("#toast-container .toast:has-text('changed on disk')")
        self.assertEqual((w38_mob / "mob_keep.txt").read_text(encoding="utf-8"), "keep-mob")
        self.assertLessEqual(
            mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"),
            1,
        )

        # 3. Read-only mode: write controls hidden and zero errors/dialogs/outbound requests
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800))
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        self.assertTrue(ro_page.locator("#choose-files").is_hidden())
        self.assertTrue(ro_page.locator("#new-folder-btn").is_hidden())
        self.assertTrue(ro_page.locator("#bulk-delete-btn").is_hidden())

