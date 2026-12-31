"""Playwright E2E cross-storage tests for macOS 4-volume CI and Linux local equivalents."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from .e2e_harness import E2EBaseCase
from .helpers import BUNDLE


def _e2e_mounted_volumes() -> list[tuple[str, Path]]:
    """Return configured multi-storage roots; enforce presence/distinctness when required."""
    specs = (
        ("apfs", "TFB_TEST_APFS_DIR"),
        ("hfsx", "TFB_TEST_HFSX_DIR"),
        ("fat32", "TFB_TEST_FAT32_DIR"),
        ("exfat", "TFB_TEST_EXFAT_DIR"),
    )
    require = os.environ.get("TFB_REQUIRE_MULTI_STORAGE") == "1"
    found: list[tuple[str, Path]] = []
    seen_devs: dict[int, str] = {}
    for label, env_key in specs:
        raw = os.environ.get(env_key, "").strip()
        if not raw:
            if require:
                raise AssertionError(f"TFB_REQUIRE_MULTI_STORAGE=1 but {env_key} is unset")
            continue
        p = Path(raw).resolve()
        if not p.is_dir():
            raise AssertionError(f"{env_key}={raw!r} is not an existing directory")
        dev = p.stat().st_dev
        if dev in seen_devs:
            raise AssertionError(f"{label} shares st_dev={dev} with {seen_devs[dev]}")
        seen_devs[dev] = label
        found.append((label, p))
    return found


class E2ECrossStorageTests(E2EBaseCase):
    """Real-browser Playwright E2E coverage across mounted volumes (APFS/HFSX/FAT32/exFAT) and Linux."""

    def test_v230_e2e_cross_storage_d01_d09_d04_combined_group1(self) -> None:
        vols: list[tuple[str, Path]] = [("local", self._make_temp_dir())]
        vols.extend(_e2e_mounted_volumes())
        big_a = b"A" * (2 * 1024 * 1024 + 1)
        big_b = b"B" * (2 * 1024 * 1024 + 1)
        sha_a = hashlib.sha256(big_a).hexdigest()

        for label, vol_root in vols:
            td_obj = tempfile.TemporaryDirectory(dir=str(vol_root))
            atd_obj = tempfile.TemporaryDirectory(dir=str(vol_root))
            self.addCleanup(td_obj.cleanup)
            self.addCleanup(atd_obj.cleanup)
            work = Path(td_obj.name).resolve()
            aside = Path(atd_obj.name).resolve()
            (work / "g1_small.txt").write_bytes(b"G1-SMALL-17-BYTE!")
            (work / "g1_big.bin").write_bytes(big_a)
            srv = self._start_bundle_server(work)
            proxy = self._start_delaying_proxy(srv.port)
            page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))

            def _make_maybe_coarse(lbl: str):
                def _handler(route) -> None:
                    resp = route.fetch()
                    data = json.loads(resp.text())
                    if lbl == "local":
                        for ent in data.get("entries", []):
                            if ent.get("name") == "g1_big.bin":
                                ent["coarse_timestamp"] = True
                    hdrs = {k: v for k, v in resp.headers.items() if k.lower() not in ("content-encoding", "content-length")}
                    route.fulfill(status=resp.status, headers=hdrs, content_type="application/json; charset=utf-8", body=json.dumps(data))
                return _handler

            maybe_coarse_handler = _make_maybe_coarse(label)
            page.route("**/_tfb/api/list*", maybe_coarse_handler)
            try:
                page.goto(f"{proxy.base_url}/", wait_until="networkidle")
                self._wait_ready(page)

                # D09: swap small file then manual refresh -> auto-deselected.
                page.locator('tr[data-path="/g1_small.txt"] input[type="checkbox"]').check()
                (work / "g1_small.txt").rename(aside / "g1_small_orig.txt")
                (work / "g1_small.txt").write_bytes(b"G1-SWAP!-17-BYTE!")
                with page.expect_response(lambda r: "/_tfb/api/list" in r.url):
                    page.click("#refresh-btn")
                page.wait_for_selector('#toast-container .toast:has-text("Deselected")', timeout=5000)
                self.assertFalse(page.locator('tr[data-path="/g1_small.txt"] input[type="checkbox"]').is_checked(), label)

                # D01 + D04 (v2.3.1): coarse > 2 MiB opens confirm directly without forced /checksum pre-hashing;
                # swapped inode rejects 409 on both normal Delete and Force Delete while preserving big_b.
                caps = BUNDLE.get_volume_capabilities(work)
                if label == "local" or caps["coarse_timestamps"]:
                    chk_reqs: list[str] = []
                    on_chk = lambda req: chk_reqs.append(req.url) if "/_tfb/api/checksum" in req.url else None
                    page.on("request", on_chk)
                    try:
                        page.locator('tr[data-path="/g1_big.bin"] .row-btn[aria-haspopup="menu"]').click()
                        page.wait_for_selector("#row-menu:not([hidden])")
                        page.locator('#row-menu button:has-text("Delete")').click()
                        page.wait_for_selector("#confirm-dialog[open]", timeout=5000)
                        self.assertEqual(chk_reqs, [], f"{label}: unexpected /checksum pre-hash: {chk_reqs}")
                        page.click("#confirm-cancel-btn")
                        page.wait_for_selector("#confirm-dialog", state="hidden")

                        page.locator('tr[data-path="/g1_big.bin"] input[type="checkbox"]').check()
                        (work / "g1_big.bin").rename(aside / "g1_big_orig.bin")
                        (work / "g1_big.bin").write_bytes(big_b)
                        page.click("#bulk-delete-btn")
                        page.wait_for_selector("#confirm-dialog[open]", timeout=5000)
                        with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as del_sw:
                            page.click("#confirm-submit-btn")
                        self.assertEqual(del_sw.value.status, 409, label)
                        page.wait_for_function(
                            "() => document.getElementById('confirm-dialog')?.open && (document.getElementById('confirm-title')?.textContent || '').includes('File Changed on Disk')",
                            timeout=5000,
                        )
                        with (
                            page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as fdel_sw,
                            page.expect_response(lambda r: "/_tfb/api/list" in r.url),
                        ):
                            page.click("#confirm-submit-btn")
                        self.assertEqual(fdel_sw.value.status, 409, label)
                        page.wait_for_selector("#confirm-dialog", state="hidden", timeout=5000)
                        self.assertEqual((work / "g1_big.bin").read_bytes(), big_b, label)
                    finally:
                        page.remove_listener("request", on_chk)
            finally:
                page.unroute_all(behavior="ignoreErrors")

    def test_v230_e2e_cross_storage_d03_d07_d08_picker_move_and_copy(self) -> None:
        vols = dict(_e2e_mounted_volumes())
        if sys.platform == "darwin" and "apfs" in vols:
            src_vol = vols["apfs"]
            pairs: list[tuple[str, Path, Path, Path]] = []
            for dlabel, dvol in vols.items():
                s_td = tempfile.TemporaryDirectory(dir=str(src_vol))
                d_td = tempfile.TemporaryDirectory(dir=str(dvol))
                self.addCleanup(s_td.cleanup)
                self.addCleanup(d_td.cleanup)
                pairs.append((dlabel, dvol, Path(s_td.name).resolve(), Path(d_td.name).resolve()))
            srv = self._start_bundle_server(src_vol.parent)
            page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))
            for dlabel, dvol, sw, dw in pairs:
                dst_caps = BUNDLE.get_volume_capabilities(dvol)
                hl_dir = sw / "pick_hl"
                hl_dir.mkdir()
                (hl_dir / "l1.bin").write_bytes(b"PICK-HL-SHARED")
                os.link(hl_dir / "l1.bin", hl_dir / "l2.bin")
                target_dest = f"/{dvol.name}/{dw.name}"
                page.goto(f"{srv.base_url}/{src_vol.name}/{sw.name}", wait_until="networkidle")
                self._wait_ready(page)
                page.locator(f'tr[data-path="/{src_vol.name}/{sw.name}/pick_hl"] .row-btn[aria-haspopup="menu"]').click()
                page.wait_for_selector("#row-menu:not([hidden])")
                page.locator('#row-menu button:has-text("Move...")').click()
                page.wait_for_selector("#picker-dialog[open]")
                page.click("#picker-path-edit-btn")
                page.wait_for_selector("#picker-path-input", state="visible")
                page.fill("#picker-path-input", target_dest)
                page.keyboard.press("Enter")
                page.wait_for_selector("#picker-path-form", state="hidden", timeout=5000)
                page.wait_for_function(
                    """(dest) => {
                        const d = document.querySelector('#picker-dest')?.textContent || '';
                        const btn = document.querySelector('#picker-submit-btn');
                        return d.includes(dest) && Boolean(btn && !btn.disabled);
                    }""",
                    arg=target_dest,
                    timeout=5000,
                )
                with page.expect_response(lambda r: "/_tfb/api/move" in r.url) as mv_r:
                    page.click("#picker-submit-btn")
                if dst_caps["supports_hardlink"]:
                    self.assertEqual(mv_r.value.status, 200, dlabel)
                else:
                    self.assertEqual(mv_r.value.status, 409, dlabel)
                    self.assertEqual(mv_r.value.json().get("code"), "hard_link_cross_volume_unsupported", dlabel)
                    self.assertTrue((hl_dir / "l1.bin").exists() and (hl_dir / "l2.bin").exists(), dlabel)
        else:
            root = self._make_temp_dir()
            src_d = root / "p_src"
            empty = src_d / "empty"
            empty.mkdir(parents=True)
            (src_d / "item.txt").write_bytes(b"PICK-LIN")
            if hasattr(os, "setxattr"):
                os.setxattr(src_d, "user.tfb.pick", b"root")
                os.setxattr(empty, "user.tfb.pick", b"empty")
            dst = root / "p_dst"
            dst.mkdir()
            srv = self._start_bundle_server(root)
            page = self._open_page(viewport=(1280, 800), color_scheme="light")
            page.goto(f"{srv.base_url}/", wait_until="networkidle")
            self._wait_ready(page)
            page.locator('tr[data-path="/p_src"] .row-btn[aria-haspopup="menu"]').click()
            page.wait_for_selector("#row-menu:not([hidden])")
            page.locator('#row-menu button:has-text("Copy...")').click()
            page.wait_for_selector("#picker-dialog[open]")
            page.wait_for_selector('.picker-row[data-path="/p_dst"]')
            page.locator('.picker-row[data-path="/p_dst"]').click()
            with page.expect_response(lambda r: "/_tfb/api/copy" in r.url) as cp_r:
                page.click("#picker-submit-btn")
            self.assertEqual(cp_r.value.status, 200)
            page.wait_for_selector("#picker-dialog", state="hidden")
            if hasattr(os, "setxattr"):
                self.assertEqual(os.getxattr(dst / "p_src", "user.tfb.pick"), b"root")
                self.assertEqual(os.getxattr(dst / "p_src" / "empty", "user.tfb.pick"), b"empty")

    def test_v230_e2e_cross_storage_d10_and_d05_proxy_on_real_storage(self) -> None:
        vols = _e2e_mounted_volumes()
        target_root = dict(vols).get("apfs") or self._make_temp_dir()
        td_obj = tempfile.TemporaryDirectory(dir=str(target_root))
        self.addCleanup(td_obj.cleanup)
        work = Path(td_obj.name).resolve()
        a = work / "d10_a.txt"
        b = work / "d10_b.txt"
        c = work / "d10_c.txt"
        a.write_bytes(b"D10-REAL-SHARED")
        os.link(a, b)
        c.write_bytes(b"D10-REAL-INDEP")
        doc = work / "d05_real.txt"
        doc.write_text("orig-real\n", encoding="utf-8")

        srv = self._start_bundle_server(work)
        proxy = self._start_delaying_proxy(srv.port)
        page = self._open_page(viewport=(1280, 800), color_scheme="light", expected_http_error_statuses=(409,))
        page.goto(f"{proxy.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # D10 reverse order (B, A, C) Delete completes 200 OK.
        page.locator('tr[data-path="/d10_b.txt"] input[type="checkbox"]').check()
        page.locator('tr[data-path="/d10_a.txt"] input[type="checkbox"]').check()
        page.locator('tr[data-path="/d10_c.txt"] input[type="checkbox"]').check()
        page.click("#bulk-delete-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        with page.expect_response(lambda r: "/_tfb/api/delete" in r.url) as dl_r:
            page.click("#confirm-submit-btn")
        self.assertEqual(dl_r.value.status, 200)
        self.assertFalse(a.exists() or b.exists() or c.exists())

        # D05 300ms delayed Reload latest locks textarea readOnly.
        page.locator('tr[data-path="/d05_real.txt"] .name-link').dblclick()
        page.wait_for_selector("#preview-dialog[open]")
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        ta = page.locator("#preview-editor-textarea")
        ta.wait_for(state="visible")
        ta.fill("local-draft\n")
        doc.write_text("ext-real\n", encoding="utf-8")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 409):
            page.click("#preview-save-btn")
        page.wait_for_selector("#confirm-dialog[open]")
        proxy.add_rule("GET", "/_tfb/api/text", delay=0.3)
        with page.expect_response(lambda r: "/_tfb/api/text" in r.url and r.status == 200):
            page.click("#confirm-alt-btn")
            page.wait_for_selector('#preview-editor-textarea[readonly][aria-busy="true"].is-reloading', timeout=2000)
        page.wait_for_selector("#preview-editor-textarea", state="detached", timeout=5000)
        self.assertIn("ext-real", page.locator("#preview-body").text_content() or "")

    def test_v230_e2e_cross_storage_retained_controls_hex_4gib_percent_crlf_diff(self) -> None:
        root = self._make_temp_dir()
        pct = root / "100%20percent.txt"
        spc = root / "100 percent.txt"
        pct.write_bytes(b"PERCENT-ORIG\r\n")
        spc.write_bytes(b"SPACE-KEEP\r\n")
        crlf = root / "crlf_note.txt"
        crlf.write_bytes(b"line1\r\nline2\r\n")
        big_a = root / "trunc_a.txt"
        big_b = root / "trunc_b.txt"
        big_a.write_bytes((b"A" * 100 + b"\n") * 12000)
        big_b.write_bytes((b"B" * 100 + b"\n") * 12000)
        sparse = root / "sparse4g.bin"
        off_4g = 4 * 1024 * 1024 * 1024
        with sparse.open("wb") as fh:
            fh.seek(off_4g)
            fh.write(b"LAST-20-BYTES-4GIB!!")

        srv = self._start_bundle_server(root)
        page = self._open_page(viewport=(1280, 800), color_scheme="light")
        page.goto(f"{srv.base_url}/", wait_until="networkidle")
        self._wait_ready(page)

        # 1. Literal percent-named file edits without touching space-named sibling; CRLF preserved.
        page.locator('tr[data-path="/100%20percent.txt"] .name-link').dblclick()
        page.wait_for_selector("#preview-dialog[open]")
        page.wait_for_selector("#preview-edit-btn:not([hidden])")
        page.click("#preview-edit-btn")
        page.locator("#preview-editor-textarea").wait_for(state="visible")
        page.locator("#preview-editor-textarea").fill("PERCENT-UPDATED\n")
        with page.expect_response(lambda r: "/_tfb/api/save" in r.url and r.status == 200):
            page.click("#preview-save-btn")
        page.wait_for_selector("#preview-editor-textarea", state="detached", timeout=5000)
        self.assertEqual(pct.read_bytes(), b"PERCENT-UPDATED\r\n")
        self.assertEqual(spc.read_bytes(), b"SPACE-KEEP\r\n")
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 2. Sparse 4 GiB + 20 B Hex last page begins at 0x100000000.
        page.locator('tr[data-path="/sparse4g.bin"] .name-link').dblclick()
        page.wait_for_selector("#preview-dialog[open]")
        page.wait_for_selector("#preview-open-hex-btn")
        page.click("#preview-open-hex-btn")
        page.wait_for_selector(".hex-goto-input", timeout=5000)
        page.fill(".hex-goto-input", "0x100000000")
        with page.expect_response(lambda r: "/_tfb/raw/sparse4g.bin" in r.url and r.status == 206):
            page.click('.hex-goto-form button[type="submit"]')
        page.wait_for_function(
            """() => {
                const txt = document.querySelector('.hex-view-wrap')?.textContent || '';
                const rng = document.querySelector('.hex-range-info')?.textContent || '';
                return txt.includes('LAST-20-BYTES-4G') && txt.includes('IB!!') && rng.includes('100000000');
            }""",
            timeout=5000,
        )
        page.click("#preview-close-btn")
        page.wait_for_selector("#preview-dialog", state="hidden")

        # 3. Truncated diff disables patch export buttons.
        page.locator('tr[data-path="/trunc_a.txt"] input[type="checkbox"]').check()
        page.locator('tr[data-path="/trunc_b.txt"] input[type="checkbox"]').check()
        page.wait_for_selector("#bulk-diff-btn:not([hidden])")
        page.click("#bulk-diff-btn")
        page.wait_for_selector("#diff-dialog[open]")
        page.wait_for_selector("#diff-toolbar:not([hidden])", timeout=5000)
        page.wait_for_selector("#diff-copy-patch-btn[disabled]", timeout=5000)
        self.assertTrue(page.locator("#diff-dl-patch-btn").is_disabled())
        page.click("#diff-close-btn")
        page.wait_for_selector("#diff-dialog", state="hidden")
