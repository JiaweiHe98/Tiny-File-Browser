"""Playwright E2E tests for CRUD, WebSocket sync, readonly/token auth, upload dock, and confirm/copy."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import quote

from .e2e_harness import E2EBaseCase


def _wait_for_tmp_file(directory: Path, timeout: float = 5.0) -> Path:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hits = [p for p in directory.iterdir() if p.name.startswith(".tfb-tmp-")]
        if hits:
            return hits[0]
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for staging file in {directory}")


def _wait_no_tmp_file(directory: Path, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(p.name.startswith(".tfb-tmp-") for p in directory.iterdir()):
            return
        time.sleep(0.02)
    raise AssertionError(f"staging file still present in {directory}: {[p.name for p in directory.iterdir()]}")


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
        for forbidden in ("Rename", "Move to...", "Copy to...", "Move...", "Copy...", "Delete"):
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
        self.assertIn("All files and subfolders inside will be permanently deleted. This cannot be undone.", page.locator("#confirm-hint").text_content() or "")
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
        self.assertNotIn("Selected folders", page.locator("#confirm-hint").text_content() or "")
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
        self.assertIn("Selected folders and everything inside them will be permanently deleted. This cannot be undone.", page.locator("#confirm-hint").text_content() or "")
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
        page.locator('#row-menu .menu-item:has-text("Move to...")').click()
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

        # Witness 38 on Desktop: file replaced by directory before confirm submit -> 409 opens Force Delete dialog,
        # and even Force Delete still rejects 409 (replaced on disk) preserving directory & child.
        page.click('button[aria-label="Actions for w38_desk"]')
        page.locator('#row-menu .menu-item:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        w38_desk.unlink()
        w38_desk.mkdir()
        (w38_desk / "precious.txt").write_text("keep-desk", encoding="utf-8")
        page.click("#confirm-submit-btn")
        page.wait_for_function(
            "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
        )
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
        page.wait_for_selector("#toast-container .toast:has-text('changed on disk')")
        self.assertEqual((w38_desk / "precious.txt").read_text(encoding="utf-8"), "keep-desk")

        # Rename conflict on Desktop: file replaced by directory before prompt submit -> 409 opens Force Rename dialog,
        # and Force Rename still rejects 409 preserving directory & child.
        page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")
        page.click('button[aria-label="Actions for ren_victim"]')
        page.locator('#row-menu .menu-item:has-text("Rename")').click()
        page.wait_for_selector("#prompt-dialog[open]")
        ren_victim.unlink()
        ren_victim.mkdir()
        (ren_victim / "keep.txt").write_text("keep-ren", encoding="utf-8")
        page.fill("#prompt-input", "ren_after.txt")
        page.click("#prompt-submit-btn")
        page.wait_for_function("() => !document.getElementById('prompt-dialog').open")
        page.wait_for_function(
            "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
        )
        page.click("#confirm-submit-btn")
        page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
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

        # 2. Mobile (360x640, Dark, reduced_motion="reduce"): Witness 38 + Force dialog zero horizontal overflow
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
        mob.wait_for_function(
            "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
        )
        self.assertLessEqual(
            mob.evaluate("() => { const d = document.getElementById('confirm-dialog'); return d.scrollWidth - d.clientWidth; }"),
            1,
        )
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

    def test_v224_wave2_e2e_batch_reconcile_cancel_upload_enum_errors_and_mobile(self) -> None:
        import json
        from urllib.parse import parse_qs, urlsplit

        root = self._make_temp_dir()
        del_ok = root / "del_ok.txt"
        del_ok.write_text("ok", encoding="utf-8")
        del_stale = root / "del_stale.txt"
        del_stale.write_text("stale", encoding="utf-8")
        (root / "dup_file.txt").write_text("orig-dup", encoding="utf-8")
        dest = root / "dest"
        dest.mkdir()
        (dest / "dup_file.txt").write_text("existing-dup", encoding="utf-8")
        (root / "sub").mkdir()

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(409,))
        self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Partial bulk delete reconciliation (Finding 13): completed deselected, failed remains selected
        def _partial_delete_route(route) -> None:
            del_ok.unlink(missing_ok=True)
            route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps({
                    "ok": False,
                    "code": "conflict",
                    "deleted": 1,
                    "error": "'del_stale.txt' changed on disk; delete aborted",
                    "results": [
                        {"source": "/del_ok.txt", "status": "completed"},
                        {"source": "/del_stale.txt", "status": "failed", "error": "changed on disk"},
                    ],
                }),
            )

        page.route("**/_tfb/api/delete", _partial_delete_route)
        page.locator('input[aria-label="Select del_ok.txt"]').click()
        page.locator('input[aria-label="Select del_stale.txt"]').click()
        page.click("#bulk-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-submit-btn")
        page.wait_for_function(
            "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Modified')"
        )
        page.click("#confirm-cancel-btn")
        page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
        page.wait_for_selector("#toast-container .toast:has-text('Deleted 1 item; remaining canceled')", timeout=5000)
        self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        page.wait_for_function("() => !document.querySelector('.name-link[title=\"del_ok.txt\"]')")
        self.assertTrue(page.locator('input[aria-label="Select del_stale.txt"]').is_checked())
        self.assertIn("1 selected", page.locator("#bulk-summary").text_content() or "")
        page.unroute("**/_tfb/api/delete", _partial_delete_route)
        page.click("#bulk-clear-btn")

        # 2. Picker single-item auto-rename toast (Finding 13)
        page.click('button[aria-label="Actions for dup_file.txt"]')
        page.locator('#row-menu .menu-item:has-text("Copy to...")').click()
        page.wait_for_selector("#picker-dialog[open]")
        page.locator('.picker-row[data-path="/dest"]').click()
        page.click("#picker-submit-btn")
        page.wait_for_function("() => !document.getElementById('picker-dialog').open")
        page.wait_for_selector('#toast-container .toast:has-text(\'Copied 1 item to /dest as "dup_file (1).txt"\')')
        self.assertEqual((dest / "dup_file (1).txt").read_text(encoding="utf-8"), "orig-dup")

        # 3. Auto-renamed upload status row (Finding 42)
        page.set_input_files("#file-input", [{"name": "dup_file.txt", "mimeType": "text/plain", "buffer": b"new-dup"}])
        page.wait_for_selector('#upload-status[data-state="done"]')
        page.wait_for_selector('#upload-results:has-text("Saved as dup_file (1).txt")')
        page.click("#close-upload-status")

        # 4. Honest upload cancellation (Finding 42): in-flight -> Interrupted (outcome_unknown), queued -> Canceled
        page.evaluate(
            """() => {
                window.__holdUploads = true;
                window.__origXhrSend = XMLHttpRequest.prototype.send;
                window.__origXhrAbort = XMLHttpRequest.prototype.abort;
                window.__heldUploadCount = 0;
                XMLHttpRequest.prototype.send = function(body) {
                    if (window.__holdUploads) {
                        window.__heldUploadCount += 1;
                        this.__heldFake = true;
                        this.upload.dispatchEvent(new Event("loadstart"));
                        this.upload.dispatchEvent(new ProgressEvent("progress", { loaded: 5, total: 10 }));
                        return;
                    }
                    return window.__origXhrSend.call(this, body);
                };
                XMLHttpRequest.prototype.abort = function() {
                    if (this.__heldFake) {
                        this.__heldFake = false;
                        this.dispatchEvent(new ProgressEvent("abort"));
                        return;
                    }
                    return window.__origXhrAbort.call(this);
                };
            }"""
        )
        page.set_input_files(
            "#file-input",
            [
                {"name": "q1.txt", "mimeType": "text/plain", "buffer": b"0123456789"},
                {"name": "q2.txt", "mimeType": "text/plain", "buffer": b"0123456789"},
                {"name": "q3.txt", "mimeType": "text/plain", "buffer": b"0123456789"},
            ],
        )
        page.wait_for_function("() => window.__heldUploadCount === 2")
        page.click("#cancel-upload-btn")
        page.wait_for_selector('#upload-status[data-state="warn"]')
        self.assertEqual(page.locator("#upload-status").get_attribute("data-outcome"), "outcome_unknown")
        self.assertEqual(page.locator('#upload-results [data-outcome="outcome_unknown"]').count(), 2)
        results_text = page.locator("#upload-results").text_content() or ""
        self.assertEqual(results_text.count("Interrupted"), 2, results_text)
        self.assertEqual(results_text.count("Canceled"), 1, results_text)
        self.assertIn("2 interrupted", page.locator("#upload-label").text_content() or "")
        page.evaluate(
            "() => { window.__holdUploads = false; XMLHttpRequest.prototype.send = window.__origXhrSend; XMLHttpRequest.prototype.abort = window.__origXhrAbort; }"
        )
        page.click("#close-upload-status")

        # 5. Drop enumeration errors surfaced with path and reason (Finding 17)
        page.evaluate(
            """() => {
                const ev = new Event("drop", { bubbles: true, cancelable: true });
                Object.defineProperty(ev, "dataTransfer", {
                    value: {
                        types: ["Files"],
                        files: [],
                        items: [
                            {
                                webkitGetAsEntry: () => ({
                                    isFile: false,
                                    isDirectory: true,
                                    name: "bad_dir",
                                    createReader: () => ({
                                        readEntries: (_ok, err) => err({ message: "Incomplete folder read" }),
                                    }),
                                }),
                            },
                            {
                                webkitGetAsEntry: () => ({
                                    isFile: true,
                                    isDirectory: false,
                                    name: "bad_file.txt",
                                    file: (_ok, err) => err({ message: "Unreadable file" }),
                                }),
                            },
                        ],
                    },
                });
                document.dispatchEvent(ev);
            }"""
        )
        page.wait_for_selector('#upload-status[data-state="error"]')
        err_text = page.locator("#upload-results").text_content() or ""
        self.assertIn("bad_dir", err_text)
        self.assertIn("Incomplete folder read", err_text)
        self.assertIn("bad_file.txt", err_text)
        self.assertIn("Unreadable file", err_text)
        page.click("#close-upload-status")

        # 6. Synchronous drop snapshot isolates target dir and conflict policy across navigation (Finding 41)
        upload_urls: list[str] = []

        def _record_upload(route) -> None:
            upload_urls.append(route.request.url)
            route.continue_()

        page.route("**/_tfb/api/upload*", _record_upload)
        page.click("#conflict-trigger")
        page.locator('#conflict-panel [data-value="skip"]').click()
        page.evaluate(
            """() => {
                const ev = new Event("drop", { bubbles: true, cancelable: true });
                Object.defineProperty(ev, "dataTransfer", {
                    value: {
                        types: ["Files"],
                        files: [],
                        items: [
                            {
                                webkitGetAsEntry: () => ({
                                    isFile: false,
                                    isDirectory: true,
                                    name: "snap_dir",
                                    createReader: () => {
                                        let called = false;
                                        return {
                                            readEntries: (ok) => {
                                                if (called) { ok([]); return; }
                                                called = true;
                                                window.__resolveDelayedDrop = () => ok([{
                                                    isFile: true,
                                                    isDirectory: false,
                                                    name: "delayed.txt",
                                                    file: (fok) => fok(new File(["snap-data"], "delayed.txt", { type: "text/plain" })),
                                                }]);
                                            },
                                        };
                                    },
                                }),
                            },
                        ],
                    },
                });
                document.dispatchEvent(ev);
            }"""
        )
        page.wait_for_function("() => typeof window.__resolveDelayedDrop === 'function'")
        page.locator('.name-link[title="sub"]').dblclick()
        page.wait_for_function("() => window.location.pathname === '/sub'")
        page.click("#conflict-trigger")
        page.locator('#conflict-panel [data-value="overwrite"]').click()
        page.evaluate("() => window.__resolveDelayedDrop()")
        page.wait_for_selector('#upload-status[data-state="done"]')
        page.wait_for_selector('#upload-results:has-text("snap_dir/delayed.txt")')
        self.assertTrue((root / "snap_dir" / "delayed.txt").is_file())
        self.assertFalse((root / "sub" / "snap_dir").exists())
        self.assertTrue(upload_urls, "expected upload URL to be captured")
        qs = parse_qs(urlsplit(upload_urls[-1]).query)
        self.assertEqual(qs.get("path"), ["/"])
        self.assertEqual(qs.get("conflict"), ["skip"])
        page.unroute("**/_tfb/api/upload*", _record_upload)

        # 7. Mobile (360x640, Dark, reduced_motion="reduce"): zero horizontal overflow with upload dock & picker open
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.set_input_files("#file-input", [{"name": "mob_ok.txt", "mimeType": "text/plain", "buffer": b"m"}])
        mob.wait_for_selector('#upload-status[data-state="done"]')
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        mob.click("#close-upload-status")
        mob.wait_for_selector("#upload-status", state="hidden")
        mob.click('button[aria-label="Actions for dup_file.txt"]')
        mob.locator('#row-menu .menu-item:has-text("Copy to...")').click()
        mob.wait_for_selector("#picker-dialog[open]")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)

    def test_v224_defect_e2e_empty_dirs_partial_409_must_render_dir_results(self) -> None:
        # DEF-v2.2.4-10: createEmptyDirs() in uploads-queue.js drops err.data on non-OK HTTP responses,
        # so partial dir_results from a 409 path_conflict render all 3 folders as failed instead of
        # created / failed / unattempted.
        root = self._make_temp_dir()
        (root / "blocker").write_text("file-blocking-dir", encoding="utf-8")
        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(409,))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        page.evaluate(
            """() => {
                const mkEmptyDir = (name) => ({
                    isFile: false,
                    isDirectory: true,
                    name,
                    createReader: () => ({ readEntries: (ok) => ok([]) }),
                });
                const ev = new Event("drop", { bubbles: true, cancelable: true });
                Object.defineProperty(ev, "dataTransfer", {
                    value: {
                        types: ["Files"],
                        files: [],
                        items: [
                            { webkitGetAsEntry: () => mkEmptyDir("ok_new_dir") },
                            { webkitGetAsEntry: () => mkEmptyDir("blocker") },
                            { webkitGetAsEntry: () => mkEmptyDir("later_dir") },
                        ],
                    },
                });
                document.dispatchEvent(ev);
            }"""
        )
        page.wait_for_selector('#upload-status[data-state="error"]')
        rows = page.evaluate(
            """() => Array.from(document.querySelectorAll('#upload-results li')).map(li => ({
                name: li.children[0]?.textContent || '',
                status: li.children[1]?.textContent || '',
                cls: li.children[1]?.className || '',
            }))"""
        )
        by_name = {r["name"]: r for r in rows}
        self.assertEqual(by_name["ok_new_dir"]["status"], "Folder created", f"rows={rows}")
        self.assertEqual(by_name["blocker"]["cls"], "status-err", f"rows={rows}")
        self.assertEqual(by_name["later_dir"]["status"], "Unattempted", f"rows={rows}")
        label = page.locator("#upload-label").text_content() or ""
        self.assertIn("1 empty folder", label)
        self.assertIn("1 failed", label)

    def test_v225_wave1b_a09_queued_upload_dest_changed_via_delayed_proxy(self) -> None:
        root = self._make_temp_dir()
        dest_d = root / "d"
        dest_d.mkdir()
        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)

        lock = threading.Lock()
        state = {"seen_ok": 0}
        b_arrived = threading.Barrier(2, timeout=10.0)
        b_swapped = threading.Barrier(2, timeout=10.0)

        def _hook_swap(method, target, req_body, status, resp_body) -> None:
            if status != 200:
                return
            with lock:
                if state["seen_ok"] >= 2:
                    return
                idx = state["seen_ok"]
                state["seen_ok"] += 1
            b_arrived.wait()
            if idx == 0:
                dest_d.rename(root / "orig")
                dest_d.mkdir()
            b_swapped.wait()

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_hook_swap)
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(409,))
        page.goto(f"{proxy.base_url}/d", wait_until="networkidle")
        self._wait_ready(page)

        payloads = [
            {"name": f"f{i}.txt", "mimeType": "text/plain", "buffer": f"file-{i}".encode("utf-8")}
            for i in range(1, 5)
        ]
        page.set_input_files("#file-input", payloads)
        page.wait_for_selector('#upload-status[data-state="error"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)

        self.assertEqual(proxy.hook_errors, [])
        self.assertEqual(sorted(p.name for p in (root / "orig").iterdir()), ["f1.txt", "f2.txt"])
        self.assertEqual(list(dest_d.iterdir()), [])

        label = page.locator("#upload-label").text_content() or ""
        self.assertNotIn("4 uploaded", label)
        self.assertIn("2 uploaded", label)
        self.assertIn("2 failed", label)

        rows = page.evaluate(
            """() => Array.from(document.querySelectorAll('#upload-results li')).map(li => ({
                name: li.children[0]?.textContent || '',
                status: li.children[1]?.textContent || '',
                cls: li.children[1]?.className || '',
            }))"""
        )
        by_name = {r["name"]: r for r in rows}
        for stopped_name in ("f3.txt", "f4.txt"):
            self.assertEqual(by_name[stopped_name]["cls"], "status-err", f"rows={rows}")
            self.assertTrue(
                ("Stopped (destination changed)" in by_name[stopped_name]["status"])
                or ("destination folder changed" in by_name[stopped_name]["status"]),
                f"unexpected status for {stopped_name}: {by_name[stopped_name]}",
            )

    def test_v225_wave1b_c03_copy_curl_command_and_real_curl_execution(self) -> None:
        curl_bin = shutil.which("curl")
        sh_bin = shutil.which("sh")
        self.assertIsNotNone(curl_bin, "curl binary is required for C03 E2E execution")
        self.assertIsNotNone(sh_bin, "sh binary is required for C03 E2E execution")

        root = self._make_temp_dir()
        fname = "hello 'world' file.txt"
        content = (b"0123456789abcdef" * 1024)  # 16 KiB
        (root / fname).write_bytes(content)
        srv = self._start_bundle_server(root)

        page = self._open_page(viewport=(1280, 800))
        page.add_init_script(
            """(() => {
                window.__copiedCurl = "";
                const stub = { writeText: (t) => { window.__copiedCurl = String(t); return Promise.resolve(); } };
                try {
                    Object.defineProperty(navigator, "clipboard", { value: stub, configurable: true });
                } catch (_) {
                    navigator.clipboard.writeText = stub.writeText;
                }
            })();"""
        )
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        page.locator(f'button[aria-label="Actions for {fname}"]').click()
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu .menu-item:has-text("Copy curl command")').click()
        page.wait_for_function("() => Boolean(window.__copiedCurl)")
        cmd = str(page.evaluate("() => window.__copiedCurl"))
        self.assertNotIn("-C -", cmd)
        self.assertIn("mktemp", cmd)
        self.assertIn("curl -fL -o", cmd)

        clean_env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        clean_env["NO_PROXY"] = "127.0.0.1,localhost"

        clean_dir = self._make_temp_dir()
        res_ok = subprocess.run([sh_bin, "-c", cmd], cwd=str(clean_dir), env=clean_env, capture_output=True, timeout=15, check=False)
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr.decode("utf-8", "replace"))
        self.assertEqual((clean_dir / fname).read_bytes(), content)
        self.assertEqual([p.name for p in clean_dir.iterdir()], [fname])

        existing_dir = self._make_temp_dir()
        existing_bytes = b"Z" * len(content)
        (existing_dir / fname).write_bytes(existing_bytes)
        res_ref = subprocess.run([sh_bin, "-c", cmd], cwd=str(existing_dir), env=clean_env, capture_output=True, timeout=15, check=False)
        self.assertNotEqual(res_ref.returncode, 0)
        self.assertEqual((existing_dir / fname).read_bytes(), existing_bytes)
        self.assertEqual([p.name for p in existing_dir.iterdir()], [fname])

    def test_v225_wave1b_a13_a16_delete_scope_hint_and_whitespace_prompts(self) -> None:
        root = self._make_temp_dir()
        (root / "sub_a").mkdir()
        (root / "f1.txt").write_text("one\n", encoding="utf-8")
        (root / "f2.txt").write_text("two\n", encoding="utf-8")
        os.symlink("sub_a", root / "link_dir")
        srv = self._start_bundle_server(root)

        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(400,))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        def _open_row_action(name: str, label: str) -> None:
            page.locator(f'button[aria-label="Actions for {name}"]').click()
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator(f'#row-menu .menu-item:has-text("{label}")').click()

        # A13: recursive delete scope disclosure matrix
        _open_row_action("sub_a", "Delete")
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertIn("All files and subfolders inside will be permanently deleted. This cannot be undone.", page.locator("#confirm-hint").text_content() or "")
        page.click("#confirm-cancel-btn")

        _open_row_action("f1.txt", "Delete")
        page.wait_for_selector("#confirm-dialog[open]")
        hint_f1 = page.locator("#confirm-hint").text_content() or ""
        self.assertNotIn("subfolders inside", hint_f1)
        self.assertNotIn("Selected folders", hint_f1)
        page.click("#confirm-cancel-btn")

        _open_row_action("link_dir", "Delete")
        page.wait_for_selector("#confirm-dialog[open]")
        hint_sym = page.locator("#confirm-hint").text_content() or ""
        self.assertIn("Only the symlink is removed", hint_sym)
        self.assertNotIn("subfolders inside", hint_sym)
        self.assertNotIn("Selected folders", hint_sym)
        page.click("#confirm-cancel-btn")

        page.locator('input[aria-label="Select f1.txt"]').click()
        page.locator('input[aria-label="Select f2.txt"]').click()
        page.click("#bulk-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        hint_files = page.locator("#confirm-hint").text_content() or ""
        self.assertNotIn("subfolders inside", hint_files)
        self.assertNotIn("Selected folders", hint_files)
        page.click("#confirm-cancel-btn")

        page.locator('input[aria-label="Select f2.txt"]').click()
        page.locator('input[aria-label="Select sub_a"]').click()
        page.click("#bulk-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertIn("Selected folders and everything inside them will be permanently deleted. This cannot be undone.", page.locator("#confirm-hint").text_content() or "")
        page.click("#confirm-cancel-btn")
        page.keyboard.press("Escape")

        # A16: New Folder, Rename, and Picker inline mkdir send literal whitespace without .trim()
        page.click("#new-folder-btn")
        page.wait_for_selector("#prompt-dialog[open]")
        page.fill("#prompt-input", " padded ")
        with page.expect_response(lambda r: "/_tfb/api/mkdir" in r.url) as mk_resp:
            page.click("#prompt-submit-btn")
        self.assertEqual(mk_resp.value.status, 400)
        self.assertEqual(json.loads(mk_resp.value.request.post_data or "{}").get("name"), " padded ")
        self.assertFalse((root / "padded").exists())
        self.assertFalse((root / " padded ").exists())

        _open_row_action("f1.txt", "Rename")
        page.wait_for_selector("#prompt-dialog[open]")
        page.fill("#prompt-input", " padded.txt ")
        with page.expect_response(lambda r: "/_tfb/api/rename" in r.url) as rn_resp:
            page.click("#prompt-submit-btn")
        self.assertEqual(rn_resp.value.status, 400)
        self.assertEqual(json.loads(rn_resp.value.request.post_data or "{}").get("new_name"), " padded.txt ")
        self.assertTrue((root / "f1.txt").exists())
        self.assertFalse((root / "padded.txt").exists())

        _open_row_action("f1.txt", "Move to...")
        page.wait_for_selector("#picker-dialog[open]")
        page.click("#picker-mkdir-btn")
        page.wait_for_selector("#picker-mkdir-form:not([hidden])")
        page.fill("#picker-mkdir-input", " subpad ")
        with page.expect_response(lambda r: "/_tfb/api/mkdir" in r.url) as pm_resp:
            page.click("#picker-mkdir-submit")
        self.assertEqual(pm_resp.value.status, 400)
        self.assertEqual(json.loads(pm_resp.value.request.post_data or "{}").get("name"), " subpad ")
        self.assertTrue(page.locator("#picker-status").is_visible())
        self.assertFalse((root / "subpad").exists())
        page.click("#picker-cancel-btn")

        # Mobile 360x640 dark mode + reduced motion zero horizontal overflow
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('button[aria-label="Actions for sub_a"]').click()
        mob.locator('#row-menu .menu-item:has-text("Delete")').click()
        mob.wait_for_selector("#confirm-dialog[open]")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        mob.click("#confirm-cancel-btn")
        mob.click("#new-folder-btn")
        mob.wait_for_selector("#prompt-dialog[open]")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)

        # --read-only creates zero probe files during list, search, preview, and diff
        ro_root = self._make_temp_dir()
        (ro_root / "a.txt").write_text("alpha\n", encoding="utf-8")
        (ro_root / "b.txt").write_text("beta\n", encoding="utf-8")
        ro_srv = self._start_bundle_server(ro_root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800))
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        ro_page.check("#recursive-toggle")
        with ro_page.expect_response(lambda r: "/_tfb/api/search" in r.url and r.status == 200):
            ro_page.fill("#filter-input", "a")
        ro_page.wait_for_function("() => document.querySelectorAll('#file-tbody tr').length >= 1")
        ro_page.locator('.name-link[title="a.txt"]').dblclick()
        ro_page.wait_for_selector("#preview-dialog[open]")
        ro_page.click("#preview-close-btn")
        ro_page.wait_for_selector("#preview-dialog", state="hidden")
        ro_page.uncheck("#recursive-toggle")
        ro_page.fill("#filter-input", "")
        self._wait_ready(ro_page)
        ro_page.locator('input[aria-label="Select a.txt"]').click()
        ro_page.locator('input[aria-label="Select b.txt"]').click()
        ro_page.click("#bulk-diff-btn")
        ro_page.wait_for_selector("#diff-dialog[open]")
        self.assertEqual(sorted(p.name for p in ro_root.iterdir()), ["a.txt", "b.txt"])

    def test_v225_wave1d_e2e_upload_dest_id_parent_breadcrumb_and_empty_dirs(self) -> None:
        from .helpers import BUNDLE

        root = self._make_temp_dir()
        alpha = root / "alpha"
        beta = alpha / "beta"
        beta.mkdir(parents=True)
        (beta / "seed.txt").write_text("seed\n", encoding="utf-8")
        srv = self._start_bundle_server(root)

        root_id = BUNDLE.make_dir_id(root)
        alpha_id = BUNDLE.make_dir_id(alpha)
        beta_id = BUNDLE.make_dir_id(beta)

        page = self._open_page(viewport=(1280, 800), color_scheme="dark")
        page.goto(f"{srv.base_url}/alpha/beta", wait_until="networkidle")
        self._wait_ready(page)

        def _drop_file(selector: str, filename: str, content: str, *, strip_attr: bool = False) -> None:
            page.evaluate(
                """([sel, fname, body, stripAttr]) => {
                    const target = document.querySelector(sel);
                    if (!target) throw new Error("missing drop target: " + sel);
                    if (stripAttr) delete target.dataset.dropDirId;
                    const dt = new DataTransfer();
                    dt.items.add(new File([body], fname, { type: "text/plain" }));
                    target.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: dt }));
                }""",
                [selector, filename, content, strip_attr],
            )

        # 1. Drop onto #back-btn with data-drop-dir-id present
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200) as r1:
            _drop_file("#back-btn", "via_back_attr.txt", "back-attr")
        self.assertEqual(r1.value.request.headers.get("x-tfb-dest-id"), alpha_id)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((alpha / "via_back_attr.txt").read_text(encoding="utf-8"), "back-attr")

        # 2. Drop onto root breadcrumb with data-drop-dir-id present
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200) as r2:
            _drop_file('.crumb-item[data-drop-dir="/"]', "via_crumb_attr.txt", "crumb-attr")
        self.assertEqual(r2.value.request.headers.get("x-tfb-dest-id"), root_id)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((root / "via_crumb_attr.txt").read_text(encoding="utf-8"), "crumb-attr")

        # 3. Strip data-drop-dir-id on #back-btn -> exercises state.parentDirId fallback in uploads-queue.js
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200) as r3:
            _drop_file("#back-btn", "via_parent_fallback.txt", "parent-fb", strip_attr=True)
        self.assertEqual(r3.value.request.headers.get("x-tfb-dest-id"), alpha_id)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((alpha / "via_parent_fallback.txt").read_text(encoding="utf-8"), "parent-fb")

        # 4. Strip data-drop-dir-id on root breadcrumb -> exercises state.breadcrumbDirIds fallback in uploads-queue.js
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200) as r4:
            _drop_file('.crumb-item[data-drop-dir="/"]', "via_crumb_fallback.txt", "crumb-fb", strip_attr=True)
        self.assertEqual(r4.value.request.headers.get("x-tfb-dest-id"), root_id)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((root / "via_crumb_fallback.txt").read_text(encoding="utf-8"), "crumb-fb")

        # 5. Drop empty directory onto #back-btn without data-drop-dir-id -> createEmptyDirs sends X-TFB-Dest-Id
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200) as r5:
            page.evaluate(
                """() => {
                    const target = document.querySelector("#back-btn");
                    if (!target) throw new Error("missing #back-btn");
                    delete target.dataset.dropDirId;
                    const ev = new Event("drop", { bubbles: true, cancelable: true });
                    Object.defineProperty(ev, "dataTransfer", {
                        value: {
                            types: ["Files"],
                            files: [],
                            items: [{
                                webkitGetAsEntry: () => ({
                                    isFile: false,
                                    isDirectory: true,
                                    name: "empty_drop_dir",
                                    createReader: () => ({ readEntries: (cb) => cb([]) }),
                                }),
                                getAsFile: () => null,
                            }],
                        },
                    });
                    target.dispatchEvent(ev);
                }"""
            )
        self.assertEqual(r5.value.request.headers.get("x-tfb-dest-id"), alpha_id)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertTrue((alpha / "empty_drop_dir").is_dir())

        # 6. Mobile 360x640 Dark + reduced motion: file-input upload sends currentDirId with zero horizontal overflow
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/alpha/beta", wait_until="networkidle")
        self._wait_ready(mob)
        with mob.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200) as rm:
            mob.set_input_files(
                "#file-input",
                [{"name": "mob_up.txt", "mimeType": "text/plain", "buffer": b"mobile-bytes"}],
            )
        self.assertEqual(rm.value.request.headers.get("x-tfb-dest-id"), beta_id)
        mob.wait_for_selector("#upload-status:not([hidden])")
        mob.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((beta / "mob_up.txt").read_bytes(), b"mobile-bytes")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)

    def test_v225_wave2_e2e_c04_c08_xattr_save_and_active_upload_parent_guard(self) -> None:
        root = self._make_temp_dir()
        note = root / "xattr_note.txt"
        note.write_text("initial-e2e-xattr", encoding="utf-8")
        os.chmod(note, 0o640)
        has_xattr = sys.platform.startswith("linux") and hasattr(os, "setxattr")
        if has_xattr:
            os.setxattr(note, "user.tfb_e2e", b"keep-xattr")
        active_dir = root / "active_dir"
        active_dir.mkdir()

        srv = self._start_bundle_server(root)

        # 1. Desktop Light (1280x800): Edit & Save preserves user.tfb_e2e xattr and mode 0o640
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)
        page.locator('.name-link[title="xattr_note.txt"]').dblclick()
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.fill("#preview-editor-textarea", "updated-e2e-xattr")
        page.click("#preview-save-btn")
        page.wait_for_function("() => document.querySelector('#preview-body pre.preview-code')?.textContent === 'updated-e2e-xattr'")
        self.assertEqual(note.read_text(encoding="utf-8"), "updated-e2e-xattr")
        self.assertEqual(note.stat().st_mode & 0o777, 0o640)
        if has_xattr:
            self.assertEqual(os.getxattr(note, "user.tfb_e2e"), b"keep-xattr")
        page.click("#preview-close-btn")
        page.wait_for_function("() => !document.getElementById('preview-dialog').open")

        # 2. Fetch active_dir dir_id and open paused 2 MiB raw upload (first 1 MiB sent)
        with urllib.request.urlopen(f"{srv.base_url}/_tfb/api/list?path=/", timeout=5) as resp:
            list_data = json.loads(resp.read().decode("utf-8"))
        active_ent = next(e for e in list_data["entries"] if e["name"] == "active_dir")
        active_dir_id = str(active_ent["dir_id"])

        half = b"P" * (1024 * 1024)
        up_sock = socket.create_connection(("127.0.0.1", srv.port), timeout=10)
        self.addCleanup(up_sock.close)
        up_sock.sendall(
            (
                f"POST /_tfb/api/upload?path={quote('/active_dir', safe='/')}&conflict=rename HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{srv.port}\r\n"
                f"X-TFB-Action: 1\r\n"
                f"X-TFB-Filename: uploaded.bin\r\n"
                f"X-TFB-Dest-Id: {active_dir_id}\r\n"
                f"Content-Type: application/octet-stream\r\n"
                f"Content-Length: {len(half) * 2}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("latin-1")
            + half
        )
        _wait_for_tmp_file(active_dir)

        # 3. Mobile 360x740 Dark + reduced-motion: zero overflow + Rename blocked with 409 active_upload_in_parent
        mob = self._open_page(
            viewport=(360, 740),
            color_scheme="dark",
            reduced_motion="reduce",
            expected_http_error_statuses=(409,),
        )
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        mob.click('button[aria-label="Actions for active_dir"]')
        mob.locator('#row-menu .menu-item:has-text("Rename")').click()
        mob.wait_for_selector("#prompt-dialog[open]")
        mob.fill("#prompt-input", "renamed_active")
        with mob.expect_response(lambda r: "/_tfb/api/rename" in r.url) as rn_resp:
            mob.click("#prompt-submit-btn")
        self.assertEqual(rn_resp.value.status, 409)
        rn_json = rn_resp.value.json()
        self.assertEqual(rn_json.get("code"), "active_upload_in_parent", rn_json)
        mob.wait_for_selector("#toast-container .toast:has-text('upload is active inside it')")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        self.assertTrue(active_dir.is_dir())
        self.assertFalse((root / "renamed_active").exists())

        # Finish paused upload -> 200 and exact 2 MiB file
        up_sock.sendall(half)
        raw_resp = bytearray()
        while True:
            chunk = up_sock.recv(65536)
            if not chunk:
                break
            raw_resp.extend(chunk)
        up_sock.close()
        self.assertIn(b" 200 ", bytes(raw_resp).split(b"\r\n", 1)[0])
        self.assertEqual((active_dir / "uploaded.bin").stat().st_size, len(half) * 2)
        _wait_no_tmp_file(active_dir)

        # 4. --read-only server hides write actions while POST /_tfb/api/archive succeeds (200)
        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="light")
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        ro_page.click('button[aria-label="Actions for active_dir"]')
        ro_menu = ro_page.locator("#row-menu").text_content() or ""
        for forbidden in ("Rename", "Move to...", "Copy to...", "Move...", "Copy...", "Delete"):
            self.assertNotIn(forbidden, ro_menu)
        req = urllib.request.Request(
            f"{ro_srv.base_url}/_tfb/api/archive",
            data=json.dumps({"paths": ["/active_dir"], "format": "zip"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-TFB-Action": "1"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as arc_resp:
            self.assertEqual(arc_resp.status, 200)
            arc_bytes = arc_resp.read()
        self.assertTrue(arc_bytes.startswith(b"PK"))

    def test_v225_wave3_a11_upload_dropped_ack_malformed_2xx_and_reconciliation_e2e(self) -> None:
        root = self._make_temp_dir()
        (root / "dup.txt").write_bytes(b"ORIGINAL-DUP")
        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)

        page = self._open_page(
            viewport=(1280, 800),
            color_scheme="light",
            expected_net_errors=("net::ERR_EMPTY_RESPONSE", "net::ERR_CONNECTION_RESET", "net::ERR_CONNECTION_CLOSED"),
        )
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        def _get_rows():
            return page.evaluate(
                """() => Array.from(document.querySelectorAll('#upload-results li')).map(li => ({
                    name: li.children[0]?.textContent || '',
                    title: li.children[0]?.title || '',
                    status: li.children[1]?.textContent || '',
                    cls: li.children[1]?.className || '',
                    outcome: li.children[1]?.dataset.outcome || '',
                }))"""
            )

        # 1. Dropped post-commit TCP ACK on file upload -> outcome_unknown + auto-refresh + reconcile
        def _drop_after_commit(method, target, req_body, status, resp_body):
            if status == 200 and (root / "ack_drop.txt").exists():
                return {"action": "drop"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_drop_after_commit)
        page.set_input_files(
            "#file-input",
            [{"name": "ack_drop.txt", "mimeType": "text/plain", "buffer": b"COMMITTED-BYTES"}],
        )
        page.wait_for_selector('#upload-status[data-outcome="outcome_unknown"][data-state="warn"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((root / "ack_drop.txt").read_bytes(), b"COMMITTED-BYTES")
        self.assertEqual(proxy.hook_errors, [])
        lbl1 = page.locator("#upload-label").text_content() or ""
        self.assertIn("1 interrupted", lbl1)
        self.assertNotIn("1 failed", lbl1)
        page.wait_for_selector('.name-link[title="ack_drop.txt"]', timeout=5000)
        rows1 = _get_rows()
        self.assertEqual(len(rows1), 1, rows1)
        self.assertEqual(rows1[0]["outcome"], "outcome_unknown", rows1)
        self.assertEqual(rows1[0]["cls"], "status-skip", rows1)
        self.assertIn("Unconfirmed \u2014 check server", rows1[0]["status"], rows1)
        self.assertNotIn("Saved on server", rows1[0]["status"], rows1)
        self.assertNotIn("Saved as ", rows1[0]["status"], rows1)

        # 2. Server-renamed stem (1).ext reconciliation on dropped ACK with pre-existing dup.txt
        proxy.clear_rules()

        def _drop_dup(method, target, req_body, status, resp_body):
            if status == 200 and (root / "dup (1).txt").exists():
                return {"action": "drop"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_drop_dup)
        page.set_input_files(
            "#file-input",
            [{"name": "dup.txt", "mimeType": "text/plain", "buffer": b"NEW-DUP-PAYLOAD"}],
        )
        page.wait_for_selector('#upload-status[data-outcome="outcome_unknown"][data-state="warn"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((root / "dup.txt").read_bytes(), b"ORIGINAL-DUP")
        self.assertEqual((root / "dup (1).txt").read_bytes(), b"NEW-DUP-PAYLOAD")
        rows2 = _get_rows()
        self.assertEqual(len(rows2), 1, rows2)
        self.assertEqual(rows2[0]["outcome"], "outcome_unknown", rows2)
        self.assertEqual(rows2[0]["cls"], "status-skip", rows2)
        self.assertIn("Unconfirmed \u2014 check server", rows2[0]["status"], rows2)
        self.assertNotIn("Saved as ", rows2[0]["status"], rows2)
        self.assertNotIn("Saved on server", rows2[0]["status"], rows2)
        self.assertEqual(rows2[0]["title"], "dup.txt", rows2)

        # 3. Malformed 2xx non-JSON response on file upload after commit -> outcome_unknown + reconcile
        proxy.clear_rules()

        def _bad_html_200(method, target, req_body, status, resp_body):
            if status == 200 and (root / "bad_json.txt").exists():
                return {"action": "replace", "status": 200, "body": b"<html>bad</html>", "content_type": "text/html"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_bad_html_200)
        page.set_input_files(
            "#file-input",
            [{"name": "bad_json.txt", "mimeType": "text/plain", "buffer": b"BAD-JSON-COMMIT"}],
        )
        page.wait_for_selector('#upload-status[data-outcome="outcome_unknown"][data-state="warn"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((root / "bad_json.txt").read_bytes(), b"BAD-JSON-COMMIT")
        rows3 = _get_rows()
        self.assertEqual(rows3[0]["outcome"], "outcome_unknown", rows3)
        self.assertIn("Unconfirmed \u2014 check server", rows3[0]["status"], rows3)
        self.assertNotIn("Saved on server", rows3[0]["status"], rows3)
        self.assertNotIn("Saved as ", rows3[0]["status"], rows3)

        # 4. Empty-dir dropped TCP connection & malformed non-JSON 200 -> outcome_unknown + folder reconciled
        _drop_empty_dir_js = """(dirName) => {
            const ev = new Event('drop', { bubbles: true, cancelable: true });
            Object.defineProperty(ev, 'dataTransfer', {
                value: {
                    types: ['Files'],
                    files: [],
                    items: [{
                        webkitGetAsEntry: () => ({
                            isFile: false,
                            isDirectory: true,
                            name: dirName,
                            createReader: () => ({ readEntries: (cb) => cb([]) }),
                        }),
                    }],
                },
            });
            document.dispatchEvent(ev);
        }"""
        proxy.clear_rules()

        def _drop_empty_dir(method, target, req_body, status, resp_body):
            if status == 200 and (root / "ghost_dir").is_dir():
                return {"action": "drop"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_drop_empty_dir)
        page.evaluate(_drop_empty_dir_js, "ghost_dir")
        page.wait_for_selector('#upload-status[data-outcome="outcome_unknown"][data-state="warn"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertTrue((root / "ghost_dir").is_dir())
        lbl4 = page.locator("#upload-label").text_content() or ""
        self.assertIn("1 interrupted", lbl4)
        self.assertNotIn("1 failed", lbl4)
        rows4 = _get_rows()
        self.assertEqual(rows4[0]["outcome"], "outcome_unknown", rows4)
        self.assertEqual(rows4[0]["cls"], "status-skip", rows4)
        self.assertIn("Unconfirmed \u2014 check server", rows4[0]["status"], rows4)
        self.assertNotIn("Saved on server", rows4[0]["status"], rows4)
        self.assertNotIn("Saved as ", rows4[0]["status"], rows4)

        proxy.clear_rules()

        def _bad_html_dir(method, target, req_body, status, resp_body):
            if status == 200 and (root / "html_dir").is_dir():
                return {"action": "replace", "status": 200, "body": b"<html>oops</html>", "content_type": "text/html"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_bad_html_dir)
        page.evaluate(_drop_empty_dir_js, "html_dir")
        page.wait_for_selector('#upload-status[data-outcome="outcome_unknown"][data-state="warn"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertTrue((root / "html_dir").is_dir())
        rows4b = _get_rows()
        self.assertEqual(rows4b[0]["outcome"], "outcome_unknown", rows4b)
        self.assertIn("Unconfirmed \u2014 check server", rows4b[0]["status"], rows4b)
        self.assertNotIn("Saved on server", rows4b[0]["status"], rows4b)
        self.assertNotIn("Saved as ", rows4b[0]["status"], rows4b)

        # 5. 360px mobile + Dark theme + prefers-reduced-motion: reduce zero horizontal overflow
        proxy.clear_rules()

        def _drop_mob(method, target, req_body, status, resp_body):
            if status == 200 and (root / "mob_drop.txt").exists():
                return {"action": "drop"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_drop_mob)
        mob = self._open_page(
            viewport=(360, 740),
            color_scheme="dark",
            reduced_motion="reduce",
            expected_net_errors=("net::ERR_EMPTY_RESPONSE", "net::ERR_CONNECTION_RESET", "net::ERR_CONNECTION_CLOSED"),
        )
        mob.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.set_input_files(
            "#file-input",
            [{"name": "mob_drop.txt", "mimeType": "text/plain", "buffer": b"MOBILE-DROP"}],
        )
        mob.wait_for_selector('#upload-status[data-outcome="outcome_unknown"][data-state="warn"]', timeout=10000)
        mob.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        tray_box = mob.locator("#upload-status").bounding_box()
        self.assertIsNotNone(tray_box)
        self.assertLessEqual(tray_box["x"] + tray_box["width"], 361.0)
        self.assertGreaterEqual(tray_box["x"], -1.0)
        self.assertEqual(proxy.hook_errors, [])

    def test_v225_wave3_defect_empty_dirs_2xx_non_boolean_ok_must_be_outcome_unknown(self) -> None:
        # DEF-v2.2.5-02: createEmptyDirs() in src/tfb/static/js/uploads-queue.js:43 sets
        # err.uncertain = (resp.ok && !parsedOk) || resp.status === 0 without treating valid JSON
        # missing a boolean `ok` field (e.g. HTTP 200 `{}`) as uncertain, misreporting committed
        # empty directories as "1 failed" instead of "outcome_unknown".
        root = self._make_temp_dir()
        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)

        def _replace_empty_json(method, target, req_body, status, resp_body):
            if status == 200 and (root / "empty_200_obj").is_dir():
                return {"action": "replace", "status": 200, "body": b"{}", "content_type": "application/json"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_replace_empty_json)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        page.evaluate(
            """(dirName) => {
                const ev = new Event('drop', { bubbles: true, cancelable: true });
                Object.defineProperty(ev, 'dataTransfer', {
                    value: {
                        types: ['Files'],
                        files: [],
                        items: [{
                            webkitGetAsEntry: () => ({
                                isFile: false,
                                isDirectory: true,
                                name: dirName,
                                createReader: () => ({ readEntries: (cb) => cb([]) }),
                            }),
                        }],
                    },
                });
                document.dispatchEvent(ev);
            }""",
            "empty_200_obj",
        )
        page.wait_for_selector('#upload-status:not([data-state="uploading"])', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)

        self.assertTrue((root / "empty_200_obj").is_dir())
        self.assertEqual(proxy.hook_errors, [])
        outcome = page.locator("#upload-status").get_attribute("data-outcome") or ""
        state_attr = page.locator("#upload-status").get_attribute("data-state") or ""
        label = page.locator("#upload-label").text_content() or ""
        self.assertEqual(outcome, "outcome_unknown", f"expected outcome_unknown, got outcome={outcome!r} state={state_attr!r} label={label!r}")
        self.assertEqual(state_attr, "warn", f"expected warn state, got {state_attr!r} label={label!r}")
        self.assertIn("1 interrupted", label)
        self.assertNotIn("1 failed", label)
        rows = page.evaluate(
            """() => Array.from(document.querySelectorAll('#upload-results li')).map(li => ({
                status: li.children[1]?.textContent || '',
                cls: li.children[1]?.className || '',
                outcome: li.children[1]?.dataset.outcome || '',
            }))"""
        )
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["outcome"], "outcome_unknown", rows)
        self.assertEqual(rows[0]["cls"], "status-skip", rows)
        self.assertIn("Unconfirmed \u2014 check server", rows[0]["status"], rows)
        self.assertNotIn("Saved on server", rows[0]["status"], rows)
        self.assertNotIn("Saved as ", rows[0]["status"], rows)

    def test_v225_wave3_defect_fix_empty_dirs_2xx_classification_matrix_e2e(self) -> None:
        root = self._make_temp_dir()
        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        drop_empty_dir_js = """(dirName) => {
            const ev = new Event('drop', { bubbles: true, cancelable: true });
            Object.defineProperty(ev, 'dataTransfer', {
                value: {
                    types: ['Files'],
                    files: [],
                    items: [{
                        webkitGetAsEntry: () => ({
                            isFile: false,
                            isDirectory: true,
                            name: dirName,
                            createReader: () => ({ readEntries: (cb) => cb([]) }),
                        }),
                    }],
                },
            });
            document.dispatchEvent(ev);
        }"""

        def _drop_and_wait(dir_name: str):
            page.evaluate(drop_empty_dir_js, dir_name)
            page.wait_for_function(
                """(d) => {
                    const s = document.querySelector('#upload-status');
                    const li = document.querySelector('#upload-results li');
                    return Boolean(
                        s && s.dataset.state !== 'uploading' &&
                        li && li.children[0] && li.children[0].textContent === d &&
                        li.children[1] && li.children[1].textContent !== 'Queued' &&
                        li.children[1].textContent !== 'Creating...'
                    );
                }""",
                arg=dir_name,
                timeout=10000,
            )
            page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
            return (
                page.locator("#upload-status").get_attribute("data-outcome") or "",
                page.locator("#upload-status").get_attribute("data-state") or "",
                page.locator("#upload-label").text_content() or "",
                page.evaluate(
                    """() => Array.from(document.querySelectorAll('#upload-results li')).map(li => ({
                        name: li.children[0]?.textContent || '',
                        status: li.children[1]?.textContent || '',
                        cls: li.children[1]?.className || '',
                        outcome: li.children[1]?.dataset.outcome || '',
                    }))"""
                ),
            )

        uncertain_cases = [
            ("dir_str_ok", b'{"ok": "true"}', True, "Unconfirmed \u2014 check server"),
            ("dir_num_ok", b'{"ok": 1}', True, "Unconfirmed \u2014 check server"),
            ("dir_null_json", b"null", True, "Unconfirmed \u2014 check server"),
            ("dir_not_found", b"{}", False, "Not saved"),
        ]
        for dir_name, body_bytes, keep_on_disk, expected_status_sub in uncertain_cases:
            proxy.clear_rules()

            def _make_hook(_dir=dir_name, _body=body_bytes, _keep=keep_on_disk):
                def _hook(method, target, req_body, status, resp_body):
                    d_path = root / _dir
                    if status == 200 and d_path.is_dir():
                        if not _keep:
                            d_path.rmdir()
                        return {"action": "replace", "status": 200, "body": _body, "content_type": "application/json"}
                    return None
                return _hook

            proxy.add_rule("POST", "/_tfb/api/upload", hook=_make_hook())
            outcome, state_attr, label, rows = _drop_and_wait(dir_name)
            self.assertEqual((root / dir_name).is_dir(), keep_on_disk, dir_name)
            self.assertEqual(outcome, "outcome_unknown", (dir_name, outcome, state_attr, label))
            self.assertEqual(state_attr, "warn", (dir_name, outcome, state_attr, label))
            self.assertIn("1 interrupted", label, dir_name)
            self.assertNotIn("1 failed", label, dir_name)
            self.assertNotIn("created", label, dir_name)
            self.assertEqual(len(rows), 1, (dir_name, rows))
            self.assertEqual(rows[0]["outcome"], "outcome_unknown", (dir_name, rows))
            self.assertEqual(rows[0]["cls"], "status-skip", (dir_name, rows))
            self.assertIn(expected_status_sub, rows[0]["status"], (dir_name, rows))
            self.assertNotIn("Saved on server", rows[0]["status"], (dir_name, rows))
            self.assertNotIn("Saved as ", rows[0]["status"], (dir_name, rows))

        # Case 5: explicit boolean ok=false stays definitive failed / error
        proxy.clear_rules()

        def _explicit_false(method, target, req_body, status, resp_body):
            if status == 200 and (root / "dir_ok_false").is_dir():
                return {
                    "action": "replace",
                    "status": 200,
                    "body": b'{"ok": false, "error": "Explicit dir rejection"}',
                    "content_type": "application/json",
                }
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_explicit_false)
        outcome5, state5, label5, rows5 = _drop_and_wait("dir_ok_false")
        self.assertEqual(outcome5, "", (outcome5, state5, label5))
        self.assertEqual(state5, "error", (outcome5, state5, label5))
        self.assertIn("1 failed", label5)
        self.assertNotIn("interrupted", label5)
        self.assertEqual(len(rows5), 1, rows5)
        self.assertEqual(rows5[0]["cls"], "status-err", rows5)
        self.assertEqual(rows5[0]["outcome"], "", rows5)
        self.assertIn("Explicit dir rejection", rows5[0]["status"], rows5)
        self.assertEqual(proxy.hook_errors, [])

    def test_v230_d10_hard_link_batch_ui_c03_curl_and_section_4_2_overwrite_disclosure(self) -> None:
        root = self._make_temp_dir()
        dst = root / "dst"
        dst.mkdir()
        link_a = root / "hl_a.txt"
        link_b = root / "hl_b.txt"
        ext_d = root / "hl_ext_d.txt"
        indep_c = root / "indep_c.txt"
        link_a.write_bytes(b"SHARED-E2E-D10")
        os.link(link_a, link_b)
        os.link(link_a, ext_d)
        indep_c.write_bytes(b"INDEP-E2E-C")

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))
        page.add_init_script(
            """(() => {
                window.__copiedCurl = null;
                Object.defineProperty(navigator, 'clipboard', {
                    configurable: true,
                    value: { writeText: async (t) => { window.__copiedCurl = String(t); } },
                });
            })();"""
        )
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Clean single-line Upload Overwrite option (no sublabel, amber trigger + tooltip, zero warning toast).
        page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")
        page.click("#conflict-trigger")
        page.wait_for_selector("#conflict-panel:not([hidden])")
        ow_opt = page.locator('#conflict-panel [data-value="overwrite"]')
        self.assertEqual((ow_opt.text_content() or "").replace("\u2713", "").strip(), "Overwrite")
        self.assertEqual(ow_opt.locator(".menu-item-meta, .menu-item-text").count(), 0)
        self.assertNotIn("xattrs/forks", ow_opt.text_content() or "")
        self.assertEqual(ow_opt.get_attribute("title"), "Replaces existing files")
        ow_opt.click()
        self._wait_raf(page, 2)
        self.assertIn("is-overwrite", page.locator("#conflict-dropdown").get_attribute("class") or "")
        self.assertEqual(
            page.locator("#conflict-trigger").get_attribute("title"),
            "Upload conflict policy: Overwrite replaces existing files",
        )
        self.assertEqual(page.locator("#toast-container .toast").count(), 0)

        # Verify zero overflow on 360px Dark mobile with Overwrite active and in --read-only.
        mob_page = self._open_page(viewport=(360, 740), color_scheme="dark", reduced_motion="reduce")
        mob_page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob_page)
        mob_page.click("#conflict-trigger")
        mob_page.locator('#conflict-panel [data-value="overwrite"]').click()
        self._wait_raf(mob_page)
        self.assertFalse(mob_page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth"))

        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="light")
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        self.assertTrue(ro_page.locator("#conflict-dropdown").is_hidden() or ro_page.locator("#conflict-trigger").is_hidden())

        # 2. D10: Batch Move individually selected hard links A, B + C via Chrome Picker -> 200 OK, external D stays linked.
        page.locator('tr[data-path="/hl_a.txt"] input[type="checkbox"]').check()
        page.locator('tr[data-path="/hl_b.txt"] input[type="checkbox"]').check()
        page.locator('tr[data-path="/indep_c.txt"] input[type="checkbox"]').check()
        page.click("#bulk-move-btn")
        page.wait_for_selector("#picker-dialog[open]")
        page.wait_for_selector('.picker-row[data-path="/dst"]')
        page.locator('.picker-row[data-path="/dst"]').click()
        with page.expect_response(lambda r: "/_tfb/api/move" in r.url) as mv_resp:
            page.click("#picker-submit-btn")
        self.assertEqual(mv_resp.value.status, 200)
        page.wait_for_selector("#picker-dialog", state="hidden")
        self.assertEqual((dst / "hl_a.txt").stat().st_ino, (dst / "hl_b.txt").stat().st_ino)
        self.assertEqual((dst / "hl_a.txt").stat().st_ino, ext_d.stat().st_ino)

        # 3. C03 copyCurlCommand() emits hardened mv -n fallback.
        page.evaluate("() => { window.__copiedCurl = null; }")
        page.locator('tr[data-path="/hl_ext_d.txt"] .row-btn[aria-haspopup="menu"]').click()
        page.wait_for_selector("#row-menu:not([hidden])")
        page.locator('#row-menu button:has-text("Copy curl command")').click()
        page.wait_for_function("() => window.__copiedCurl !== null", timeout=5000)
        copied_cmd = page.evaluate("() => window.__copiedCurl")
        self.assertIn('mv -n "$t" "$f" 2>/dev/null && [ ! -e "$t" ]', copied_cmd)
        self.assertNotIn("-C -", copied_cmd)

        # 4. Real UI toast rendering for all 4 v2.3.0 refusal payloads via proxy-injected 409 JSON responses.
        error_cases = [
            (
                {"ok": False, "error": "op busy", "code": "active_operation_in_parent"},
                ["op busy"],
            ),
            (
                {"ok": False, "error": "xattr fail", "code": "secondary_data_unsupported", "failed_paths": ["/dir/empty"], "failed_attrs": ["org.example.tfb.test"]},
                ["xattr fail", "/dir/empty", "org.example.tfb.test"],
            ),
            (
                {"ok": False, "error": "hl unsup", "code": "hard_link_cross_volume_unsupported", "groups": [["a", "b"]], "hint": "Use Copy."},
                ["hl unsup", "linked groups:", "Use Copy."],
            ),
            (
                {"ok": False, "error": "partial", "code": "partial_source_retained", "retained_sources": ["/src/a"], "hint": "Compare first."},
                ["partial", "/src/a", "Compare first."],
            ),
        ]
        for idx, (payload_obj, expected_tokens) in enumerate(error_cases):
            raw_body = json.dumps(payload_obj).encode("utf-8")

            def _make_err_route(_raw=raw_body):
                def _handle(route) -> None:
                    route.fulfill(status=409, content_type="application/json; charset=utf-8", body=_raw)
                return _handle

            err_handler = _make_err_route()
            page.route("**/_tfb/api/rename*", err_handler)
            try:
                page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")
                page.locator('tr[data-path="/hl_ext_d.txt"] .row-btn[aria-haspopup="menu"]').click()
                page.wait_for_selector("#row-menu:not([hidden])")
                page.locator('#row-menu button:has-text("Rename")').click()
                page.wait_for_selector("#prompt-dialog[open]")
                page.fill("#prompt-input", f"hl_ext_d_try_{idx}.txt")
                with page.expect_response(lambda r: "/_tfb/api/rename" in r.url and r.status == 409):
                    page.click("#prompt-submit-btn")
                page.wait_for_selector("#toast-container .toast.error", timeout=5000)
                toast_text = page.locator("#toast-container .toast.error").last.text_content() or ""
                for tok in expected_tokens:
                    self.assertIn(tok, toast_text, (payload_obj, toast_text))
            finally:
                page.unroute("**/_tfb/api/rename*", err_handler)
        self.assertEqual(proxy.hook_errors, [])

    def test_v232_cross_storage_escape_hatch_dialogs_and_retry(self) -> None:
        root = self._make_temp_dir()
        (root / "sec_copy.txt").write_text("copy-payload\n", encoding="utf-8")
        (root / "sec_edit.txt").write_text("before-edit\n", encoding="utf-8")
        hl_dir = root / "hl_move_dir"
        hl_dir.mkdir()
        (hl_dir / "a.txt").write_text("hl-content\n", encoding="utf-8")
        (root / "dst_box").mkdir()

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), expected_http_error_statuses=(409,))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)
        page.wait_for_selector('tr[data-path="/sec_copy.txt"]')

        # 1. Picker Copy -> 409 secondary_data_unsupported -> themed confirm dialog -> retry with ignore_secondary_data=true
        copy_payloads: list[dict] = []

        def _copy_route(route) -> None:
            body = json.loads(route.request.post_data or "{}")
            copy_payloads.append(body)
            if not body.get("ignore_secondary_data"):
                route.fulfill(
                    status=409,
                    content_type="application/json; charset=utf-8",
                    body=json.dumps({
                        "ok": False,
                        "error": "destination does not support xattrs",
                        "code": "secondary_data_unsupported",
                        "failed_attrs": ["user.tfb.demo"],
                    }).encode("utf-8"),
                )
            else:
                route.continue_()

        page.route("**/_tfb/api/copy*", _copy_route)
        try:
            page.locator('tr[data-path="/sec_copy.txt"] .row-btn[aria-haspopup="menu"]').click()
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator('#row-menu .menu-item:has-text("Copy to...")').click()
            page.wait_for_selector("#picker-dialog[open]")
            page.locator('.picker-row[data-path="/dst_box"]').click()
            page.click("#picker-submit-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertIn("Attributes Not Supported", page.locator("#confirm-title").text_content() or "")
            self.assertIn("Destination doesn't support extended attributes. Continue without them?", page.locator("#confirm-message").text_content() or "")
            self.assertEqual(page.locator("#confirm-submit-btn").text_content(), "Continue without attributes")
            self.assertIn("Skipped attributes: user.tfb.demo", page.locator("#confirm-hint").text_content() or "")
            with page.expect_response(lambda r: "/_tfb/api/copy" in r.url and r.status == 200):
                page.click("#confirm-submit-btn")
            page.wait_for_function("() => !document.getElementById('picker-dialog').open")
        finally:
            page.unroute("**/_tfb/api/copy*", _copy_route)
        self.assertEqual(len(copy_payloads), 2, copy_payloads)
        self.assertFalse(bool(copy_payloads[0].get("ignore_secondary_data")))
        self.assertTrue(bool(copy_payloads[1].get("ignore_secondary_data")))
        self.assertEqual((root / "dst_box" / "sec_copy.txt").read_text(encoding="utf-8"), "copy-payload\n")

        # 2. Picker Move -> 409 hard_link_cross_volume_unsupported -> Cancel closes picker with neutral toast, reopen & confirm retries with break_hard_links=true
        move_payloads: list[dict] = []

        def _move_route(route) -> None:
            body = json.loads(route.request.post_data or "{}")
            move_payloads.append(body)
            if not body.get("break_hard_links"):
                route.fulfill(
                    status=409,
                    content_type="application/json; charset=utf-8",
                    body=json.dumps({
                        "ok": False,
                        "error": "hard links unsupported on destination",
                        "code": "hard_link_cross_volume_unsupported",
                        "hard_link_groups": [["a.txt", "b.txt"]],
                    }).encode("utf-8"),
                )
            else:
                route.continue_()

        page.route("**/_tfb/api/move*", _move_route)
        try:
            page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")
            page.locator('tr[data-path="/hl_move_dir"] .row-btn[aria-haspopup="menu"]').click()
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator('#row-menu .menu-item:has-text("Move to...")').click()
            page.wait_for_selector("#picker-dialog[open]")
            page.locator('.picker-row[data-path="/dst_box"]').click()
            page.click("#picker-submit-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertIn("Hard Links Not Supported", page.locator("#confirm-title").text_content() or "")
            self.assertIn("Destination doesn't support hard links. Move as separate copies instead?", page.locator("#confirm-message").text_content() or "")
            self.assertEqual(page.locator("#confirm-submit-btn").text_content(), "Move as independent copies")
            # Cancel closes both confirm and picker cleanly with neutral toast and does not retry
            page.click("#confirm-cancel-btn")
            page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
            page.wait_for_function("() => !document.getElementById('picker-dialog').open")
            page.wait_for_selector('#toast-container .toast:has-text("Move canceled")', timeout=5000)
            self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
            self.assertEqual(len(move_payloads), 1, move_payloads)
            # Reopen and confirm
            page.locator('tr[data-path="/hl_move_dir"] .row-btn[aria-haspopup="menu"]').click()
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator('#row-menu .menu-item:has-text("Move to...")').click()
            page.wait_for_selector("#picker-dialog[open]")
            page.locator('.picker-row[data-path="/dst_box"]').click()
            page.click("#picker-submit-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            with page.expect_response(lambda r: "/_tfb/api/move" in r.url and r.status == 200):
                page.click("#confirm-submit-btn")
            page.wait_for_function("() => !document.getElementById('picker-dialog').open")
        finally:
            page.unroute("**/_tfb/api/move*", _move_route)
        self.assertEqual(len(move_payloads), 3, move_payloads)
        self.assertTrue(bool(move_payloads[-1].get("break_hard_links")))
        self.assertFalse(hl_dir.exists())
        self.assertEqual((root / "dst_box" / "hl_move_dir" / "a.txt").read_text(encoding="utf-8"), "hl-content\n")

        # 3. Preview Editor Save -> 409 secondary_data_unsupported -> themed confirm dialog -> retry with ignore_secondary_data=true
        save_payloads: list[dict] = []

        def _save_route(route) -> None:
            body = json.loads(route.request.post_data or "{}")
            save_payloads.append(body)
            if not body.get("ignore_secondary_data"):
                route.fulfill(
                    status=409,
                    content_type="application/json; charset=utf-8",
                    body=json.dumps({
                        "ok": False,
                        "error": "xattr unsupported on save",
                        "code": "secondary_data_unsupported",
                        "failed_attrs": ["user.edit.attr"],
                    }).encode("utf-8"),
                )
            else:
                route.continue_()

        page.route("**/_tfb/api/save*", _save_route)
        try:
            page.locator('.name-link:has-text("sec_edit.txt")').dblclick()
            page.wait_for_selector("#preview-dialog[open]")
            page.wait_for_selector("#preview-edit-btn:not([hidden])")
            page.click("#preview-edit-btn")
            page.fill("#preview-editor-textarea", "after-edit-v232\n")
            page.click("#preview-save-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-submit-btn").text_content(), "Continue without attributes")
            with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 200):
                page.click("#confirm-submit-btn")
            page.wait_for_function("() => !document.getElementById('confirm-dialog').open")
        finally:
            page.unroute("**/_tfb/api/save*", _save_route)
        self.assertEqual(len(save_payloads), 2, save_payloads)
        self.assertFalse(bool(save_payloads[0].get("ignore_secondary_data")))
        self.assertTrue(bool(save_payloads[1].get("ignore_secondary_data")))
        self.assertEqual((root / "sec_edit.txt").read_text(encoding="utf-8"), "after-edit-v232\n")

    def test_v233_part_b_clean_escape_hatch_cancellations_overwrite_and_menus(self) -> None:
        root = self._make_temp_dir()
        dst = root / "dst"
        dst.mkdir()
        ren_live = root / "ren_live.txt"
        ren_live.write_text("r1\n", encoding="utf-8")
        del_live = root / "del_live.txt"
        del_live.write_text("d1\n", encoding="utf-8")
        mv_pick = root / "mv_pick.txt"
        mv_pick.write_text("mp1\n", encoding="utf-8")
        mv_dnd = root / "mv_dnd.txt"
        mv_dnd.write_text("md1\n", encoding="utf-8")
        cp_sec = root / "cp_sec.txt"
        cp_sec.write_text("cs1\n", encoding="utf-8")
        hl_dnd = root / "hl_dnd"
        hl_dnd.mkdir()
        (hl_dnd / "a.txt").write_text("ha\n", encoding="utf-8")
        batch_a = root / "batch_a.txt"
        batch_b = root / "batch_b.txt"
        batch_c = root / "batch_c.txt"
        batch_a.write_text("ba\n", encoding="utf-8")
        batch_b.write_text("bb\n", encoding="utf-8")
        batch_c.write_text("bc\n", encoding="utf-8")
        self_ow = root / "self_ow.txt"
        self_ow.write_bytes(b"OLD-SELF-OW-16B!")
        ext_rep = root / "ext_rep.txt"
        ext_rep.write_bytes(b"OLD-EXT-REP-16B!")
        aside = self._make_temp_dir()

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="dark", expected_http_error_statuses=(409,))
        self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        def _clear_toasts() -> None:
            page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")

        def _dispatch_drag(src_sel: str, dst_sel: str, *, copy: bool = False) -> None:
            page.evaluate(
                """([srcSel, dstSel, altKey]) => {
                    const src = document.querySelector(srcSel);
                    const dst = document.querySelector(dstSel);
                    if (!src || !dst) throw new Error('missing drag node: ' + srcSel + ' -> ' + dstSel);
                    const dt = new DataTransfer();
                    src.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt, altKey }));
                    dst.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt, altKey }));
                    dst.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt, altKey }));
                    src.dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: dt }));
                }""",
                [src_sel, dst_sel, copy],
            )

        # B.1: Compact bulk button labels + full "Move to..." / "Copy to..." titles & context menu labels.
        page.locator('tr[data-path="/ren_live.txt"] input[type="checkbox"]').check()
        self.assertEqual(page.locator("#bulk-move-btn").text_content(), "Move")
        self.assertEqual(page.locator("#bulk-move-btn").get_attribute("title"), "Move to...")
        self.assertEqual(page.locator("#bulk-copy-btn").text_content(), "Copy")
        self.assertEqual(page.locator("#bulk-copy-btn").get_attribute("title"), "Copy to...")
        page.locator('tr[data-path="/ren_live.txt"]').click(button="right")
        page.wait_for_selector("#row-menu:not([hidden])")
        bulk_txt = page.locator("#row-menu").text_content() or ""
        self.assertIn("Move to...", bulk_txt)
        self.assertIn("Copy to...", bulk_txt)
        page.keyboard.press("Escape")
        page.click("#bulk-clear-btn")

        # B.2: Clean single-line Overwrite option with zero warning toast.
        _clear_toasts()
        page.click("#conflict-trigger")
        page.wait_for_selector("#conflict-panel:not([hidden])")
        ow = page.locator('#conflict-panel [data-value="overwrite"]')
        self.assertEqual((ow.text_content() or "").replace("\u2713", "").strip(), "Overwrite")
        self.assertEqual(ow.locator(".menu-item-meta, .menu-item-text").count(), 0)
        ow.click()
        self._wait_raf(page, 2)
        self.assertIn("is-overwrite", page.locator("#conflict-dropdown").get_attribute("class") or "")
        self.assertEqual(
            page.locator("#conflict-trigger").get_attribute("title"),
            "Upload conflict policy: Overwrite replaces existing files",
        )
        self.assertEqual(page.locator("#toast-container .toast").count(), 0)

        # B.3 & B.4: Force Rename cancel (same-inode append).
        _clear_toasts()
        page.click('button[aria-label="Actions for ren_live.txt"]')
        page.locator('#row-menu .menu-item:has-text("Rename")').click()
        page.wait_for_selector("#prompt-dialog[open]")
        with ren_live.open("a", encoding="utf-8") as fh:
            fh.write("r2\n")
        page.fill("#prompt-input", "ren_live_after.txt")
        with page.expect_response(lambda r: "/_tfb/api/rename" in r.url) as rn_r:
            page.click("#prompt-submit-btn")
        self.assertEqual(rn_r.value.status, 409)
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertEqual(page.locator("#confirm-title").text_content(), "File Modified")
        self.assertEqual(page.locator("#confirm-message").text_content(), '"ren_live.txt" was modified. Force rename anyway?')
        self.assertEqual((page.locator("#confirm-hint").text_content() or "").strip(), "")
        page.click("#confirm-cancel-btn")
        page.wait_for_selector('#toast-container .toast:has-text("Rename canceled")', timeout=5000)
        self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        self.assertTrue(ren_live.exists())
        self.assertFalse((root / "ren_live_after.txt").exists())

        # B.3 & B.4: Force Delete cancel (single same-inode append).
        _clear_toasts()
        page.click('button[aria-label="Actions for del_live.txt"]')
        page.locator('#row-menu .menu-item:has-text("Delete")').click()
        page.wait_for_selector("#confirm-dialog[open]")
        with del_live.open("a", encoding="utf-8") as fh:
            fh.write("d2\n")
        with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as dl_r:
            page.click("#confirm-submit-btn")
        self.assertEqual(dl_r.value.status, 409)
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertEqual(page.locator("#confirm-title").text_content(), "File Modified")
        self.assertEqual(page.locator("#confirm-message").text_content(), '"del_live.txt" was modified. Force delete anyway?')
        page.click("#confirm-cancel-btn")
        page.wait_for_selector('#toast-container .toast:has-text("Delete canceled")', timeout=5000)
        self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        self.assertTrue(del_live.exists())

        # B.3 & B.4: Force Move cancel via Picker.
        _clear_toasts()
        page.click('button[aria-label="Actions for mv_pick.txt"]')
        page.locator('#row-menu .menu-item:has-text("Move to...")').click()
        page.wait_for_selector("#picker-dialog[open]")
        page.locator('.picker-row[data-path="/dst"]').click()
        with mv_pick.open("a", encoding="utf-8") as fh:
            fh.write("mp2\n")
        with page.expect_response(lambda r: "/_tfb/api/move" in r.url) as mp_r:
            page.click("#picker-submit-btn")
        self.assertEqual(mp_r.value.status, 409)
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertEqual(page.locator("#confirm-title").text_content(), "File Modified")
        self.assertEqual(page.locator("#confirm-message").text_content(), '"mv_pick.txt" was modified. Force move anyway?')
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#picker-dialog", state="hidden")
        page.wait_for_selector('#toast-container .toast:has-text("Move canceled")', timeout=5000)
        self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        self.assertTrue(mv_pick.exists())
        self.assertFalse((dst / "mv_pick.txt").exists())

        # B.4: Force Move cancel via DnD.
        _clear_toasts()
        with mv_dnd.open("a", encoding="utf-8") as fh:
            fh.write("md2\n")
        with page.expect_response(lambda r: "/_tfb/api/move" in r.url) as md_r:
            _dispatch_drag('tr[data-path="/mv_dnd.txt"]', 'tr[data-drop-dir="/dst"]')
        self.assertEqual(md_r.value.status, 409)
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertEqual(page.locator("#confirm-title").text_content(), "File Modified")
        page.click("#confirm-cancel-btn")
        page.wait_for_selector('#toast-container .toast:has-text("Move canceled")', timeout=5000)
        self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        self.assertTrue(mv_dnd.exists())

        # B.4 & B.10: secondary_data_unsupported Copy cancel via Picker & Alt-DnD Copy.
        def _sec_409(route) -> None:
            route.fulfill(
                status=409,
                content_type="application/json; charset=utf-8",
                body=json.dumps({
                    "ok": False,
                    "code": "secondary_data_unsupported",
                    "error": "xattrs unsupported",
                    "failed_attrs": ["user.test"],
                }).encode("utf-8"),
            )

        page.route("**/_tfb/api/copy*", _sec_409)
        try:
            _clear_toasts()
            page.click('button[aria-label="Actions for cp_sec.txt"]')
            page.locator('#row-menu .menu-item:has-text("Copy to...")').click()
            page.wait_for_selector("#picker-dialog[open]")
            page.locator('.picker-row[data-path="/dst"]').click()
            page.click("#picker-submit-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "Attributes Not Supported")
            page.click("#confirm-cancel-btn")
            page.wait_for_selector("#picker-dialog", state="hidden")
            page.wait_for_selector('#toast-container .toast:has-text("Copy canceled")', timeout=5000)
            self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)

            _clear_toasts()
            _dispatch_drag('tr[data-path="/cp_sec.txt"]', 'tr[data-drop-dir="/dst"]', copy=True)
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "Attributes Not Supported")
            page.click("#confirm-cancel-btn")
            page.wait_for_selector('#toast-container .toast:has-text("Copy canceled")', timeout=5000)
            self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        finally:
            page.unroute("**/_tfb/api/copy*", _sec_409)

        # B.4 & B.10: hard_link_cross_volume_unsupported Move cancel via DnD.
        def _hl_409(route) -> None:
            route.fulfill(
                status=409,
                content_type="application/json; charset=utf-8",
                body=json.dumps({
                    "ok": False,
                    "code": "hard_link_cross_volume_unsupported",
                    "error": "hard links unsupported",
                    "hard_link_groups": [["a.txt", "b.txt"]],
                }).encode("utf-8"),
            )

        page.route("**/_tfb/api/move*", _hl_409)
        try:
            _clear_toasts()
            _dispatch_drag('tr[data-path="/hl_dnd"]', 'tr[data-drop-dir="/dst"]')
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "Hard Links Not Supported")
            page.click("#confirm-cancel-btn")
            page.wait_for_selector('#toast-container .toast:has-text("Move canceled")', timeout=5000)
            self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        finally:
            page.unroute("**/_tfb/api/move*", _hl_409)

        # B.4: Partial batch Move cancel via Picker (2 remaining items) emits "This file was modified..." and "1 moved; remaining canceled".
        def _partial_move_409(route) -> None:
            route.fulfill(
                status=409,
                content_type="application/json; charset=utf-8",
                body=json.dumps({
                    "ok": False,
                    "code": "conflict",
                    "error": "'batch_b.txt' changed on disk",
                    "results": [
                        {"source": "/batch_a.txt", "destination": "/dst/batch_a.txt", "status": "completed"},
                        {"source": "/batch_b.txt", "status": "failed", "error": "changed on disk"},
                        {"source": "/batch_c.txt", "status": "unattempted"},
                    ],
                }).encode("utf-8"),
            )

        page.route("**/_tfb/api/move*", _partial_move_409)
        try:
            _clear_toasts()
            page.locator('tr[data-path="/batch_a.txt"] input[type="checkbox"]').check()
            page.locator('tr[data-path="/batch_b.txt"] input[type="checkbox"]').check()
            page.locator('tr[data-path="/batch_c.txt"] input[type="checkbox"]').check()
            page.click("#bulk-move-btn")
            page.wait_for_selector("#picker-dialog[open]")
            page.locator('.picker-row[data-path="/dst"]').click()
            page.click("#picker-submit-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "File Modified")
            self.assertEqual(
                page.locator("#confirm-message").text_content(),
                "This file was modified. Force move anyway?",
            )
            page.click("#confirm-cancel-btn")
            page.wait_for_selector("#picker-dialog", state="hidden")
            page.wait_for_selector('#toast-container .toast:has-text("1 moved; remaining canceled")', timeout=5000)
            self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        finally:
            page.unroute("**/_tfb/api/move*", _partial_move_409)
        page.click("#bulk-clear-btn")

        # B.11: Self-Overwrite upload silently unchecks with zero warn toast; external replace still warns.
        _clear_toasts()
        page.locator('tr[data-path="/self_ow.txt"] input[type="checkbox"]').check()
        with page.expect_response(lambda r: "/_tfb/api/upload" in r.url and r.status == 200):
            page.set_input_files(
                "#file-input",
                [{"name": "self_ow.txt", "mimeType": "text/plain", "buffer": b"NEW-SELF-OW-16B!"}],
            )
        page.wait_for_function("() => !document.querySelector('tr[data-path=\"/self_ow.txt\"] input[type=\"checkbox\"]')?.checked", timeout=5000)
        self._wait_raf(page, 2)
        self.assertEqual(page.locator("#toast-container .toast.warn").count(), 0)

        _clear_toasts()
        page.locator('tr[data-path="/ext_rep.txt"] input[type="checkbox"]').check()
        ext_rep.rename(aside / "ext_rep_old.txt")
        ext_rep.write_bytes(b"NEW-EXT-REP-16B!")
        with page.expect_response(lambda r: "/_tfb/api/list" in r.url):
            page.click("#refresh-btn")
        page.wait_for_selector('#toast-container .toast.warn:has-text("Deselected 1")', timeout=5000)
        self.assertFalse(page.locator('tr[data-path="/ext_rep.txt"] input[type="checkbox"]').is_checked())

        # 360x640 Dark mobile + reduced motion bulk bar zero overflow & --read-only check.
        mob = self._open_page(viewport=(360, 640), color_scheme="dark", reduced_motion="reduce")
        mob.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.locator('tr[data-path="/ren_live.txt"] input[type="checkbox"]').check()
        self._wait_raf(mob, 2)
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 0)
        self.assertEqual(mob.locator("#bulk-move-btn").get_attribute("title"), "Move to...")
        self.assertEqual(mob.locator("#bulk-copy-btn").get_attribute("title"), "Copy to...")

        ro_srv = self._start_bundle_server(root, extra_args=["--read-only"])
        ro_page = self._open_page(viewport=(1280, 800), color_scheme="dark")
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        self.assertTrue(ro_page.locator("#bulk-move-btn").is_hidden())
        self.assertTrue(ro_page.locator("#conflict-dropdown").is_hidden() or ro_page.locator("#conflict-trigger").is_hidden())

    def test_v233_picker_partial_batch_move_names_single_remaining_item(self) -> None:
        root = self._make_temp_dir()
        dst = root / "dst"
        dst.mkdir()
        batch_a = root / "batch_a.txt"
        batch_b = root / "batch_b.txt"
        batch_a.write_text("ba\n", encoding="utf-8")
        batch_b.write_text("bb\n", encoding="utf-8")

        dst2 = root / "dst2"
        dst2.mkdir()
        force_a = root / "force_a.txt"
        force_b = root / "force_b.txt"
        force_a.write_text("fa\n", encoding="utf-8")
        force_b.write_text("fb\n", encoding="utf-8")

        dst3 = root / "dst3"
        dst3.mkdir()
        pre_a = root / "pre_a.txt"
        pre_b = root / "pre_b.txt"
        pre_a.write_text("pa\n", encoding="utf-8")
        pre_b.write_text("pb\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="dark", expected_http_error_statuses=(409,))
        self.addCleanup(lambda: page.unroute_all(behavior="ignoreErrors"))
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        def _clear_toasts() -> None:
            page.evaluate("() => { for (const n of document.querySelectorAll('#toast-container .toast')) n.remove(); }")

        # Case 1: Pass-2 partial-batch 409 + Cancel leaves only batch_b.txt remaining and names it explicitly.
        def _pass2_cancel_409(route) -> None:
            if batch_a.exists():
                batch_a.rename(dst / "batch_a.txt")
            route.fulfill(
                status=409,
                content_type="application/json; charset=utf-8",
                body=json.dumps({
                    "ok": False,
                    "code": "conflict",
                    "error": "'batch_b.txt' changed on disk",
                    "results": [
                        {"source": "/batch_a.txt", "destination": "/dst/batch_a.txt", "status": "completed"},
                        {
                            "source": "/batch_b.txt",
                            "destination": "/dst/batch_b.txt",
                            "status": "conflict",
                            "error": "'batch_b.txt' changed on disk",
                        },
                    ],
                }).encode("utf-8"),
            )

        page.route("**/_tfb/api/move*", _pass2_cancel_409)
        try:
            _clear_toasts()
            page.locator('tr[data-path="/batch_a.txt"] input[type="checkbox"]').check()
            page.locator('tr[data-path="/batch_b.txt"] input[type="checkbox"]').check()
            page.click("#bulk-move-btn")
            page.wait_for_selector("#picker-dialog[open]")
            page.locator('.picker-row[data-path="/dst"]').click()
            page.click("#picker-submit-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "File Modified")
            self.assertEqual(
                page.locator("#confirm-message").text_content(),
                '"batch_b.txt" was modified. Force move anyway?',
            )
            page.click("#confirm-cancel-btn")
            page.wait_for_selector("#picker-dialog", state="hidden")
            page.wait_for_selector('#toast-container .toast:has-text("1 moved; remaining canceled")', timeout=5000)
            self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
            self.assertTrue((dst / "batch_a.txt").exists())
            self.assertTrue((root / "batch_b.txt").exists())
            page.wait_for_selector('tr[data-path="/batch_a.txt"]', state="detached")
            self.assertTrue(page.locator('tr[data-path="/batch_b.txt"] input[type="checkbox"]').is_checked())
        finally:
            page.unroute("**/_tfb/api/move*", _pass2_cancel_409)
        page.click("#bulk-clear-btn")

        # Case 2: Pass-2 partial-batch 409 + Force retry forwarded to real unmodified backend.
        seen_bodies: list[dict] = []

        def _pass2_force_then_real(route) -> None:
            body = json.loads(route.request.post_data or "{}")
            seen_bodies.append(body)
            if len(seen_bodies) == 1:
                if force_a.exists():
                    force_a.rename(dst2 / "force_a.txt")
                force_b.write_text("fb-mutated-inplace\n", encoding="utf-8")
                route.fulfill(
                    status=409,
                    content_type="application/json; charset=utf-8",
                    body=json.dumps({
                        "ok": False,
                        "code": "conflict",
                        "error": "'force_b.txt' changed on disk",
                        "results": [
                            {"source": "/force_a.txt", "destination": "/dst2/force_a.txt", "status": "completed"},
                            {
                                "source": "/force_b.txt",
                                "destination": "/dst2/force_b.txt",
                                "status": "conflict",
                                "error": "'force_b.txt' changed on disk",
                            },
                        ],
                    }).encode("utf-8"),
                )
                return
            route.continue_()

        page.route("**/_tfb/api/move*", _pass2_force_then_real)
        try:
            _clear_toasts()
            page.locator('tr[data-path="/force_a.txt"] input[type="checkbox"]').check()
            page.locator('tr[data-path="/force_b.txt"] input[type="checkbox"]').check()
            page.click("#bulk-move-btn")
            page.wait_for_selector("#picker-dialog[open]")
            page.locator('.picker-row[data-path="/dst2"]').click()
            page.click("#picker-submit-btn")
            page.wait_for_selector("#confirm-dialog[open]")
            self.assertEqual(page.locator("#confirm-title").text_content(), "File Modified")
            self.assertEqual(
                page.locator("#confirm-message").text_content(),
                '"force_b.txt" was modified. Force move anyway?',
            )
            page.click("#confirm-submit-btn")
            page.wait_for_selector("#picker-dialog", state="hidden")
            page.wait_for_selector('#toast-container .toast.ok:has-text("Moved 2 items to /dst2")', timeout=5000)
            self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
            self.assertEqual(len(seen_bodies), 2)
            self.assertEqual(seen_bodies[1].get("sources"), ["/force_b.txt"])
            self.assertIs(seen_bodies[1].get("force"), True)
            self.assertTrue((dst2 / "force_a.txt").exists())
            self.assertTrue((dst2 / "force_b.txt").exists())
            self.assertEqual((dst2 / "force_b.txt").read_text(encoding="utf-8"), "fb-mutated-inplace\n")
        finally:
            page.unroute("**/_tfb/api/move*", _pass2_force_then_real)

        # Case 3: Pass-1 preflight 409 + Cancel against real unmodified backend (0 moved, both remain).
        _clear_toasts()
        page.locator('tr[data-path="/pre_a.txt"] input[type="checkbox"]').check()
        page.locator('tr[data-path="/pre_b.txt"] input[type="checkbox"]').check()
        page.click("#bulk-move-btn")
        page.wait_for_selector("#picker-dialog[open]")
        pre_b.write_text("pb-modified-before-submit\n", encoding="utf-8")
        page.locator('.picker-row[data-path="/dst3"]').click()
        page.click("#picker-submit-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        self.assertEqual(page.locator("#confirm-title").text_content(), "File Modified")
        self.assertEqual(
            page.locator("#confirm-message").text_content(),
            "This file was modified. Force move anyway?",
        )
        page.click("#confirm-cancel-btn")
        page.wait_for_selector("#picker-dialog", state="hidden")
        page.wait_for_selector('#toast-container .toast:has-text("Move canceled")', timeout=5000)
        self.assertEqual(page.locator("#toast-container .toast.error").count(), 0)
        self.assertTrue((root / "pre_a.txt").exists())
        self.assertTrue((root / "pre_b.txt").exists())
        self.assertFalse((dst3 / "pre_a.txt").exists())

    def test_v240_wave1_issue55_interrupted_upload_no_false_positive_success_e2e(self) -> None:
        root = self._make_temp_dir()
        sub = root / "sub"
        sub.mkdir()
        (root / "a.txt").write_bytes(b"X")
        (root / "dup.txt").write_bytes(b"ORIG")
        (root / "dup (1).txt").write_bytes(b"OLD-TEN-01")
        (root / "skip_me.txt").write_bytes(b"KEEP")
        (sub / "sub_dup.txt").write_bytes(b"SO")
        (sub / "sub_dup (1).txt").write_bytes(b"SUB-TEN-01")

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        expected_net = ("net::ERR_EMPTY_RESPONSE", "net::ERR_CONNECTION_RESET", "net::ERR_CONNECTION_CLOSED")
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_net_errors=expected_net)
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        def _set_conflict(policy: str) -> None:
            page.click("#conflict-trigger")
            page.wait_for_selector("#conflict-panel:not([hidden])")
            page.locator(f'#conflict-panel [data-value="{policy}"]').click()
            page.wait_for_selector(f'#conflict-dropdown[data-value="{policy}"]')

        def _get_rows() -> list[dict[str, str]]:
            return page.evaluate(
                """() => Array.from(document.querySelectorAll('#upload-results li')).map(li => ({
                    name: li.children[0]?.textContent || '',
                    title: li.children[0]?.title || '',
                    status: li.children[1]?.textContent || '',
                    cls: li.children[1]?.className || '',
                    outcome: li.children[1]?.dataset.outcome || '',
                }))"""
            )

        def _wait_unknown() -> dict[str, str]:
            page.wait_for_selector('#upload-status[data-outcome="outcome_unknown"][data-state="warn"]', timeout=10000)
            page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
            rows = _get_rows()
            self.assertEqual(len(rows), 1, rows)
            self.assertEqual(rows[0]["outcome"], "outcome_unknown", rows)
            self.assertEqual(rows[0]["cls"], "status-skip", rows)
            self.assertNotIn("Saved on server", rows[0]["status"], rows)
            self.assertNotIn("Saved as ", rows[0]["status"], rows)
            return rows[0]

        def _pre_drop(method, target, req_body):
            return {"action": "drop"}

        # A. Overwrite pre-commit TCP drop: existing 1-byte a.txt must not claim Saved on server
        proxy.add_rule("POST", "/_tfb/api/upload", pre_hook=_pre_drop)
        _set_conflict("overwrite")
        page.set_input_files(
            "#file-input",
            [{"name": "a.txt", "mimeType": "text/plain", "buffer": b"NEW-TWENTY-BYTE-DATA"}],
        )
        row_a = _wait_unknown()
        self.assertEqual((root / "a.txt").read_bytes(), b"X")
        self.assertEqual(row_a["status"], "Unconfirmed \u2014 check server", row_a)

        # B. Rename pre-commit TCP drop with same-size numbered sibling dup (1).txt
        _set_conflict("rename")
        page.set_input_files(
            "#file-input",
            [{"name": "dup.txt", "mimeType": "text/plain", "buffer": b"NEW-TEN-02"}],
        )
        row_b = _wait_unknown()
        self.assertEqual((root / "dup.txt").read_bytes(), b"ORIG")
        self.assertEqual((root / "dup (1).txt").read_bytes(), b"OLD-TEN-01")
        self.assertFalse((root / "dup (2).txt").exists())
        self.assertEqual(row_b["status"], "Not saved", row_b)
        self.assertEqual(row_b["title"], "dup.txt", row_b)

        # C. Skip pre-commit TCP drop: must stay unconfirmed, never Skipped / Saved on server
        _set_conflict("skip")
        page.set_input_files(
            "#file-input",
            [{"name": "skip_me.txt", "mimeType": "text/plain", "buffer": b"NEW-SKIP"}],
        )
        row_c = _wait_unknown()
        self.assertEqual((root / "skip_me.txt").read_bytes(), b"KEEP")
        self.assertEqual(row_c["status"], "Unconfirmed \u2014 check server", row_c)
        self.assertNotIn("Skipped", row_c["status"], row_c)

        # D. Brand-new file pre-commit TCP drop -> Not saved
        _set_conflict("rename")
        page.set_input_files(
            "#file-input",
            [{"name": "never_saved.txt", "mimeType": "text/plain", "buffer": b"NEVER"}],
        )
        row_d = _wait_unknown()
        self.assertFalse((root / "never_saved.txt").exists())
        self.assertEqual(row_d["status"], "Not saved", row_d)

        # E. Post-commit dropped ACK for Overwrite and Rename -> Unconfirmed — check server
        proxy.clear_rules()

        def _drop_overwrite_ack(method, target, req_body, status, resp_body):
            if status == 200 and (root / "a.txt").read_bytes() == b"OVERWRITTEN-20-BYTES":
                return {"action": "drop"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_drop_overwrite_ack)
        _set_conflict("overwrite")
        page.set_input_files(
            "#file-input",
            [{"name": "a.txt", "mimeType": "text/plain", "buffer": b"OVERWRITTEN-20-BYTES"}],
        )
        row_e1 = _wait_unknown()
        self.assertEqual((root / "a.txt").read_bytes(), b"OVERWRITTEN-20-BYTES")
        self.assertEqual(row_e1["status"], "Unconfirmed \u2014 check server", row_e1)

        proxy.clear_rules()

        def _drop_rename_ack(method, target, req_body, status, resp_body):
            if status == 200 and (root / "dup (2).txt").exists():
                return {"action": "drop"}
            return None

        proxy.add_rule("POST", "/_tfb/api/upload", hook=_drop_rename_ack)
        _set_conflict("rename")
        page.set_input_files(
            "#file-input",
            [{"name": "dup.txt", "mimeType": "text/plain", "buffer": b"COMMITTED-RENAME-2"}],
        )
        row_e2 = _wait_unknown()
        self.assertEqual((root / "dup (2).txt").read_bytes(), b"COMMITTED-RENAME-2")
        self.assertEqual(row_e2["status"], "Unconfirmed \u2014 check server", row_e2)

        # F. Targeted drop onto non-current subfolder /sub fetches pre-snapshot and avoids false attribution
        proxy.clear_rules()
        proxy.add_rule("POST", "/_tfb/api/upload", pre_hook=_pre_drop)
        _set_conflict("rename")
        page.evaluate(
            """() => {
                const target = document.querySelector('tr[data-drop-dir="/sub"]');
                if (!target) throw new Error('missing drop target /sub');
                const dt = new DataTransfer();
                dt.items.add(new File(['SUB-TEN-02'], 'sub_dup.txt', { type: 'text/plain' }));
                target.dispatchEvent(new DragEvent('dragenter', { bubbles: true, cancelable: true, dataTransfer: dt }));
                target.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
                target.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
            }"""
        )
        row_f = _wait_unknown()
        self.assertEqual((sub / "sub_dup.txt").read_bytes(), b"SO")
        self.assertEqual((sub / "sub_dup (1).txt").read_bytes(), b"SUB-TEN-01")
        self.assertFalse((sub / "sub_dup (2).txt").exists())
        self.assertEqual(row_f["status"], "Not saved", row_f)

        # G. Mobile 360x740 Dark reduced-motion zero horizontal overflow
        mob = self._open_page(
            viewport=(360, 740),
            color_scheme="dark",
            reduced_motion="reduce",
            expected_net_errors=expected_net,
        )
        mob.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(mob)
        mob.click("#conflict-trigger")
        mob.locator('#conflict-panel [data-value="overwrite"]').click()
        mob.set_input_files(
            "#file-input",
            [{"name": "a.txt", "mimeType": "text/plain", "buffer": b"MOBILE-UNCONFIRMED-X"}],
        )
        mob.wait_for_selector('#upload-status[data-outcome="outcome_unknown"][data-state="warn"]', timeout=10000)
        mob.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        mob_status = mob.locator("#upload-results li").first.locator("span").nth(1).text_content() or ""
        self.assertEqual(mob_status, "Unconfirmed \u2014 check server")
        self.assertLessEqual(mob.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"), 1)
        box = mob.locator("#upload-status").bounding_box()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box["x"], -1.0)
        self.assertLessEqual(box["x"] + box["width"], 361.0)
        self.assertEqual(proxy.hook_errors, [])

    def test_v240_wave1_issue56_beforeunload_guard_active_queued_cancel_nav_and_editor_e2e(self) -> None:
        root = self._make_temp_dir()
        (root / "note.txt").write_text("initial\n", encoding="utf-8")
        sub = root / "sub"
        sub.mkdir()
        (sub / "inside.txt").write_text("ok\n", encoding="utf-8")

        ro_root = self._make_temp_dir()
        (ro_root / "ro.txt").write_text("read-only\n", encoding="utf-8")

        srv = self._start_bundle_server(root)
        proxy = self._start_delaying_proxy(srv.port)
        ro_srv = self._start_bundle_server(ro_root, ["--read-only"])

        beforeunload_events: list[str] = []

        def _on_beforeunload(d) -> None:
            beforeunload_events.append(d.type)
            d.dismiss()

        page = self._open_page(
            viewport=(1280, 800),
            color_scheme="light",
            expected_http_error_statuses=(500,),
            expected_net_errors=(
                "net::ERR_ABORTED",
                "net::ERR_EMPTY_RESPONSE",
                "net::ERR_CONNECTION_RESET",
                "net::ERR_CONNECTION_CLOSED",
            ),
            beforeunload_handler=_on_beforeunload,
        )
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)
        page.click("#filter-input")

        def _prevented(p) -> bool:
            return bool(
                p.evaluate(
                    "() => { const ev = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(ev); return ev.defaultPrevented; }"
                )
            )

        def _expect_beforeunload_stay(js_action: str) -> None:
            beforeunload_events.clear()
            with page.expect_event("dialog", timeout=5000) as dlg_info:
                page.evaluate(js_action)
            self.assertEqual(dlg_info.value.type, "beforeunload", f"expected beforeunload dialog for: {js_action}")
            self.assertIn("beforeunload", beforeunload_events)

        # A. Idle state: guard false, real reload triggers zero beforeunload dialogs
        self.assertFalse(_prevented(page))
        beforeunload_events.clear()
        page.reload(wait_until="networkidle")
        self._wait_ready(page)
        page.click("#filter-input")
        self.assertEqual(beforeunload_events, [])

        # B. Active upload blocks refresh & navigation, and Stay keeps upload running
        b_entered = threading.Event()
        b_release = threading.Event()
        self.addCleanup(b_release.set)

        def _hold_once(entered_ev: threading.Event, release_ev: threading.Event):
            fired = [False]

            def _pre(method, target, req_body):
                if not fired[0]:
                    fired[0] = True
                    entered_ev.set()
                    release_ev.wait(10.0)
                return None

            return _pre

        proxy.add_rule("POST", "/_tfb/api/upload", pre_hook=_hold_once(b_entered, b_release))
        page.set_input_files(
            "#file-input",
            [{"name": "held_one.txt", "mimeType": "text/plain", "buffer": b"HELD-ONE"}],
        )
        self.assertTrue(b_entered.wait(5.0))
        self.assertTrue(_prevented(page))
        _expect_beforeunload_stay("() => { setTimeout(() => window.location.reload(), 0); }")
        _expect_beforeunload_stay(f"() => {{ setTimeout(() => {{ window.location.href = {json.dumps(proxy.base_url + '/?nav=1')}; }}, 0); }}")
        self.assertEqual(page.locator("#upload-status").get_attribute("data-state"), "uploading")
        b_release.set()
        page.wait_for_selector('#upload-status[data-state="done"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((root / "held_one.txt").read_bytes(), b"HELD-ONE")
        self.assertFalse(_prevented(page))
        beforeunload_events.clear()
        page.reload(wait_until="networkidle")
        self._wait_ready(page)
        page.click("#filter-input")
        self.assertEqual(beforeunload_events, [])

        # C. Queued-batch transition interval (activeUploads empty, pendingUploadBatches non-empty)
        proxy.clear_rules()
        c_up_entered = threading.Event()
        c_up_release = threading.Event()
        c_list_entered = threading.Event()
        c_list_release = threading.Event()
        self.addCleanup(c_up_release.set)
        self.addCleanup(c_list_release.set)
        proxy.add_rule("POST", "/_tfb/api/upload", pre_hook=_hold_once(c_up_entered, c_up_release))
        page.set_input_files(
            "#file-input",
            [{"name": "b1.txt", "mimeType": "text/plain", "buffer": b"BATCH-1"}],
        )
        self.assertTrue(c_up_entered.wait(5.0))
        page.set_input_files(
            "#file-input",
            [{"name": "b2.txt", "mimeType": "text/plain", "buffer": b"BATCH-2"}],
        )
        page.wait_for_selector('#toast-container .toast:has-text("Queued 1 item")', timeout=5000)
        proxy.add_rule("GET", "/_tfb/api/list", pre_hook=_hold_once(c_list_entered, c_list_release))
        c_up_release.set()
        self.assertTrue(c_list_entered.wait(5.0))
        page.wait_for_function(
            "() => document.querySelector('#upload-results li')?.children[1]?.textContent === 'Done'",
            timeout=5000,
        )
        self.assertTrue(_prevented(page))
        _expect_beforeunload_stay("() => { setTimeout(() => window.location.reload(), 0); }")
        c_list_release.set()
        page.wait_for_selector('#upload-status[data-state="done"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        page.wait_for_function("() => document.querySelectorAll('#upload-results li').length === 2", timeout=5000)
        self.assertEqual((root / "b1.txt").read_bytes(), b"BATCH-1")
        self.assertEqual((root / "b2.txt").read_bytes(), b"BATCH-2")
        self.assertFalse(_prevented(page))

        # D. Internal SPA navigation during active upload triggers zero beforeunload dialogs
        proxy.clear_rules()
        d_entered = threading.Event()
        d_release = threading.Event()
        self.addCleanup(d_release.set)
        proxy.add_rule("POST", "/_tfb/api/upload", pre_hook=_hold_once(d_entered, d_release))
        page.set_input_files(
            "#file-input",
            [{"name": "spa_keep.txt", "mimeType": "text/plain", "buffer": b"SPA-KEEP"}],
        )
        self.assertTrue(d_entered.wait(5.0))
        beforeunload_events.clear()
        page.locator('tr[data-path="/sub"] .name-link').dblclick()
        page.wait_for_selector('.name-link[title="inside.txt"]', timeout=5000)
        self.assertEqual(page.evaluate("() => window.location.pathname"), "/sub")
        self.assertEqual(beforeunload_events, [])
        self.assertEqual(page.locator("#upload-status").get_attribute("data-state"), "uploading")
        d_release.set()
        page.wait_for_selector('#upload-status[data-state="done"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertEqual((root / "spa_keep.txt").read_bytes(), b"SPA-KEEP")
        page.locator("#breadcrumbs .crumb-root").click()
        page.wait_for_selector('.name-link[title="note.txt"]', timeout=5000)

        # E. Explicit Cancel clears guard immediately & subsequent upload re-arms guard
        proxy.clear_rules()
        e1_entered = threading.Event()
        e1_release = threading.Event()
        self.addCleanup(e1_release.set)
        proxy.add_rule("POST", "/_tfb/api/upload", pre_hook=_hold_once(e1_entered, e1_release))
        page.set_input_files(
            "#file-input",
            [{"name": "cancel_me.txt", "mimeType": "text/plain", "buffer": b"CANCEL-ME"}],
        )
        self.assertTrue(e1_entered.wait(5.0))
        self.assertTrue(_prevented(page))
        page.click("#cancel-upload-btn")
        self.assertFalse(_prevented(page))
        e1_release.set()
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        beforeunload_events.clear()
        page.reload(wait_until="networkidle")
        self._wait_ready(page)
        page.click("#filter-input")
        self.assertEqual(beforeunload_events, [])

        proxy.clear_rules()
        e2_entered = threading.Event()
        e2_release = threading.Event()
        self.addCleanup(e2_release.set)
        proxy.add_rule("POST", "/_tfb/api/upload", pre_hook=_hold_once(e2_entered, e2_release))
        page.set_input_files(
            "#file-input",
            [{"name": "after_cancel.txt", "mimeType": "text/plain", "buffer": b"AFTER-CANCEL"}],
        )
        self.assertTrue(e2_entered.wait(5.0))
        self.assertTrue(_prevented(page))
        e2_release.set()
        page.wait_for_selector('#upload-status[data-state="done"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertFalse(_prevented(page))

        # F. Failed upload (HTTP 500) clears guard
        proxy.clear_rules()
        proxy.add_rule(
            "POST",
            "/_tfb/api/upload",
            pre_hook=lambda m, t, b: {
                "action": "replace",
                "status": 500,
                "body": b'{"ok":false,"error":"boom"}',
                "content_type": "application/json",
            },
        )
        page.set_input_files(
            "#file-input",
            [{"name": "fail_me.txt", "mimeType": "text/plain", "buffer": b"FAIL"}],
        )
        page.wait_for_selector('#upload-status[data-state="error"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertFalse(_prevented(page))

        # G. Unsaved editor (isPreviewDirty) parity & combined interaction with uploads
        proxy.clear_rules()
        g1_entered = threading.Event()
        g1_release = threading.Event()
        self.addCleanup(g1_release.set)
        proxy.add_rule("POST", "/_tfb/api/upload", pre_hook=_hold_once(g1_entered, g1_release))
        page.locator('tr[data-path="/note.txt"] .name-link').dblclick()
        page.wait_for_selector("#preview-dialog[open] #preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.locator("#preview-editor-textarea").fill("dirty editor text\n")
        self.assertTrue(_prevented(page))

        page.set_input_files(
            "#file-input",
            [{"name": "combo.txt", "mimeType": "text/plain", "buffer": b"COMBO-1"}],
        )
        self.assertTrue(g1_entered.wait(5.0))
        g1_release.set()
        page.wait_for_selector('#upload-status[data-state="done"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertTrue(_prevented(page))

        proxy.clear_rules()
        g2_entered = threading.Event()
        g2_release = threading.Event()
        self.addCleanup(g2_release.set)
        proxy.add_rule("POST", "/_tfb/api/upload", pre_hook=_hold_once(g2_entered, g2_release))
        page.set_input_files(
            "#file-input",
            [{"name": "combo2.txt", "mimeType": "text/plain", "buffer": b"COMBO-2"}],
        )
        self.assertTrue(g2_entered.wait(5.0))
        page.click("#preview-cancel-edit-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        page.click("#confirm-alt-btn")
        page.wait_for_selector("#preview-editor-textarea", state="detached", timeout=5000)
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")
        self.assertTrue(_prevented(page))
        g2_release.set()
        page.wait_for_selector('#upload-status[data-state="done"]', timeout=10000)
        page.wait_for_selector("#cancel-upload-btn[hidden]", state="attached", timeout=5000)
        self.assertFalse(_prevented(page))

        # H. --read-only mode: guard stays false and reload triggers zero beforeunload dialogs
        ro_bu: list[str] = []
        ro_page = self._open_page(
            viewport=(1280, 800),
            color_scheme="light",
            beforeunload_handler=lambda d: (ro_bu.append(d.type), d.dismiss()),
        )
        ro_page.goto(f"{ro_srv.base_url}/", wait_until="networkidle")
        self._wait_ready(ro_page)
        self.assertFalse(_prevented(ro_page))
        ro_page.reload(wait_until="networkidle")
        self._wait_ready(ro_page)
        self.assertEqual(ro_bu, [])
        self.assertEqual(proxy.hook_errors, [])





