"""End-to-end tests for JSON API, file operations, symlink safety, text preview/edit, and search."""

from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
from unittest import mock
from urllib.parse import quote

from .helpers import BUNDLE, REPO_ROOT, ServerCase


class HttpApiFeatureTests(ServerCase):
    def test_spa_shell_and_api_info(self) -> None:
        status, headers, html_bytes = self.request("GET", "/")
        html = html_bytes.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("Tiny File Browser", html)
        self.assertIn(f"v{BUNDLE.__version__}", html)
        self.assertNotIn("__APP_CSS__", html)
        self.assertNotIn("__APP_JS__", html)

        info_status, _h, info = self.json_request("GET", "/_tfb/api/info")
        self.assertEqual(info_status, 200)
        self.assertTrue(info["ok"])
        self.assertEqual(info["version"], BUNDLE.__version__)
        self.assertFalse(info["read_only"])

    def test_api_list_reports_broken_and_escaped_symlinks_safely(self) -> None:
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside_file = Path(outside_tmp).resolve() / "outside.txt"
            outside_file.write_text("top-secret-length", encoding="utf-8")

            (self.root / "docs").mkdir()
            (self.root / "hello.txt").write_text("hi", encoding="utf-8")
            (self.root / "broken-link").symlink_to(self.root / "missing-target")
            (self.root / "escape-link").symlink_to(outside_file)

            status, _h, payload = self.json_request("GET", "/_tfb/api/list?path=/")
            self.assertEqual(status, 200)
            by_name = {item["name"]: item for item in payload["entries"]}

            self.assertIn("broken-link", by_name)
            self.assertTrue(by_name["broken-link"]["broken"])
            self.assertIsNone(by_name["broken-link"]["size"])

            self.assertIn("escape-link", by_name)
            self.assertTrue(by_name["escape-link"]["escaped"])
            # Must NOT leak external file's size
            self.assertIsNone(by_name["escape-link"]["size"])

            # Direct access to escaping symlink is still 403
            esc_status, _h2, _b2 = self.request("GET", "/escape-link")
            self.assertEqual(esc_status, 403)

    def test_delete_and_rename_symlink_do_not_harm_target(self) -> None:
        real_dir = self.root / "important_dir"
        real_dir.mkdir()
        (real_dir / "data.txt").write_text("keep me", encoding="utf-8")
        link = self.root / "alias_dir"
        link.symlink_to(real_dir)

        # Rename symlink -> renames the link itself
        alias_spec = self._entry_spec("/alias_dir")
        r_status, _h, r_payload = self.json_request(
            "POST",
            "/_tfb/api/rename",
            {
                "path": "/alias_dir",
                "new_name": "renamed_link",
                "expected_rev": alias_spec["rev"],
                "expected_kind": alias_spec["kind"],
            },
        )
        self.assertEqual(r_status, 200)
        self.assertTrue(r_payload["ok"])
        self.assertTrue((self.root / "renamed_link").is_symlink())
        self.assertTrue(real_dir.is_dir())

        # Delete symlink -> unlinks symlink ONLY, target directory remains intact!
        renamed_spec = self._entry_spec("/renamed_link")
        d_status, _h, d_payload = self.json_request(
            "POST",
            "/_tfb/api/delete",
            {"paths": ["/renamed_link"], "expected": {"/renamed_link": renamed_spec}},
        )
        self.assertEqual(d_status, 200)
        self.assertTrue(d_payload["ok"])
        self.assertFalse((self.root / "renamed_link").exists())
        self.assertFalse((self.root / "renamed_link").is_symlink())
        self.assertTrue((real_dir / "data.txt").exists())
        self.assertEqual((real_dir / "data.txt").read_text(encoding="utf-8"), "keep me")

    def test_mkdir_move_copy_and_batch_delete(self) -> None:
        # mkdir
        s, _h, p = self.json_request("POST", "/_tfb/api/mkdir", {"path": "/", "name": "folderA"})
        self.assertEqual(s, 200)
        self.assertTrue((self.root / "folderA").is_dir())
        # conflict mkdir
        s_conf, _h, _p = self.json_request("POST", "/_tfb/api/mkdir", {"path": "/", "name": "folderA"})
        self.assertEqual(s_conf, 409)

        (self.root / "folderB").mkdir()
        (self.root / "a.txt").write_text("alpha", encoding="utf-8")

        # copy file into folderA
        a_spec = self._entry_spec("/a.txt")
        folder_a_id = self._dir_id("/folderA")
        folder_b_id = self._dir_id("/folderB")
        s_cp, _h, p_cp = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {
                "sources": ["/a.txt"],
                "destination": "/folderA",
                "expected": {"/a.txt": a_spec},
                "expected_dest_id": folder_a_id,
            },
        )
        self.assertEqual(s_cp, 200)
        self.assertEqual(p_cp["count"], 1)
        self.assertTrue((self.root / "a.txt").exists())
        self.assertEqual((self.root / "folderA" / "a.txt").read_text(encoding="utf-8"), "alpha")

        # prevent moving folder into itself
        (self.root / "folderA" / "sub").mkdir()
        fa_spec = self._entry_spec("/folderA")
        fa_sub_id = self._dir_id("/folderA/sub")
        s_self, _h, _p = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/folderA"],
                "destination": "/folderA/sub",
                "expected": {"/folderA": fa_spec},
                "expected_dest_id": fa_sub_id,
            },
        )
        self.assertEqual(s_self, 400)

        # move a.txt into folderB
        s_mv, _h, p_mv = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/a.txt"],
                "destination": "/folderB",
                "expected": {"/a.txt": a_spec},
                "expected_dest_id": folder_b_id,
            },
        )
        self.assertEqual(s_mv, 200)
        self.assertFalse((self.root / "a.txt").exists())
        self.assertTrue((self.root / "folderB" / "a.txt").exists())

        # batch delete
        fb_spec = self._entry_spec("/folderB")
        s_del, _h, p_del = self.json_request(
            "POST",
            "/_tfb/api/delete",
            {"paths": ["/folderA", "/folderB"], "expected": {"/folderA": fa_spec, "/folderB": fb_spec}},
        )
        self.assertEqual(s_del, 200)
        self.assertEqual(p_del["deleted"], 2)
        self.assertFalse((self.root / "folderA").exists())
        self.assertFalse((self.root / "folderB").exists())

    def test_text_preview_head_tail_binary_and_atomic_save(self) -> None:
        # Small editable text file
        note = self.root / "config.ini"
        note.write_text("key=old\n", encoding="utf-8")
        s, _h, p = self.json_request("GET", "/_tfb/api/text?path=/config.ini")
        self.assertEqual(s, 200)
        self.assertEqual(p["content"], "key=old\n")
        self.assertTrue(p["editable"])
        self.assertFalse(p["truncated"])

        # Atomic edit save
        s_save, _h, p_save = self.json_request(
            "POST",
            "/_tfb/api/save",
            {"path": "/config.ini", "content": "key=new\n", "expected_rev": p["rev"]},
        )
        self.assertEqual(s_save, 200)
        self.assertTrue(p_save["ok"])
        self.assertTrue(p_save.get("rev"))
        self.assertEqual(note.read_text(encoding="utf-8"), "key=new\n")

        # Percent-encoded %2F query paths (exact format browser encodeURIComponent sends)
        s_enc, _h_enc, p_enc = self.json_request("GET", "/_tfb/api/text?path=%2Fconfig.ini&tail=0")
        self.assertEqual(s_enc, 200)
        self.assertEqual(p_enc["content"], "key=new\n")

        # Large log file -> head vs tail truncation
        big = self.root / "huge.log"
        self.config.max_preview_bytes = 64
        big.write_text("HEAD" + ("x" * 200) + "TAIL", encoding="utf-8")
        _s1, _h1, head_res = self.json_request("GET", "/_tfb/api/text?path=/huge.log&tail=0")
        _s2, _h2, tail_res = self.json_request("GET", "/_tfb/api/text?path=/huge.log&tail=1")
        self.assertTrue(head_res["truncated"])
        self.assertTrue(str(head_res["content"]).startswith("HEAD"))
        self.assertTrue(tail_res["truncated"])
        self.assertTrue(str(tail_res["content"]).endswith("TAIL"))

        # Binary detection
        (self.root / "bin.dat").write_bytes(b"\x89PNG\x00\x01\x02")
        _sb, _hb, bin_res = self.json_request("GET", "/_tfb/api/text?path=/bin.dat")
        self.assertTrue(bin_res["binary"])
        self.assertFalse(bin_res["editable"])

    def test_recursive_search_and_sha256_checksum(self) -> None:
        nested = self.root / "logs" / "2026"
        nested.mkdir(parents=True)
        target = nested / "wireguard-debug.log"
        payload_bytes = b"wireguard tunnel established\n"
        target.write_bytes(payload_bytes)

        s, _h, res = self.json_request("GET", "/_tfb/api/search?path=/&q=wireguard")
        self.assertEqual(s, 200)
        self.assertEqual(len(res["entries"]), 1)
        self.assertEqual(res["entries"][0]["path"], "/logs/2026/wireguard-debug.log")

        sc, _hc, chk = self.json_request("GET", "/_tfb/api/checksum?path=/logs/2026/wireguard-debug.log")
        self.assertEqual(sc, 200)
        self.assertEqual(chk["digest"], hashlib.sha256(payload_bytes).hexdigest())

    def test_legacy_v1_post_actions_still_work(self) -> None:
        (self.root / "old.txt").write_text("v1", encoding="utf-8")
        old_spec = self._entry_spec("/old.txt")
        s_ren, _h, p_ren = self.json_request(
            "POST",
            "/old.txt?action=rename",
            f"name=new.txt&expected_rev={quote(old_spec['rev'], safe='')}&expected_kind={old_spec['kind']}",
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(s_ren, 200)
        self.assertTrue(p_ren["ok"])
        self.assertTrue((self.root / "new.txt").exists())

        new_spec = self._entry_spec("/new.txt")
        s_del, _h, p_del = self.json_request(
            "POST",
            f"/new.txt?action=delete&expected_rev={quote(new_spec['rev'], safe='')}&expected_kind={new_spec['kind']}",
        )
        self.assertEqual(s_del, 200)
        self.assertFalse((self.root / "new.txt").exists())

    def test_atomic_two_pass_move_and_copy(self) -> None:
        (self.root / "a").mkdir()
        (self.root / "b").mkdir()
        (self.root / "dst").mkdir()
        (self.root / "a" / "ok.txt").write_text("ok", encoding="utf-8")
        (self.root / "a" / "dup.txt").write_text("a-dup", encoding="utf-8")
        (self.root / "b" / "dup.txt").write_text("b-dup", encoding="utf-8")
        (self.root / "dst" / "taken.txt").write_text("existing", encoding="utf-8")
        (self.root / "a" / "taken.txt").write_text("incoming", encoding="utf-8")

        ok_spec = self._entry_spec("/a/ok.txt")
        taken_spec = self._entry_spec("/a/taken.txt")
        a_dup_spec = self._entry_spec("/a/dup.txt")
        b_dup_spec = self._entry_spec("/b/dup.txt")
        dst_id = self._dir_id("/dst")
        a_dir_id = self._dir_id("/a")

        # Item #1 valid + Item #2 409 conflict -> item #1 NOT moved on disk!
        s1, _h1, p1 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/a/ok.txt", "/a/taken.txt"],
                "destination": "/dst",
                "expected": {"/a/ok.txt": ok_spec, "/a/taken.txt": taken_spec},
                "expected_dest_id": dst_id,
            },
        )
        self.assertEqual(s1, 409)
        self.assertTrue((self.root / "a" / "ok.txt").exists())
        self.assertFalse((self.root / "dst" / "ok.txt").exists())

        # Intra-batch duplicate basenames -> 409 and both untouched
        s2, _h2, p2 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/a/dup.txt", "/b/dup.txt"],
                "destination": "/dst",
                "expected": {"/a/dup.txt": a_dup_spec, "/b/dup.txt": b_dup_spec},
                "expected_dest_id": dst_id,
            },
        )
        self.assertEqual(s2, 409)
        self.assertIn("duplicate", str(p2["error"]))
        self.assertTrue((self.root / "a" / "dup.txt").exists())
        self.assertTrue((self.root / "b" / "dup.txt").exists())

        # Item #1 valid + Item #2 real dir into itself -> 400 and item #1 untouched
        (self.root / "sub").mkdir()
        (self.root / "sub" / "child").mkdir()
        sub_spec = self._entry_spec("/sub")
        sub_id = self._dir_id("/sub")
        sub_child_id = self._dir_id("/sub/child")
        s3, _h3, _p3 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/a/ok.txt", "/sub"],
                "destination": "/sub/child",
                "expected": {"/a/ok.txt": ok_spec, "/sub": sub_spec},
                "expected_dest_id": sub_child_id,
            },
        )
        self.assertEqual(s3, 400)
        self.assertTrue((self.root / "a" / "ok.txt").exists())
        self.assertFalse((self.root / "sub" / "child" / "ok.txt").exists())

        # Same-dir move returns 200 with count 0
        s4, _h4, p4 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/a/ok.txt"],
                "destination": "/a",
                "expected": {"/a/ok.txt": ok_spec},
                "expected_dest_id": a_dir_id,
            },
        )
        self.assertEqual(s4, 200)
        self.assertEqual(p4["count"], 0)
        self.assertTrue((self.root / "a" / "ok.txt").exists())

        # Batch copy with duplicate basenames & same-dir succeeds with (1) suffix
        s5, _h5, p5 = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {
                "sources": ["/a/dup.txt", "/b/dup.txt"],
                "destination": "/dst",
                "expected": {"/a/dup.txt": a_dup_spec, "/b/dup.txt": b_dup_spec},
                "expected_dest_id": dst_id,
            },
        )
        self.assertEqual(s5, 200)
        self.assertEqual(p5["count"], 2)
        self.assertTrue((self.root / "dst" / "dup.txt").exists())
        self.assertTrue((self.root / "dst" / "dup (1).txt").exists())

        s6, _h6, p6 = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {
                "sources": ["/a/ok.txt"],
                "destination": "/a",
                "expected": {"/a/ok.txt": ok_spec},
                "expected_dest_id": a_dir_id,
            },
        )
        self.assertEqual(s6, 200)
        self.assertEqual(p6["count"], 1)
        self.assertTrue((self.root / "a" / "ok (1).txt").exists())

        # Symlink-to-dir is allowed to move into sibling without false self-nesting error
        link_dir = self.root / "link_to_sub"
        link_dir.symlink_to(self.root / "sub")
        link_spec = self._entry_spec("/link_to_sub")
        s7, _h7, p7 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/link_to_sub"],
                "destination": "/sub",
                "expected": {"/link_to_sub": link_spec},
                "expected_dest_id": sub_id,
            },
        )
        self.assertEqual(s7, 200)
        self.assertTrue((self.root / "sub" / "link_to_sub").is_symlink())

        # Outside-root symlink source or destination -> 403 without touching valid siblings
        with tempfile.TemporaryDirectory() as out_tmp:
            outside_dir = Path(out_tmp).resolve()
            (outside_dir / "secret.txt").write_text("no", encoding="utf-8")
            (self.root / "outside_dir_link").symlink_to(outside_dir)
            s8, _h8, _p8 = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/a/ok.txt", "/outside_dir_link/secret.txt"],
                    "destination": "/dst",
                    "expected": {"/a/ok.txt": ok_spec},
                    "expected_dest_id": dst_id,
                },
            )
            self.assertEqual(s8, 403)
            self.assertTrue((self.root / "a" / "ok.txt").exists())
            s9, _h9, _p9 = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {
                    "sources": ["/a/ok.txt", "/outside_dir_link/secret.txt"],
                    "destination": "/dst",
                    "expected": {"/a/ok.txt": ok_spec},
                    "expected_dest_id": dst_id,
                },
            )
            self.assertEqual(s9, 403)
            s10, _h10, _p10 = self.json_request(
                "POST",
                "/_tfb/api/move",
                {"sources": ["/a/ok.txt"], "destination": "/outside_dir_link", "expected": {"/a/ok.txt": ok_spec}},
            )
            self.assertEqual(s10, 403)
            s11, _h11, _p11 = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/a/ok.txt"], "destination": "/outside_dir_link"},
            )
            self.assertEqual(s11, 403)

    def test_v224_witness01_full_file_edit_mode_and_save_limits(self) -> None:
        # Witness 01: 768 KiB file is truncated in preview with can_load_full_edit=True,
        # loads completely under ?mode=edit, and saves exact 786,433 bytes.
        content_768k = "0123456789abcdef" * 49152  # 786,432 bytes
        big_edit = self.root / "log_768k.txt"
        big_edit.write_bytes(content_768k.encode("utf-8"))

        sp, _hp, prev = self.json_request("GET", "/_tfb/api/text?path=/log_768k.txt")
        self.assertEqual(sp, 200)
        self.assertTrue(prev["truncated"])
        self.assertFalse(prev["editable"])
        self.assertTrue(prev["can_load_full_edit"])
        self.assertEqual(len(str(prev["content"])), 524288)

        se, _he, edit = self.json_request("GET", "/_tfb/api/text?path=/log_768k.txt&mode=edit")
        self.assertEqual(se, 200)
        self.assertFalse(edit["truncated"])
        self.assertTrue(edit["editable"])
        self.assertEqual(edit["size"], 786432)
        self.assertEqual(edit["content"], content_768k)
        self.assertEqual(edit["eol"], "None")
        self.assertFalse(edit["bom"])

        updated_768k = content_768k + "!"
        ss, _hs, saved = self.json_request(
            "POST",
            "/_tfb/api/save",
            {
                "path": "/log_768k.txt",
                "content": updated_768k,
                "expected_rev": edit["rev"],
                "eol": "None",
                "bom": False,
            },
        )
        self.assertEqual(ss, 200)
        self.assertEqual(saved["size"], 786433)
        disk_bytes = big_edit.read_bytes()
        self.assertEqual(len(disk_bytes), 786433)
        self.assertEqual(disk_bytes, updated_768k.encode("utf-8"))
        self.assertEqual(saved["rev"], BUNDLE.make_content_rev(big_edit.lstat(), hashlib.sha256(disk_bytes).hexdigest()))

        # File > 2 MiB is blocked from edit mode with too_large / 413
        over_2m = self.root / "huge_over_2m.txt"
        over_2m.write_bytes(b"x" * (2 * 1024 * 1024 + 32))
        so_p, _ho, p_over = self.json_request("GET", "/_tfb/api/text?path=/huge_over_2m.txt")
        self.assertEqual(so_p, 200)
        self.assertFalse(p_over["editable"])
        self.assertFalse(p_over["can_load_full_edit"])
        self.assertEqual(p_over["edit_blocked_reason"], "too_large")
        self.assertEqual(self.json_request("GET", "/_tfb/api/text?path=/huge_over_2m.txt&mode=edit")[0], 413)
        over_spec = self._entry_spec("/huge_over_2m.txt")
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/save",
                {"path": "/huge_over_2m.txt", "content": "a" * (2 * 1024 * 1024 + 1), "expected_rev": over_spec["rev"]},
            )[0],
            413,
        )
        self.assertEqual(over_2m.stat().st_size, 2 * 1024 * 1024 + 32)

        # Finding 09: escaped JSON save body (~2.4 MB) > max_json_body_bytes succeeds when UTF-8 payload <= max_edit_bytes
        esc_file = self.root / "esc.txt"
        esc_file.write_bytes(b"init")
        esc_edit = self.json_request("GET", "/_tfb/api/text?path=/esc.txt&mode=edit")[2]
        esc_content = "\x1b" * 400000
        s_esc, _h_esc, d_esc = self.json_request(
            "POST",
            "/_tfb/api/save",
            {"path": "/esc.txt", "content": esc_content, "expected_rev": esc_edit["rev"], "eol": "None", "bom": False},
        )
        self.assertEqual(s_esc, 200, d_esc)
        self.assertEqual(esc_file.read_bytes(), esc_content.encode("utf-8"))

        # Finding 08: invalid Unicode lone surrogate rejected with 400, disk untouched
        small = self.root / "small.txt"
        small.write_bytes(b"safe")
        small_edit = self.json_request("GET", "/_tfb/api/text?path=/small.txt&mode=edit")[2]
        raw_surrogate = f'{{"path":"/small.txt","content":"\\ud800","expected_rev":"{small_edit["rev"]}"}}'
        s_sur, _h_sur, _d_sur = self.json_request(
            "POST",
            "/_tfb/api/save",
            raw_surrogate,
            {"Content-Type": "application/json"},
        )
        self.assertEqual(s_sur, 400)
        self.assertEqual(small.read_bytes(), b"safe")

    def test_v224_witness02_percent_and_space_siblings_across_all_routes(self) -> None:
        import io
        import zipfile

        pct_f = self.root / "a%20b.txt"
        spc_f = self.root / "a b.txt"
        plus_f = self.root / "a+b.txt"
        pct_d = self.root / "dir%20one"
        spc_d = self.root / "dir one"
        pct_d.mkdir()
        spc_d.mkdir()
        pct_f.write_text("pct-content", encoding="utf-8")
        spc_f.write_text("spc-content", encoding="utf-8")
        plus_f.write_text("plus-content", encoding="utf-8")
        (pct_d / "in_pct.txt").write_text("pct-dir", encoding="utf-8")
        (spc_d / "in_spc.txt").write_text("spc-dir", encoding="utf-8")

        # List, search, text, checksum, diff
        s_lst, _h, d_lst = self.json_request("GET", f"/_tfb/api/list?path={quote('/dir%20one', safe='')}")
        self.assertEqual(s_lst, 200)
        self.assertEqual([e["name"] for e in d_lst["entries"]], ["in_pct.txt"])

        s_srch, _h, d_srch = self.json_request("GET", f"/_tfb/api/search?path={quote('/dir%20one', safe='')}&q=in_")
        self.assertEqual(s_srch, 200)
        self.assertEqual([e["name"] for e in d_srch["entries"]], ["in_pct.txt"])

        s_txt, _h, d_txt = self.json_request("GET", f"/_tfb/api/text?path={quote('/a%20b.txt', safe='')}")
        self.assertEqual((s_txt, d_txt["content"]), (200, "pct-content"))

        s_chk, _h, d_chk = self.json_request("GET", f"/_tfb/api/checksum?path={quote('/a%20b.txt', safe='')}")
        self.assertEqual((s_chk, d_chk["digest"]), (200, hashlib.sha256(b"pct-content").hexdigest()))

        s_dif, _h, d_dif = self.json_request(
            "GET",
            f"/_tfb/api/diff?a={quote('/a%20b.txt', safe='')}&b={quote('/a b.txt', safe='')}",
        )
        self.assertEqual(s_dif, 200)
        self.assertFalse(d_dif["identical"])

        # Direct GET, download, raw, GET archive, POST archive
        for url in ("/a%2520b.txt", "/_tfb/download/a%2520b.txt", "/_tfb/raw/a%2520b.txt"):
            st, _h, raw = self.request("GET", url)
            self.assertEqual((st, raw), (200, b"pct-content"), url)

        s_ga, _h, ga_zip = self.request("GET", "/_tfb/archive/a%2520b.txt?format=zip")
        self.assertEqual(s_ga, 200)
        with zipfile.ZipFile(io.BytesIO(ga_zip), "r") as zf:
            self.assertEqual(zf.read("a%20b.txt"), b"pct-content")

        s_pa, _h, pa_zip = self.request(
            "POST",
            "/_tfb/api/archive",
            '{"paths":["/a%20b.txt"],"format":"zip"}',
            {"Content-Type": "application/json"},
        )
        self.assertEqual(s_pa, 200)
        with zipfile.ZipFile(io.BytesIO(pa_zip), "r") as zf:
            self.assertEqual(zf.read("a%20b.txt"), b"pct-content")

        # Save, copy, move, rename, delete, legacy rename/delete operate strictly on a%20b.txt
        s_sv, _h, _d = self.json_request(
            "POST",
            "/_tfb/api/save",
            {"path": "/a%20b.txt", "content": "pct-updated", "expected_rev": d_txt["rev"]},
        )
        self.assertEqual(s_sv, 200)
        self.assertEqual(pct_f.read_text(encoding="utf-8"), "pct-updated")
        self.assertEqual(spc_f.read_text(encoding="utf-8"), "spc-content")

        pct_spec = self._entry_spec("/a%20b.txt")
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/copy",
                {
                    "sources": ["/a%20b.txt"],
                    "destination": "/dir%20one",
                    "expected": {"/a%20b.txt": pct_spec},
                    "expected_dest_id": self._dir_id("/dir%20one"),
                },
            )[0],
            200,
        )
        copied_spec = self._entry_spec("/dir%20one/a%20b.txt")
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/dir%20one/a%20b.txt"],
                    "destination": "/dir one",
                    "expected": {"/dir%20one/a%20b.txt": copied_spec},
                    "expected_dest_id": self._dir_id("/dir one"),
                },
            )[0],
            200,
        )
        moved_spec = self._entry_spec("/dir one/a%20b.txt")
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/rename",
                {
                    "path": "/dir one/a%20b.txt",
                    "new_name": "renamed%20x.txt",
                    "expected_rev": moved_spec["rev"],
                    "expected_kind": moved_spec["kind"],
                },
            )[0],
            200,
        )
        ren_spec = self._entry_spec("/dir one/renamed%20x.txt")
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/delete",
                {"paths": ["/dir one/renamed%20x.txt"], "expected": {"/dir one/renamed%20x.txt": ren_spec}},
            )[0],
            200,
        )

        # Legacy POST /a%2520b.txt?action=rename and delete
        pct_spec = self._entry_spec("/a%20b.txt")
        s_lr, _h, _d = self.json_request(
            "POST",
            "/a%2520b.txt?action=rename",
            f"name=a%2520b_leg.txt&expected_rev={quote(pct_spec['rev'], safe='')}&expected_kind={pct_spec['kind']}",
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(s_lr, 200)
        leg_name = "a%20b_leg.txt"
        self.assertTrue((self.root / leg_name).exists())
        leg_spec = self._entry_spec(f"/{leg_name}")
        s_ld, _h, _d = self.json_request(
            "POST",
            f"/{quote(leg_name, safe='')}?action=delete&expected_rev={quote(leg_spec['rev'], safe='')}&expected_kind={leg_spec['kind']}",
        )
        self.assertEqual(s_ld, 200)
        self.assertFalse((self.root / leg_name).exists())

        # Untouched siblings
        self.assertEqual(spc_f.read_text(encoding="utf-8"), "spc-content")
        self.assertEqual(plus_f.read_text(encoding="utf-8"), "plus-content")
        self.assertEqual((spc_d / "in_spc.txt").read_text(encoding="utf-8"), "spc-dir")

    def test_v224_text_eol_bom_lossy_utf8_and_symlink_edit_guards(self) -> None:
        # Finding 07: round-trip BOM+CRLF, bare CR, LF, no-trailing-NL
        cases = (
            ("bom_crlf.txt", b"\xef\xbb\xbfone\r\ntwo\r\n", b"\xef\xbb\xbfone\r\ntwo\r\nthree\r\n", "CRLF", True),
            ("bare_cr.txt", b"one\rtwo", b"one\rtwo\rthree", "CR", False),
            ("lf_nonl.txt", b"alpha\nbeta", b"alpha\nbeta\ngamma", "LF", False),
        )
        for fname, initial, expected, exp_eol, exp_bom in cases:
            fp = self.root / fname
            fp.write_bytes(initial)
            st_t, _h, info = self.json_request("GET", f"/_tfb/api/text?path=/{fname}")
            self.assertEqual(st_t, 200)
            self.assertTrue(info["editable"], fname)
            self.assertEqual(info["eol"], exp_eol, fname)
            self.assertEqual(info["bom"], exp_bom, fname)
            norm_text = str(info["content"]).replace("\r\n", "\n").replace("\r", "\n")
            if fname == "bom_crlf.txt":
                norm_text += "three\n"
            elif fname == "lf_nonl.txt":
                norm_text += "\ngamma"
            else:
                norm_text += "\nthree"
            st_s, _h, _d = self.json_request(
                "POST",
                "/_tfb/api/save",
                {
                    "path": f"/{fname}",
                    "content": norm_text,
                    "expected_rev": info["rev"],
                    "eol": info["eol"],
                    "bom": info["bom"],
                },
            )
            self.assertEqual(st_s, 200, fname)
            self.assertEqual(fp.read_bytes(), expected, fname)

        # Mixed EOL blocked in preview and mode=edit
        mixed = self.root / "mixed.txt"
        mixed.write_bytes(b"a\r\nb\nc\n")
        _sm, _h, pm = self.json_request("GET", "/_tfb/api/text?path=/mixed.txt")
        self.assertFalse(pm["editable"])
        self.assertEqual(pm["edit_blocked_reason"], "mixed_eol")
        sm_e, _h, em = self.json_request("GET", "/_tfb/api/text?path=/mixed.txt&mode=edit")
        self.assertEqual(sm_e, 409)
        self.assertEqual(em.get("code"), "mixed_eol")

        # Finding 08: late invalid UTF-8 bytes blocked as lossy_utf8 / not_utf8_editable
        lossy_f = self.root / "lossy.txt"
        lossy_f.write_bytes((b"a" * 9000) + b"\xff\xfe")
        _sl, _h, pl = self.json_request("GET", "/_tfb/api/text?path=/lossy.txt")
        self.assertTrue(pl["lossy"])
        self.assertFalse(pl["editable"])
        self.assertEqual(pl["edit_blocked_reason"], "lossy_utf8")
        sl_e, _h, el = self.json_request("GET", "/_tfb/api/text?path=/lossy.txt&mode=edit")
        self.assertEqual(sl_e, 400)
        self.assertEqual(el.get("code"), "not_utf8_editable")

        # Finding 40: leaf symlink edit refused in preview, mode=edit, and save
        real_f = self.root / "real_target.txt"
        real_f.write_text("original target", encoding="utf-8")
        sym_f = self.root / "sym_note.txt"
        sym_f.symlink_to(real_f)
        _ss, _h, ps = self.json_request("GET", "/_tfb/api/text?path=/sym_note.txt")
        self.assertFalse(ps["editable"])
        self.assertEqual(ps["edit_blocked_reason"], "symlink")
        self.assertEqual(ps["symlink_target"], str(real_f))

        ss_e, _h, es = self.json_request("GET", "/_tfb/api/text?path=/sym_note.txt&mode=edit")
        self.assertEqual(ss_e, 403)
        self.assertEqual(es.get("code"), "symlink_edit_blocked")

        sym_spec = self._entry_spec("/sym_note.txt")
        ss_sv, _h, es_sv = self.json_request(
            "POST",
            "/_tfb/api/save",
            {"path": "/sym_note.txt", "content": "hacked", "expected_rev": sym_spec["rev"]},
        )
        self.assertEqual(ss_sv, 403)
        self.assertEqual(es_sv.get("code"), "symlink_edit_blocked")
        self.assertEqual(real_f.read_text(encoding="utf-8"), "original target")

        # Read-only mode blocks mode=edit and sets edit_blocked_reason="read_only"
        self.config.read_only = True
        try:
            _sr, _h, pr = self.json_request("GET", "/_tfb/api/text?path=/real_target.txt")
            self.assertFalse(pr["editable"])
            self.assertEqual(pr["edit_blocked_reason"], "read_only")
            self.assertEqual(self.json_request("GET", "/_tfb/api/text?path=/real_target.txt&mode=edit")[0], 403)
        finally:
            self.config.read_only = False

    def test_v224_mode_preservation_hard_link_split_and_precondition_conflicts(self) -> None:
        # Finding 03: mode preservation (0o755 kept, sticky 0o1750 stripped to 0o750)
        sh = self.root / "run.sh"
        sh.write_text("#!/bin/sh\necho old\n", encoding="utf-8")
        os.chmod(sh, 0o755)
        sh_rev = self._edit_rev("/run.sh")
        self.assertEqual(
            self.json_request("POST", "/_tfb/api/save", {"path": "/run.sh", "content": "#!/bin/sh\necho new\n", "expected_rev": sh_rev})[0],
            200,
        )
        self.assertEqual(sh.stat().st_mode & 0o7777, 0o755)

        stk = self.root / "sticky_note.txt"
        stk.write_text("old", encoding="utf-8")
        os.chmod(stk, 0o1750)
        stk_rev = self._edit_rev("/sticky_note.txt")
        self.assertEqual(
            self.json_request("POST", "/_tfb/api/save", {"path": "/sticky_note.txt", "content": "new", "expected_rev": stk_rev})[0],
            200,
        )
        self.assertEqual(stk.stat().st_mode & 0o7777, 0o750)

        # Finding 03: hard-linked save returns 409 hard_link_split until break_hard_links=True
        hl1 = self.root / "hl1.txt"
        hl2 = self.root / "hl2.txt"
        hl1.write_text("shared", encoding="utf-8")
        os.link(hl1, hl2)
        hl_info = self.json_request("GET", "/_tfb/api/text?path=/hl1.txt")[2]
        s_hl, _h, d_hl = self.json_request(
            "POST",
            "/_tfb/api/save",
            {"path": "/hl1.txt", "content": "changed", "expected_rev": hl_info["rev"]},
        )
        self.assertEqual(s_hl, 409)
        self.assertEqual(d_hl.get("code"), "hard_link_split")
        self.assertEqual(d_hl.get("hard_link_count"), 2)
        self.assertTrue(d_hl.get("current_rev"))
        self.assertEqual(hl1.read_text(encoding="utf-8"), "shared")
        self.assertEqual(hl2.read_text(encoding="utf-8"), "shared")

        s_brk, _h, _d = self.json_request(
            "POST",
            "/_tfb/api/save",
            {"path": "/hl1.txt", "content": "changed", "expected_rev": hl_info["rev"], "break_hard_links": True},
        )
        self.assertEqual(s_brk, 200)
        self.assertEqual(hl1.read_text(encoding="utf-8"), "changed")
        self.assertEqual(hl2.read_text(encoding="utf-8"), "shared")
        self.assertEqual(hl1.stat().st_nlink, 1)

        # Finding 04: stale expected_rev / If-Match / expected_kind -> 409 conflict with current_rev
        dst = self.root / "mv_dst"
        dst.mkdir()
        doc = self.root / "doc.txt"
        doc.write_text("v1", encoding="utf-8")
        stale = "v1:file:0:0:0:0:0"

        for url, body, hdrs in (
            ("/_tfb/api/save", {"path": "/doc.txt", "content": "x", "expected_rev": stale}, {}),
            ("/_tfb/api/save", {"path": "/doc.txt", "content": "x"}, {"If-Match": stale}),
            ("/_tfb/api/rename", {"path": "/doc.txt", "new_name": "doc2.txt", "expected_rev": stale, "expected_kind": "file"}, {}),
            ("/_tfb/api/rename", {"path": "/doc.txt", "new_name": "doc2.txt", "expected_kind": "dir"}, {}),
            ("/doc.txt?action=rename", f"name=doc2.txt&expected_rev={stale}&expected_kind=file", {"Content-Type": "application/x-www-form-urlencoded"}),
            ("/_tfb/api/move", {"sources": ["/doc.txt"], "destination": "/mv_dst", "expected": {"/doc.txt": {"kind": "file", "rev": stale}}}, {}),
            ("/_tfb/api/delete", {"paths": ["/doc.txt"], "expected": {"/doc.txt": {"kind": "file", "rev": stale}}}, {}),
            (f"/doc.txt?action=delete&expected_rev={stale}&expected_kind=file", b"", {}),
        ):
            st_c, _h, d_c = self.json_request("POST", url, body, hdrs)
            self.assertEqual(st_c, 409, f"expected 409 for {url}")
            self.assertEqual(d_c.get("code"), "conflict", f"expected conflict code for {url}: {d_c}")
            self.assertTrue(d_c.get("current_rev"), f"expected current_rev for {url}: {d_c}")
        self.assertEqual(doc.read_text(encoding="utf-8"), "v1")

        # Witness 38: file replaced by directory before delete -> 409 conflict, directory & child preserved
        victim = self.root / "victim"
        victim.write_text("file-before", encoding="utf-8")
        victim_spec = self._entry_spec("/victim")
        victim.unlink()
        victim.mkdir()
        precious = victim / "precious.txt"
        precious.write_text("do not destroy", encoding="utf-8")
        s_v, _h, d_v = self.json_request(
            "POST",
            "/_tfb/api/delete",
            {"paths": ["/victim"], "expected": {"/victim": victim_spec}},
        )
        self.assertEqual(s_v, 409)
        self.assertEqual(d_v.get("code"), "conflict")
        self.assertEqual(d_v.get("current_kind"), "dir")
        self.assertEqual(precious.read_text(encoding="utf-8"), "do not destroy")

    def test_v224_witness37_case_insensitive_move_collision_staging_and_checksum_race(self) -> None:
        m1 = self.root / "m1"
        m2 = self.root / "m2"
        dst = self.root / "dst"
        for d in (m1, m2, dst):
            d.mkdir()
        caps = BUNDLE.get_volume_capabilities(dst)
        dst_id = self._dir_id("/dst")
        (m1 / "Cat.txt").write_text("upper", encoding="utf-8")
        cat_l_name = "cat.txt" if not caps["case_insensitive"] else "CAT.txt"
        (m2 / cat_l_name).write_text("lower", encoding="utf-8")
        (m1 / "cafe\u0301.txt").write_text("nfd", encoding="utf-8")
        (m2 / "caf\u00e9.txt").write_text("nfc", encoding="utf-8")
        cat_u = self._entry_spec("/m1/Cat.txt")
        cat_l = self._entry_spec(f"/m2/{cat_l_name}")
        nfd_s = self._entry_spec("/m1/cafe\u0301.txt")
        nfc_s = self._entry_spec("/m2/caf\u00e9.txt")

        # Simulated case-insensitive/normalizing destination rejects Cat.txt + cat.txt AND NFD + NFC pairs
        with (
            mock.patch.object(BUNDLE, "_fs_dir_is_case_insensitive", return_value=True),
            mock.patch.object(BUNDLE, "_fs_dir_is_unicode_normalizing", return_value=True),
        ):
            s_ci, _h, _d = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/m1/Cat.txt", f"/m2/{cat_l_name}"],
                    "destination": "/dst",
                    "expected": {"/m1/Cat.txt": cat_u, f"/m2/{cat_l_name}": cat_l},
                    "expected_dest_id": dst_id,
                },
            )
            self.assertEqual(s_ci, 409)
            self.assertTrue((m1 / "Cat.txt").exists())
            self.assertTrue((m2 / cat_l_name).exists())

            s_uni, _h, _d = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/m1/cafe\u0301.txt", "/m2/caf\u00e9.txt"],
                    "destination": "/dst",
                    "expected": {"/m1/cafe\u0301.txt": nfd_s, "/m2/caf\u00e9.txt": nfc_s},
                    "expected_dest_id": dst_id,
                },
            )
            self.assertEqual(s_uni, 409)
            self.assertTrue((m1 / "cafe\u0301.txt").exists())
            self.assertTrue((m2 / "caf\u00e9.txt").exists())

        # Native capability-aware move assertion (A18)
        s_cs, _h, d_cs = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/m1/Cat.txt", f"/m2/{cat_l_name}"],
                "destination": "/dst",
                "expected": {"/m1/Cat.txt": cat_u, f"/m2/{cat_l_name}": cat_l},
                "expected_dest_id": dst_id,
            },
        )
        if not caps["case_insensitive"]:
            self.assertEqual((s_cs, d_cs["count"]), (200, 2))
            self.assertEqual((dst / "Cat.txt").read_text(encoding="utf-8"), "upper")
            self.assertEqual((dst / cat_l_name).read_text(encoding="utf-8"), "lower")
            moved_check = "Cat.txt"
        else:
            self.assertEqual(s_cs, 409)
            self.assertTrue((m1 / "Cat.txt").exists())
            self.assertTrue((m2 / cat_l_name).exists())
            moved_check = None

        # Finding 20: .tfb-tmp-user.txt visible in list/search while registered active staging is hidden
        user_tmp = self.root / ".tfb-tmp-user.txt"
        user_tmp.write_text("user", encoding="utf-8")
        active = BUNDLE.make_staging_path(self.root)
        try:
            active.write_text("staging", encoding="utf-8")
            names_list = {e["name"] for e in self.json_request("GET", "/_tfb/api/list?path=/")[2]["entries"]}
            self.assertIn(".tfb-tmp-user.txt", names_list)
            self.assertNotIn(active.name, names_list)
            names_srch = {e["name"] for e in self.json_request("GET", "/_tfb/api/search?path=/&q=.tfb-tmp-")[2]["entries"]}
            self.assertIn(".tfb-tmp-user.txt", names_srch)
            self.assertNotIn(active.name, names_srch)
        finally:
            active.unlink(missing_ok=True)
            BUNDLE.unregister_staging_path(active)

        # Finding 45: checksum includes rev and returns 409 file_changed on unstable read
        chk_rel = f"/dst/{moved_check}" if moved_check else "/m1/Cat.txt"
        chk_fs = (dst / moved_check) if moved_check else (m1 / "Cat.txt")
        chk_data = self.json_request("GET", f"/_tfb/api/checksum?path={chk_rel}")[2]
        exp_rev = BUNDLE.make_content_rev(chk_fs.stat(), hashlib.sha256(b"upper").hexdigest())
        self.assertEqual(chk_data["rev"], exp_rev)

        def _unstable_sha(file_obj, chunk_size: int = 512 * 1024):
            return "0" * 64, os.fstat(file_obj.fileno()), False

        with mock.patch.object(BUNDLE, "compute_open_file_sha256", side_effect=_unstable_sha):
            sc, _hc, dc = self.json_request("GET", f"/_tfb/api/checksum?path={chk_rel}")
            self.assertEqual(sc, 409)
            self.assertEqual(dc.get("code"), "file_changed")

    def test_v224_defect_rename_hard_link_to_existing_sibling_must_conflict(self) -> None:
        # DEF-v2.2.4-02: renaming a hard-linked file onto an existing hard-linked sibling
        # shares (st_dev, st_ino) and must return 409 Conflict instead of unlinking source.
        caps = BUNDLE.get_volume_capabilities(self.root)
        a = self.root / "a.txt"
        b = self.root / "b.txt"
        a.write_text("shared", encoding="utf-8")
        os.link(a, b)
        spec_a = self._entry_spec("/a.txt")
        st_r, _h, d_r = self.json_request(
            "POST",
            "/_tfb/api/rename",
            {"path": "/a.txt", "new_name": "b.txt", "expected_rev": spec_a["rev"], "expected_kind": spec_a["kind"]},
        )
        self.assertEqual(st_r, 409, f"expected 409 renaming hard-linked sibling: {d_r}")
        self.assertEqual(d_r.get("code"), "conflict")
        self.assertTrue(a.exists(), "source hard link a.txt must still exist")
        self.assertTrue(b.exists(), "sibling hard link b.txt must still exist")
        self.assertEqual(a.stat().st_nlink, 2)

        # Identical-name rename must return 409 with code="conflict".
        st_same, _hs, d_same = self.json_request(
            "POST",
            "/_tfb/api/rename",
            {"path": "/a.txt", "new_name": "a.txt", "expected_rev": spec_a["rev"], "expected_kind": spec_a["kind"]},
        )
        self.assertEqual(st_same, 409)
        self.assertEqual(d_same.get("code"), "conflict")
        self.assertTrue(a.exists())

        # Same-casefold hard-linked siblings (A18: capability-aware)
        foo_low = self.root / "foo.txt"
        foo_up = self.root / "FOO.txt"
        foo_low.write_text("fold-shared", encoding="utf-8")
        if not caps["case_insensitive"]:
            os.link(foo_low, foo_up)
            spec_foo = self._entry_spec("/foo.txt")
            st_fold, _hf, d_fold = self.json_request(
                "POST",
                "/_tfb/api/rename",
                {"path": "/foo.txt", "new_name": "FOO.txt", "expected_rev": spec_foo["rev"], "expected_kind": spec_foo["kind"]},
            )
            self.assertEqual(st_fold, 409)
            self.assertEqual(d_fold.get("code"), "conflict")
            self.assertTrue(foo_low.exists())
            self.assertTrue(foo_up.exists())
            self.assertEqual(foo_low.stat().st_nlink, 2)
        else:
            self.assertTrue(os.path.samefile(foo_low, foo_up))
            spec_foo = self._entry_spec("/foo.txt")
            st_ci_ren, _hf, d_ci_ren = self.json_request(
                "POST",
                "/_tfb/api/rename",
                {"path": "/foo.txt", "new_name": "FOO.txt", "expected_rev": spec_foo["rev"], "expected_kind": spec_foo["kind"]},
            )
            self.assertEqual(st_ci_ren, 200, d_ci_ren)
            self.assertIn("FOO.txt", {d.name for d in os.scandir(self.root)})

        # NFC/NFD hard-linked siblings (A18: capability-aware)
        nfd = self.root / "cafe\u0301.txt"
        nfc = self.root / "caf\u00e9.txt"
        nfd.write_text("uni-shared", encoding="utf-8")
        if not caps["unicode_normalizing"]:
            os.link(nfd, nfc)
            spec_nfd = self._entry_spec("/cafe\u0301.txt")
            st_uni, _hu, d_uni = self.json_request(
                "POST",
                "/_tfb/api/rename",
                {"path": "/cafe\u0301.txt", "new_name": "caf\u00e9.txt", "expected_rev": spec_nfd["rev"], "expected_kind": spec_nfd["kind"]},
            )
            self.assertEqual(st_uni, 409)
            self.assertEqual(d_uni.get("code"), "conflict")
            self.assertTrue(nfd.exists())
            self.assertTrue(nfc.exists())
            self.assertEqual(nfd.stat().st_nlink, 2)
        else:
            self.assertTrue(os.path.samefile(nfd, nfc))
            spec_nfd = self._entry_spec("/cafe\u0301.txt")
            st_uni, _hu, d_uni = self.json_request(
                "POST",
                "/_tfb/api/rename",
                {"path": "/cafe\u0301.txt", "new_name": "caf\u00e9.txt", "expected_rev": spec_nfd["rev"], "expected_kind": spec_nfd["kind"]},
            )
            self.assertEqual(st_uni, 409, f"expected 409 for NFC/NFD alias on normalizing volume: {d_uni}")
            self.assertEqual(d_uni.get("code"), "conflict")

        # Simulated case_only rename: mid-flight FileExistsError rollback + happy path.
        case_src = self.root / "case_src.txt"
        case_dst = self.root / "CASE_SRC.txt"
        case_src.write_text("case-only-body", encoding="utf-8")
        case_spec = self._entry_spec("/case_src.txt")
        orig_lstat = Path.lstat

        def _ci_lstat(path_obj: Path, *args, **kwargs):
            if path_obj == case_dst:
                try:
                    return os.lstat(path_obj)
                except FileNotFoundError:
                    return orig_lstat(case_src, *args, **kwargs)
            return orig_lstat(path_obj, *args, **kwargs)

        with (
            mock.patch.object(Path, "lstat", _ci_lstat),
            mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=FileExistsError("race")),
        ):
            st_race, _hr, d_race = self.json_request(
                "POST",
                "/_tfb/api/rename",
                {"path": "/case_src.txt", "new_name": "CASE_SRC.txt", "expected_rev": case_spec["rev"], "expected_kind": case_spec["kind"]},
            )
        self.assertEqual(st_race, 409)
        self.assertEqual(d_race.get("code"), "conflict")
        lit_names_after_race = {d.name for d in os.scandir(self.root)}
        self.assertIn("case_src.txt", lit_names_after_race)
        self.assertNotIn("CASE_SRC.txt", lit_names_after_race)
        self.assertEqual(case_src.read_text(encoding="utf-8"), "case-only-body")
        self.assertEqual(list(self.root.glob(".tfb-tmp-ren-*")), [])
        with BUNDLE._FS_STAGING_LOCK:
            self.assertFalse(any(".tfb-tmp-ren-" in k for k in BUNDLE._FS_ACTIVE_STAGING))

        case_spec_after = self._entry_spec("/case_src.txt")
        with mock.patch.object(Path, "lstat", _ci_lstat):
            st_ok, _ho, d_ok = self.json_request(
                "POST",
                "/_tfb/api/rename",
                {"path": "/case_src.txt", "new_name": "CASE_SRC.txt", "expected_rev": case_spec_after["rev"], "expected_kind": case_spec_after["kind"]},
            )
        self.assertEqual(st_ok, 200, f"expected 200 on happy-path case_only rename: {d_ok}")
        self.assertTrue(d_ok.get("ok"))
        lit_names_after_ok = {d.name for d in os.scandir(self.root)}
        self.assertIn("CASE_SRC.txt", lit_names_after_ok)
        self.assertNotIn("case_src.txt", lit_names_after_ok)
        self.assertEqual(case_dst.read_text(encoding="utf-8"), "case-only-body")
        self.assertEqual(list(self.root.glob(".tfb-tmp-ren-*")), [])
        with BUNDLE._FS_STAGING_LOCK:
            self.assertFalse(any(".tfb-tmp-ren-" in k for k in BUNDLE._FS_ACTIVE_STAGING))

    def test_v224_defect_move_expected_raw_key_and_target_conflict_code(self) -> None:
        # DEF-v2.2.4-04: (1) api_move must match raw source key without leading slash in expected map;
        # (2) mid-flight target FileExistsError must emit code="conflict".
        dst = self.root / "dst"
        dst.mkdir()
        dst_id = self._dir_id("/dst")
        src = self.root / "a.txt"
        src.write_text("move-me", encoding="utf-8")

        st1, _h1, d1 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["a.txt"],
                "destination": "/dst",
                "expected": {"a.txt": {"kind": "file", "rev": "v1:file:stale"}},
                "expected_dest_id": dst_id,
            },
        )
        self.assertEqual(st1, 409, f"raw key expected mismatch should return 409: {d1}")
        self.assertEqual(d1.get("code"), "conflict")
        self.assertTrue(src.exists(), "source file must remain unmoved on stale raw-key expected")

        # rel_key.lstrip("/") fallback when caller sends leading slash in sources but omits it in expected.
        st_strip, _hs, d_strip = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/a.txt"],
                "destination": "/dst",
                "expected": {"a.txt": {"kind": "file", "rev": "v1:file:stale"}},
                "expected_dest_id": dst_id,
            },
        )
        self.assertEqual(st_strip, 409)
        self.assertEqual(d_strip.get("code"), "conflict")
        self.assertTrue(src.exists())

        spec = self._entry_spec("/a.txt")

        # plan_move_operations 409 conflict when destination already contains a.txt.
        dst_existing = dst / "a.txt"
        dst_existing.write_text("dest-orig", encoding="utf-8")
        try:
            st_plan, _hp, d_plan = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/a.txt"],
                    "destination": "/dst",
                    "expected": {"/a.txt": spec},
                    "expected_dest_id": dst_id,
                },
            )
            self.assertEqual(st_plan, 409)
            self.assertEqual(d_plan.get("code"), "conflict")
            self.assertEqual(src.read_text(encoding="utf-8"), "move-me")
            self.assertEqual(dst_existing.read_text(encoding="utf-8"), "dest-orig")
        finally:
            dst_existing.unlink()

        with mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=FileExistsError("exists")):
            st2, _h2, d2 = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/a.txt"],
                    "destination": "/dst",
                    "expected": {"/a.txt": spec},
                    "expected_dest_id": dst_id,
                },
            )
        self.assertEqual(st2, 409)
        self.assertEqual(d2.get("code"), "conflict", f"target conflict response missing code='conflict': {d2}")
        self.assertEqual(d2.get("moved"), [])
        self.assertEqual(d2.get("count"), 0)

    def test_v224_defect_text_preview_late_nul_consistent_binary_flag(self) -> None:
        # DEF-v2.2.4-05: a file with NUL bytes after the initial 8 KiB sample must report
        # binary=True and content="" consistently with edit_blocked_reason="binary".
        late_nul = self.root / "late_nul.txt"
        late_nul.write_bytes((b"A" * 8200) + b"\x00\x01\x02\x03")
        st, _h, payload = self.json_request("GET", "/_tfb/api/text?path=/late_nul.txt")
        self.assertEqual(st, 200)
        self.assertFalse(payload["editable"])
        self.assertEqual(payload["edit_blocked_reason"], "binary")
        self.assertTrue(payload["binary"], f"expected binary=True for late NUL payload: { {k: payload[k] for k in ('binary','editable','edit_blocked_reason')} }")
        self.assertEqual(payload["content"], "")

        # mode=edit must reject the late-NUL file with 400 not_utf8_editable.
        st_edit, _he, p_edit = self.json_request("GET", "/_tfb/api/text?path=/late_nul.txt&mode=edit")
        self.assertEqual(st_edit, 400)
        self.assertEqual(p_edit.get("code"), "not_utf8_editable")

        # Late high-control-byte payload (>2% control bytes past initial 8 KiB sample).
        late_ctrl = self.root / "late_ctrl.txt"
        late_ctrl.write_bytes((b"A" * 8200) + (b"\x01" * 500))
        st_ctrl, _hc, p_ctrl = self.json_request("GET", "/_tfb/api/text?path=/late_ctrl.txt")
        self.assertEqual(st_ctrl, 200)
        self.assertTrue(p_ctrl["binary"])
        self.assertEqual(p_ctrl["content"], "")
        self.assertFalse(p_ctrl["editable"])
        self.assertEqual(p_ctrl["edit_blocked_reason"], "binary")

        # Leaf symlink pointing to late_nul.txt must also return consistent binary metadata.
        late_sym = self.root / "late_nul_link.txt"
        late_sym.symlink_to(late_nul)
        st_sym, _hsy, p_sym = self.json_request("GET", "/_tfb/api/text?path=/late_nul_link.txt")
        self.assertEqual(st_sym, 200)
        self.assertTrue(p_sym["binary"])
        self.assertEqual(p_sym["content"], "")
        self.assertFalse(p_sym["editable"])
        self.assertEqual(p_sym["edit_blocked_reason"], "binary")

    def test_v224_wave1d_strict_428_missing_preconditions_all_six_routes(self) -> None:
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside_file = Path(outside_tmp).resolve() / "outside.txt"
            outside_file.write_text("keep-outside", encoding="utf-8")

            a = self.root / "a.txt"
            b = self.root / "b.txt"
            sub = self.root / "sub"
            sub.mkdir()
            nested = sub / "nested.txt"
            dest = self.root / "dest"
            dest.mkdir()
            a.write_text("alpha", encoding="utf-8")
            b.write_text("beta", encoding="utf-8")
            nested.write_text("nested-body", encoding="utf-8")
            sym = self.root / "sym.txt"
            sym.symlink_to(a)
            broken_sym = self.root / "broken_sym"
            broken_sym.symlink_to(self.root / "does_not_exist")
            esc_sym = self.root / "esc_sym"
            esc_sym.symlink_to(outside_file)

            a_ino = a.lstat().st_ino
            a_spec = self._entry_spec("/a.txt")
            sym_spec = self._entry_spec("/sym.txt")
            nested_spec = self._entry_spec("/sub/nested.txt")
            broken_spec = self._entry_spec("/broken_sym")
            esc_spec = self._entry_spec("/esc_sym")

            def _assert_428(label: str, method: str, url: str, body=None, hdrs=None) -> None:
                st, _h, d = self.json_request(method, url, body, hdrs)
                self.assertEqual(st, 428, f"{label} expected 428, got {st}: {d}")
                self.assertFalse(d.get("ok"))
                self.assertEqual(d.get("code"), "precondition_required", f"{label}: {d}")
                self.assertTrue(str(d.get("error", "")).strip(), f"{label}: empty error")

            # 1. POST /_tfb/api/save
            save_text = self.json_request("GET", "/_tfb/api/text?path=/a.txt&mode=edit")[2]
            for label, body, hdrs in (
                ("save omitted", {"path": "/a.txt", "content": "bad"}, {}),
                ("save empty str", {"path": "/a.txt", "content": "bad", "expected_rev": ""}, {}),
                ("save none", {"path": "/a.txt", "content": "bad", "expected_rev": None}, {}),
                ("save spaces", {"path": "/a.txt", "content": "bad", "expected_rev": "   "}, {}),
                ("save empty If-Match", {"path": "/a.txt", "content": "bad"}, {"If-Match": ""}),
            ):
                _assert_428(label, "POST", "/_tfb/api/save", body, hdrs)
            self.assertEqual(a.read_text(encoding="utf-8"), "alpha")
            self.assertEqual(a.lstat().st_ino, a_ino)
            st_sv, _hs, d_sv = self.json_request(
                "POST", "/_tfb/api/save", {"path": "/a.txt", "content": "alpha2"}, {"If-Match": str(save_text["rev"])}
            )
            self.assertEqual(st_sv, 200, d_sv)
            self.assertEqual(a.read_text(encoding="utf-8"), "alpha2")
            a_spec = self._entry_spec("/a.txt")

            # 2. POST /_tfb/api/rename
            for label, body in (
                ("rename omitted", {"path": "/a.txt", "new_name": "a2.txt"}),
                ("rename empty", {"path": "/a.txt", "new_name": "a2.txt", "expected_rev": ""}),
                ("rename spaces", {"path": "/a.txt", "new_name": "a2.txt", "expected_rev": "   "}),
                ("rename matching kind only", {"path": "/a.txt", "new_name": "a2.txt", "expected_kind": "file"}),
                ("rename symlink omitted", {"path": "/sym.txt", "new_name": "sym2.txt"}),
            ):
                _assert_428(label, "POST", "/_tfb/api/rename", body)
            st_rm, _hrm, d_rm = self.json_request(
                "POST", "/_tfb/api/rename", {"path": "/a.txt", "new_name": "a2.txt", "expected_kind": "dir"}
            )
            self.assertEqual(st_rm, 409)
            self.assertEqual(d_rm.get("code"), "conflict")
            self.assertEqual(d_rm.get("current_kind"), "file")
            self.assertTrue(d_rm.get("current_rev"))
            st_sr, _hsr, d_sr = self.json_request(
                "POST",
                "/_tfb/api/rename",
                {"path": "/sym.txt", "new_name": "sym2.txt", "expected_kind": sym_spec["kind"]},
                {"If-Match": sym_spec["rev"]},
            )
            self.assertEqual(st_sr, 200, d_sr)
            self.assertTrue((self.root / "sym2.txt").is_symlink())
            self.assertTrue(a.exists())
            sym_spec = self._entry_spec("/sym2.txt")

            # 3. Legacy POST /<path>?action=rename
            form_hdr = {"Content-Type": "application/x-www-form-urlencoded"}
            for label, url, body in (
                ("legacy rename omitted", "/a.txt?action=rename", "name=a2.txt"),
                ("legacy rename empty rev", "/a.txt?action=rename", "name=a2.txt&expected_rev="),
                ("legacy rename matching kind only", "/a.txt?action=rename", "name=a2.txt&expected_kind=file"),
            ):
                _assert_428(label, "POST", url, body, form_hdr)
            st_lrm, _hlrm, d_lrm = self.json_request("POST", "/a.txt?action=rename", "name=a2.txt&expected_kind=dir", form_hdr)
            self.assertEqual(st_lrm, 409)
            self.assertEqual(d_lrm.get("code"), "conflict")
            st_lro, _hlro, d_lro = self.json_request(
                "POST",
                "/sym2.txt?action=rename",
                f"name=sym.txt&expected_kind={sym_spec['kind']}",
                {**form_hdr, "If-Match": sym_spec["rev"]},
            )
            self.assertEqual(st_lro, 200, d_lro)
            self.assertTrue(sym.is_symlink())
            sym_spec = self._entry_spec("/sym.txt")

            # 4. POST /_tfb/api/move
            dest_id = self._dir_id("/dest")
            for label, body in (
                ("move omitted", {"sources": ["/a.txt"], "destination": "/dest"}),
                ("move none", {"sources": ["/a.txt"], "destination": "/dest", "expected": None}),
                ("move list", {"sources": ["/a.txt"], "destination": "/dest", "expected": []}),
                ("move str", {"sources": ["/a.txt"], "destination": "/dest", "expected": "bad"}),
                ("move empty dict", {"sources": ["/a.txt"], "destination": "/dest", "expected": {}}),
                ("move partial", {"sources": ["/a.txt", "/b.txt"], "destination": "/dest", "expected": {"/a.txt": a_spec}}),
                ("move matching kind only", {"sources": ["/a.txt"], "destination": "/dest", "expected": {"/a.txt": {"kind": "file", "rev": ""}}}),
            ):
                _assert_428(label, "POST", "/_tfb/api/move", body)
            self.assertTrue(a.exists())
            self.assertTrue(b.exists())
            self.assertEqual(list(dest.iterdir()), [])
            st_mm, _hmm, d_mm = self.json_request(
                "POST", "/_tfb/api/move", {"sources": ["/a.txt"], "destination": "/dest", "expected": {"/a.txt": {"kind": "dir", "rev": ""}}}
            )
            self.assertEqual(st_mm, 409)
            self.assertEqual(d_mm.get("code"), "conflict")
            st_ms, _hms, d_ms = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/sub/nested.txt"],
                    "destination": "/dest",
                    "expected": {"sub/nested.txt": nested_spec},
                    "expected_dest_id": dest_id,
                },
            )
            self.assertEqual(st_ms, 200, d_ms)
            self.assertTrue((dest / "nested.txt").exists())

            # 5. POST /_tfb/api/delete
            for label, body in (
                ("delete omitted", {"paths": ["/a.txt"]}),
                ("delete none", {"paths": ["/a.txt"], "expected": None}),
                ("delete list", {"paths": ["/a.txt"], "expected": []}),
                ("delete empty dict", {"paths": ["/a.txt"], "expected": {}}),
                ("delete partial", {"paths": ["/a.txt", "/b.txt"], "expected": {"/a.txt": a_spec}}),
                ("delete matching kind only", {"paths": ["/a.txt"], "expected": {"/a.txt": {"kind": "file", "rev": ""}}}),
                ("delete broken sym omitted", {"paths": ["/broken_sym"]}),
                ("delete escaped sym omitted", {"paths": ["/esc_sym"]}),
            ):
                _assert_428(label, "POST", "/_tfb/api/delete", body)
            self.assertTrue(a.exists())
            self.assertTrue(b.exists())
            self.assertTrue(broken_sym.is_symlink())
            self.assertTrue(esc_sym.is_symlink())
            st_dm, _hdm, d_dm = self.json_request(
                "POST", "/_tfb/api/delete", {"paths": ["/a.txt"], "expected": {"/a.txt": {"kind": "dir", "rev": ""}}}
            )
            self.assertEqual(st_dm, 409)
            self.assertEqual(d_dm.get("code"), "conflict")
            st_ds, _hds, d_ds = self.json_request(
                "POST",
                "/_tfb/api/delete",
                {"paths": ["/broken_sym", "/esc_sym"], "expected": {"broken_sym": broken_spec, "esc_sym": esc_spec}},
            )
            self.assertEqual(st_ds, 200, d_ds)
            self.assertFalse(broken_sym.is_symlink())
            self.assertFalse(esc_sym.is_symlink())
            self.assertEqual(outside_file.read_text(encoding="utf-8"), "keep-outside")

            # 6. Legacy POST /<path>?action=delete
            for label, url in (
                ("legacy delete omitted", "/b.txt?action=delete"),
                ("legacy delete matching kind only", "/b.txt?action=delete&expected_kind=file"),
            ):
                _assert_428(label, "POST", url, b"")
            st_ldm, _hldm, d_ldm = self.json_request("POST", "/b.txt?action=delete&expected_kind=dir", b"")
            self.assertEqual(st_ldm, 409)
            self.assertEqual(d_ldm.get("code"), "conflict")
            st_ldo, _hldo, d_ldo = self.json_request(
                "POST", f"/sym.txt?action=delete&expected_kind={sym_spec['kind']}", b"", {"If-Match": sym_spec["rev"]}
            )
            self.assertEqual(st_ldo, 200, d_ldo)
            self.assertFalse(sym.is_symlink())
            self.assertTrue(a.exists())

    def test_v224_wave1d_witness38_delete_escalation_guards_and_pass2_race(self) -> None:
        # Case A: rev-only string spec (no kind) when file is replaced by directory
        victim_a = self.root / "victim_a"
        victim_a.write_text("file-a", encoding="utf-8")
        va_rev = self._entry_spec("/victim_a")["rev"]
        victim_a.unlink()
        victim_a.mkdir()
        (victim_a / "precious.txt").write_text("keep-a", encoding="utf-8")
        sa, _ha, da = self.json_request("POST", "/_tfb/api/delete", {"paths": ["/victim_a"], "expected": {"/victim_a": va_rev}})
        self.assertEqual(sa, 409)
        self.assertEqual(da.get("code"), "conflict")
        self.assertEqual(da.get("current_kind"), "dir")
        self.assertEqual((victim_a / "precious.txt").read_text(encoding="utf-8"), "keep-a")

        # Case B: legacy ?action=delete Witness 38 (query params and If-Match)
        victim_b = self.root / "victim_b"
        victim_b.write_text("file-b", encoding="utf-8")
        vb_spec = self._entry_spec("/victim_b")
        victim_b.unlink()
        victim_b.mkdir()
        (victim_b / "precious.txt").write_text("keep-b", encoding="utf-8")
        for url, hdrs in (
            (f"/victim_b?action=delete&expected_rev={quote(vb_spec['rev'], safe='')}&expected_kind=file", {}),
            ("/victim_b?action=delete", {"If-Match": vb_spec["rev"]}),
        ):
            sb, _hb, db = self.json_request("POST", url, b"", hdrs)
            self.assertEqual(sb, 409)
            self.assertEqual(db.get("code"), "conflict")
            self.assertEqual(db.get("current_kind"), "dir")
        self.assertEqual((victim_b / "precious.txt").read_text(encoding="utf-8"), "keep-b")

        # Case C: symlink replaced by directory before delete
        target = self.root / "target.txt"
        target.write_text("target", encoding="utf-8")
        sym_v = self.root / "sym_victim"
        sym_v.symlink_to(target)
        sv_spec = self._entry_spec("/sym_victim")
        sym_v.unlink()
        sym_v.mkdir()
        (sym_v / "precious.txt").write_text("keep-s", encoding="utf-8")
        sc, _hc, dc = self.json_request("POST", "/_tfb/api/delete", {"paths": ["/sym_victim"], "expected": {"/sym_victim": sv_spec}})
        self.assertEqual(sc, 409)
        self.assertEqual(dc.get("current_kind"), "dir")
        self.assertEqual((sym_v / "precious.txt").read_text(encoding="utf-8"), "keep-s")

        # Case D: deterministic Pass-1 -> Pass-2 race inside batch delete
        first = self.root / "first.txt"
        race_v = self.root / "race_victim"
        first.write_text("first", encoding="utf-8")
        race_v.write_text("file-before-race", encoding="utf-8")
        first_spec = self._entry_spec("/first.txt")
        race_spec = self._entry_spec("/race_victim")
        orig_unlink = Path.unlink
        swapped = {"done": False}

        def _racing_unlink(path_obj: Path, *args, **kwargs):
            res = orig_unlink(path_obj, *args, **kwargs)
            if path_obj == first and not swapped["done"]:
                swapped["done"] = True
                orig_unlink(race_v)
                race_v.mkdir()
                (race_v / "precious.txt").write_text("keep-race", encoding="utf-8")
            return res

        with mock.patch.object(Path, "unlink", _racing_unlink):
            sd, _hd, dd = self.json_request(
                "POST",
                "/_tfb/api/delete",
                {"paths": ["/first.txt", "/race_victim"], "expected": {"/first.txt": first_spec, "/race_victim": race_spec}},
            )
        self.assertEqual(sd, 409)
        self.assertEqual(dd.get("code"), "conflict")
        self.assertEqual(dd.get("deleted"), 1)
        self.assertEqual(dd.get("current_kind"), "dir")
        self.assertFalse(first.exists())
        self.assertEqual((race_v / "precious.txt").read_text(encoding="utf-8"), "keep-race")

        # Case E: Pass-2 micro-race guard using exp_rev prefix when exp_kind is empty
        micro_v = self.root / "micro_victim"
        micro_v.write_text("micro-file", encoding="utf-8")
        micro_lstat = micro_v.lstat()
        micro_rev = self._entry_spec("/micro_victim")["rev"]
        self.assertTrue(micro_rev.startswith("v1:file:"))
        micro_v.unlink()
        micro_v.mkdir()
        (micro_v / "precious.txt").write_text("keep-micro", encoding="utf-8")
        orig_lstat = Path.lstat

        def _stale_lstat(path_obj: Path, *args, **kwargs):
            if path_obj == micro_v:
                return micro_lstat
            return orig_lstat(path_obj, *args, **kwargs)

        with (
            mock.patch.object(Path, "lstat", _stale_lstat),
            mock.patch.object(BUNDLE.shutil, "rmtree", side_effect=AssertionError("rmtree must not be called for file rev")),
        ):
            se, _he, _de = self.json_request(
                "POST",
                "/_tfb/api/delete",
                {"paths": ["/micro_victim"], "expected": {"/micro_victim": micro_rev}},
            )
        self.assertEqual(se, 403)
        self.assertEqual((micro_v / "precious.txt").read_text(encoding="utf-8"), "keep-micro")

    def test_v224_defect_whitespace_precondition_must_return_428_uniformly(self) -> None:
        # DEF-v2.2.4-07: whitespace-only expected_rev must be stripped uniformly so missing/blank
        # preconditions return 428 precondition_required (and allow If-Match fallback on legacy routes).
        w = self.root / "w.txt"
        w.write_text("ws-test", encoding="utf-8")
        dst = self.root / "dst"
        dst.mkdir()
        spec = self._entry_spec("/w.txt")
        form_hdr = {"Content-Type": "application/x-www-form-urlencoded"}

        for label, url, body, hdrs in (
            ("move dict ws", "/_tfb/api/move", {"sources": ["/w.txt"], "destination": "/dst", "expected": {"/w.txt": {"kind": "file", "rev": "   "}}}, {}),
            ("move str ws", "/_tfb/api/move", {"sources": ["/w.txt"], "destination": "/dst", "expected": {"/w.txt": "   "}}, {}),
            ("delete dict ws", "/_tfb/api/delete", {"paths": ["/w.txt"], "expected": {"/w.txt": {"kind": "file", "rev": "   "}}}, {}),
            ("delete str ws", "/_tfb/api/delete", {"paths": ["/w.txt"], "expected": {"/w.txt": "   "}}, {}),
            ("legacy rename ws", "/w.txt?action=rename", "name=w2.txt&expected_rev=%20%20", form_hdr),
            ("legacy delete ws", "/w.txt?action=delete&expected_rev=%20%20", b"", {}),
        ):
            st, _h, d = self.json_request("POST", url, body, hdrs)
            self.assertEqual(st, 428, f"{label} expected 428, got {st}: {d}")
            self.assertEqual(d.get("code"), "precondition_required", f"{label}: {d}")

        # Padded mismatched expected_kind with whitespace rev must strip and return 409 conflict.
        for label, url, body, hdrs in (
            ("move padded kind", "/_tfb/api/move", {"sources": ["/w.txt"], "destination": "/dst", "expected": {"/w.txt": {"kind": "  dir  ", "rev": "   "}}}, {}),
            ("delete padded kind", "/_tfb/api/delete", {"paths": ["/w.txt"], "expected": {"/w.txt": {"kind": "  dir  ", "rev": "   "}}}, {}),
            ("legacy rename padded kind", "/w.txt?action=rename", "name=w2.txt&expected_rev=%20%20&expected_kind=%20dir%20", form_hdr),
            ("legacy delete padded kind", "/w.txt?action=delete&expected_rev=%20%20&expected_kind=%20dir%20", b"", {}),
            ("legacy rename form ws kind -> query kind", "/w.txt?action=rename&expected_kind=dir", "name=w2.txt&expected_kind=%20%20", form_hdr),
        ):
            st_k, _hk, d_k = self.json_request("POST", url, body, hdrs)
            self.assertEqual(st_k, 409, f"{label} expected 409, got {st_k}: {d_k}")
            self.assertEqual(d_k.get("code"), "conflict", f"{label}: {d_k}")

        # Legacy rename with whitespace form expected_rev must fall back to query expected_rev.
        st_q, _hq, d_q = self.json_request(
            "POST",
            f"/w.txt?action=rename&expected_rev={quote(spec['rev'], safe='')}&expected_kind={spec['kind']}",
            "name=w_q.txt&expected_rev=%20%20",
            form_hdr,
        )
        self.assertEqual(st_q, 200, f"legacy rename ws form should fall back to query expected_rev: {d_q}")
        spec_q = self._entry_spec("/w_q.txt")

        # Legacy rename/delete with whitespace expected_rev must fall back to valid If-Match.
        st_rn, _hrn, d_rn = self.json_request(
            "POST",
            "/w_q.txt?action=rename",
            f"name=w2.txt&expected_rev=%20%20&expected_kind={spec_q['kind']}",
            {**form_hdr, "If-Match": spec_q["rev"]},
        )
        self.assertEqual(st_rn, 200, f"legacy rename ws should fall back to If-Match: {d_rn}")
        spec2 = self._entry_spec("/w2.txt")
        st_dl, _hdl, d_dl = self.json_request(
            "POST",
            f"/w2.txt?action=delete&expected_rev=%20%20&expected_kind={spec2['kind']}",
            b"",
            {"If-Match": spec2["rev"]},
        )
        self.assertEqual(st_dl, 200, f"legacy delete ws should fall back to If-Match: {d_dl}")

    @staticmethod
    def _build_synthetic_tiff_exif(endian: str = "<") -> bytes:
        import struct

        # Build TIFF with IFD0 (Make, Model, Software, Orientation, ExifIFD, GPSIFD), ExifIFD, and GPSIFD.
        header = (b"II" if endian == "<" else b"MM") + struct.pack(f"{endian}HI", 42, 8)

        def make_entry(tag: int, typ: int, count: int, val_bytes: bytes) -> bytes:
            assert len(val_bytes) == 4
            return struct.pack(f"{endian}HHI", tag, typ, count) + val_bytes

        # Precompute placeholder sizes
        n_ifd0 = 6
        n_exif = 9
        n_gps = 6
        ifd0_size = 2 + n_ifd0 * 12 + 4
        exif_off = 8 + ifd0_size
        exif_size = 2 + n_exif * 12 + 4
        gps_off = exif_off + exif_size
        gps_size = 2 + n_gps * 12 + 4
        data_base = gps_off + gps_size

        data_blob = bytearray()

        def put(b: bytes) -> int:
            off = data_base + len(data_blob)
            data_blob.extend(b)
            return off

        make_b = b"TestCam\x00"
        model_b = b"TestCam X100\x00"
        sw_b = b"TFB Test\x00"
        lens_b = b"Test 35mm f/1.8\x00"
        dt_b = b"2026:12:25 19:30:00\x00"

        fnum_off = put(struct.pack(f"{endian}II", 18, 10))         # f/1.8
        shutter_off = put(struct.pack(f"{endian}II", 1, 250))      # 1/250 s
        focal_off = put(struct.pack(f"{endian}II", 350, 10))       # 35 mm
        ev_off = put(struct.pack(f"{endian}ii", 3, 10))            # +0.3 EV
        lat_off = put(struct.pack(f"{endian}IIIIII", 37, 1, 46, 1, 297, 10))
        lon_off = put(struct.pack(f"{endian}IIIIII", 122, 1, 25, 1, 99, 10))
        alt_off = put(struct.pack(f"{endian}II", 184, 10))

        ifd0_entries = [
            make_entry(0x010F, 2, len(make_b), struct.pack(f"{endian}I", put(make_b))),
            make_entry(0x0110, 2, len(model_b), struct.pack(f"{endian}I", put(model_b))),
            make_entry(0x0112, 3, 1, struct.pack(f"{endian}HH", 1, 0)),
            make_entry(0x0131, 2, len(sw_b), struct.pack(f"{endian}I", put(sw_b))),
            make_entry(0x8769, 4, 1, struct.pack(f"{endian}I", exif_off)),
            make_entry(0x8825, 4, 1, struct.pack(f"{endian}I", gps_off)),
        ]
        ifd0_buf = struct.pack(f"{endian}H", len(ifd0_entries)) + b"".join(ifd0_entries) + struct.pack(f"{endian}I", 0)

        exif_entries = [
            make_entry(0x829A, 5, 1, struct.pack(f"{endian}I", shutter_off)),
            make_entry(0x829D, 5, 1, struct.pack(f"{endian}I", fnum_off)),
            make_entry(0x8827, 3, 1, struct.pack(f"{endian}HH", 200, 0)),
            make_entry(0x9003, 2, len(dt_b), struct.pack(f"{endian}I", put(dt_b))),
            make_entry(0x9204, 10, 1, struct.pack(f"{endian}I", ev_off)),
            make_entry(0x9207, 3, 1, struct.pack(f"{endian}HH", 5, 0)),
            make_entry(0x9209, 3, 1, struct.pack(f"{endian}HH", 0, 0)),
            make_entry(0x920A, 5, 1, struct.pack(f"{endian}I", focal_off)),
            make_entry(0xA434, 2, len(lens_b), struct.pack(f"{endian}I", put(lens_b))),
        ]
        exif_buf = struct.pack(f"{endian}H", len(exif_entries)) + b"".join(exif_entries) + struct.pack(f"{endian}I", 0)

        gps_entries = [
            make_entry(0x0001, 2, 2, b"N\x00\x00\x00"),
            make_entry(0x0002, 5, 3, struct.pack(f"{endian}I", lat_off)),
            make_entry(0x0003, 2, 2, b"W\x00\x00\x00"),
            make_entry(0x0004, 5, 3, struct.pack(f"{endian}I", lon_off)),
            make_entry(0x0005, 1, 1, b"\x00\x00\x00\x00"),
            make_entry(0x0006, 5, 1, struct.pack(f"{endian}I", alt_off)),
        ]
        gps_buf = struct.pack(f"{endian}H", len(gps_entries)) + b"".join(gps_entries) + struct.pack(f"{endian}I", 0)

        return header + ifd0_buf + exif_buf + gps_buf + bytes(data_blob)

    def test_api_exif_formats_errors_and_guards(self) -> None:
        import struct
        import zlib

        tiff_le = self._build_synthetic_tiff_exif("<")
        tiff_be = self._build_synthetic_tiff_exif(">")

        # 1. Synthetic JPEG with APP1 EXIF + SOF0 (4000x3000)
        app1 = b"Exif\x00\x00" + tiff_le
        sof0 = b"\x08" + struct.pack(">HH", 3000, 4000) + b"\x03\x01\x11\x00\x02\x11\x00\x03\x11\x00"
        jpeg = (
            b"\xff\xd8"
            + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
            + b"\xff\xc0" + struct.pack(">H", len(sof0) + 2) + sof0
            + b"\xff\xda\x00\x02\xff\xd9"
        )
        (self.root / "photo.jpg").write_bytes(jpeg)
        sj, _hj, pj = self.json_request("GET", "/_tfb/api/exif?path=/photo.jpg")
        self.assertEqual(sj, 200)
        self.assertTrue(pj["has_exif"])
        self.assertEqual(pj["format"], "JPEG")
        self.assertEqual(pj["width"], 4000)
        self.assertEqual(pj["height"], 3000)
        self.assertIsNotNone(pj["gps"])
        self.assertAlmostEqual(pj["gps"]["lat"], 37.774917, places=4)
        self.assertAlmostEqual(pj["gps"]["lon"], -122.419417, places=4)
        self.assertAlmostEqual(pj["gps"]["alt_m"], 18.4, places=1)
        by_group = {g["title"]: dict(g["items"]) for g in pj["groups"]}
        self.assertEqual(by_group["Camera"]["Camera"], "TestCam X100")
        self.assertEqual(by_group["Exposure"]["Aperture"], "f/1.8")
        self.assertEqual(by_group["Exposure"]["Shutter"], "1/250 s")
        self.assertEqual(by_group["Exposure"]["ISO"], "200")
        self.assertEqual(by_group["Capture"]["Date taken"], "2026:12:25 19:30:00")

        # 2. Synthetic PNG with eXIf chunk + tEXt chunk
        def png_chunk(ctype: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

        ihdr = struct.pack(">IIBBBBB", 640, 480, 8, 2, 0, 0, 0)
        png_exif = (
            b"\x89PNG\r\n\x1a\n"
            + png_chunk(b"IHDR", ihdr)
            + png_chunk(b"eXIf", tiff_be)
            + png_chunk(b"tEXt", b"Author\x00Alice")
            + png_chunk(b"IEND", b"")
        )
        (self.root / "meta.png").write_bytes(png_exif)
        sp, _hp, pp = self.json_request("GET", "/_tfb/api/exif?path=/meta.png")
        self.assertEqual(sp, 200)
        self.assertTrue(pp["has_exif"])
        self.assertEqual((pp["format"], pp["width"], pp["height"]), ("PNG", 640, 480))

        # 3. Synthetic WebP with VP8X + EXIF chunk
        vp8x = b"\x00\x00\x00\x00" + (319).to_bytes(3, "little") + (239).to_bytes(3, "little")
        exif_chunk_data = b"Exif\x00\x00" + tiff_le
        webp_body = (
            b"WEBP"
            + b"VP8X" + struct.pack("<I", len(vp8x)) + vp8x
            + b"EXIF" + struct.pack("<I", len(exif_chunk_data)) + exif_chunk_data + (b"\x00" if len(exif_chunk_data) & 1 else b"")
        )
        (self.root / "pic.webp").write_bytes(b"RIFF" + struct.pack("<I", len(webp_body)) + webp_body)
        sw, _hw, pw = self.json_request("GET", "/_tfb/api/exif?path=/pic.webp")
        self.assertEqual(sw, 200)
        self.assertTrue(pw["has_exif"])
        self.assertEqual((pw["format"], pw["width"], pw["height"]), ("WebP", 320, 240))

        # 4. Native TIFF (big-endian)
        (self.root / "raw.tiff").write_bytes(tiff_be)
        st, _ht, pt = self.json_request("GET", "/_tfb/api/exif?path=/raw.tiff")
        self.assertEqual(st, 200)
        self.assertTrue(pt["has_exif"])
        self.assertEqual(pt["format"], "TIFF")

        # 5. Dimension-only PNG, GIF, BMP, SVG -> has_exif: False
        plain_png = b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 12, 8, 8, 2, 0, 0, 0)) + png_chunk(b"IEND", b"")
        (self.root / "plain.png").write_bytes(plain_png)
        (self.root / "anim.gif").write_bytes(b"GIF89a" + struct.pack("<HH", 32, 16) + b"\x00" * 10)
        (self.root / "img.bmp").write_bytes(b"BM" + b"\x00" * 16 + struct.pack("<ii", 64, -48) + b"\x00" * 10)
        (self.root / "vec.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 80"></svg>', encoding="utf-8")
        for fname, exp in (
            ("plain.png", ("PNG", 12, 8)),
            ("anim.gif", ("GIF", 32, 16)),
            ("img.bmp", ("BMP", 64, 48)),
            ("vec.svg", ("SVG", 120, 80)),
        ):
            s_d, _hd, p_d = self.json_request("GET", f"/_tfb/api/exif?path=/{fname}")
            self.assertEqual(s_d, 200)
            self.assertFalse(p_d["has_exif"], fname)
            self.assertEqual((p_d["format"], p_d["width"], p_d["height"]), exp)

        # 6. Malformed / truncated / cyclic IFD JPEG -> graceful 200 without crash or hang
        cyc_tiff = b"II" + struct.pack("<HI", 42, 8) + struct.pack("<HHHI", 1, 0x8769, 4, 1) + struct.pack("<I", 8) + struct.pack("<I", 0)
        cyc_app1 = b"Exif\x00\x00" + cyc_tiff
        cyc_jpeg = b"\xff\xd8\xff\xe1" + struct.pack(">H", len(cyc_app1) + 2) + cyc_app1 + b"\xff\xd9"
        (self.root / "cyclic.jpg").write_bytes(cyc_jpeg)
        (self.root / "trunc.jpg").write_bytes(b"\xff\xd8\xff\xe1\x00\x20Exif\x00\x00II")
        for bad in ("cyclic.jpg", "trunc.jpg"):
            s_b, _hb, p_b = self.json_request("GET", f"/_tfb/api/exif?path=/{bad}")
            self.assertEqual(s_b, 200)
            self.assertFalse(p_b["has_exif"])

        # 7. Missing file -> 404; escaped symlink -> 403
        s_404, _h404, _p404 = self.json_request("GET", "/_tfb/api/exif?path=/nope.jpg")
        self.assertEqual(s_404, 404)
        with tempfile.TemporaryDirectory() as out_tmp:
            ext_f = Path(out_tmp).resolve() / "secret.jpg"
            ext_f.write_bytes(jpeg)
            (self.root / "esc.jpg").symlink_to(ext_f)
            s_403, _h403, _p403 = self.json_request("GET", "/_tfb/api/exif?path=/esc.jpg")
            self.assertEqual(s_403, 403)

        # 8. WebP VP8L (lossless) and VP8 (lossy) dimension parsing + long shutter / 0 EV helpers
        vp8l_bits = ((199) << 14) | 299  # 300x200
        vp8l = b"\x2f" + struct.pack("<I", vp8l_bits) + b"\x00"
        vp8l_body = b"WEBP" + b"VP8L" + struct.pack("<I", len(vp8l)) + vp8l
        (self.root / "lossless.webp").write_bytes(b"RIFF" + struct.pack("<I", len(vp8l_body)) + vp8l_body)
        sl, _hl, pl = self.json_request("GET", "/_tfb/api/exif?path=/lossless.webp")
        self.assertEqual(sl, 200)
        self.assertEqual((pl["format"], pl["width"], pl["height"], pl["has_exif"]), ("WebP", 300, 200, False))

        vp8 = b"\x00\x00\x00\x9d\x01\x2a" + struct.pack("<HH", 160, 120) + b"\x00\x00"
        vp8_body = b"WEBP" + b"VP8 " + struct.pack("<I", len(vp8)) + vp8
        (self.root / "lossy.webp").write_bytes(b"RIFF" + struct.pack("<I", len(vp8_body)) + vp8_body)
        sv, _hv, pv = self.json_request("GET", "/_tfb/api/exif?path=/lossy.webp")
        self.assertEqual(sv, 200)
        self.assertEqual((pv["format"], pv["width"], pv["height"], pv["has_exif"]), ("WebP", 160, 120, False))

        self.assertEqual(BUNDLE._exif_format_shutter(2.0), "2 s")
        self.assertEqual(BUNDLE._exif_format_shutter(2.5), "2.5 s")
        self.assertEqual(BUNDLE._exif_format_shutter(0.0), "")
        self.assertEqual(BUNDLE._exif_format_ev(0.0), "0 EV")

    def test_v224_wave2_batch_preflight_results_partial_failure_and_finally_ws(self) -> None:
        import json

        def _recv_changed(sock, buf, want_action: str, want_path: str | None = None) -> dict[str, object]:
            sock.settimeout(3.0)
            while True:
                op, payload = self.recv_ws_frame(sock, buf)
                if op != 1:
                    continue
                msg = json.loads(payload.decode("utf-8"))
                if msg.get("type") == "changed" and msg.get("action") == want_action:
                    if want_path is None or msg.get("path") == want_path:
                        return msg

        dir_a = self.root / "ov_a"
        sub_a = dir_a / "sub"
        sub_a.mkdir(parents=True)
        child_a = sub_a / "child.txt"
        child_a.write_text("child", encoding="utf-8")
        sibling = self.root / "sibling.txt"
        sibling.write_text("untouched", encoding="utf-8")
        fifo_path = self.root / "fifo_node"
        os.mkfifo(fifo_path)
        dest = self.root / "dest"
        dest.mkdir()

        # 1. Pass-1 rejections: delete
        del_cases = (
            (["/sibling.txt", "/sibling.txt"], "duplicate"),
            (["/sibling.txt", "/fifo_node"], "fifo"),
            (["/sibling.txt", "/"], "root"),
            (["/ov_a", "/ov_a/sub/child.txt", "/sibling.txt"], "overlap-fwd"),
            (["/ov_a/sub/child.txt", "/ov_a", "/sibling.txt"], "overlap-rev"),
        )
        for paths, label in del_cases:
            st, _h, body = self.json_request("POST", "/_tfb/api/delete", {"paths": paths})
            self.assertEqual(st, 400, f"delete {label}: {body}")
            self.assertTrue(sibling.exists(), f"delete {label} mutated sibling")
            self.assertTrue(child_a.exists(), f"delete {label} mutated child")

        # 2. Pass-1 rejections: copy + happy-path results with auto-rename
        dest_id = self._dir_id("/dest")
        sib_spec = self._entry_spec("/sibling.txt")
        copy_cases = (
            (["/sibling.txt", "/sibling.txt"], "/dest", "duplicate"),
            (["/sibling.txt", "/fifo_node"], "/dest", "fifo"),
            (["/"], "/dest", "root"),
            (["/ov_a"], "/ov_a/sub", "self-nest"),
            (["/ov_a", "/ov_a/sub/child.txt"], "/dest", "overlap-fwd"),
            (["/ov_a/sub/child.txt", "/ov_a"], "/dest", "overlap-rev"),
        )
        for sources, dst, label in copy_cases:
            st, _h, body = self.json_request("POST", "/_tfb/api/copy", {"sources": sources, "destination": dst})
            self.assertEqual(st, 400, f"copy {label}: {body}")
            self.assertEqual(list(dest.iterdir()), [], f"copy {label} mutated dest")

        st_cp1, _h, b_cp1 = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {
                "sources": ["/sibling.txt"],
                "destination": "/dest",
                "expected": {"/sibling.txt": sib_spec},
                "expected_dest_id": dest_id,
            },
        )
        self.assertEqual(st_cp1, 200)
        self.assertEqual(
            b_cp1.get("results"),
            [{"source": "/sibling.txt", "destination": "/dest/sibling.txt", "status": "completed"}],
        )
        st_cp2, _h, b_cp2 = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {
                "sources": ["/sibling.txt"],
                "destination": "/dest",
                "expected": {"/sibling.txt": sib_spec},
                "expected_dest_id": dest_id,
            },
        )
        self.assertEqual(st_cp2, 200)
        self.assertEqual(
            b_cp2.get("results"),
            [{"source": "/sibling.txt", "destination": "/dest/sibling (1).txt", "status": "completed"}],
        )

        # 3. Pass-1 rejections: move (to separate dest) + happy-path results
        move_cases = (
            (["/ov_a", "/ov_a/sub/child.txt"], "/dest", "overlap-fwd"),
            (["/ov_a/sub/child.txt", "/ov_a"], "/dest", "overlap-rev"),
            (["/fifo_node"], "/dest", "fifo"),
        )
        for sources, dst, label in move_cases:
            st, _h, body = self.json_request("POST", "/_tfb/api/move", {"sources": sources, "destination": dst})
            self.assertEqual(st, 400, f"move {label}: {body}")
            self.assertTrue(child_a.exists(), f"move {label} mutated child")

        mv_ok = self.root / "mv_ok.txt"
        mv_ok.write_text("move-me", encoding="utf-8")
        st_mv, _h, b_mv = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/mv_ok.txt"],
                "destination": "/dest",
                "expected": {"/mv_ok.txt": self._entry_spec("/mv_ok.txt")},
                "expected_dest_id": dest_id,
            },
        )
        self.assertEqual(st_mv, 200)
        self.assertEqual(
            b_mv.get("results"),
            [{"source": "/mv_ok.txt", "destination": "/dest/mv_ok.txt", "status": "completed"}],
        )

        # 4. Mid-batch partial failures + finally: WS broadcasts
        sock, buf = self.connect_websocket("/_tfb/ws")
        self.addCleanup(sock.close)
        self.recv_ws_frame(sock, buf)  # hello

        # 4a. Delete 3 items: item 2 mutates during item 1 unlink -> 409, [completed, failed, unattempted]
        d1, d2, d3 = self.root / "d1.txt", self.root / "d2.txt", self.root / "d3.txt"
        d1.write_text("1", encoding="utf-8")
        d2.write_text("2", encoding="utf-8")
        d3.write_text("3", encoding="utf-8")
        del_exp = {f"/{p.name}": self._entry_spec(f"/{p.name}") for p in (d1, d2, d3)}
        real_unlink = Path.unlink

        def _mutate_d2_after_d1(self_path: Path, missing_ok: bool = False):
            res = real_unlink(self_path, missing_ok=missing_ok)
            if self_path == d1:
                d2.write_text("2-changed-mid-batch", encoding="utf-8")
            return res

        with mock.patch.object(Path, "unlink", _mutate_d2_after_d1):
            st_del, _h, b_del = self.json_request(
                "POST",
                "/_tfb/api/delete",
                {"paths": ["/d1.txt", "/d2.txt", "/d3.txt"], "expected": del_exp},
            )
        self.assertEqual(st_del, 409, b_del)
        self.assertEqual(b_del.get("deleted"), 1)
        self.assertEqual([r["status"] for r in b_del["results"]], ["completed", "failed", "unattempted"])
        self.assertFalse(d1.exists())
        self.assertTrue(d2.exists())
        self.assertTrue(d3.exists())
        _recv_changed(sock, buf, "delete", "/")

        # 4b. Move 3 items: item 2 destination created during item 1 move -> 409, [completed, failed, unattempted]
        m1, m2, m3 = self.root / "pm1.txt", self.root / "pm2.txt", self.root / "pm3.txt"
        for p in (m1, m2, m3):
            p.write_text(p.name, encoding="utf-8")
        mv_exp = {f"/{p.name}": self._entry_spec(f"/{p.name}") for p in (m1, m2, m3)}
        real_move = BUNDLE.move_entry_no_clobber

        def _collide_m2_after_m1(src_p: Path, dst_p: Path):
            real_move(src_p, dst_p)
            if src_p == m1:
                (dest / "pm2.txt").write_text("raced-in", encoding="utf-8")

        with mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=_collide_m2_after_m1):
            st_pm, _h, b_pm = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/pm1.txt", "/pm2.txt", "/pm3.txt"],
                    "destination": "/dest",
                    "expected": mv_exp,
                    "expected_dest_id": dest_id,
                },
            )
        self.assertEqual(st_pm, 409, b_pm)
        self.assertEqual(b_pm.get("count"), 1)
        self.assertEqual([r["status"] for r in b_pm["results"]], ["completed", "failed", "unattempted"])
        self.assertFalse(m1.exists())
        self.assertTrue((dest / "pm1.txt").exists())
        self.assertTrue(m2.exists())
        self.assertEqual((dest / "pm2.txt").read_text(encoding="utf-8"), "raced-in")
        self.assertTrue(m3.exists())
        _recv_changed(sock, buf, "move")

        # 4c. Copy 3 items: item 2 raises PermissionError -> 403, [completed, failed, unattempted]
        c1, c2, c3 = self.root / "pc1.txt", self.root / "pc2.txt", self.root / "pc3.txt"
        for p in (c1, c2, c3):
            p.write_text(p.name, encoding="utf-8")
        cp_exp = {f"/{p.name}": self._entry_spec(f"/{p.name}") for p in (c1, c2, c3)}
        real_pub = BUNDLE.publish_file_no_clobber

        def _deny_c2(tmp_p: Path, dst_p: Path, conflict: str = "rename"):
            if dst_p.name == "pc2.txt":
                tmp_p.unlink(missing_ok=True)
                BUNDLE.unregister_staging_path(tmp_p)
                raise PermissionError("simulated copy deny")
            return real_pub(tmp_p, dst_p, conflict=conflict)

        with mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=_deny_c2):
            st_pc, _h, b_pc = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {
                    "sources": ["/pc1.txt", "/pc2.txt", "/pc3.txt"],
                    "destination": "/dest",
                    "expected": cp_exp,
                    "expected_dest_id": dest_id,
                },
            )
        self.assertEqual(st_pc, 403, b_pc)
        self.assertEqual(b_pc.get("count"), 1)
        self.assertEqual([r["status"] for r in b_pc["results"]], ["completed", "failed", "unattempted"])
        self.assertTrue((dest / "pc1.txt").exists())
        self.assertFalse((dest / "pc2.txt").exists())
        self.assertFalse((dest / "pc3.txt").exists())
        _recv_changed(sock, buf, "copy", "/dest")

    def test_v224_wave2_exdev_move_partial_source_retained_and_active_staging_copy(self) -> None:
        import errno
        import json
        import shutil

        dest = self.root / "exdev_dest"
        dest.mkdir()
        exdev_dest_id = self._dir_id("/exdev_dest")
        real_link = os.link
        real_unlink = Path.unlink
        real_rmtree = shutil.rmtree
        real_try_rn = BUNDLE._fs_try_rename_noreplace

        def _exdev_for(targets: set[str], orig_fn):
            def _wrapper(s, d):
                if os.path.abspath(str(s)) in targets:
                    raise OSError(errno.EXDEV, "cross-device link")
                return orig_fn(s, d)

            return _wrapper

        def _no_rn_for(targets: set[str]):
            def _wrapper(s: Path, d: Path) -> bool:
                if os.path.abspath(str(s)) in targets:
                    return False
                return real_try_rn(s, d)

            return _wrapper

        sock, buf = self.connect_websocket("/_tfb/ws")
        self.addCleanup(sock.close)
        self.recv_ws_frame(sock, buf)  # hello

        # 1. File, dir, symlink happy-path EXDEV moves
        f_ok = self.root / "ex_f.txt"
        f_ok.write_text("ex-file", encoding="utf-8")
        d_ok = self.root / "ex_d"
        d_ok.mkdir()
        (d_ok / "inside.txt").write_text("ex-dir", encoding="utf-8")
        s_ok = self.root / "ex_s"
        s_ok.symlink_to("ex_f.txt")
        ex_targets = {str(p) for p in (f_ok, d_ok, s_ok)}
        exp_ok = {f"/{p.name}": self._entry_spec(f"/{p.name}") for p in (f_ok, d_ok, s_ok)}

        with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_for(ex_targets, real_try_rn)):
            st, _h, body = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/ex_f.txt", "/ex_d", "/ex_s"],
                    "destination": "/exdev_dest",
                    "expected": exp_ok,
                    "expected_dest_id": exdev_dest_id,
                },
            )
        self.assertEqual(st, 200, body)
        self.assertEqual([r["status"] for r in body["results"]], ["completed", "completed", "completed"])
        self.assertFalse(f_ok.exists())
        self.assertFalse(d_ok.exists())
        self.assertFalse(s_ok.is_symlink())
        self.assertEqual((dest / "ex_f.txt").read_text(encoding="utf-8"), "ex-file")
        self.assertEqual((dest / "ex_d" / "inside.txt").read_text(encoding="utf-8"), "ex-dir")
        self.assertEqual(os.readlink(dest / "ex_s"), "ex_f.txt")

        # 2. Write failure rollback -> 403, source intact, no temp residue
        f_fail = self.root / "ex_fail.txt"
        f_fail.write_text("keep-src", encoding="utf-8")
        with (
            mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_no_rn_for({str(f_fail)})),
            mock.patch.object(os, "link", side_effect=_exdev_for({str(f_fail)}, real_link)),
            mock.patch.object(shutil, "copyfileobj", side_effect=OSError(errno.ENOSPC, "no space")),
        ):
            st_f, _h, b_f = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/ex_fail.txt"],
                    "destination": "/exdev_dest",
                    "expected": {"/ex_fail.txt": self._entry_spec("/ex_fail.txt")},
                    "expected_dest_id": exdev_dest_id,
                },
            )
        self.assertEqual(st_f, 403, b_f)
        self.assertEqual(f_fail.read_text(encoding="utf-8"), "keep-src")
        self.assertFalse((dest / "ex_fail.txt").exists())
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in dest.iterdir()))

        # 3. Source unlink failure after publish -> 409 partial_source_retained + unattempted + WS dest broadcast
        f_part = self.root / "ex_part.txt"
        f_part.write_text("partial-bytes", encoding="utf-8")
        f_next = self.root / "ex_next.txt"
        f_next.write_text("next-bytes", encoding="utf-8")

        def _deny_part_unlink(self_path: Path, missing_ok: bool = False):
            if self_path == f_part:
                raise PermissionError("source unlink blocked")
            return real_unlink(self_path, missing_ok=missing_ok)

        with (
            mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_no_rn_for({str(f_part), str(f_next)})),
            mock.patch.object(os, "link", side_effect=_exdev_for({str(f_part), str(f_next)}, real_link)),
            mock.patch.object(Path, "unlink", _deny_part_unlink),
        ):
            st_p, _h, b_p = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/ex_part.txt", "/ex_next.txt"],
                    "destination": "/exdev_dest",
                    "expected": {
                        "/ex_part.txt": self._entry_spec("/ex_part.txt"),
                        "/ex_next.txt": self._entry_spec("/ex_next.txt"),
                    },
                    "expected_dest_id": exdev_dest_id,
                },
            )
        self.assertEqual(st_p, 409, b_p)
        self.assertEqual(b_p.get("code"), "partial_source_retained")
        self.assertEqual(b_p.get("count"), 0)
        self.assertEqual([r["status"] for r in b_p["results"]], ["partial_source_retained", "unattempted"])
        self.assertEqual(f_part.read_text(encoding="utf-8"), "partial-bytes")
        self.assertEqual((dest / "ex_part.txt").read_text(encoding="utf-8"), "partial-bytes")
        self.assertTrue(f_next.exists())
        self.assertFalse((dest / "ex_next.txt").exists())

        saw_dest_ws = False
        sock.settimeout(3.0)
        for _ in range(10):
            op, payload = self.recv_ws_frame(sock, buf)
            if op == 1:
                msg = json.loads(payload.decode("utf-8"))
                if msg.get("type") == "changed" and msg.get("action") == "move" and msg.get("path") == "/exdev_dest":
                    saw_dest_ws = True
                    break
        self.assertTrue(saw_dest_ws, "expected WS changed event for /exdev_dest on partial_source_retained")

        # 4. Directory EXDEV source removal failure -> 409 partial_source_retained (rmdir-only, zero shutil.rmtree)
        d_part = self.root / "ex_dpart"
        d_part.mkdir()
        (d_part / "keep.txt").write_text("dir-keep", encoding="utf-8")
        d_part_abs = os.path.abspath(str(d_part))

        def _forbid_dpart_rmtree(path_obj, *args, **kwargs):
            p_abs = os.path.abspath(str(path_obj))
            if p_abs == d_part_abs or p_abs.startswith(d_part_abs + os.sep):
                raise AssertionError(f"shutil.rmtree must not be called on src: {path_obj}")
            return real_rmtree(path_obj, *args, **kwargs)

        def _deny_dpart_unlink(self_path: Path, missing_ok: bool = False):
            if self_path == d_part / "keep.txt":
                raise PermissionError("child unlink blocked")
            return real_unlink(self_path, missing_ok=missing_ok)

        with (
            mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_for({str(d_part)}, real_try_rn)),
            mock.patch.object(shutil, "rmtree", side_effect=_forbid_dpart_rmtree),
            mock.patch.object(Path, "unlink", _deny_dpart_unlink),
        ):
            st_dp, _h, b_dp = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/ex_dpart"],
                    "destination": "/exdev_dest",
                    "expected": {"/ex_dpart": self._entry_spec("/ex_dpart")},
                    "expected_dest_id": exdev_dest_id,
                },
            )
        self.assertEqual(st_dp, 409, b_dp)
        self.assertEqual(b_dp.get("code"), "partial_source_retained")
        self.assertTrue(
            any("keep.txt" in p for p in b_dp.get("retained_sources", [])),
            f"expected keep.txt in retained_sources: {b_dp}",
        )
        self.assertEqual((d_part / "keep.txt").read_text(encoding="utf-8"), "dir-keep")
        self.assertEqual((dest / "ex_dpart" / "keep.txt").read_text(encoding="utf-8"), "dir-keep")

        # 5. Risk R3: copy tree during active upload excludes active staging only & cleans owned staging only
        src_tree = self.root / "r3_src"
        src_tree.mkdir()
        (src_tree / ".tfb-tmp-user-keep.txt").write_text("user-owned", encoding="utf-8")
        live_upload = src_tree / ".tfb-tmp-live-upload"
        live_upload.write_text("in-flight", encoding="utf-8")
        cp_dest = self.root / "r3_dest"
        cp_dest.mkdir()
        r3_dest_id = self._dir_id("/r3_dest")
        pre_dest_tmp = cp_dest / ".tfb-tmp-user-dir"
        pre_dest_tmp.mkdir()
        (pre_dest_tmp / "safe.txt").write_text("safe", encoding="utf-8")

        BUNDLE.register_staging_path(live_upload)
        try:
            st_r3, _h, b_r3 = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {
                    "sources": ["/r3_src"],
                    "destination": "/r3_dest",
                    "expected": {"/r3_src": self._entry_spec("/r3_src")},
                    "expected_dest_id": r3_dest_id,
                },
            )
            self.assertEqual(st_r3, 200, b_r3)
            self.assertTrue((cp_dest / "r3_src" / ".tfb-tmp-user-keep.txt").is_file())
            self.assertFalse((cp_dest / "r3_src" / ".tfb-tmp-live-upload").exists())
            self.assertEqual((pre_dest_tmp / "safe.txt").read_text(encoding="utf-8"), "safe")

            # Mid-copy error deletes ONLY owned staging dir
            src_tree2 = self.root / "r3_src2"
            src_tree2.mkdir()
            (src_tree2 / "payload.bin").write_bytes(b"abc")
            with mock.patch.object(shutil, "copyfileobj", side_effect=OSError(errno.ENOSPC, "full")):
                st_r3e, _h, _b_r3e = self.json_request(
                    "POST",
                    "/_tfb/api/copy",
                    {
                        "sources": ["/r3_src2"],
                        "destination": "/r3_dest",
                        "expected": {"/r3_src2": self._entry_spec("/r3_src2")},
                        "expected_dest_id": r3_dest_id,
                    },
                )
            self.assertEqual(st_r3e, 403)
            self.assertFalse((cp_dest / "r3_src2").exists())
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in cp_dest.iterdir()))
            self.assertTrue(live_upload.exists())
            self.assertEqual((pre_dest_tmp / "safe.txt").read_text(encoding="utf-8"), "safe")
        finally:
            BUNDLE.unregister_staging_path(live_upload)

    def test_v224_wave2_write_endpoints_watchdog_transfer_guards(self) -> None:
        import time

        observed: dict[str, list[int]] = {}
        srv = self.server

        def _rec(label: str) -> None:
            observed.setdefault(label, []).append(srv.active_transfers)

        def _wait_idle() -> None:
            deadline = time.monotonic() + 2.0
            while srv.active_transfers != 0 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(srv.active_transfers, 0)

        f_save = self.root / "wd_save.txt"
        f_save.write_text("init", encoding="utf-8")
        f_ren = self.root / "wd_ren.txt"
        f_ren.write_text("ren", encoding="utf-8")
        f_mv = self.root / "wd_mv.txt"
        f_mv.write_text("mv", encoding="utf-8")
        f_cp = self.root / "wd_cp.txt"
        f_cp.write_text("cp", encoding="utf-8")
        f_del = self.root / "wd_del.txt"
        f_del.write_text("del", encoding="utf-8")
        f_lren = self.root / "wd_lren.txt"
        f_lren.write_text("lren", encoding="utf-8")
        f_ldel = self.root / "wd_ldel.txt"
        f_ldel.write_text("ldel", encoding="utf-8")
        dst = self.root / "wd_dst"
        dst.mkdir()

        real_fsync = BUNDLE.fsync_file_and_parent
        real_mkdir = Path.mkdir
        real_move = BUNDLE.move_entry_no_clobber
        real_pub = BUNDLE.publish_file_no_clobber
        real_unlink = Path.unlink

        # save
        with mock.patch.object(BUNDLE, "fsync_file_and_parent", side_effect=lambda fd, p: (_rec("save"), real_fsync(fd, p))):
            st, _h, _b = self.json_request(
                "POST", "/_tfb/api/save", {"path": "/wd_save.txt", "content": "updated", "expected_rev": self._edit_rev("/wd_save.txt")}
            )
            self.assertEqual(st, 200)
        _wait_idle()

        # mkdir
        def _spy_mkdir(self_p: Path, *args, **kwargs):
            if self_p.name == "wd_new_dir":
                _rec("mkdir")
            return real_mkdir(self_p, *args, **kwargs)

        with mock.patch.object(Path, "mkdir", _spy_mkdir):
            self.assertEqual(self.json_request("POST", "/_tfb/api/mkdir", {"path": "/", "name": "wd_new_dir"})[0], 200)
        _wait_idle()

        # rename & legacy rename
        def _spy_move(label: str):
            def _fn(s: Path, d: Path):
                _rec(label)
                return real_move(s, d)

            return _fn

        with mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=_spy_move("rename")):
            wd_ren_spec = self._entry_spec("/wd_ren.txt")
            self.assertEqual(
                self.json_request(
                    "POST",
                    "/_tfb/api/rename",
                    {
                        "path": "/wd_ren.txt",
                        "new_name": "wd_ren2.txt",
                        "expected_rev": wd_ren_spec["rev"],
                        "expected_kind": wd_ren_spec["kind"],
                    },
                )[0],
                200,
            )
        _wait_idle()

        with mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=_spy_move("legacy_rename")):
            wd_lren_spec = self._entry_spec("/wd_lren.txt")
            self.assertEqual(
                self.json_request(
                    "POST",
                    "/wd_lren.txt?action=rename",
                    f"name=wd_lren2.txt&expected_rev={quote(wd_lren_spec['rev'], safe='')}&expected_kind={wd_lren_spec['kind']}",
                    {"Content-Type": "application/x-www-form-urlencoded"},
                )[0],
                200,
            )
        _wait_idle()

        # move
        wd_dst_id = self._dir_id("/wd_dst")
        with mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=_spy_move("move")):
            self.assertEqual(
                self.json_request(
                    "POST",
                    "/_tfb/api/move",
                    {
                        "sources": ["/wd_mv.txt"],
                        "destination": "/wd_dst",
                        "expected": {"/wd_mv.txt": self._entry_spec("/wd_mv.txt")},
                        "expected_dest_id": wd_dst_id,
                    },
                )[0],
                200,
            )
        _wait_idle()

        # copy
        with mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=lambda t, d, conflict="rename": (_rec("copy"), real_pub(t, d, conflict=conflict))[1]):
            self.assertEqual(
                self.json_request(
                    "POST",
                    "/_tfb/api/copy",
                    {
                        "sources": ["/wd_cp.txt"],
                        "destination": "/wd_dst",
                        "expected": {"/wd_cp.txt": self._entry_spec("/wd_cp.txt")},
                        "expected_dest_id": wd_dst_id,
                    },
                )[0],
                200,
            )
        _wait_idle()

        # delete & legacy delete
        def _spy_unlink(label: str, target_p: Path):
            def _fn(self_p: Path, missing_ok: bool = False):
                if self_p == target_p:
                    _rec(label)
                return real_unlink(self_p, missing_ok=missing_ok)

            return _fn

        with mock.patch.object(Path, "unlink", _spy_unlink("delete", f_del)):
            self.assertEqual(
                self.json_request(
                    "POST",
                    "/_tfb/api/delete",
                    {"paths": ["/wd_del.txt"], "expected": {"/wd_del.txt": self._entry_spec("/wd_del.txt")}},
                )[0],
                200,
            )
        _wait_idle()

        with mock.patch.object(Path, "unlink", _spy_unlink("legacy_delete", f_ldel)):
            wd_ldel_spec = self._entry_spec("/wd_ldel.txt")
            self.assertEqual(
                self.json_request(
                    "POST",
                    f"/wd_ldel.txt?action=delete&expected_rev={quote(wd_ldel_spec['rev'], safe='')}&expected_kind={wd_ldel_spec['kind']}",
                    b"",
                )[0],
                200,
            )
        _wait_idle()

        # Error paths also reset active_transfers to 0
        with mock.patch.object(Path, "mkdir", side_effect=PermissionError("no mkdir")):
            self.assertEqual(self.json_request("POST", "/_tfb/api/mkdir", {"path": "/", "name": "wd_err_dir"})[0], 403)
        _wait_idle()

        for label in ("save", "mkdir", "rename", "legacy_rename", "move", "copy", "delete", "legacy_delete"):
            self.assertTrue(observed.get(label), f"spy did not fire for {label}")
            self.assertTrue(all(v >= 1 for v in observed[label]), f"active_transfers not >= 1 during {label}: {observed[label]}")

    def test_v224_defect_api_copy_existing_folder_must_auto_rename(self) -> None:
        # DEF-v2.2.4-08: copying a folder onto a destination that already has that name must auto-rename to "name (1)".
        src = self.root / "myfolder"
        src.mkdir()
        (src / "a.txt").write_text("folder-body", encoding="utf-8")
        dest = self.root / "dest"
        (dest / "myfolder").mkdir(parents=True)
        mf_spec = self._entry_spec("/myfolder")

        for dst_url, expected_dst in (("/", "/myfolder (1)"), ("/dest", "/dest/myfolder (1)")):
            st, _h, body = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {
                    "sources": ["/myfolder"],
                    "destination": dst_url,
                    "expected": {"/myfolder": mf_spec},
                    "expected_dest_id": self._dir_id(dst_url),
                },
            )
            self.assertEqual(st, 200, f"copy into {dst_url} failed: {body}")
            self.assertEqual(body["results"][0]["status"], "completed")
            self.assertEqual(body["results"][0]["destination"], expected_dst)
            copied_dir = self.root / expected_dst.lstrip("/")
            self.assertEqual((copied_dir / "a.txt").read_text(encoding="utf-8"), "folder-body")
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in copied_dir.parent.iterdir()))

    def test_v224_defect_api_move_overlap_and_exact_duplicate_must_return_400(self) -> None:
        # DEF-v2.2.4-09: POST /_tfb/api/move must reject ancestor/descendant overlaps (even when parent is in dest)
        # and exact duplicates with 400 Bad Request order-independently before mutating disk.
        d = self.root / "dir"
        d.mkdir()
        (d / "child.txt").write_text("keep-inside-dir", encoding="utf-8")
        (self.root / "dup.txt").write_text("dup", encoding="utf-8")
        dest = self.root / "dest"
        dest.mkdir()
        root_id = self._dir_id("/")
        dest_id = self._dir_id("/dest")

        for sources in (["/dir", "/dir/child.txt"], ["/dir/child.txt", "/dir"]):
            exp = {p: self._entry_spec(p) for p in sources}
            st, _h, body = self.json_request(
                "POST",
                "/_tfb/api/move",
                {"sources": sources, "destination": "/", "expected": exp, "expected_dest_id": root_id},
            )
            self.assertEqual(st, 400, f"expected 400 for overlap {sources}, got {st}: {body}")
            self.assertTrue((d / "child.txt").exists(), f"overlap {sources} mutated disk")
            self.assertFalse((self.root / "child.txt").exists(), f"overlap {sources} moved child out")

        st_dup, _h, b_dup = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/dup.txt", "/dup.txt"],
                "destination": "/dest",
                "expected": {"/dup.txt": self._entry_spec("/dup.txt")},
                "expected_dest_id": dest_id,
            },
        )
        self.assertEqual(st_dup, 400, f"expected 400 for exact duplicate move, got {st_dup}: {b_dup}")
        self.assertFalse((dest / "dup.txt").exists())

    def test_v224_defect_api_copy_nested_fifo_must_reject_in_pass1_order_independently(self) -> None:
        # DEF-v2.2.4-13: nested FIFO inside a directory must be rejected before copying earlier items in the batch.
        (self.root / "good.txt").write_text("good-data", encoding="utf-8")
        bad_dir = self.root / "dir_with_fifo"
        bad_dir.mkdir()
        os.mkfifo(bad_dir / "pipe")
        dest = self.root / "dest"
        dest.mkdir()
        dest_id = self._dir_id("/dest")
        good_spec = self._entry_spec("/good.txt")
        fifo_dir_spec = self._entry_spec("/dir_with_fifo")

        st, _h, body = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {
                "sources": ["/good.txt", "/dir_with_fifo"],
                "destination": "/dest",
                "expected": {"/good.txt": good_spec, "/dir_with_fifo": fifo_dir_spec},
                "expected_dest_id": dest_id,
            },
        )
        self.assertEqual(st, 400, f"expected 400 for nested FIFO copy: {body}")
        self.assertFalse((dest / "good.txt").exists(), "good.txt was copied before nested FIFO was rejected")
        self.assertEqual(list(dest.iterdir()), [])

        locked_dir = self.root / "locked_sub_dir"
        locked_dir.mkdir()
        (locked_dir / "secret.txt").write_text("hidden", encoding="utf-8")
        os.chmod(locked_dir, 0o000)
        self.addCleanup(lambda: os.chmod(locked_dir, 0o755) if locked_dir.exists() else None)
        locked_spec = self._entry_spec("/locked_sub_dir")
        st_l, _hl, body_l = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {
                "sources": ["/good.txt", "/locked_sub_dir"],
                "destination": "/dest",
                "expected": {"/good.txt": good_spec, "/locked_sub_dir": locked_spec},
                "expected_dest_id": dest_id,
            },
        )
        self.assertEqual(st_l, 403, f"expected 403 for unreadable nested dir copy: {body_l}")
        self.assertFalse((dest / "good.txt").exists(), "good.txt was copied before unreadable dir was rejected")
        self.assertEqual(list(dest.iterdir()), [])

    def test_v224_defect_batch_write_disconnect_must_not_leak_active_transfers(self) -> None:
        # DEF-v2.2.4-11: BrokenPipeError raised from send_json() must not abort broadcast_change()
        # or leak active_transfers across save/mkdir/rename/copy/move/delete.
        import http.client
        import json
        import socket
        import time

        dest = self.root / "disc_dest"
        dest.mkdir()
        disc_dest_id = self._dir_id("/disc_dest")
        (self.root / "disc_save.txt").write_text("old-save", encoding="utf-8")
        (self.root / "disc_ren.txt").write_text("ren", encoding="utf-8")
        (self.root / "disc_cp.txt").write_text("copy", encoding="utf-8")
        (self.root / "disc_mv.txt").write_text("move", encoding="utf-8")
        (self.root / "disc_del.txt").write_text("del", encoding="utf-8")
        save_edit_rev = self._edit_rev("/disc_save.txt")
        ren_spec = self._entry_spec("/disc_ren.txt")
        cp_spec = self._entry_spec("/disc_cp.txt")
        mv_spec = self._entry_spec("/disc_mv.txt")
        del_spec = self._entry_spec("/disc_del.txt")

        sock, buf = self.connect_websocket("/_tfb/ws")
        self.addCleanup(sock.close)
        self.recv_ws_frame(sock, buf)  # hello
        orig_send_json = BUNDLE._HttpBaseMixin.send_json

        cases = (
            ("save", "/_tfb/api/save", {"path": "/disc_save.txt", "content": "new-save", "expected_rev": save_edit_rev}, "etag", [("save", "/")]),
            ("mkdir", "/_tfb/api/mkdir", {"path": "/", "name": "disc_dir"}, "href", [("mkdir", "/")]),
            ("rename", "/_tfb/api/rename", {"path": "/disc_ren.txt", "new_name": "disc_ren2.txt", "expected_rev": ren_spec["rev"], "expected_kind": ren_spec["kind"]}, "display_path", [("rename", "/")]),
            ("copy", "/_tfb/api/copy", {"sources": ["/disc_cp.txt"], "destination": "/disc_dest", "expected": {"/disc_cp.txt": cp_spec}, "expected_dest_id": disc_dest_id}, "copied", [("copy", "/disc_dest")]),
            ("move", "/_tfb/api/move", {"sources": ["/disc_mv.txt"], "destination": "/disc_dest", "expected": {"/disc_mv.txt": mv_spec}, "expected_dest_id": disc_dest_id}, "moved", [("move", "/"), ("move", "/disc_dest")]),
            ("delete", "/_tfb/api/delete", {"paths": ["/disc_del.txt"], "expected": {"/disc_del.txt": del_spec}}, "deleted", [("delete", "/")]),
        )
        for action, url, payload, key, expected_events in cases:
            fired = {"done": False}

            def _boom_once(handler_self, data, status=200, head_only=False, _key=key, _fired=fired):
                if not _fired["done"] and isinstance(data, dict) and _key in data:
                    _fired["done"] = True
                    raise BrokenPipeError("client disconnected")
                return orig_send_json(handler_self, data, status=status, head_only=head_only)

            with mock.patch.object(BUNDLE._HttpBaseMixin, "send_json", _boom_once):
                conn = http.client.HTTPConnection(self.host, self.port, timeout=3)
                try:
                    conn.request("POST", url, body=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
                    with self.assertRaises(OSError):
                        conn.getresponse()
                finally:
                    conn.close()

            self.assertTrue(fired["done"], f"spy did not fire for {action}")
            deadline = time.monotonic() + 1.0
            while self.server.active_transfers != 0 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(self.server.active_transfers, 0, f"{action} leaked active_transfers={self.server.active_transfers}")
            self.assertGreater(self.server.idle_seconds(), 0.0, f"{action} froze idle_seconds() at 0.0")

            received: list[tuple[str, str]] = []
            sock.settimeout(2.0)
            while len(received) < len(expected_events):
                op, frame = self.recv_ws_frame(sock, buf)
                if op == 1:
                    event = json.loads(frame.decode("utf-8"))
                    if event.get("type") == "changed":
                        received.append((str(event.get("action")), str(event.get("path"))))
            sock.settimeout(0.15)
            while True:
                try:
                    op, frame = self.recv_ws_frame(sock, buf)
                except socket.timeout:
                    break
                if op == 1:
                    event = json.loads(frame.decode("utf-8"))
                    if event.get("type") == "changed":
                        received.append((str(event.get("action")), str(event.get("path"))))
            self.assertEqual(sorted(received), sorted(expected_events), f"{action} WS events mismatch")

    def test_v224_wave3_list_watch_freshness_and_search_include_hidden_api(self) -> None:
        st_list, _h_list, list_payload = self.json_request("GET", "/_tfb/api/list?path=/")
        self.assertEqual(st_list, 200)
        self.assertIn(list_payload.get("watch_backend"), ("inotify", "polling", "none"))
        self.assertEqual(list_payload.get("watch_freshness"), "live")

        hidden_dir = self.root / ".hidden_dir"
        hidden_dir.mkdir()
        for idx in range(210):
            (hidden_dir / f"hit_{idx:03d}.txt").write_text("h", encoding="utf-8")
        (self.root / "hit_vis.txt").write_text("v", encoding="utf-8")

        # Default omitted include_hidden -> True
        st_def, _h_def, d_def = self.json_request("GET", "/_tfb/api/search?path=/&q=hit")
        self.assertEqual(st_def, 200)
        self.assertIs(d_def.get("include_hidden"), True)
        self.assertIs(d_def.get("truncated"), True)
        self.assertEqual(len(d_def["entries"]), 200)

        # Explicit include_hidden=1
        st_one, _h_one, d_one = self.json_request("GET", "/_tfb/api/search?path=/&q=hit&include_hidden=1")
        self.assertEqual(st_one, 200)
        self.assertIs(d_one.get("include_hidden"), True)
        self.assertIs(d_one.get("truncated"), True)
        self.assertTrue(any(".hidden_dir" in str(e["path"]) for e in d_one["entries"]))

        # Falsy values prune hidden subtrees before applying the 200-item cap
        for val in ("0", "false", "no"):
            st_off, _h_off, d_off = self.json_request(
                "GET",
                f"/_tfb/api/search?path=/&q=hit&include_hidden={val}",
            )
            self.assertEqual(st_off, 200, val)
            self.assertIs(d_off.get("include_hidden"), False, val)
            self.assertIs(d_off.get("truncated"), False, val)
            self.assertEqual([str(e["path"]) for e in d_off["entries"]], ["/hit_vis.txt"], val)

        # Confinement & error cases with include_hidden=0
        with tempfile.TemporaryDirectory() as out_tmp:
            out_dir = Path(out_tmp).resolve()
            (self.root / "esc_dir").symlink_to(out_dir)
            st_esc, _h_esc, _d_esc = self.json_request("GET", "/_tfb/api/search?path=/esc_dir&q=hit&include_hidden=0")
            self.assertEqual(st_esc, 403)
        st_miss, _h_miss, _d_miss = self.json_request("GET", "/_tfb/api/search?path=/does_not_exist&q=hit&include_hidden=0")
        self.assertEqual(st_miss, 400)

    def test_v225_wave3_move_entry_same_dev_no_clobber_unsupported_http_409(self) -> None:
        import errno

        src_dir = self.root / "mv_nc_dir"
        src_dir.mkdir()
        (src_dir / "item.txt").write_bytes(b"dir-payload")
        src_file = self.root / "mv_nc_file.txt"
        src_file.write_bytes(b"file-payload")
        dst_dir = self.root / "mv_nc_dst"
        dst_dir.mkdir()
        tgt_f = self.root / "mv_nc_target.txt"
        tgt_f.write_bytes(b"sym-target")
        sym_p = self.root / "mv_nc_sym"
        sym_p.symlink_to("mv_nc_target.txt")

        st_l, _h, d_l = self.json_request("GET", "/_tfb/api/list?path=/")
        self.assertEqual(st_l, 200)
        by_name = {e["name"]: e for e in d_l["entries"]}
        dst_id = self._dir_id("/mv_nc_dst")

        # Pre-create occupied destination folder to verify v2.3.2 fallback never clobbers existing entries
        taken_dst = self.root / "mv_nc_taken_dst"
        taken_dst.mkdir()
        (taken_dst / "mv_nc_dir").mkdir()
        (taken_dst / "mv_nc_dir" / "orig.txt").write_bytes(b"orig-dir")
        (taken_dst / "mv_nc_file.txt").write_bytes(b"orig-file")
        (taken_dst / "mv_nc_sym").write_bytes(b"orig-sym")
        taken_dst_id = self._dir_id("/mv_nc_taken_dst")

        no_link_err = getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)
        for name, kind in (("mv_nc_dir", "dir"), ("mv_nc_file.txt", "file")):
            ent = by_name[name]
            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "link", side_effect=OSError(no_link_err, "not supported")),
            ):
                # Existing target MUST still be rejected with 409 conflict
                st_c, _hc, d_c = self.json_request(
                    "POST",
                    "/_tfb/api/move",
                    {
                        "sources": [f"/{name}"],
                        "destination": "/mv_nc_taken_dst",
                        "expected": {f"/{name}": {"kind": kind, "rev": ent["rev"]}},
                        "expected_dest_id": taken_dst_id,
                    },
                )
                self.assertEqual(st_c, 409, (name, d_c))
                # Absent target succeeds via v2.3.2 dir-locked fallback
                st_m, _hm, d_m = self.json_request(
                    "POST",
                    "/_tfb/api/move",
                    {
                        "sources": [f"/{name}"],
                        "destination": "/mv_nc_dst",
                        "expected": {f"/{name}": {"kind": kind, "rev": ent["rev"]}},
                        "expected_dest_id": dst_id,
                    },
                )
            self.assertEqual(st_m, 200, (name, d_m))
            self.assertTrue((dst_dir / name).exists(), name)
            self.assertFalse((self.root / name).exists(), name)

        sym_ent = by_name["mv_nc_sym"]
        with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False):
            st_sc, _hsc, d_sc = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/mv_nc_sym"],
                    "destination": "/mv_nc_taken_dst",
                    "expected": {"/mv_nc_sym": {"kind": "symlink", "rev": sym_ent["rev"]}},
                    "expected_dest_id": taken_dst_id,
                },
            )
            self.assertEqual(st_sc, 409, d_sc)
            st_s, _hs, d_s = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/mv_nc_sym"],
                    "destination": "/mv_nc_dst",
                    "expected": {"/mv_nc_sym": {"kind": "symlink", "rev": sym_ent["rev"]}},
                    "expected_dest_id": dst_id,
                },
            )
        self.assertEqual(st_s, 200, d_s)
        self.assertTrue((dst_dir / "mv_nc_sym").is_symlink())
        self.assertEqual(os.readlink(dst_dir / "mv_nc_sym"), "mv_nc_target.txt")
        self.assertEqual((taken_dst / "mv_nc_dir" / "orig.txt").read_bytes(), b"orig-dir")
        self.assertEqual((taken_dst / "mv_nc_file.txt").read_bytes(), b"orig-file")
        self.assertEqual((taken_dst / "mv_nc_sym").read_bytes(), b"orig-sym")
        self.assertEqual((dst_dir / "mv_nc_dir" / "item.txt").read_bytes(), b"dir-payload")
        self.assertEqual((dst_dir / "mv_nc_file.txt").read_bytes(), b"file-payload")

    def test_v240_wave1_api_search_truncation_reason_and_result_limit(self) -> None:
        # Empty query and complete search
        (self.root / "solo_hit.txt").write_text("s", encoding="utf-8")
        st_e, _, d_e = self.json_request("GET", "/_tfb/api/search?path=/&q=")
        self.assertEqual(st_e, 200)
        self.assertEqual(d_e["entries"], [])
        self.assertIs(d_e["truncated"], False)
        self.assertIsNone(d_e["truncation_reason"])
        self.assertEqual(d_e["result_limit"], 200)

        st_c, _, d_c = self.json_request("GET", "/_tfb/api/search?path=/&q=solo_hit")
        self.assertEqual(st_c, 200)
        self.assertEqual(len(d_c["entries"]), 1)
        self.assertIs(d_c["truncated"], False)
        self.assertIsNone(d_c["truncation_reason"])
        self.assertEqual(d_c["result_limit"], 200)

        # Real 205-file limit truncation
        for idx in range(205):
            (self.root / f"tfbmatch-{idx + 1:03d}.txt").write_text("x", encoding="utf-8")
        st_lim, _, d_lim = self.json_request("GET", "/_tfb/api/search?path=/&q=tfbmatch")
        self.assertEqual(st_lim, 200)
        self.assertEqual(len(d_lim["entries"]), 200)
        self.assertIs(d_lim["truncated"], True)
        self.assertEqual(d_lim["truncation_reason"], "limit")
        self.assertEqual(d_lim["result_limit"], 200)

        # Hidden-subtree pruning flips truncation between False/None and True/"limit"
        hid_dir = self.root / ".hidden_api"
        hid_dir.mkdir()
        for idx in range(205):
            (hid_dir / f"hidq-{idx:03d}.txt").write_text("h", encoding="utf-8")
        (self.root / "hidq_vis_1.txt").write_text("v", encoding="utf-8")
        (self.root / "hidq_vis_2.txt").write_text("v", encoding="utf-8")

        st_h0, _, d_h0 = self.json_request("GET", "/_tfb/api/search?path=/&q=hidq&include_hidden=0")
        self.assertEqual(st_h0, 200)
        self.assertEqual(len(d_h0["entries"]), 2)
        self.assertIs(d_h0["truncated"], False)
        self.assertIsNone(d_h0["truncation_reason"])
        self.assertEqual(d_h0["result_limit"], 200)

        st_h1, _, d_h1 = self.json_request("GET", "/_tfb/api/search?path=/&q=hidq&include_hidden=1")
        self.assertEqual(st_h1, 200)
        self.assertEqual(len(d_h1["entries"]), 200)
        self.assertIs(d_h1["truncated"], True)
        self.assertEqual(d_h1["truncation_reason"], "limit")
        self.assertEqual(d_h1["result_limit"], 200)

        # Immediate 0-match timeout truncation
        import sys
        imm_calls = {"n": 0}
        real_monotonic = BUNDLE.time.monotonic

        def _called_by_search_entries() -> bool:
            frame = sys._getframe(1)
            while frame is not None:
                if frame.f_code.co_name == "search_entries":
                    return True
                frame = frame.f_back
            return False

        def _imm_timeout() -> float:
            if not _called_by_search_entries():
                return real_monotonic()
            imm_calls["n"] += 1
            return 10.0 if imm_calls["n"] == 1 else 999.0

        with mock.patch.object(BUNDLE.time, "monotonic", side_effect=_imm_timeout):
            st_t0, _, d_t0 = self.json_request("GET", "/_tfb/api/search?path=/&q=tfbmatch")
        self.assertEqual(st_t0, 200)
        self.assertEqual(d_t0["entries"], [])
        self.assertIs(d_t0["truncated"], True)
        self.assertEqual(d_t0["truncation_reason"], "timeout")
        self.assertEqual(d_t0["result_limit"], 200)

        # Partial-match mid-scan timeout truncation
        part_calls = {"n": 0}

        def _part_timeout() -> float:
            if not _called_by_search_entries():
                return real_monotonic()
            part_calls["n"] += 1
            return 10.0 if part_calls["n"] <= 6 else 999.0

        with mock.patch.object(BUNDLE.time, "monotonic", side_effect=_part_timeout):
            st_tp, _, d_tp = self.json_request("GET", "/_tfb/api/search?path=/&q=tfbmatch")
        self.assertEqual(st_tp, 200)
        self.assertGreater(len(d_tp["entries"]), 0)
        self.assertLess(len(d_tp["entries"]), 200)
        self.assertIs(d_tp["truncated"], True)
        self.assertEqual(d_tp["truncation_reason"], "timeout")
        self.assertEqual(d_tp["result_limit"], 200)

        # Path boundary errors remain enforced
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside = Path(outside_tmp).resolve()
            (outside / "secret.txt").write_text("s", encoding="utf-8")
            (self.root / "ext_escape").symlink_to(outside)
            self.assertEqual(self.request("GET", "/_tfb/api/search?path=/ext_escape&q=a")[0], 403)
        self.assertEqual(self.request("GET", "/_tfb/api/search?path=/%00&q=a")[0], 403)
        self.assertEqual(self.request("GET", "/_tfb/api/search?path=/../../etc&q=a")[0], 400)
        self.assertEqual(self.request("GET", "/_tfb/api/search?path=/no_such_dir&q=a")[0], 400)
        self.assertEqual(self.request("GET", "/_tfb/api/search?path=/solo_hit.txt&q=a")[0], 400)

    def test_v240_wave2_checksum_multi_algo_unit_http_continuity_and_race(self) -> None:
        import hashlib
        import os
        from urllib.parse import quote as _quote

        algos = ("md5", "sha1", "sha256", "sha384", "sha512", "blake2b", "blake2s")
        self.assertEqual(tuple(BUNDLE._INT_CHECKSUM_ALGORITHMS), algos)

        samples = {
            "empty.bin": b"",
            "small.txt": "héllo wörld\n".encode("utf-8"),
            "large.bin": (b"0123456789abcdef" * 38400),  # 600 KiB > 512 KiB chunk size
        }
        for name, data in samples.items():
            (self.root / name).write_bytes(data)

        # Unit & boundary: compute_open_file_digest & verify_open_file_digest
        for name, data in samples.items():
            p = self.root / name
            expected_sha256 = hashlib.sha256(data).hexdigest()
            with p.open("rb") as fh:
                for algo in algos:
                    expected = hashlib.new(algo, data).hexdigest()
                    for also_sha in (False, True):
                        d1, s1, st1, ok1 = BUNDLE.compute_open_file_digest(fh, algorithm=algo, also_sha256=also_sha)
                        self.assertTrue(ok1, (name, algo, also_sha))
                        self.assertEqual(d1, expected, (name, algo, also_sha))
                        self.assertEqual(st1.st_size, len(data))
                        if algo == "sha256" or also_sha:
                            self.assertEqual(s1, expected_sha256, (name, algo, also_sha))
                        else:
                            self.assertIsNone(s1)

                        d2, s2, st2, ok2 = BUNDLE.verify_open_file_digest(fh, algorithm=algo, also_sha256=also_sha)
                        self.assertTrue(ok2, (name, algo, also_sha))
                        self.assertEqual(d2, expected, (name, algo, also_sha))
                        self.assertEqual(st2.st_size, len(data))
                        if algo == "sha256" or also_sha:
                            self.assertEqual(s2, expected_sha256, (name, algo, also_sha))
                        else:
                            self.assertIsNone(s2)

        # HTTP GET & HEAD happy paths (default sha256 + case-insensitive allowlist)
        small_bytes = samples["small.txt"]
        small_sha256 = hashlib.sha256(small_bytes).hexdigest()
        st_def, _h, d_def = self.json_request("GET", "/_tfb/api/checksum?path=/small.txt")
        self.assertEqual(st_def, 200)
        self.assertEqual(d_def["algorithm"], "sha256")
        self.assertEqual(d_def["digest"], small_sha256)
        self.assertEqual(d_def["size"], len(small_bytes))
        self.assertEqual(str(d_def["rev"]).count(":"), 7)

        for raw_algo in ("MD5", "SHA1", "SHA256", "SHA384", "SHA512", "Blake2b", "Blake2s"):
            low = raw_algo.lower()
            st_g, _hg, d_g = self.json_request("GET", f"/_tfb/api/checksum?path=/small.txt&algo={raw_algo}")
            self.assertEqual(st_g, 200, raw_algo)
            self.assertEqual(d_g["algorithm"], low)
            self.assertEqual(d_g["digest"], hashlib.new(low, small_bytes).hexdigest())
            self.assertEqual(d_g["size"], len(small_bytes))
            self.assertEqual(d_g["path"], "/small.txt")
            expected_colons = 7 if low == "sha256" else 6
            self.assertEqual(str(d_g["rev"]).count(":"), expected_colons, (raw_algo, d_g["rev"]))

            st_hd, h_hd, b_hd = self.request("HEAD", f"/_tfb/api/checksum?path=/small.txt&algo={raw_algo}")
            self.assertEqual(st_hd, 200, raw_algo)
            self.assertEqual(b_hd, b"")
            self.assertGreater(int(h_hd["content-length"]), 0)

        # Disallowed algo values -> 400 unsupported_algorithm
        for bad_algo in ("sha3_256", "crc32", "../bad", "%20%20"):
            st_bad, _hb, d_bad = self.json_request("GET", f"/_tfb/api/checksum?path=/small.txt&algo={bad_algo}")
            self.assertEqual(st_bad, 400, (bad_algo, d_bad))
            self.assertFalse(d_bad["ok"])
            self.assertEqual(d_bad["code"], "unsupported_algorithm")
            self.assertEqual(d_bad["supported"], list(BUNDLE._INT_CHECKSUM_ALGORITHMS))

        # Unavailable allowlisted algorithm -> 501 algorithm_unavailable
        with mock.patch.object(BUNDLE.hashlib, "algorithms_available", {"sha256"}):
            st_u1, _h, d_u1 = self.json_request("GET", "/_tfb/api/checksum?path=/small.txt&algo=md5")
            self.assertEqual(st_u1, 501, d_u1)
            self.assertEqual(d_u1["code"], "algorithm_unavailable")

        real_hashlib_new = BUNDLE.hashlib.new

        def _fail_md5(name: str, *args, **kwargs):
            if name.lower() == "md5":
                raise ValueError("disabled")
            return real_hashlib_new(name, *args, **kwargs)

        with mock.patch.object(BUNDLE.hashlib, "new", side_effect=_fail_md5):
            st_u2, _h, d_u2 = self.json_request("GET", "/_tfb/api/checksum?path=/small.txt&algo=md5")
            self.assertEqual(st_u2, 501, d_u2)
            self.assertEqual(d_u2["code"], "algorithm_unavailable")

        # Continuity & parallel SHA-256 verification
        small_path = self.root / "small.txt"
        small_st = small_path.stat()
        valid_7colon = str(d_def["rev"])
        tampered_7colon = valid_7colon.rsplit(":", 1)[0] + ":" + ("0" * 64)
        valid_8colon = BUNDLE.make_coarse_entry_rev(small_st, small_sha256)
        tampered_8colon = valid_8colon.rsplit(":", 1)[0] + ":" + ("f" * 64)

        st_c1, _h, d_c1 = self.json_request(
            "GET", f"/_tfb/api/checksum?path=/small.txt&algo=md5&expected_rev={_quote(valid_7colon, safe='')}"
        )
        self.assertEqual(st_c1, 200, d_c1)
        self.assertEqual(d_c1["algorithm"], "md5")
        self.assertEqual(d_c1["digest"], hashlib.md5(small_bytes).hexdigest())
        self.assertEqual(str(d_c1["rev"]).count(":"), 6)

        st_c2, _h, d_c2 = self.json_request(
            "GET", f"/_tfb/api/checksum?path=/small.txt&algo=md5&expected_rev={_quote(tampered_7colon, safe='')}"
        )
        self.assertEqual(st_c2, 409, d_c2)
        self.assertEqual(d_c2["code"], "conflict")

        st_c3, _h, d_c3 = self.json_request(
            "GET", f"/_tfb/api/checksum?path=/small.txt&algo=sha512&expected_rev={_quote(valid_8colon, safe='')}"
        )
        self.assertEqual(st_c3, 200, d_c3)
        self.assertEqual(d_c3["digest"], hashlib.sha512(small_bytes).hexdigest())

        st_c4, _h, d_c4 = self.json_request(
            "GET", f"/_tfb/api/checksum?path=/small.txt&algo=sha512&expected_rev={_quote(tampered_8colon, safe='')}"
        )
        self.assertEqual(st_c4, 409, d_c4)
        self.assertEqual(d_c4["code"], "conflict")

        st_c5, _h, d_c5 = self.json_request(
            "GET", "/_tfb/api/checksum?path=/small.txt&algo=md5&expected_kind=dir"
        )
        self.assertEqual(st_c5, 409, d_c5)
        self.assertEqual(d_c5["code"], "conflict")
        self.assertEqual(d_c5["current_kind"], "file")

        sym_in = self.root / "in_link.txt"
        sym_in.symlink_to(small_path)
        sym_rev = BUNDLE.make_entry_rev(sym_in, sym_in.lstat(), allow_probe=False)
        st_c6, _h, d_c6 = self.json_request(
            "GET", f"/_tfb/api/checksum?path=/in_link.txt&algo=md5&expected_rev={_quote(sym_rev, safe='')}"
        )
        self.assertEqual(st_c6, 409, d_c6)
        self.assertEqual(d_c6["code"], "conflict")

        # Adversarial mid-read in-place mutation race between Pass 1 and Pass 2 for non-SHA-256
        race_path = self.root / "race.bin"
        race_path.write_bytes(b"A" * 4096)
        real_compute = BUNDLE.compute_open_file_digest
        race_state = {"calls": 0}

        def _mutate_between_passes(file_obj, algorithm="sha256", chunk_size=512 * 1024, *, also_sha256=False):
            res = real_compute(file_obj, algorithm=algorithm, chunk_size=chunk_size, also_sha256=also_sha256)
            race_state["calls"] += 1
            if algorithm == "sha512" and race_state["calls"] == 1:
                with race_path.open("r+b") as wf:
                    wf.write(b"B" * 4096)
                    wf.flush()
                    os.fsync(wf.fileno())
            return res

        with mock.patch.object(BUNDLE, "compute_open_file_digest", side_effect=_mutate_between_passes):
            st_race, _h, d_race = self.json_request("GET", "/_tfb/api/checksum?path=/race.bin&algo=sha512")
        self.assertEqual(st_race, 409, d_race)
        self.assertEqual(d_race["code"], "file_changed")

    def test_v240_wave2_api_stat_dir_stats_and_diff_mtime_contracts(self) -> None:
        import os

        expected_keys = {
            "ok", "name", "path", "href", "kind", "is_dir", "extension", "mime", "preview",
            "size", "size_human", "mtime", "mtime_str", "ctime", "atime", "birthtime",
            "mode_octal", "mode_str", "nlink", "owner", "group", "symlink_target",
            "broken", "escaped", "rev", "image_dimensions",
        }

        hello_p = self.root / "hello.txt"
        hello_p.write_text("hello world\n", encoding="utf-8")
        (self.root / "empty.txt").write_bytes(b"")
        (self.root / "pic.gif").write_bytes(b"GIF89a\x04\x00\x03\x00" + b"\x00" * 8)
        (self.root / "corrupt.png").write_bytes(b"\x89PNG\r\n\x1a\nNOTVALID")
        (self.root / "sub").mkdir()
        (self.root / "sub" / "a.txt").write_bytes(b"12345")
        (self.root / "sub" / "inner").mkdir()
        (self.root / "sub" / "inner" / "b.bin").write_bytes(b"0123456789")
        (self.root / "sub" / "in_link.txt").symlink_to(hello_p)
        (self.root / "empty_dir").mkdir()
        os.mkfifo(self.root / "direct.fifo")
        (self.root / "link_hello.txt").symlink_to(hello_p)
        (self.root / "link_sub").symlink_to(self.root / "sub")
        (self.root / "link_pic.gif").symlink_to(self.root / "pic.gif")
        (self.root / "broken_link").symlink_to("/nonexistent/secret_host_dir/x")

        with tempfile.TemporaryDirectory() as out_tmp:
            outside = Path(out_tmp).resolve()
            outside_f = outside / "outside_secret.txt"
            outside_f.write_text("top-secret", encoding="utf-8")
            (self.root / "esc_link").symlink_to(outside_f)
            (self.root / "esc_dir").symlink_to(outside)

            # Regular file
            st_f, _h, d_f = self.json_request("GET", "/_tfb/api/entry-info?path=/hello.txt")
            self.assertEqual(st_f, 200)
            self.assertEqual(set(d_f.keys()), expected_keys)
            self.assertTrue(d_f["ok"])
            self.assertEqual(d_f["kind"], "file")
            self.assertIs(d_f["is_dir"], False)
            self.assertEqual(d_f["size"], len("hello world\n"))
            self.assertEqual(d_f["extension"], ".txt")
            self.assertIsNone(d_f["symlink_target"])
            self.assertIsNone(d_f["image_dimensions"])

            # Empty file, valid GIF, corrupt PNG
            st_em, _h, d_em = self.json_request("GET", "/_tfb/api/entry-info?path=/empty.txt")
            self.assertEqual((st_em, d_em["size"]), (200, 0))
            st_gif, _h, d_gif = self.json_request("GET", "/_tfb/api/entry-info?path=/pic.gif")
            self.assertEqual(st_gif, 200)
            self.assertEqual(d_gif["image_dimensions"], {"width": 4, "height": 3})
            st_bad, _h, d_bad = self.json_request("GET", "/_tfb/api/entry-info?path=/corrupt.png")
            self.assertEqual(st_bad, 200)
            self.assertIsNone(d_bad["image_dimensions"])

            # Directory and root "/"
            for d_url, exp_path in (("/_tfb/api/entry-info?path=/sub", "/sub"), ("/_tfb/api/entry-info?path=/", "/")):
                st_d, _h, d_d = self.json_request("GET", d_url)
                self.assertEqual(st_d, 200, d_url)
                self.assertEqual(set(d_d.keys()), expected_keys)
                self.assertIs(d_d["is_dir"], True)
                self.assertEqual(d_d["path"], exp_path)
                self.assertIsNone(d_d["size"])
                self.assertEqual(d_d["extension"], "")
                self.assertEqual(d_d["mime"], "")
                self.assertIsNone(d_d["preview"])

            # Direct POSIX FIFO must not hang
            st_fifo, _h, d_fifo = self.json_request("GET", "/_tfb/api/entry-info?path=/direct.fifo")
            self.assertEqual(st_fifo, 200)
            self.assertEqual(d_fifo["kind"], "other")
            self.assertIsNone(d_fifo["size"])
            self.assertIsNone(d_fifo["preview"])
            self.assertIsNone(d_fifo["image_dimensions"])

            # In-root symlinks
            st_lh, _h, d_lh = self.json_request("GET", "/_tfb/api/entry-info?path=/link_hello.txt")
            self.assertEqual(st_lh, 200)
            self.assertEqual(d_lh["kind"], "symlink")
            self.assertEqual(d_lh["symlink_target"], "/hello.txt")
            self.assertEqual(d_lh["size"], len("hello world\n"))
            self.assertIs(d_lh["broken"], False)
            self.assertIs(d_lh["escaped"], False)

            st_ls, _h, d_ls = self.json_request("GET", "/_tfb/api/entry-info?path=/link_sub")
            self.assertEqual(st_ls, 200)
            self.assertIs(d_ls["is_dir"], True)
            self.assertEqual(d_ls["symlink_target"], "/sub")

            st_lp, _h, d_lp = self.json_request("GET", "/_tfb/api/entry-info?path=/link_pic.gif")
            self.assertEqual(st_lp, 200)
            self.assertEqual(d_lp["image_dimensions"], {"width": 4, "height": 3})

            # Escaped & broken symlinks must not leak host paths
            st_esc, _h, raw_esc = self.request("GET", "/_tfb/api/entry-info?path=/esc_link")
            self.assertEqual(st_esc, 200)
            txt_esc = raw_esc.decode("utf-8")
            d_esc = json.loads(txt_esc)
            self.assertIs(d_esc["escaped"], True)
            self.assertIsNone(d_esc["symlink_target"])
            self.assertIsNone(d_esc["size"])
            self.assertIsNone(d_esc["image_dimensions"])
            self.assertNotIn(str(outside), txt_esc)
            self.assertNotIn("outside_secret.txt", txt_esc)

            st_brk, _h, raw_brk = self.request("GET", "/_tfb/api/entry-info?path=/broken_link")
            self.assertEqual(st_brk, 200)
            txt_brk = raw_brk.decode("utf-8")
            d_brk = json.loads(txt_brk)
            self.assertIs(d_brk["broken"], True)
            self.assertIsNone(d_brk["symlink_target"])
            self.assertNotIn("secret_host_dir", txt_brk)

            # Active staging file excluded (404), missing (404), traversal (403)
            staged = self.root / ".tfb-tmp-stat-active"
            staged.write_bytes(b"staging")
            BUNDLE.register_staging_path(staged)
            try:
                self.assertEqual(self.request("GET", "/_tfb/api/entry-info?path=/.tfb-tmp-stat-active")[0], 404)
            finally:
                BUNDLE.unregister_staging_path(staged)
            self.assertEqual(self.request("GET", "/_tfb/api/entry-info?path=/missing.txt")[0], 404)
            self.assertEqual(self.request("GET", "/_tfb/api/entry-info?path=/../outside")[0], 404)
            self.assertEqual(self.request("GET", "/_tfb/api/entry-info?path=/esc_dir/outside_secret.txt")[0], 403)
            self.assertEqual(self.request("GET", "/_tfb/api/entry-info?path=/%00")[0], 403)

            # Legacy renamed routes return 404 for both GET and HEAD; new routes support HEAD 200
            for legacy_url in ("/_tfb/api/stat?path=/hello.txt", "/_tfb/api/dir-stats?path=/"):
                self.assertEqual(self.request("GET", legacy_url)[0], 404, legacy_url)
                self.assertEqual(self.request("HEAD", legacy_url)[0], 404, legacy_url)
            for new_url in ("/_tfb/api/entry-info?path=/hello.txt", "/_tfb/api/directory-summary?path=/sub"):
                st_hd, _h_hd, b_hd = self.request("HEAD", new_url)
                self.assertEqual((st_hd, b_hd), (200, b""), new_url)

            # GET /_tfb/api/diff includes numeric mtime alongside mtime_str (text and binary)
            (self.root / "diff_a.txt").write_text("alpha\n", encoding="utf-8")
            (self.root / "diff_b.txt").write_text("beta\n", encoding="utf-8")
            (self.root / "diff_a.bin").write_bytes(b"\x00\x01\x02")
            (self.root / "diff_b.bin").write_bytes(b"\x00\x01\x03")
            for url in (
                "/_tfb/api/diff?a=/diff_a.txt&b=/diff_b.txt",
                "/_tfb/api/diff?a=/diff_a.bin&b=/diff_b.bin",
            ):
                st_df, _h, d_df = self.json_request("GET", url)
                self.assertEqual(st_df, 200, url)
                for side in ("a", "b"):
                    self.assertIsInstance(d_df[side]["mtime"], (int, float), (url, side))
                    self.assertTrue(d_df[side]["mtime_str"], (url, side))

            # GET /_tfb/api/directory-summary
            st_ed, _h, d_ed = self.json_request("GET", "/_tfb/api/directory-summary?path=/empty_dir")
            self.assertEqual(st_ed, 200)
            self.assertEqual(
                (d_ed["total_bytes"], d_ed["file_count"], d_ed["dir_count"], d_ed["symlink_count"], d_ed["partial"], d_ed["reason"]),
                (0, 0, 0, 0, False, None),
            )

            sub_staged = self.root / "sub" / ".tfb-tmp-ds-active"
            sub_staged.write_bytes(b"X" * 999)
            BUNDLE.register_staging_path(sub_staged)
            try:
                st_sd, _h, d_sd = self.json_request("GET", "/_tfb/api/directory-summary?path=/sub")
            finally:
                BUNDLE.unregister_staging_path(sub_staged)
            self.assertEqual(st_sd, 200)
            self.assertEqual(
                (d_sd["total_bytes"], d_sd["file_count"], d_sd["dir_count"], d_sd["symlink_count"], d_sd["partial"], d_sd["reason"]),
                (15, 2, 1, 1, False, None),
            )

            # Error & unreadable-subdir handling
            self.assertEqual(self.request("GET", "/_tfb/api/directory-summary?path=/hello.txt")[0], 400)
            self.assertEqual(self.request("GET", "/_tfb/api/directory-summary?path=/no_such_dir")[0], 404)
            self.assertEqual(self.request("GET", "/_tfb/api/directory-summary?path=/esc_dir")[0], 403)

            locked_dir = self.root / "locked_holder" / "secret_sub"
            locked_dir.mkdir(parents=True)
            (locked_dir / "hidden.txt").write_bytes(b"abc")
            os.chmod(locked_dir, 0o000)
            self.addCleanup(lambda: os.chmod(locked_dir, 0o755) if locked_dir.exists() else None)
            st_lk, _h, d_lk = self.json_request("GET", "/_tfb/api/directory-summary?path=/locked_holder")
            self.assertEqual(st_lk, 200, d_lk)
            self.assertEqual(d_lk["dir_count"], 1)

        # Direct compute_dir_stats() boundary checks: max_entries, timeout, cycle guard
        with tempfile.TemporaryDirectory() as ds_tmp:
            ds_root = Path(ds_tmp).resolve()
            for i in range(4):
                (ds_root / f"f{i}.txt").write_bytes(b"ab")
            exact = BUNDLE.compute_dir_stats(ds_root, ds_root, max_entries=4, max_seconds=5.0)
            self.assertEqual((exact["file_count"], exact["total_bytes"], exact["partial"], exact["reason"]), (4, 8, False, None))
            capped = BUNDLE.compute_dir_stats(ds_root, ds_root, max_entries=3, max_seconds=5.0)
            self.assertEqual((capped["partial"], capped["reason"]), (True, "max_entries"))
            timed_out = BUNDLE.compute_dir_stats(ds_root, ds_root, max_entries=100, max_seconds=0.0)
            self.assertEqual((timed_out["partial"], timed_out["reason"]), (True, "timeout"))

            cyc = ds_root / "cyc"
            cyc.mkdir()
            (cyc / "leaf.txt").write_bytes(b"z")
            (cyc / "loop").symlink_to(cyc)
            cyc_res = BUNDLE.compute_dir_stats(ds_root, cyc, max_entries=100, max_seconds=5.0, follow_symlinks=True)
            self.assertEqual((cyc_res["partial"], cyc_res["reason"], cyc_res["file_count"], cyc_res["symlink_count"]), (False, None, 1, 1))

    def test_v240_wave2_defect_stat_symlink_to_fifo_with_image_ext_must_not_deadlock(self) -> None:
        import http.client
        import os
        import socket

        pipe = self.root / "pipe.fifo"
        os.mkfifo(pipe)
        link = self.root / "link_fifo.png"
        link.symlink_to(pipe)

        def _unblock_fifo() -> None:
            try:
                wfd = os.open(str(pipe), os.O_WRONLY | os.O_NONBLOCK)
            except OSError as exc:
                _ = exc
                return
            os.close(wfd)

        self.addCleanup(_unblock_fifo)

        conn = http.client.HTTPConnection(self.host, self.port, timeout=2.0)
        try:
            conn.request("GET", "/_tfb/api/entry-info?path=/link_fifo.png")
            resp = conn.getresponse()
            raw = resp.read()
        except (TimeoutError, socket.timeout):
            _unblock_fifo()
            self.fail(
                "DEF-v2.4.0-02: GET /_tfb/api/entry-info deadlocked opening in-root symlink to POSIX FIFO with image extension"
            )
        finally:
            conn.close()

        self.assertEqual(resp.status, 200, raw)
        payload = json.loads(raw.decode("utf-8"))
        self.assertIs(payload["ok"], True)
        self.assertEqual(payload["kind"], "symlink")
        self.assertIsNone(payload["size"])
        self.assertIsNone(payload["preview"])
        self.assertIsNone(payload["image_dimensions"])

    def test_v240_wave2_fix_stat_direct_fifo_and_symlink_fifo_mime_empty(self) -> None:
        import http.client
        import os
        import socket

        reg_file = self.root / "regular.txt"
        reg_file.write_bytes(b"regular-data\n")
        sym_reg = self.root / "sym_regular.txt"
        sym_reg.symlink_to(reg_file)
        direct_fifo = self.root / "direct_fifo.png"
        os.mkfifo(direct_fifo)
        raw_pipe = self.root / "raw_pipe.fifo"
        os.mkfifo(raw_pipe)
        sym_fifo = self.root / "sym_fifo.jpg"
        sym_fifo.symlink_to(raw_pipe)

        def _make_unblocker(target: Path):
            def _unblock() -> None:
                try:
                    wfd = os.open(str(target), os.O_WRONLY | os.O_NONBLOCK)
                except OSError as exc:
                    _ = exc
                    return
                os.close(wfd)

            return _unblock

        unblock_direct = _make_unblocker(direct_fifo)
        unblock_raw = _make_unblocker(raw_pipe)
        self.addCleanup(unblock_direct)
        self.addCleanup(unblock_raw)

        for req_path, unblocker in (
            ("/direct_fifo.png", unblock_direct),
            ("/sym_fifo.jpg", unblock_raw),
        ):
            conn = http.client.HTTPConnection(self.host, self.port, timeout=2.0)
            try:
                conn.request("GET", f"/_tfb/api/entry-info?path={req_path}")
                resp = conn.getresponse()
                raw = resp.read()
            except (TimeoutError, socket.timeout):
                unblocker()
                self.fail(f"GET /_tfb/api/entry-info?path={req_path} deadlocked on POSIX FIFO")
            finally:
                conn.close()

            self.assertEqual(resp.status, 200, (req_path, raw))
            payload = json.loads(raw.decode("utf-8"))
            self.assertIs(payload["ok"], True, req_path)
            self.assertIsNone(payload["size"], req_path)
            self.assertEqual(payload["mime"], "", req_path)
            self.assertIsNone(payload["preview"], req_path)
            self.assertIsNone(payload["image_dimensions"], req_path)
            if req_path == "/direct_fifo.png":
                self.assertEqual(payload["kind"], "other")
            else:
                self.assertEqual(payload["kind"], "symlink")
                self.assertEqual(payload["symlink_target"], "/raw_pipe.fifo")

        # Direct inspect_entry() and /_tfb/api/list is_regular gating
        for name in ("direct_fifo.png", "sym_fifo.jpg"):
            insp = BUNDLE.inspect_entry(self.root, self.root / name)
            self.assertIsNotNone(insp, name)
            self.assertIsNone(insp["size"], name)
            self.assertEqual(insp["mime"], "", name)
            self.assertIsNone(insp["preview"], name)
        for name in ("regular.txt", "sym_regular.txt"):
            insp_r = BUNDLE.inspect_entry(self.root, self.root / name)
            self.assertIsNotNone(insp_r, name)
            self.assertEqual(insp_r["size"], len(b"regular-data\n"), name)
            self.assertTrue(insp_r["mime"], name)
            self.assertEqual(insp_r["preview"], "text", name)

        st_lst, _h_lst, d_lst = self.json_request("GET", "/_tfb/api/list?path=/")
        self.assertEqual(st_lst, 200)
        by_name = {item["name"]: item for item in d_lst["entries"]}
        for name in ("direct_fifo.png", "sym_fifo.jpg"):
            self.assertIsNone(by_name[name]["size"], name)
            self.assertEqual(by_name[name]["mime"], "", name)
            self.assertIsNone(by_name[name]["preview"], name)
        for name in ("regular.txt", "sym_regular.txt"):
            self.assertEqual(by_name[name]["size"], len(b"regular-data\n"), name)
            self.assertTrue(by_name[name]["mime"], name)
            self.assertEqual(by_name[name]["preview"], "text", name)



def _build_jpeg_with_ifd1_thumb(thumb_jpeg: bytes, *, cyclic: bool = False, bad_offset: bool = False) -> bytes:
    """Build a minimal JPEG containing an APP1 EXIF IFD0 -> IFD1 embedded thumbnail."""
    # TIFF header (8 B) + IFD0 (2 + 12 + 4 = 18 B) + IFD1 (2 + 24 + 4 = 30 B) = 56 B before thumb
    ifd1_off = 26
    thumb_off = 99999 if bad_offset else 56
    next_ifd1 = 8 if cyclic else 0
    ifd0 = struct.pack("<H", 1) + struct.pack("<HHII", 0x0112, 3, 1, 1) + struct.pack("<I", 8 if cyclic else ifd1_off)
    ifd1 = (
        struct.pack("<H", 2)
        + struct.pack("<HHII", 0x0201, 4, 1, thumb_off)
        + struct.pack("<HHII", 0x0202, 4, 1, len(thumb_jpeg))
        + struct.pack("<I", next_ifd1)
    )
    tiff = b"II" + struct.pack("<HI", 42, 8) + ifd0 + ifd1 + thumb_jpeg
    app1 = b"Exif\x00\x00" + tiff
    return b"\xff\xd8\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xd9"


class V221ThumbSnippetAndDiffTests(ServerCase):
    def test_api_thumb_ifd1_etag_304_fallbacks_and_errors(self) -> None:
        tiny_thumb = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
        (self.root / "with_thumb.jpg").write_bytes(_build_jpeg_with_ifd1_thumb(tiny_thumb))
        (self.root / "no_thumb.jpg").write_bytes(b"\xff\xd8\xff\xd9")
        (self.root / "sample.png").write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x10\x00\x00\x00\x0c\x08\x02\x00\x00\x00\x00\x00\x00\x00"
        )
        (self.root / "cyclic_ifd.jpg").write_bytes(_build_jpeg_with_ifd1_thumb(tiny_thumb, cyclic=True))
        (self.root / "bad_off.jpg").write_bytes(_build_jpeg_with_ifd1_thumb(tiny_thumb, bad_offset=True))
        (self.root / "bad_magic.jpg").write_bytes(_build_jpeg_with_ifd1_thumb(b"NOTAJPEG1234567890"))
        (self.root / "sub").mkdir()

        s_ok, h_ok, b_ok = self.request("GET", "/_tfb/api/thumb?path=/with_thumb.jpg")
        self.assertEqual(s_ok, 200)
        self.assertEqual(h_ok.get("content-type"), "image/jpeg")
        self.assertEqual(h_ok.get("x-content-type-options"), "nosniff")
        self.assertEqual(h_ok.get("content-security-policy"), "default-src 'none'")
        self.assertEqual(b_ok, tiny_thumb)
        etag = h_ok["etag"]

        s_304, _h304, b_304 = self.request("GET", "/_tfb/api/thumb?path=/with_thumb.jpg", headers={"If-None-Match": etag})
        self.assertEqual((s_304, b_304), (304, b""))

        s_head, h_head, b_head = self.request("HEAD", "/_tfb/api/thumb?path=/with_thumb.jpg")
        self.assertEqual(s_head, 200)
        self.assertEqual(int(h_head["content-length"]), len(tiny_thumb))
        self.assertEqual(b_head, b"")

        for no_thumb_name in ("no_thumb.jpg", "sample.png", "cyclic_ifd.jpg", "bad_off.jpg", "bad_magic.jpg"):
            s_204, _h, b_204 = self.request("GET", f"/_tfb/api/thumb?path=/{no_thumb_name}")
            self.assertEqual((s_204, b_204), (204, b""), no_thumb_name)

        self.assertEqual(self.request("GET", "/_tfb/api/thumb?path=/missing.jpg")[0], 404)
        self.assertEqual(self.request("GET", "/_tfb/api/thumb?path=/sub")[0], 400)
        with tempfile.TemporaryDirectory() as outside_tmp:
            ext = Path(outside_tmp).resolve() / "ext.jpg"
            ext.write_bytes(_build_jpeg_with_ifd1_thumb(tiny_thumb))
            (self.root / "esc.jpg").symlink_to(ext)
            self.assertEqual(self.request("GET", "/_tfb/api/thumb?path=/esc.jpg")[0], 403)

    def test_api_text_snippet_mode(self) -> None:
        long_text = "\n".join(f"line {i:02d}: " + ("x" * 60) for i in range(30))
        (self.root / "notes.txt").write_text(long_text, encoding="utf-8")
        (self.root / "blob.txt").write_bytes(b"abc\x00def")

        s, _h, data = self.json_request("GET", "/_tfb/api/text?path=/notes.txt&snippet=1")
        self.assertEqual(s, 200)
        self.assertTrue(data["snippet"])
        self.assertTrue(data["truncated"])
        self.assertFalse(data["editable"])
        self.assertFalse(data["binary"])
        self.assertLessEqual(len(data["content"].encode("utf-8")), 1024)
        self.assertLessEqual(len(data["content"].splitlines()), 10)

        sb, _hb, db = self.json_request("GET", "/_tfb/api/text?path=/blob.txt&snippet=1")
        self.assertEqual(sb, 200)
        self.assertTrue(db["binary"])
        self.assertEqual(db["content"], "")

        # Smart text/binary detection: PEM, extensionless key, DER binary .crt, and CJK tail=1
        (self.root / "cert.pem").write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n", encoding="utf-8")
        (self.root / "id_ed25519").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaA==\n", encoding="utf-8")
        (self.root / "der.crt").write_bytes(b"\x30\x82\x01\x0a\x02\x82\x01\x01\xff\xfe")
        (self.root / "cjk_big.txt").write_text("你好世界\n" * 30000, encoding="utf-8")
        self.assertFalse(self.json_request("GET", "/_tfb/api/text?path=/cert.pem")[2]["binary"])
        self.assertFalse(self.json_request("GET", "/_tfb/api/text?path=/id_ed25519")[2]["binary"])
        d_der = self.json_request("GET", "/_tfb/api/text?path=/der.crt")[2]
        self.assertTrue(d_der["binary"])
        self.assertEqual(d_der["content"], "")
        d_cjk_tail = self.json_request("GET", "/_tfb/api/text?path=/cjk_big.txt&tail=1")[2]
        self.assertFalse(d_cjk_tail["binary"])

    def test_api_diff_text_eol_bom_marks_gaps_truncated_binary_image_and_errors(self) -> None:
        # 1. Identical text
        (self.root / "same1.txt").write_text("alpha\nbeta\n", encoding="utf-8")
        (self.root / "same2.txt").write_text("alpha\nbeta\n", encoding="utf-8")
        s, _h, d = self.json_request("GET", "/_tfb/api/diff?a=/same1.txt&b=/same2.txt")
        self.assertEqual(s, 200)
        self.assertEqual(d["mode"], "text")
        self.assertTrue(d["identical"])
        self.assertEqual(d["hunks"], [])
        self.assertTrue(d["a"]["mtime_str"])
        self.assertEqual(d["a"]["preview"], "text")
        self.assertTrue(d["b"]["mtime_str"])
        self.assertEqual(d["b"]["preview"], "text")

        # 2. Modified text + intra-line marks + noise suppression (<0.25 & >500 chars)
        (self.root / "a.txt").write_text(
            "header\nhello world value\n" + ("a" * 520) + "\ncompletely different line one\nfooter\n",
            encoding="utf-8",
        )
        (self.root / "b.txt").write_text(
            "header\nhello tiny value\n" + ("b" * 520) + "\n9876543210 xyzzy quux!\nfooter\n",
            encoding="utf-8",
        )
        s2, _h2, d2 = self.json_request("GET", "/_tfb/api/diff?a=/a.txt&b=/b.txt")
        self.assertEqual(s2, 200)
        self.assertFalse(d2["identical"])
        self.assertGreater(d2["stats"]["added"], 0)
        self.assertGreater(d2["stats"]["removed"], 0)
        rows = d2["hunks"][0]["rows"]
        rep_word = next(r for r in rows if r["type"] == "rep" and "world" in r["text_a"])
        self.assertTrue(rep_word["marks_a"])
        self.assertTrue(rep_word["marks_b"])
        rep_long = next(r for r in rows if r["type"] == "rep" and len(r["text_a"]) > 500)
        self.assertEqual((rep_long["marks_a"], rep_long["marks_b"]), ([], []))
        rep_low = next(r for r in rows if r["type"] == "rep" and "completely" in r["text_a"])
        self.assertEqual((rep_low["marks_a"], rep_low["marks_b"]), ([], []))

        # 3. CRLF vs LF, BOM, trailing NL
        (self.root / "crlf.txt").write_bytes(b"\xef\xbb\xbfone\r\ntwo\r\n")
        (self.root / "lf.txt").write_bytes(b"one\ntwo")
        s3, _h3, d3 = self.json_request("GET", "/_tfb/api/diff?a=/crlf.txt&b=/lf.txt")
        self.assertEqual(s3, 200)
        self.assertTrue(d3["line_endings_differ"])
        self.assertTrue(d3["bom_differs"])
        self.assertTrue(d3["trailing_nl_differs"])
        self.assertTrue(d3["text_identical"])
        self.assertFalse(d3["identical"])
        # Ensure BOM stripped from displayed text
        self.assertEqual(d3["hunks"], [])

        # 4. ignore_ws=1, context=-1, gap expansion slice_a/slice_b
        base_lines = [f"line {i:03d}" for i in range(40)]
        mod_lines = list(base_lines)
        mod_lines[0] = "line   000"
        mod_lines[35] = "line 035 CHANGED"
        (self.root / "gap_a.txt").write_text("\n".join(base_lines) + "\n", encoding="utf-8")
        (self.root / "gap_b.txt").write_text("\n".join(mod_lines) + "\n", encoding="utf-8")

        sw, _hw, dw = self.json_request("GET", "/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt&ignore_ws=1")
        self.assertEqual(sw, 200)
        self.assertEqual(dw["stats"]["changed_hunks"], 1)
        self.assertIsNotNone(dw["hunks"][0]["gap_before"])
        gap = dw["hunks"][0]["gap_before"]
        sg, _hg, dg = self.json_request(
            "GET",
            f"/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt&slice_a={gap['a_start']}:{gap['a_end']}&slice_b={gap['b_start']}:{gap['b_end']}",
        )
        self.assertEqual(sg, 200)
        self.assertEqual(len(dg["rows"]), gap["count"])

        # Bad/oversized slices rejected with 400
        self.assertEqual(self.json_request("GET", "/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt&slice_a=0:250&slice_b=0:250")[0], 400)
        self.assertEqual(self.json_request("GET", "/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt&slice_a=bad&slice_b=0:1")[0], 400)
        self.assertEqual(self.json_request("GET", "/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt&slice_a=5:2&slice_b=5:2")[0], 400)

        sf, _hf, df = self.json_request("GET", "/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt&context=-1")
        self.assertEqual(sf, 200)
        self.assertEqual(len(df["hunks"]), 1)
        self.assertIsNone(df["hunks"][0]["gap_before"])
        self.assertEqual(len(df["hunks"][0]["rows"]), 40)

        # 5. Truncated >1 MB Head/Tail + full SHA-256 verdict
        chunk = ("0123456789abcdef\n" * 65000)  # ~1.1 MB
        big_a = chunk + "TAIL_ALPHA\n"
        big_b = chunk + "TAIL_BETA\n"
        (self.root / "big_a.log").write_text(big_a, encoding="utf-8")
        (self.root / "big_b.log").write_text(big_b, encoding="utf-8")
        sh, _hh, dh = self.json_request("GET", "/_tfb/api/diff?a=/big_a.log&b=/big_b.log&tail=0")
        self.assertEqual(sh, 200)
        self.assertTrue(dh["truncated"])
        self.assertTrue(dh["text_identical"])
        self.assertFalse(dh["full_identical"])
        self.assertFalse(dh["identical"])
        st, _ht, dt = self.json_request("GET", "/_tfb/api/diff?a=/big_a.log&b=/big_b.log&tail=1")
        self.assertEqual(st, 200)
        self.assertTrue(dt["truncated"])
        self.assertFalse(dt["text_identical"])
        self.assertFalse(dt["full_identical"])
        self.assertGreater(dt["stats"]["added"], 0)

        # 6. Binary mode & SHA-256 + NUL-free DER binary routing
        bin1 = b"\x00\x01\x02\x03"
        bin2 = b"\x00\x01\x02\x04"
        (self.root / "bin1.bin").write_bytes(bin1)
        (self.root / "bin2.bin").write_bytes(bin2)
        sb1, _hb1, db1 = self.json_request("GET", "/_tfb/api/diff?a=/bin1.bin&b=/bin2.bin")
        self.assertEqual(sb1, 200)
        self.assertEqual(db1["mode"], "binary")
        self.assertFalse(db1["identical"])
        self.assertEqual(db1["a"]["sha256"], hashlib.sha256(bin1).hexdigest())
        self.assertEqual(db1["b"]["sha256"], hashlib.sha256(bin2).hexdigest())
        self.assertTrue(db1["a"]["mtime_str"])
        self.assertIsNone(db1["a"]["preview"])

        (self.root / "der_a.crt").write_bytes(b"\x30\x82\x01\x0a\xff\xfe")
        (self.root / "der_b.crt").write_bytes(b"\x30\x82\x01\x0b\xff\xfe")
        s_der, _h_der, d_der = self.json_request("GET", "/_tfb/api/diff?a=/der_a.crt&b=/der_b.crt")
        self.assertEqual(s_der, 200)
        self.assertEqual(d_der["mode"], "binary")
        self.assertFalse(d_der["identical"])

        # 7. Image mode with dimensions, mtime_str, and preview=="image"
        png_a = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x20\x00\x00\x00\x10\x08\x02\x00\x00\x00\x00\x00\x00\x00"
        png_b = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x40\x00\x00\x00\x30\x08\x02\x00\x00\x00\x00\x00\x00\x00"
        (self.root / "img_a.png").write_bytes(png_a)
        (self.root / "img_b.png").write_bytes(png_b)
        si, _hi, di = self.json_request("GET", "/_tfb/api/diff?a=/img_a.png&b=/img_b.png")
        self.assertEqual(si, 200)
        self.assertEqual(di["mode"], "image")
        self.assertEqual((di["a"]["width"], di["a"]["height"]), (32, 16))
        self.assertEqual((di["b"]["width"], di["b"]["height"]), (64, 48))
        self.assertEqual(di["a"]["preview"], "image")
        self.assertEqual(di["b"]["preview"], "image")
        self.assertTrue(di["a"]["mtime_str"])
        self.assertTrue(di["b"]["mtime_str"])
        self.assertFalse(di["identical"])
        self.assertEqual(di["size_delta"], 0)

        # 8. Error & security paths
        (self.root / "dir_x").mkdir()
        self.assertEqual(self.json_request("GET", "/_tfb/api/diff?a=/a.txt")[0], 400)
        self.assertEqual(self.json_request("GET", "/_tfb/api/diff?a=/a.txt&b=/dir_x")[0], 400)
        self.assertEqual(self.json_request("GET", "/_tfb/api/diff?a=/missing.txt&b=/a.txt")[0], 404)
        with tempfile.TemporaryDirectory() as outside_tmp:
            ext = Path(outside_tmp).resolve() / "secret.txt"
            ext.write_text("secret", encoding="utf-8")
            (self.root / "esc.txt").symlink_to(ext)
            self.assertEqual(self.json_request("GET", "/_tfb/api/diff?a=/esc.txt&b=/a.txt")[0], 403)
            self.assertEqual(self.json_request("GET", "/_tfb/api/diff?a=/a.txt&b=/esc.txt")[0], 403)

    def test_diff_and_thumb_edge_branches(self) -> None:
        # Mixed/None EOL, pure ins/del, asymmetric replace, multi-hunk context=0, gap EOF clamp
        (self.root / "mixed.txt").write_bytes(b"a\r\nb\nc\nd\n")
        (self.root / "single.txt").write_bytes(b"singleline")
        s_eol, _h, d_eol = self.json_request("GET", "/_tfb/api/diff?a=/mixed.txt&b=/single.txt")
        self.assertEqual(s_eol, 200)
        self.assertEqual(d_eol["a"]["eol"], "Mixed")
        self.assertEqual(d_eol["b"]["eol"], "None")
        self.assertFalse(d_eol["line_endings_differ"])

        # Multi-hunk with pure del, pure ins, and context=0 split
        lines_a = [f"k{i:02d}" for i in range(30)]
        lines_b = list(lines_a)
        del lines_b[2]
        lines_b.insert(15, "INS_A")
        lines_b.insert(16, "INS_B")
        lines_b[27] = "REP_1"
        lines_b.insert(28, "REP_EXTRA")
        (self.root / "mh_a.txt").write_text("\n".join(lines_a) + "\n", encoding="utf-8")
        (self.root / "mh_b.txt").write_text("\n".join(lines_b) + "\n", encoding="utf-8")
        s_mh, _h, d_mh = self.json_request("GET", "/_tfb/api/diff?a=/mh_a.txt&b=/mh_b.txt&context=0")
        self.assertEqual(s_mh, 200)
        self.assertGreaterEqual(len(d_mh["hunks"]), 3)
        row_types = {r["type"] for h in d_mh["hunks"] for r in h["rows"]}
        self.assertTrue({"del", "ins", "rep"}.issubset(row_types))
        self.assertIsNotNone(d_mh["gap_after"])

        # Slice clamped beyond EOF
        s_eof, _h, d_eof = self.json_request("GET", "/_tfb/api/diff?a=/mh_a.txt&b=/mh_b.txt&slice_a=28:40&slice_b=28:40")
        self.assertEqual(s_eof, 200)
        self.assertLessEqual(len(d_eof["rows"]), 12)
        self.assertGreater(len(d_eof["rows"]), 0)

        # extract_jpeg_thumbnail big-endian MM TIFF, missing EOI, bad TIFF byte order/magic, oversized length
        tiny_thumb = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"

        def _mk_exif(endian: str, magic: int, thumb: bytes, tlen: int | None = None) -> bytes:
            bo = b"MM" if endian == ">" else b"II"
            ifd0 = struct.pack(f"{endian}H", 1) + struct.pack(f"{endian}HHII", 0x0112, 3, 1, 1) + struct.pack(f"{endian}I", 26)
            ifd1 = (
                struct.pack(f"{endian}H", 2)
                + struct.pack(f"{endian}HHII", 0x0201, 4, 1, 56)
                + struct.pack(f"{endian}HHII", 0x0202, 4, 1, len(thumb) if tlen is None else tlen)
                + struct.pack(f"{endian}I", 0)
            )
            tiff = bo + struct.pack(f"{endian}HI", magic, 8) + ifd0 + ifd1 + thumb
            app1 = b"Exif\x00\x00" + tiff
            return b"\xff\xd8\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xd9"

        mm_jpg = self.root / "mm.jpg"
        mm_jpg.write_bytes(_mk_exif(">", 42, tiny_thumb))
        self.assertEqual(BUNDLE.extract_jpeg_thumbnail(mm_jpg), tiny_thumb)

        for name, data in (
            ("no_eoi.jpg", _mk_exif("<", 42, b"\xff\xd8\xff\xe0\x00\x10JFIF")),
            ("bad_tiff_magic.jpg", _mk_exif("<", 99, tiny_thumb)),
            ("oversized_len.jpg", _mk_exif("<", 42, tiny_thumb, tlen=BUNDLE._EXIF_MAX_PAYLOAD + 10)),
            ("bad_order.jpg", b"\xff\xd8\xff\xe1\x00\x12Exif\x00\x00ZZ\x00*\x00\x00\x00\x08\xff\xd9"),
            ("not_jpeg.bin", b"NOTJPEG"),
        ):
            p = self.root / name
            p.write_bytes(data)
            self.assertIsNone(BUNDLE.extract_jpeg_thumbnail(p), name)

    def test_v224_wave3_diff_api_verdicts_patch_gate_and_rev_409_conflict(self) -> None:
        (self.root / "eq_a.txt").write_bytes(b"hello\nworld\n")
        (self.root / "eq_b.txt").write_bytes(b"hello\nworld\n")
        (self.root / "ws_a.txt").write_bytes(b"a  b\n")
        (self.root / "ws_b.txt").write_bytes(b"a b\n")
        (self.root / "bom_a.txt").write_bytes(b"\xef\xbb\xbfabc\n")
        (self.root / "bom_b.txt").write_bytes(b"abc\n")
        (self.root / "cr_a.txt").write_bytes(b"a\rb\r")
        (self.root / "cr_b.txt").write_bytes(b"a\rc\r")
        (self.root / "bad_a.txt").write_bytes(b"ok\n" * 3000 + b"\xff\xfe\n")
        (self.root / "bad_b.txt").write_bytes(b"ok\n" * 3000 + b"\xff\xfd\n")
        (self.root / "tnl_a.txt").write_bytes(b"one\ntwo\n")
        (self.root / "tnl_b.txt").write_bytes(b"one\ntwo")
        (self.root / "bin_a.bin").write_bytes(b"\x00\x01\x02")
        (self.root / "bin_b.bin").write_bytes(b"\x00\x01\x03")
        png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90\x77\x53\xde"
        (self.root / "im_a.png").write_bytes(png)
        (self.root / "im_b.png").write_bytes(png)

        s_eq, _, d_eq = self.json_request("GET", "/_tfb/api/diff?a=/eq_a.txt&b=/eq_b.txt")
        self.assertEqual(s_eq, 200)
        self.assertEqual(d_eq["verdict"], "identical")
        self.assertTrue(d_eq["patch_exportable"])
        self.assertEqual(d_eq["patch_block_reason"], "")
        self.assertIsNone(d_eq["trailing_nl_hunk"])
        self.assertTrue(str(d_eq["a"]["rev"]).startswith("v1:file:"))
        self.assertEqual(str(d_eq["a"]["rev"]).count(":"), 7)
        self.assertTrue(str(d_eq["b"]["rev"]).startswith("v1:file:"))
        self.assertEqual(str(d_eq["b"]["rev"]).count(":"), 7)

        s_ws, _, d_ws = self.json_request("GET", "/_tfb/api/diff?a=/ws_a.txt&b=/ws_b.txt&ignore_ws=1")
        self.assertEqual(s_ws, 200)
        self.assertEqual(d_ws["verdict"], "equivalent_ignore_ws")
        self.assertFalse(d_ws["patch_exportable"])

        s_bom, _, d_bom = self.json_request("GET", "/_tfb/api/diff?a=/bom_a.txt&b=/bom_b.txt")
        self.assertEqual(s_bom, 200)
        self.assertEqual(d_bom["verdict"], "text_identical")
        self.assertFalse(d_bom["patch_exportable"])

        s_cr, _, d_cr = self.json_request("GET", "/_tfb/api/diff?a=/cr_a.txt&b=/cr_b.txt")
        self.assertEqual(s_cr, 200)
        self.assertEqual(d_cr["verdict"], "different")
        self.assertEqual(d_cr["a"]["eol"], "CR")
        self.assertEqual(d_cr["b"]["eol"], "CR")
        self.assertFalse(d_cr["patch_exportable"])

        s_bad, _, d_bad = self.json_request("GET", "/_tfb/api/diff?a=/bad_a.txt&b=/bad_b.txt")
        self.assertEqual(s_bad, 200)
        self.assertTrue(d_bad["lossy_decode"])
        self.assertFalse(d_bad["patch_exportable"])

        s_tnl, _, d_tnl = self.json_request("GET", "/_tfb/api/diff?a=/tnl_a.txt&b=/tnl_b.txt")
        self.assertEqual(s_tnl, 200)
        self.assertTrue(d_tnl["trailing_nl_differs"])
        self.assertTrue(d_tnl["patch_exportable"])
        self.assertIsNotNone(d_tnl["trailing_nl_hunk"])

        s_bin, _, d_bin = self.json_request("GET", "/_tfb/api/diff?a=/bin_a.bin&b=/bin_b.bin")
        self.assertEqual(s_bin, 200)
        self.assertEqual(d_bin["verdict"], "different")
        self.assertTrue(str(d_bin["a"]["rev"]).startswith("v1:file:"))
        self.assertEqual(str(d_bin["a"]["rev"]).count(":"), 7)

        s_im, _, d_im = self.json_request("GET", "/_tfb/api/diff?a=/im_a.png&b=/im_b.png")
        self.assertEqual(s_im, 200)
        self.assertEqual(d_im["verdict"], "identical")
        self.assertTrue(str(d_im["a"]["rev"]).startswith("v1:file:"))
        self.assertEqual(str(d_im["a"]["rev"]).count(":"), 7)

        # Gap-slice rev_a/rev_b validation and 409 Conflict
        pa = self.root / "gap_a.txt"
        pb = self.root / "gap_b.txt"
        pa.write_text("".join(f"row {i}\n" for i in range(30)), encoding="utf-8")
        pb.write_text("".join(f"row {i}\n" for i in range(30)), encoding="utf-8")
        s_g0, _, d_g0 = self.json_request("GET", "/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt")
        self.assertEqual(s_g0, 200)
        rev_a = quote(str(d_g0["a"]["rev"]), safe="")
        rev_b = quote(str(d_g0["b"]["rev"]), safe="")

        s_ok, _, d_ok = self.json_request(
            "GET",
            f"/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt&slice_a=0:5&slice_b=0:5&rev_a={rev_a}&rev_b={rev_b}",
        )
        self.assertEqual(s_ok, 200)
        self.assertEqual(len(d_ok["rows"]), 5)

        pa.write_text("edited\n" + "".join(f"row {i}\n" for i in range(29)), encoding="utf-8")
        s_409a, _, d_409a = self.json_request(
            "GET",
            f"/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt&slice_a=0:5&slice_b=0:5&rev_a={rev_a}&rev_b={rev_b}",
        )
        self.assertEqual(s_409a, 409)
        self.assertFalse(d_409a.get("ok"))
        self.assertEqual(d_409a.get("code"), "file_changed")

        # Refresh rev_a, then mutate B -> 409 file_changed
        s_g1, _, d_g1 = self.json_request("GET", "/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt")
        rev_a2 = quote(str(d_g1["a"]["rev"]), safe="")
        pb.write_text("edited_b\n" + "".join(f"row {i}\n" for i in range(29)), encoding="utf-8")
        s_409b, _, d_409b = self.json_request(
            "GET",
            f"/_tfb/api/diff?a=/gap_a.txt&b=/gap_b.txt&slice_a=0:5&slice_b=0:5&rev_a={rev_a2}&rev_b={rev_b}",
        )
        self.assertEqual(s_409b, 409)
        self.assertFalse(d_409b.get("ok"))
        self.assertEqual(d_409b.get("code"), "file_changed")

        # Full /_tfb/api/diff mid-read DiffFileChangedError -> 409 file_changed
        with mock.patch.object(BUNDLE, "_diff_read_window", side_effect=BUNDLE.DiffFileChangedError("simulated mid-read change")):
            s_mid, _, d_mid = self.json_request("GET", "/_tfb/api/diff?a=/eq_a.txt&b=/eq_b.txt")
        self.assertEqual(s_mid, 409)
        self.assertFalse(d_mid.get("ok"))
        self.assertEqual(d_mid.get("code"), "file_changed")

    def test_v224_defect_truncated_diff_outside_window_must_not_claim_text_identical(self) -> None:
        # DEF-v2.2.4-16: When lines 1..15,000 match and lines 15,001..15,010 differ, full-file
        # SHA-256 proves the files differ, so verdict/text_identical must not claim text_identical
        # or equivalent_ignore_ws.
        prefix = "".join(["same line\n"] * 15000)
        (self.root / "trunc_a.txt").write_text(prefix + "".join(["tail A\n"] * 10), encoding="utf-8")
        (self.root / "trunc_b.txt").write_text(prefix + "".join(["tail B\n"] * 10), encoding="utf-8")

        for extra in ("", "&ignore_ws=1"):
            status, _, payload = self.json_request("GET", f"/_tfb/api/diff?a=/trunc_a.txt&b=/trunc_b.txt{extra}")
            self.assertEqual(status, 200)
            self.assertTrue(payload["truncated"])
            self.assertFalse(payload["identical"])
            self.assertFalse(payload["full_identical"])
            self.assertFalse(payload["patch_exportable"])
            # text_identical stays window-level (matching line 2475 contract), while whole-file verdict must be "different".
            self.assertTrue(payload["text_identical"], f"expected window-level text_identical=True (extra={extra!r})")
            self.assertEqual(payload["verdict"], "different", f"truncated diff returned wrong verdict (extra={extra!r}): {payload['verdict']}")

    def test_v224_defect_diff_trailing_nl_hunk_when_hunks_nonempty_and_eof_in_gap(self) -> None:
        # DEF-v2.2.4-15 (backend): When a real change exists at line 1 and the trailing newline
        # differs on line 20 (inside gap_after under context=3), either a hunk must cover line 20
        # or trailing_nl_hunk must be provided so unified patch export does not silently drop the
        # trailing newline difference.
        lines = [f"line {i:02d}" for i in range(1, 21)]
        (self.root / "nl_a.txt").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        lines_b = list(lines)
        lines_b[0] = "line 01 MOD"
        (self.root / "nl_b.txt").write_bytes(("\n".join(lines_b)).encode("utf-8"))

        status, _, payload = self.json_request("GET", "/_tfb/api/diff?a=/nl_a.txt&b=/nl_b.txt&context=3")
        self.assertEqual(status, 200)
        self.assertTrue(payload["trailing_nl_differs"])
        self.assertTrue(payload["patch_exportable"])
        self.assertGreaterEqual(len(payload["hunks"]), 1)
        covers_eof = any(
            (r.get("ln_a") == 20 or r.get("ln_b") == 20)
            for h in payload["hunks"]
            for r in h.get("rows", [])
        )
        self.assertTrue(
            covers_eof or payload.get("trailing_nl_hunk") is not None,
            "diff omitted EOF line 20 from hunks and left trailing_nl_hunk=None despite trailing_nl_differs=True",
        )

    def test_v224_defect_diff_gap_slice_over_1mb_unchanged_must_not_409(self) -> None:
        # DEF-v2.2.4-19 (backend): slice_diff_gap() checks startswith("v1:content:") instead of
        # "v1:file:" (the prefix emitted by make_content_rev()), so gap expansion on unchanged
        # 1 MB..100 MB files skips SHA-256 computation and always returns 409 file_changed.
        lines = [f"row {i:06d} " + ("x" * 100) for i in range(10000)]
        lines_b = list(lines)
        lines_b[0] = "row 000000 CHANGED " + ("x" * 100)
        lines_b[50] = "row 000050 CHANGED " + ("x" * 100)
        big_a = self.root / "big_a.txt"
        big_b = self.root / "big_b.txt"
        big_a.write_text("\n".join(lines) + "\n", encoding="utf-8")
        big_b.write_text("\n".join(lines_b) + "\n", encoding="utf-8")

        s0, _, d0 = self.json_request("GET", "/_tfb/api/diff?a=/big_a.txt&b=/big_b.txt")
        self.assertEqual(s0, 200)
        self.assertTrue(d0["truncated"])
        rev_a = str(d0["a"]["rev"])
        rev_b = str(d0["b"]["rev"])
        self.assertTrue(rev_a.startswith("v1:file:"))
        self.assertTrue(rev_b.startswith("v1:file:"))

        s_sl, _, d_sl = self.json_request(
            "GET",
            f"/_tfb/api/diff?a=/big_a.txt&b=/big_b.txt&slice_a=10:20&slice_b=10:20&rev_a={quote(rev_a, safe='')}&rev_b={quote(rev_b, safe='')}",
        )
        self.assertEqual(s_sl, 200, f"unchanged >1 MB gap slice returned {s_sl}: {d_sl}")
        self.assertEqual(len(d_sl["rows"]), 10)

        # Mutating big_b.txt must invalidate old rev_b -> 409 file_changed
        lines_b[1] = "row 000001 MUTATED_B " + ("x" * 100)
        big_b.write_text("\n".join(lines_b) + "\n", encoding="utf-8")
        s_409b, _, d_409b = self.json_request(
            "GET",
            f"/_tfb/api/diff?a=/big_a.txt&b=/big_b.txt&slice_a=10:20&slice_b=10:20&rev_a={quote(rev_a, safe='')}&rev_b={quote(rev_b, safe='')}",
        )
        self.assertEqual(s_409b, 409)
        self.assertEqual(d_409b.get("code"), "file_changed")

        # Refresh rev_b, then mutate big_a.txt -> 409 file_changed on old rev_a
        s1, _, d1 = self.json_request("GET", "/_tfb/api/diff?a=/big_a.txt&b=/big_b.txt")
        self.assertEqual(s1, 200)
        rev_b2 = str(d1["b"]["rev"])
        lines[1] = "row 000001 MUTATED_A " + ("x" * 100)
        big_a.write_text("\n".join(lines) + "\n", encoding="utf-8")
        s_409a, _, d_409a = self.json_request(
            "GET",
            f"/_tfb/api/diff?a=/big_a.txt&b=/big_b.txt&slice_a=10:20&slice_b=10:20&rev_a={quote(rev_a, safe='')}&rev_b={quote(rev_b2, safe='')}",
        )
        self.assertEqual(s_409a, 409)
        self.assertEqual(d_409a.get("code"), "file_changed")

    def test_v225_wave1b_a01_save_requires_full_edit_content_rev_and_blocks_non_editable(self) -> None:
        # 1. Truncated 768 KiB file: preview emits metadata rev (6 colons) + weak ETag, never 7-colon content rev.
        big_text = "0123456789abcdef" * 49152  # 786,432 B
        big_f = self.root / "a01_768k.txt"
        big_f.write_bytes(big_text.encode("utf-8"))

        for extra in ("", "&tail=1", "&snippet=1"):
            st_p, _h, pv = self.json_request("GET", f"/_tfb/api/text?path=/a01_768k.txt{extra}")
            self.assertEqual(st_p, 200, extra)
            self.assertFalse(pv["editable"], extra)
            self.assertTrue(str(pv["etag"]).startswith('W/"'), f"{extra}: {pv['etag']}")
            self.assertNotEqual(str(pv["rev"]).count(":"), 7, f"{extra} leaked 7-colon content rev: {pv['rev']}")

            st_sv, _h, d_sv = self.json_request(
                "POST",
                "/_tfb/api/save",
                {"path": "/a01_768k.txt", "content": str(pv["content"]) + "X", "expected_rev": pv["rev"]},
            )
            self.assertEqual(st_sv, 409, f"{extra}: {d_sv}")
            self.assertEqual(d_sv.get("code"), "conflict")
            self.assertEqual(d_sv.get("reason"), "edit_baseline_required")
            self.assertEqual(big_f.read_bytes(), big_text.encode("utf-8"))

        # Full edit baseline (7-colon content rev) authorizes intentional shortening and deliberate empty save.
        edit_rev = self._edit_rev("/a01_768k.txt")
        self.assertEqual(edit_rev.count(":"), 7)
        st_sh, _h, d_sh = self.json_request(
            "POST",
            "/_tfb/api/save",
            {"path": "/a01_768k.txt", "content": "shortened", "expected_rev": edit_rev},
        )
        self.assertEqual(st_sh, 200, d_sh)
        self.assertEqual(big_f.read_bytes(), b"shortened")
        st_em, _h, d_em = self.json_request(
            "POST",
            "/_tfb/api/save",
            {"path": "/a01_768k.txt", "content": "", "expected_rev": d_sh["rev"]},
        )
        self.assertEqual(st_em, 200, d_em)
        self.assertEqual(big_f.read_bytes(), b"")

        # 2. Non-editable states never emit 7-colon content rev; direct save rejects binary/lossy (400) & mixed EOL (409).
        bin_f = self.root / "a01_bin.dat"
        bin_f.write_bytes(b"\x00\x01\x02binary")
        lossy_f = self.root / "a01_lossy.txt"
        lossy_f.write_bytes((b"x" * 9000) + b"\xff\xfe")
        mixed_f = self.root / "a01_mixed.txt"
        mixed_f.write_bytes(b"a\r\nb\nc\n")
        sym_f = self.root / "a01_sym.txt"
        sym_f.symlink_to(big_f)
        over_f = self.root / "a01_over.txt"
        over_f.write_bytes(b"Z" * (2 * 1024 * 1024 + 5))

        for rel in ("/a01_bin.dat", "/a01_lossy.txt", "/a01_mixed.txt", "/a01_sym.txt", "/a01_over.txt"):
            pv = self.json_request("GET", f"/_tfb/api/text?path={rel}")[2]
            self.assertFalse(pv["editable"], rel)
            self.assertFalse(
                str(pv["rev"]).startswith("v1:file:") and str(pv["rev"]).count(":") == 7,
                f"{rel} leaked content rev: {pv['rev']}",
            )
            if rel == "/a01_sym.txt":
                self.assertTrue(str(pv["rev"]).startswith("v1:symlink:"), pv["rev"])
                st_sym_sv, _h, d_sym_sv = self.json_request(
                    "POST", "/_tfb/api/save", {"path": rel, "content": "nope", "expected_rev": pv["rev"]}
                )
                self.assertEqual(st_sym_sv, 403, d_sym_sv)
                self.assertEqual(d_sym_sv.get("code"), "symlink_edit_blocked")
        self.assertTrue(str(self.json_request("GET", "/_tfb/api/text?path=/a01_over.txt")[2]["etag"]).startswith('W/"'))

        # A16: ASCII prefix > max_preview_bytes with invalid UTF-8 tail reports can_load_full_edit=True, mode=edit returns 400.
        late_lossy = self.root / "a16_late_lossy.txt"
        late_lossy.write_bytes((b"a" * (self.config.max_preview_bytes + 64)) + b"\xff\xfe")
        pv_ll = self.json_request("GET", "/_tfb/api/text?path=/a16_late_lossy.txt")[2]
        self.assertTrue(pv_ll["truncated"])
        self.assertFalse(pv_ll["editable"])
        self.assertTrue(pv_ll["can_load_full_edit"])
        st_lle, _h, d_lle = self.json_request("GET", "/_tfb/api/text?path=/a16_late_lossy.txt&mode=edit")
        self.assertEqual(st_lle, 400)
        self.assertEqual(d_lle.get("code"), "not_utf8_editable")

        # Direct save refuses binary, lossy, and mixed EOL even with a valid 7-colon content rev.
        for fp, exp_st, exp_code in (
            (bin_f, 400, "not_utf8_editable"),
            (lossy_f, 400, "not_utf8_editable"),
            (mixed_f, 409, "mixed_eol"),
        ):
            orig_bytes = fp.read_bytes()
            chk_rev = self.json_request("GET", f"/_tfb/api/checksum?path=/{fp.name}")[2]["rev"]
            st_bad, _h, d_bad = self.json_request(
                "POST", "/_tfb/api/save", {"path": f"/{fp.name}", "content": "overwrite", "expected_rev": chk_rev}
            )
            self.assertEqual(st_bad, exp_st, f"{fp.name}: {d_bad}")
            self.assertEqual(d_bad.get("code"), exp_code)
            self.assertEqual(fp.read_bytes(), orig_bytes)

        # Read-only preview omits 7-colon content rev
        small = self.root / "a01_ro.txt"
        small.write_text("hello\n", encoding="utf-8")
        self.config.read_only = True
        try:
            pv_ro = self.json_request("GET", "/_tfb/api/text?path=/a01_ro.txt")[2]
            self.assertFalse(pv_ro["editable"])
            self.assertEqual(pv_ro["edit_blocked_reason"], "read_only")
            self.assertNotEqual(str(pv_ro["rev"]).count(":"), 7)
        finally:
            self.config.read_only = False

        # Coarse-timestamp volume rejects both 6-colon metadata rev and 8-colon coarse entry rev on save
        small_entry = self._entry_spec("/a01_ro.txt")
        small_sha = hashlib.sha256(small.read_bytes()).hexdigest()
        coarse_rev = BUNDLE.make_coarse_entry_rev(small.lstat(), small_sha)
        with mock.patch.object(BUNDLE, "_fs_is_coarse_timestamp_dev", return_value=True):
            for bad_rev in (small_entry["rev"], coarse_rev):
                st_c, _h, d_c = self.json_request(
                    "POST", "/_tfb/api/save", {"path": "/a01_ro.txt", "content": "nope", "expected_rev": bad_rev}
                )
                self.assertEqual(st_c, 409, f"bad_rev={bad_rev}: {d_c}")
                self.assertEqual(d_c.get("reason"), "edit_baseline_required")
                self.assertEqual(small.read_text(encoding="utf-8"), "hello\n")
            good_rev = self._edit_rev("/a01_ro.txt")
            st_ok, _h, d_ok = self.json_request(
                "POST", "/_tfb/api/save", {"path": "/a01_ro.txt", "content": "ok\n", "expected_rev": good_rev}
            )
            self.assertEqual(st_ok, 200, d_ok)
            self.assertEqual(small.read_text(encoding="utf-8"), "ok\n")

    def test_v225_wave1b_a16_whitespace_rejection_and_quoted_etag_not_revision(self) -> None:
        doc = self.root / "etag_doc.txt"
        doc.write_text("original", encoding="utf-8")
        dst = self.root / "etag_dst"
        dst.mkdir()
        dst_id = self._dir_id("/etag_dst")
        spec = self._entry_spec("/etag_doc.txt")

        # 1. mkdir, rename, and legacy ?action=rename reject leading/trailing whitespace with 400
        for bad_name in (" lead", "trail ", " both ", "\ttab", "nl\n", "   "):
            s_mk, _h, _d = self.json_request("POST", "/_tfb/api/mkdir", {"path": "/", "name": bad_name})
            self.assertEqual(s_mk, 400, f"mkdir accepted {bad_name!r}")
            s_rn, _h, _d = self.json_request(
                "POST",
                "/_tfb/api/rename",
                {"path": "/etag_doc.txt", "new_name": bad_name, "expected_rev": spec["rev"], "expected_kind": "file"},
            )
            self.assertEqual(s_rn, 400, f"rename accepted {bad_name!r}")
            s_lr, _h, _d = self.json_request(
                "POST",
                "/etag_doc.txt?action=rename",
                f"name={quote(bad_name, safe='')}&expected_rev={quote(spec['rev'], safe='')}&expected_kind=file",
                {"Content-Type": "application/x-www-form-urlencoded"},
            )
            self.assertEqual(s_lr, 400, f"legacy rename accepted {bad_name!r}")
        self.assertTrue(doc.exists())
        self.assertEqual(doc.read_text(encoding="utf-8"), "original")

        # 2. Strong "..." and weak W/"..." download ETags rejected with 409 etag_not_revision on all write endpoints
        strong_etag = self.request("GET", "/_tfb/download/etag_doc.txt")[1]["etag"]
        weak_etag = f"W/{strong_etag}"
        form_hdr = {"Content-Type": "application/x-www-form-urlencoded"}
        for tag in (strong_etag, weak_etag):
            cases = (
                ("save body", "/_tfb/api/save", {"path": "/etag_doc.txt", "content": "x", "expected_rev": tag}, {}),
                ("save If-Match", "/_tfb/api/save", {"path": "/etag_doc.txt", "content": "x"}, {"If-Match": tag}),
                ("rename body", "/_tfb/api/rename", {"path": "/etag_doc.txt", "new_name": "n.txt", "expected_rev": tag, "expected_kind": "file"}, {}),
                ("rename If-Match", "/_tfb/api/rename", {"path": "/etag_doc.txt", "new_name": "n.txt", "expected_kind": "file"}, {"If-Match": tag}),
                ("legacy rename", "/etag_doc.txt?action=rename", f"name=n.txt&expected_rev={quote(tag, safe='')}&expected_kind=file", form_hdr),
                ("move", "/_tfb/api/move", {"sources": ["/etag_doc.txt"], "destination": "/etag_dst", "expected": {"/etag_doc.txt": {"kind": "file", "rev": tag}}, "expected_dest_id": dst_id}, {}),
                ("copy", "/_tfb/api/copy", {"sources": ["/etag_doc.txt"], "destination": "/etag_dst", "expected": {"/etag_doc.txt": {"kind": "file", "rev": tag}}, "expected_dest_id": dst_id}, {}),
                ("delete", "/_tfb/api/delete", {"paths": ["/etag_doc.txt"], "expected": {"/etag_doc.txt": {"kind": "file", "rev": tag}}}, {}),
                ("legacy delete", f"/etag_doc.txt?action=delete&expected_rev={quote(tag, safe='')}&expected_kind=file", b"", {}),
            )
            for label, url, body, hdrs in cases:
                st, _h, d = self.json_request("POST", url, body, hdrs)
                self.assertEqual(st, 409, f"{label} tag={tag}: {d}")
                self.assertEqual(d.get("code"), "etag_not_revision", f"{label} tag={tag}: {d}")
        self.assertEqual(doc.read_text(encoding="utf-8"), "original")
        self.assertEqual(list(dst.iterdir()), [])

        # 3. Mismatched expected_kind with empty expected_rev returns 409 conflict before 428
        st_k, _h, d_k = self.json_request(
            "POST", "/_tfb/api/rename", {"path": "/etag_doc.txt", "new_name": "n.txt", "expected_kind": "dir"}
        )
        self.assertEqual(st_k, 409)
        self.assertEqual(d_k.get("code"), "conflict")

    def test_v225_wave1b_c07_dir_id_binding_move_copy_and_literal_percent_breadcrumbs(self) -> None:
        pct_parent = self.root / "dir%20one"
        pct_child = pct_parent / "sub%25two"
        pct_child.mkdir(parents=True)
        src = self.root / "c07_src.txt"
        src.write_text("payload", encoding="utf-8")
        broken_sym = self.root / "broken_dir_link"
        broken_sym.symlink_to(self.root / "missing_dir")
        dir_sym = self.root / "valid_dir_link"
        dir_sym.symlink_to(pct_parent)

        s_lst, _h, d_lst = self.json_request("GET", f"/_tfb/api/list?path={quote('/dir%20one/sub%25two', safe='')}")
        self.assertEqual(s_lst, 200, d_lst)
        self.assertEqual(d_lst["dir_id"], BUNDLE.make_dir_id(pct_child))
        self.assertEqual(d_lst["parent_dir_id"], BUNDLE.make_dir_id(pct_parent))
        b_ids = d_lst["breadcrumb_dir_ids"]
        self.assertEqual(b_ids.get("/"), BUNDLE.make_dir_id(self.root))
        self.assertEqual(b_ids.get("/dir%20one"), BUNDLE.make_dir_id(pct_parent))
        self.assertEqual(b_ids.get("/dir%20one/sub%25two"), BUNDLE.make_dir_id(pct_child))

        root_entries = {e["name"]: e for e in self.json_request("GET", "/_tfb/api/list?path=/")[2]["entries"]}
        self.assertEqual(root_entries["dir%20one"]["dir_id"], BUNDLE.make_dir_id(pct_parent))
        self.assertEqual(root_entries["valid_dir_link"]["dir_id"], BUNDLE.make_dir_id(pct_parent))
        self.assertIsNone(root_entries["c07_src.txt"]["dir_id"])
        self.assertIsNone(root_entries["broken_dir_link"]["dir_id"])

        # Adding an ordinary child keeps dir_id valid for copy and move
        dst = self.root / "c07_dst"
        dst.mkdir()
        orig_dst_id = self._dir_id("/c07_dst")
        (dst / "new_sibling.txt").write_text("hi", encoding="utf-8")
        src_spec = self._entry_spec("/c07_src.txt")
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/c07_src.txt"], "destination": "/c07_dst", "expected": {"/c07_src.txt": src_spec}, "expected_dest_id": orig_dst_id},
            )[0],
            200,
        )
        # Replacing destination folder rejects both copy and move with 409 dest_changed
        dst.rename(self.root / "c07_dst_old")
        dst.mkdir()
        new_dst_id = self._dir_id("/c07_dst")
        self.assertNotEqual(new_dst_id, orig_dst_id)
        for op in ("copy", "move"):
            st_dc, _h, d_dc = self.json_request(
                "POST",
                f"/_tfb/api/{op}",
                {"sources": ["/c07_src.txt"], "destination": "/c07_dst", "expected": {"/c07_src.txt": src_spec}, "expected_dest_id": orig_dst_id},
            )
            self.assertEqual(st_dc, 409, f"{op}: {d_dc}")
            self.assertEqual(d_dc.get("code"), "dest_changed")
            self.assertEqual(d_dc.get("current_dest_id"), new_dst_id)
        self.assertTrue(src.exists())
        self.assertEqual(list(dst.iterdir()), [])

        # Replacing ancestor folder rejects copy/move into nested child with 409 dest_changed
        anc = self.root / "anc"
        (anc / "leaf").mkdir(parents=True)
        leaf_id = self._dir_id("/anc/leaf")
        anc.rename(self.root / "anc_old")
        (anc / "leaf").mkdir(parents=True)
        st_anc, _h, d_anc = self.json_request(
            "POST",
            "/_tfb/api/move",
            {"sources": ["/c07_src.txt"], "destination": "/anc/leaf", "expected": {"/c07_src.txt": src_spec}, "expected_dest_id": leaf_id},
        )
        self.assertEqual(st_anc, 409, d_anc)
        self.assertEqual(d_anc.get("code"), "dest_changed")
        self.assertTrue(src.exists())
        self.assertEqual(list((anc / "leaf").iterdir()), [])

    def test_v225_wave1b_c05_copy_source_preconditions_before_tree_scan_and_mid_batch(self) -> None:
        dst = self.root / "c05_dst"
        dst.mkdir()
        dst_id = self._dir_id("/c05_dst")

        # 1. File replaced by directory containing a FIFO: MUST return 409 conflict before tree scan (never 400).
        f_fifo = self.root / "swap_fifo"
        f_fifo.write_text("file-orig", encoding="utf-8")
        spec_fifo = self._entry_spec("/swap_fifo")
        f_fifo.unlink()
        f_fifo.mkdir()
        os.mkfifo(f_fifo / "pipe")
        st_ff, _h, d_ff = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {"sources": ["/swap_fifo"], "destination": "/c05_dst", "expected": {"/swap_fifo": spec_fifo}, "expected_dest_id": dst_id},
        )
        self.assertEqual(st_ff, 409, d_ff)
        self.assertEqual(d_ff.get("code"), "conflict")
        self.assertEqual(d_ff.get("current_kind"), "dir")

        # 2. File replaced by directory containing unreadable 0o000 subdir: MUST return 409 conflict before scan (never 403).
        f_lock = self.root / "swap_lock"
        f_lock.write_text("file-orig", encoding="utf-8")
        spec_lock = self._entry_spec("/swap_lock")
        f_lock.unlink()
        (f_lock / "locked").mkdir(parents=True)
        os.chmod(f_lock / "locked", 0o000)
        self.addCleanup(lambda: os.chmod(f_lock / "locked", 0o755) if (f_lock / "locked").exists() else None)
        st_fl, _h, d_fl = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {"sources": ["/swap_lock"], "destination": "/c05_dst", "expected": {"/swap_lock": spec_lock}, "expected_dest_id": dst_id},
        )
        self.assertEqual(st_fl, 409, d_fl)
        self.assertEqual(d_fl.get("code"), "conflict")
        self.assertEqual(d_fl.get("current_kind"), "dir")

        # 3. Dir -> file swap and file edit swap return 409
        d_swap = self.root / "dir_to_file"
        d_swap.mkdir()
        spec_dir = self._entry_spec("/dir_to_file")
        d_swap.rmdir()
        d_swap.write_text("now-file", encoding="utf-8")
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/dir_to_file"], "destination": "/c05_dst", "expected": {"/dir_to_file": spec_dir}, "expected_dest_id": dst_id},
            )[0],
            409,
        )

        # 4. Deterministic 3-item mid-batch copy: item 2 source swap and dest swap -> [completed, conflict, unattempted]
        c1, c2, c3 = self.root / "cb1.txt", self.root / "cb2.txt", self.root / "cb3.txt"
        for p in (c1, c2, c3):
            p.write_text(p.name, encoding="utf-8")
        exp3 = {f"/{p.name}": self._entry_spec(f"/{p.name}") for p in (c1, c2, c3)}
        real_pub = BUNDLE.publish_file_no_clobber
        swapped = {"done": False}

        def _swap_cb2_after_cb1(tmp_p: Path, dst_p: Path, conflict: str = "rename"):
            out = real_pub(tmp_p, dst_p, conflict=conflict)
            if dst_p.name == "cb1.txt" and not swapped["done"]:
                swapped["done"] = True
                c2.unlink()
                c2.mkdir()
                (c2 / "precious.txt").write_text("untouched", encoding="utf-8")
            return out

        with mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=_swap_cb2_after_cb1):
            st_mb, _h, d_mb = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/cb1.txt", "/cb2.txt", "/cb3.txt"], "destination": "/c05_dst", "expected": exp3, "expected_dest_id": dst_id},
            )
        self.assertEqual(st_mb, 409, d_mb)
        self.assertEqual([r["status"] for r in d_mb["results"]], ["completed", "conflict", "unattempted"])
        self.assertTrue((dst / "cb1.txt").exists())
        self.assertFalse((dst / "cb2.txt").exists())
        self.assertFalse((dst / "cb3.txt").exists())
        self.assertEqual((c2 / "precious.txt").read_text(encoding="utf-8"), "untouched")

        # Mid-batch destination directory swap
        d_dest2 = self.root / "c05_dst2"
        d_dest2.mkdir()
        dst2_id = self._dir_id("/c05_dst2")
        s1, s2, s3 = self.root / "ds1.txt", self.root / "ds2.txt", self.root / "ds3.txt"
        for p in (s1, s2, s3):
            p.write_text(p.name, encoding="utf-8")
        exp_s = {f"/{p.name}": self._entry_spec(f"/{p.name}") for p in (s1, s2, s3)}
        dst_swapped = {"done": False}

        def _swap_dst2_after_s1(tmp_p: Path, dst_p: Path, conflict: str = "rename"):
            out = real_pub(tmp_p, dst_p, conflict=conflict)
            if dst_p.name == "ds1.txt" and not dst_swapped["done"]:
                dst_swapped["done"] = True
                d_dest2.rename(self.root / "c05_dst2_old")
                d_dest2.mkdir()
            return out

        with mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=_swap_dst2_after_s1):
            st_ds, _h, d_ds = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/ds1.txt", "/ds2.txt", "/ds3.txt"], "destination": "/c05_dst2", "expected": exp_s, "expected_dest_id": dst2_id},
            )
        self.assertEqual(st_ds, 409, d_ds)
        self.assertEqual(d_ds.get("code"), "dest_changed")
        self.assertEqual([r["status"] for r in d_ds["results"]], ["completed", "conflict", "unattempted"])
        self.assertEqual(list(d_dest2.iterdir()), [])
        self.assertTrue((self.root / "c05_dst2_old" / "ds1.txt").exists())

    def test_v225_wave1b_a02_real_external_inplace_writer_during_save(self) -> None:
        import threading
        import time

        size = 1_900_000
        orig_text = "O" * size
        ext_text = "EXTERNAL" + ("E" * (size - 8))
        draft_text = "DRAFT___" + ("D" * (size - 8))
        target = self.root / "a02_live.txt"
        target.write_text(orig_text, encoding="utf-8")
        st0 = target.lstat()

        # 1. Unmodified-server real external writer watching for .tfb-tmp-* staging file.
        edit_rev = self._edit_rev("/a02_live.txt")
        writer_state = {"wrote_before_replace": False, "done": False}
        stop_watch = threading.Event()

        def _external_writer() -> None:
            while not stop_watch.is_set():
                if any(e.name.startswith(".tfb-tmp-") for e in os.scandir(self.root)):
                    with open(target, "r+b") as f_rw:
                        if os.fstat(f_rw.fileno()).st_ino == st0.st_ino:
                            f_rw.write(ext_text.encode("utf-8"))
                            f_rw.flush()
                            os.utime(target, ns=(st0.st_atime_ns, st0.st_mtime_ns))
                            writer_state["wrote_before_replace"] = True
                    writer_state["done"] = True
                    return
                time.sleep(0.0005)

        wt = threading.Thread(target=_external_writer, daemon=True)
        wt.start()
        st_live, _h, _d_live = self.json_request(
            "POST",
            "/_tfb/api/save",
            {"path": "/a02_live.txt", "content": draft_text, "expected_rev": edit_rev},
        )
        stop_watch.set()
        wt.join(timeout=3.0)
        if writer_state["wrote_before_replace"]:
            # If the external write happened before os.replace(), server MUST NOT have silently overwritten it unless uncooperative window.
            self.assertIn(st_live, (200, 409))
            if st_live == 409:
                self.assertEqual(target.read_text(encoding="utf-8"), ext_text)
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()))

        # 2. Deterministic barrier right after staging fsync (same-length write + restored timestamps).
        target.write_text(orig_text, encoding="utf-8")
        st1 = target.lstat()
        rev1 = self._edit_rev("/a02_live.txt")
        real_fsync = BUNDLE.fsync_file_and_parent
        injected = {"done": False}

        def _inject_inplace_after_stage(fd: int, parent: Path):
            real_fsync(fd, parent)
            if parent == self.root and not injected["done"]:
                injected["done"] = True
                with open(target, "r+b") as f_rw:
                    f_rw.write(ext_text.encode("utf-8"))
                    f_rw.flush()
                os.utime(target, ns=(st1.st_atime_ns, st1.st_mtime_ns))

        with mock.patch.object(BUNDLE, "fsync_file_and_parent", side_effect=_inject_inplace_after_stage):
            st_det, _h, d_det = self.json_request(
                "POST",
                "/_tfb/api/save",
                {"path": "/a02_live.txt", "content": draft_text, "expected_rev": rev1},
            )
        self.assertTrue(injected["done"])
        self.assertEqual(st_det, 409, d_det)
        self.assertEqual(d_det.get("code"), "conflict")
        self.assertEqual(target.read_text(encoding="utf-8"), ext_text)
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()))

        # 3. Two concurrent TFB saves serialize cleanly: exactly one 200 and one 409.
        rev2 = self._edit_rev("/a02_live.txt")
        barrier = threading.Barrier(2)
        outcomes: list[int] = []
        lock = threading.Lock()

        def _save_worker(payload_str: str) -> None:
            barrier.wait(timeout=5.0)
            st_w, _h, _d = self.json_request(
                "POST", "/_tfb/api/save", {"path": "/a02_live.txt", "content": payload_str, "expected_rev": rev2}
            )
            with lock:
                outcomes.append(st_w)

        t1 = threading.Thread(target=_save_worker, args=("WINNER_A",))
        t2 = threading.Thread(target=_save_worker, args=("WINNER_B",))
        t1.start()
        t2.start()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
        self.assertEqual(sorted(outcomes), [200, 409])
        self.assertIn(target.read_text(encoding="utf-8"), ("WINNER_A", "WINNER_B"))

    def test_v225_wave1b_a04_real_concurrent_batch_move_and_3_item_barrier(self) -> None:
        import threading
        import time

        src_dir = self.root / "a04_src"
        dst_dir = self.root / "a04_dst"
        src_dir.mkdir()
        dst_dir.mkdir()
        dst_id = self._dir_id("/a04_dst")

        # 1. Unmodified-server 240-item batch move with external writer swapping last file for a non-empty dir.
        sources: list[str] = []
        for idx in range(240):
            fp = src_dir / f"f_{idx:03d}.txt"
            fp.write_text(f"payload-{idx}", encoding="utf-8")
            sources.append(f"/a04_src/{fp.name}")
        lst = self.json_request("GET", "/_tfb/api/list?path=/a04_src")[2]["entries"]
        expected = {f"/a04_src/{e['name']}": {"kind": e["kind"], "rev": e["rev"]} for e in lst}
        last_src = src_dir / "f_239.txt"
        last_saved = self.root / "a04_orig_239.txt"
        swapped_real = {"done": False}
        stop_ev = threading.Event()

        def _swap_last_on_first_move() -> None:
            while not stop_ev.is_set():
                if any(dst_dir.iterdir()):
                    try:
                        last_src.rename(last_saved)
                        last_src.mkdir()
                        (last_src / "precious.txt").write_text("do-not-move", encoding="utf-8")
                        swapped_real["done"] = True
                    except FileNotFoundError:
                        swapped_real["done"] = False
                    return
                time.sleep(0.0005)

        wt = threading.Thread(target=_swap_last_on_first_move, daemon=True)
        wt.start()
        st_real, _h, d_real = self.json_request(
            "POST",
            "/_tfb/api/move",
            {"sources": sources, "destination": "/a04_dst", "expected": expected, "expected_dest_id": dst_id},
        )
        stop_ev.set()
        wt.join(timeout=3.0)
        if swapped_real["done"]:
            self.assertFalse((dst_dir / "f_239.txt").is_dir(), "A04: replacement directory was moved!")
            self.assertEqual((last_src / "precious.txt").read_text(encoding="utf-8"), "do-not-move")
            self.assertEqual(last_saved.read_text(encoding="utf-8"), "payload-239")
            self.assertEqual(st_real, 409, d_real)

        # 2. Deterministic 3-item barrier tests: dir swap, same-kind file edit, and dest dir swap.
        for mode in ("dir_swap", "same_kind_edit", "dest_swap"):
            s_d = self.root / f"a04_{mode}_s"
            d_d = self.root / f"a04_{mode}_d"
            s_d.mkdir()
            d_d.mkdir()
            d_id = self._dir_id(f"/a04_{mode}_d")
            f1, f2, f3 = s_d / "i1.txt", s_d / "i2.txt", s_d / "i3.txt"
            for f in (f1, f2, f3):
                f.write_text(f.name, encoding="utf-8")
            exp_m = {f"/a04_{mode}_s/{f.name}": self._entry_spec(f"/a04_{mode}_s/{f.name}") for f in (f1, f2, f3)}
            real_move = BUNDLE.move_entry_no_clobber
            did = {"v": False}

            def _after_i1(src_p: Path, dst_p: Path, _mode=mode, _f1=f1, _f2=f2, _dd=d_d, _did=did):
                real_move(src_p, dst_p)
                if src_p == _f1 and not _did["v"]:
                    _did["v"] = True
                    if _mode == "dir_swap":
                        _f2.unlink()
                        _f2.mkdir()
                        (_f2 / "precious.txt").write_text("keep", encoding="utf-8")
                    elif _mode == "same_kind_edit":
                        _f2.write_text("edited-mid-batch", encoding="utf-8")
                    else:
                        _dd.rename(self.root / f"a04_{_mode}_d_old")
                        _dd.mkdir()

            with mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=_after_i1):
                st_b, _h, d_b = self.json_request(
                    "POST",
                    "/_tfb/api/move",
                    {
                        "sources": [f"/a04_{mode}_s/i1.txt", f"/a04_{mode}_s/i2.txt", f"/a04_{mode}_s/i3.txt"],
                        "destination": f"/a04_{mode}_d",
                        "expected": exp_m,
                        "expected_dest_id": d_id,
                    },
                )
            self.assertEqual(st_b, 409, f"{mode}: {d_b}")
            self.assertEqual([r["status"] for r in d_b["results"]], ["completed", "conflict", "unattempted"], mode)
            if mode == "dir_swap":
                self.assertEqual((f2 / "precious.txt").read_text(encoding="utf-8"), "keep")
            elif mode == "same_kind_edit":
                self.assertEqual(f2.read_text(encoding="utf-8"), "edited-mid-batch")
            else:
                self.assertEqual(d_b.get("code"), "dest_changed")
                self.assertEqual(list(d_d.iterdir()), [])
                self.assertTrue(f2.exists())
            self.assertTrue(f3.exists())

    def test_v225_wave1b_a13_recursive_delete_scope_and_file_to_dir_guard(self) -> None:
        # (a) Nested descendant added after listing leaves a13_dir's own lstat unchanged -> 200 recursive delete
        folder = self.root / "a13_dir"
        nested = folder / "nested"
        nested.mkdir(parents=True)
        (nested / "old.txt").write_text("old", encoding="utf-8")
        spec_dir = self._entry_spec("/a13_dir")
        (nested / "added_later.txt").write_text("new", encoding="utf-8")
        st_del, _h, d_del = self.json_request(
            "POST", "/_tfb/api/delete", {"paths": ["/a13_dir"], "expected": {"/a13_dir": spec_dir}}
        )
        self.assertEqual(st_del, 200, d_del)
        self.assertFalse(folder.exists())

        # (b) Direct child added after listing updates a13_direct's own mtime/rev -> 409 preserving both
        direct_dir = self.root / "a13_direct"
        direct_dir.mkdir()
        (direct_dir / "old.txt").write_text("old", encoding="utf-8")
        spec_direct = self._entry_spec("/a13_direct")
        (direct_dir / "direct_late.txt").write_text("late", encoding="utf-8")
        st_dir_c, _h, d_dir_c = self.json_request(
            "POST", "/_tfb/api/delete", {"paths": ["/a13_direct"], "expected": {"/a13_direct": spec_direct}}
        )
        self.assertEqual(st_dir_c, 409, d_dir_c)
        self.assertTrue((direct_dir / "direct_late.txt").exists())

        # File replaced by dir returns 409 preserving replacement tree
        victim = self.root / "a13_victim"
        victim.write_text("file", encoding="utf-8")
        spec_file = self._entry_spec("/a13_victim")
        victim.unlink()
        victim.mkdir()
        (victim / "keep.txt").write_text("keep", encoding="utf-8")
        st_v, _h, d_v = self.json_request(
            "POST", "/_tfb/api/delete", {"paths": ["/a13_victim"], "expected": {"/a13_victim": spec_file}}
        )
        self.assertEqual(st_v, 409, d_v)
        self.assertEqual((victim / "keep.txt").read_text(encoding="utf-8"), "keep")

    def test_v225_wave1b_c01_coarse_timestamp_mutations_and_readonly_no_probe(self) -> None:
        # 1. --read-only (allow_probe=False) creates zero probe files during list, search, text, and diff
        ro_file = self.root / "c01_ro.txt"
        ro_file.write_text("alpha\n", encoding="utf-8")
        ro_file2 = self.root / "c01_ro2.txt"
        ro_file2.write_text("beta\n", encoding="utf-8")
        dev = self.root.stat().st_dev
        with BUNDLE._FS_COARSE_TS_GUARD:
            saved_ts = dict(BUNDLE._FS_COARSE_TS_CACHE)
            BUNDLE._FS_COARSE_TS_CACHE.pop(dev, None)
        self.config.read_only = True
        try:
            with mock.patch.object(os, "open", wraps=os.open) as open_spy:
                self.assertEqual(self.json_request("GET", "/_tfb/api/list?path=/")[0], 200)
                self.assertEqual(self.json_request("GET", "/_tfb/api/search?path=/&q=c01")[0], 200)
                self.assertEqual(self.json_request("GET", "/_tfb/api/text?path=/c01_ro.txt")[0], 200)
                self.assertEqual(self.json_request("GET", "/_tfb/api/diff?a=/c01_ro.txt&b=/c01_ro2.txt")[0], 200)
                probe_opens = [
                    str(c.args[0]) for c in open_spy.call_args_list if c.args and ".tfb-tmp-ts-" in str(c.args[0])
                ]
            self.assertEqual(probe_opens, [], f"read-only read endpoint created probe file(s): {probe_opens}")
            self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()))
        finally:
            self.config.read_only = False
            with BUNDLE._FS_COARSE_TS_GUARD:
                BUNDLE._FS_COARSE_TS_CACHE.clear()
                BUNDLE._FS_COARSE_TS_CACHE.update(saved_ts)

        # 2. Coarse-timestamp <= 2 MiB: api/list returns coarse_timestamp=True and 8-colon rev; stale edit rejects all mutations.
        dst = self.root / "c01_dst"
        dst.mkdir()
        dst_id = self._dir_id("/c01_dst")
        small = self.root / "c01_small.txt"
        small.write_bytes(b"AAhello")
        st0 = small.lstat()
        with mock.patch.object(BUNDLE, "_fs_is_coarse_timestamp_dev", return_value=True):
            lst_c = self.json_request("GET", "/_tfb/api/list?path=/")[2]["entries"]
            ent = next(e for e in lst_c if e["name"] == "c01_small.txt")
            self.assertTrue(ent["coarse_timestamp"])
            self.assertEqual(str(ent["rev"]).count(":"), 8)
            self.assertIn(":h:", str(ent["rev"]))
            stale_spec = {"kind": "file", "rev": str(ent["rev"])}
            edit_rev = self._edit_rev("/c01_small.txt")

            with open(small, "r+b") as f_rw:
                f_rw.write(b"BB")
            os.utime(small, ns=(st0.st_atime_ns, st0.st_mtime_ns))

            for label, url, body in (
                ("delete", "/_tfb/api/delete", {"paths": ["/c01_small.txt"], "expected": {"/c01_small.txt": stale_spec}}),
                ("rename", "/_tfb/api/rename", {"path": "/c01_small.txt", "new_name": "renamed.txt", "expected_rev": stale_spec["rev"], "expected_kind": "file"}),
                ("move", "/_tfb/api/move", {"sources": ["/c01_small.txt"], "destination": "/c01_dst", "expected": {"/c01_small.txt": stale_spec}, "expected_dest_id": dst_id}),
                ("copy", "/_tfb/api/copy", {"sources": ["/c01_small.txt"], "destination": "/c01_dst", "expected": {"/c01_small.txt": stale_spec}, "expected_dest_id": dst_id}),
                ("save", "/_tfb/api/save", {"path": "/c01_small.txt", "content": "CLOBBER", "expected_rev": edit_rev}),
            ):
                st_m, _h, d_m = self.json_request("POST", url, body)
                self.assertEqual(st_m, 409, f"coarse stale {label}: {d_m}")
                self.assertEqual(small.read_bytes(), b"BBhello", label)

        # 3. v2.3.1 coarse-timestamp > 2 MiB: matching 6-colon metadata rev succeeds without coarse_timestamp_unverifiable;
        # explicit 7-colon checksum rev still detects in-place content edits with restored mtime.
        big_del = self.root / "c01_big_meta.bin"
        big_del.write_bytes(b"M" * (2 * 1024 * 1024 + 16))
        big = self.root / "c01_big.bin"
        big.write_bytes(b"A" * (2 * 1024 * 1024 + 16))
        st_b0 = big.lstat()
        with mock.patch.object(BUNDLE, "_fs_is_coarse_timestamp_dev", return_value=True):
            meta_del_spec = self._entry_spec("/c01_big_meta.bin")
            self.assertEqual(str(meta_del_spec["rev"]).count(":"), 6)
            st_u, _h, d_u = self.json_request(
                "POST", "/_tfb/api/delete", {"paths": ["/c01_big_meta.bin"], "expected": {"/c01_big_meta.bin": meta_del_spec}}
            )
            self.assertEqual(st_u, 200, d_u)
            self.assertFalse(big_del.exists())

            meta_spec = self._entry_spec("/c01_big.bin")
            self.assertEqual(str(meta_spec["rev"]).count(":"), 6)
            chk_rev = self.json_request("GET", "/_tfb/api/checksum?path=/c01_big.bin")[2]["rev"]
            self.assertEqual(str(chk_rev).count(":"), 7)
            st_cp, _h, d_cp = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/c01_big.bin"], "destination": "/c01_dst", "expected": {"/c01_big.bin": {"kind": "file", "rev": chk_rev}}, "expected_dest_id": dst_id},
            )
            self.assertEqual(st_cp, 200, d_cp)

            with open(big, "r+b") as f_rw:
                f_rw.write(b"BB")
            os.utime(big, ns=(st_b0.st_atime_ns, st_b0.st_mtime_ns))
            st_del, _h, d_del = self.json_request(
                "POST",
                "/_tfb/api/delete",
                {"paths": ["/c01_big.bin"], "expected": {"/c01_big.bin": {"kind": "file", "rev": chk_rev}}},
            )
            self.assertEqual(st_del, 409, d_del)
            self.assertEqual(d_del.get("code"), "conflict")
            self.assertEqual(big.read_bytes()[:2], b"BB")

    def test_v225_wave1d_a01_strict_save_content_rev_all_volumes_and_sizes(self) -> None:
        small = self.root / "small.txt"
        small.write_bytes(b"hello world\n")
        empty = self.root / "empty.txt"
        empty.write_bytes(b"")

        for fp, orig_bytes in ((small, b"hello world\n"), (empty, b"")):
            rel = f"/{fp.name}"
            list_spec = self._entry_spec(rel)
            list_rev = list_spec["rev"]
            self.assertEqual(list_rev.count(":"), 6, f"{rel} expected 6-colon metadata rev on fine volume: {list_rev}")

            st_sn, _h, snip = self.json_request("GET", f"/_tfb/api/text?path={quote(rel, safe='')}&snippet=1")
            self.assertEqual(st_sn, 200, snip)
            self.assertFalse(snip["editable"], rel)
            snip_rev = str(snip["rev"])
            self.assertEqual(snip_rev.count(":"), 6, f"{rel} snippet leaked non-metadata rev: {snip_rev}")

            sha = hashlib.sha256(orig_bytes).hexdigest()
            coarse_rev = BUNDLE.make_coarse_entry_rev(fp.lstat(), sha)
            self.assertEqual(coarse_rev.count(":"), 8)

            # Non-7-colon tokens rejected via both body expected_rev and If-Match header
            for label, bad_rev in (
                ("list_6colon", list_rev),
                ("snippet_6colon", snip_rev),
                ("coarse_8colon", coarse_rev),
                ("dir_token", "v1:dir:1:2:3:4:5"),
                ("garbage", "not-a-rev"),
            ):
                for mode, payload, hdrs in (
                    ("body", {"path": rel, "content": "CLOBBER", "expected_rev": bad_rev}, {}),
                    ("if_match", {"path": rel, "content": "CLOBBER"}, {"If-Match": bad_rev}),
                ):
                    st, _h, d = self.json_request("POST", "/_tfb/api/save", payload, hdrs)
                    self.assertEqual(st, 409, f"{rel} {label} {mode}: {d}")
                    self.assertEqual(d.get("code"), "conflict", f"{rel} {label} {mode}: {d}")
                    self.assertEqual(d.get("reason"), "edit_baseline_required", f"{rel} {label} {mode}: {d}")
                    self.assertEqual(str(d.get("current_rev", "")).count(":"), 7, f"{rel} {label} {mode}: {d}")
                    self.assertEqual(fp.read_bytes(), orig_bytes, f"{rel} {label} {mode} mutated file")

            # Valid 7-colon shape with wrong digest returns conflict WITHOUT edit_baseline_required
            wrong_7 = BUNDLE.make_content_rev(fp.lstat(), "0" * 64)
            st_w7, _h, d_w7 = self.json_request(
                "POST", "/_tfb/api/save", {"path": rel, "content": "CLOBBER", "expected_rev": wrong_7}
            )
            self.assertEqual(st_w7, 409, d_w7)
            self.assertEqual(d_w7.get("code"), "conflict")
            self.assertIsNone(d_w7.get("reason"), d_w7)
            self.assertEqual(fp.read_bytes(), orig_bytes)

            # Quoted strong and weak ETags return etag_not_revision before edit_baseline_required
            strong_etag = self.request("GET", f"/_tfb/download/{fp.name}")[1]["etag"]
            weak_etag = f"W/{strong_etag}" if not strong_etag.startswith('W/"') else strong_etag
            for tag in (strong_etag, weak_etag):
                for mode, payload, hdrs in (
                    ("body", {"path": rel, "content": "CLOBBER", "expected_rev": tag}, {}),
                    ("if_match", {"path": rel, "content": "CLOBBER"}, {"If-Match": tag}),
                ):
                    st_e, _h, d_e = self.json_request("POST", "/_tfb/api/save", payload, hdrs)
                    self.assertEqual(st_e, 409, f"{rel} {tag} {mode}: {d_e}")
                    self.assertEqual(d_e.get("code"), "etag_not_revision", f"{rel} {tag} {mode}: {d_e}")
                    self.assertEqual(fp.read_bytes(), orig_bytes)

            # Missing and whitespace-only expected_rev return 428 precondition_required
            for bad_empty in (None, "", "   "):
                body_428: dict[str, object] = {"path": rel, "content": "CLOBBER"}
                if bad_empty is not None:
                    body_428["expected_rev"] = bad_empty
                st_428, _h, d_428 = self.json_request("POST", "/_tfb/api/save", body_428)
                self.assertEqual(st_428, 428, f"{rel} {bad_empty!r}: {d_428}")
                self.assertEqual(d_428.get("code"), "precondition_required")
                self.assertEqual(fp.read_bytes(), orig_bytes)

            # Positive controls: 7-colon edit rev via body, If-Match (omitted & blank body expected_rev), shortening, and empty save
            edit_rev = self._edit_rev(rel)
            self.assertEqual(edit_rev.count(":"), 7)
            st_ok1, _h, d_ok1 = self.json_request(
                "POST", "/_tfb/api/save", {"path": rel, "content": "longer-v1\n", "expected_rev": edit_rev}
            )
            self.assertEqual(st_ok1, 200, d_ok1)
            self.assertEqual(fp.read_bytes(), b"longer-v1\n")

            st_ok2, _h, d_ok2 = self.json_request(
                "POST", "/_tfb/api/save", {"path": rel, "content": "sh", "expected_rev": "   "}, {"If-Match": str(d_ok1["rev"])}
            )
            self.assertEqual(st_ok2, 200, d_ok2)
            self.assertEqual(fp.read_bytes(), b"sh")

            st_ok3, _h, d_ok3 = self.json_request(
                "POST", "/_tfb/api/save", {"path": rel, "content": ""}, {"If-Match": str(d_ok2["rev"])}
            )
            self.assertEqual(st_ok3, 200, d_ok3)
            self.assertEqual(fp.read_bytes(), b"")

    def test_v225_wave1d_strict_428_lock_rename_move_copy_delete_and_precedence(self) -> None:
        f1 = self.root / "f1.txt"
        f2 = self.root / "f2.txt"
        f1.write_text("one", encoding="utf-8")
        f2.write_text("two", encoding="utf-8")
        dir_a = self.root / "dir_a"
        dir_a.mkdir()
        (dir_a / "c.txt").write_text("child", encoding="utf-8")
        dst = self.root / "dst"
        dst.mkdir()
        other_dst = self.root / "other_dst"
        other_dst.mkdir()
        (other_dst / "f1.txt").write_text("collide", encoding="utf-8")

        f1_spec = self._entry_spec("/f1.txt")
        f2_spec = self._entry_spec("/f2.txt")
        root_id = self._dir_id("/")
        dst_id = self._dir_id("/dst")
        f1_etag = self.request("GET", "/_tfb/download/f1.txt")[1]["etag"]
        form_hdr = {"Content-Type": "application/x-www-form-urlencoded"}

        def _assert_428(label: str, url: str, body=None, hdrs=None) -> None:
            st, _h, d = self.json_request("POST", url, body, hdrs)
            self.assertEqual(st, 428, f"{label} expected 428, got {st}: {d}")
            self.assertEqual(d.get("code"), "precondition_required", f"{label}: {d}")

        # ---- 1. Rename (JSON + legacy) ----
        for bad_kind in (None, "", "  "):
            j_body: dict[str, object] = {"path": "/f1.txt", "new_name": "renamed.txt", "expected_rev": f1_spec["rev"]}
            if bad_kind is not None:
                j_body["expected_kind"] = bad_kind
            _assert_428(f"rename json rev-only kind={bad_kind!r}", "/_tfb/api/rename", j_body)

            im_body: dict[str, object] = {"path": "/f1.txt", "new_name": "renamed.txt"}
            if bad_kind is not None:
                im_body["expected_kind"] = bad_kind
            _assert_428(f"rename json If-Match kind={bad_kind!r}", "/_tfb/api/rename", im_body, {"If-Match": f1_spec["rev"]})

            k_qs = f"&expected_kind={quote(bad_kind, safe='')}" if bad_kind is not None else ""
            _assert_428(
                f"legacy rename form rev-only kind={bad_kind!r}",
                "/f1.txt?action=rename",
                f"name=renamed.txt&expected_rev={quote(f1_spec['rev'], safe='')}{k_qs}",
                form_hdr,
            )
            _assert_428(
                f"legacy rename query rev-only kind={bad_kind!r}",
                f"/f1.txt?action=rename&expected_rev={quote(f1_spec['rev'], safe='')}{k_qs}",
                "name=renamed.txt",
                form_hdr,
            )
            _assert_428(
                f"legacy rename If-Match rev-only kind={bad_kind!r}",
                f"/f1.txt?action=rename{k_qs}",
                "name=renamed.txt",
                {**form_hdr, "If-Match": f1_spec["rev"]},
            )

        for bad_rev in (None, "", "   "):
            j_kr: dict[str, object] = {"path": "/f1.txt", "new_name": "renamed.txt", "expected_kind": "file"}
            if bad_rev is not None:
                j_kr["expected_rev"] = bad_rev
            _assert_428(f"rename json kind-only rev={bad_rev!r}", "/_tfb/api/rename", j_kr)
            r_qs = f"&expected_rev={quote(bad_rev, safe='')}" if bad_rev is not None else ""
            _assert_428(
                f"legacy rename kind-only rev={bad_rev!r}",
                f"/f1.txt?action=rename&expected_kind=file{r_qs}",
                "name=renamed.txt",
                form_hdr,
            )

        # Rename mismatch precedence (409 BEFORE 428) and structural 400 BEFORE 428
        for label, url, body, hdrs, exp_st, exp_code in (
            ("rename json wrong rev no kind", "/_tfb/api/rename", {"path": "/f1.txt", "new_name": "r.txt", "expected_rev": "v1:file:wrong"}, {}, 409, "conflict"),
            ("rename json wrong kind no rev", "/_tfb/api/rename", {"path": "/f1.txt", "new_name": "r.txt", "expected_kind": "dir"}, {}, 409, "conflict"),
            ("rename json etag no kind", "/_tfb/api/rename", {"path": "/f1.txt", "new_name": "r.txt", "expected_rev": f1_etag}, {}, 409, "etag_not_revision"),
            ("legacy rename wrong rev no kind", "/f1.txt?action=rename", "name=r.txt&expected_rev=v1%3Afile%3Awrong", form_hdr, 409, "conflict"),
            ("legacy rename wrong kind no rev", "/f1.txt?action=rename&expected_kind=dir", "name=r.txt", form_hdr, 409, "conflict"),
            ("legacy rename etag no kind", f"/f1.txt?action=rename&expected_rev={quote(f1_etag, safe='')}", "name=r.txt", form_hdr, 409, "etag_not_revision"),
            ("rename json padded 400", "/_tfb/api/rename", {"path": "/f1.txt", "new_name": " pad.txt "}, {}, 400, None),
            ("legacy rename padded 400", "/f1.txt?action=rename", f"name={quote(' pad.txt ', safe='')}", form_hdr, 400, None),
        ):
            st, _h, d = self.json_request("POST", url, body, hdrs)
            self.assertEqual(st, exp_st, f"{label}: {d}")
            if exp_code is not None:
                self.assertEqual(d.get("code"), exp_code, f"{label}: {d}")

        # ---- 2. Move ----
        for bad_did in (None, "", "   "):
            mv_no_did: dict[str, object] = {"sources": ["/f1.txt"], "destination": "/dst", "expected": {"/f1.txt": f1_spec}}
            mv_noop: dict[str, object] = {"sources": ["/f1.txt"], "destination": "/", "expected": {"/f1.txt": f1_spec}}
            if bad_did is not None:
                mv_no_did["expected_dest_id"] = bad_did
                mv_noop["expected_dest_id"] = bad_did
            _assert_428(f"move missing dest_id={bad_did!r}", "/_tfb/api/move", mv_no_did)
            _assert_428(f"move same-dir noop missing dest_id={bad_did!r}", "/_tfb/api/move", mv_noop)

        for label, exp_obj in (
            ("missing expected", None),
            ("bare rev string", {"/f1.txt": f1_spec["rev"]}),
            ("dict missing kind", {"/f1.txt": {"rev": f1_spec["rev"]}}),
            ("dict blank kind", {"/f1.txt": {"kind": "   ", "rev": f1_spec["rev"]}}),
            ("dict missing rev", {"/f1.txt": {"kind": "file"}}),
            ("dict blank rev", {"/f1.txt": {"kind": "file", "rev": "  "}}),
        ):
            mv_b: dict[str, object] = {"sources": ["/f1.txt"], "destination": "/dst", "expected_dest_id": dst_id}
            if exp_obj is not None:
                mv_b["expected"] = exp_obj
            _assert_428(f"move {label}", "/_tfb/api/move", mv_b)

        _assert_428(
            "move 2-item batch missing kind on item 2",
            "/_tfb/api/move",
            {
                "sources": ["/f1.txt", "/f2.txt"],
                "destination": "/dst",
                "expected": {"/f1.txt": f1_spec, "/f2.txt": {"rev": f2_spec["rev"]}},
                "expected_dest_id": dst_id,
            },
        )
        self.assertTrue(f1.exists())
        self.assertTrue(f2.exists())
        self.assertEqual(list(dst.iterdir()), [])

        # Move precedence: dest_changed (409), source conflict (409), plan_move_operations (404/400/409) BEFORE 428
        for label, body, exp_st, exp_code in (
            ("move wrong dest_id no expected", {"sources": ["/f1.txt"], "destination": "/dst", "expected_dest_id": "d1:0:0"}, 409, "dest_changed"),
            ("move wrong src rev no dest_id", {"sources": ["/f1.txt"], "destination": "/dst", "expected": {"/f1.txt": {"kind": "file", "rev": "v1:file:bad"}}}, 409, "conflict"),
            ("move wrong src kind no dest_id", {"sources": ["/f1.txt"], "destination": "/dst", "expected": {"/f1.txt": {"kind": "dir", "rev": f1_spec["rev"]}}}, 409, "conflict"),
            ("move missing src 404", {"sources": ["/does_not_exist.txt"], "destination": "/dst"}, 404, None),
            ("move self-nest 400", {"sources": ["/dir_a"], "destination": "/dir_a"}, 400, None),
            ("move dest collision 409", {"sources": ["/f1.txt"], "destination": "/other_dst"}, 409, "conflict"),
        ):
            st, _h, d = self.json_request("POST", "/_tfb/api/move", body)
            self.assertEqual(st, exp_st, f"{label}: {d}")
            if exp_code is not None:
                self.assertEqual(d.get("code"), exp_code, f"{label}: {d}")

        # ---- 3. Copy ----
        for bad_did in (None, "", "   "):
            cp_no_did: dict[str, object] = {"sources": ["/f1.txt"], "destination": "/dst", "expected": {"/f1.txt": f1_spec}}
            if bad_did is not None:
                cp_no_did["expected_dest_id"] = bad_did
            _assert_428(f"copy missing dest_id={bad_did!r}", "/_tfb/api/copy", cp_no_did)

        for label, exp_obj in (
            ("missing expected", None),
            ("bare rev string", {"/f1.txt": f1_spec["rev"]}),
            ("dict missing kind", {"/f1.txt": {"rev": f1_spec["rev"]}}),
            ("dict blank kind", {"/f1.txt": {"kind": "  ", "rev": f1_spec["rev"]}}),
            ("dict missing rev", {"/f1.txt": {"kind": "file"}}),
            ("dict blank rev", {"/f1.txt": {"kind": "file", "rev": "  "}}),
        ):
            cp_b: dict[str, object] = {"sources": ["/f1.txt"], "destination": "/dst", "expected_dest_id": dst_id}
            if exp_obj is not None:
                cp_b["expected"] = exp_obj
            _assert_428(f"copy {label}", "/_tfb/api/copy", cp_b)

        _assert_428(
            "copy 2-item batch missing kind on item 2",
            "/_tfb/api/copy",
            {
                "sources": ["/f1.txt", "/f2.txt"],
                "destination": "/dst",
                "expected": {"/f1.txt": f1_spec, "/f2.txt": {"rev": f2_spec["rev"]}},
                "expected_dest_id": dst_id,
            },
        )
        self.assertEqual(list(dst.iterdir()), [])

        # Copy precedence: dest_changed, Pass-1 C05 source swap (FIFO dir) before scan/428, and plan_copy_operations (404/400)
        swap_fifo = self.root / "cp_swap_fifo"
        swap_fifo.write_text("orig", encoding="utf-8")
        swap_spec = self._entry_spec("/cp_swap_fifo")
        swap_fifo.unlink()
        swap_fifo.mkdir()
        os.mkfifo(swap_fifo / "pipe")
        for label, body, exp_st, exp_code in (
            ("copy wrong dest_id no expected", {"sources": ["/f1.txt"], "destination": "/dst", "expected_dest_id": "d1:0:0"}, 409, "dest_changed"),
            ("copy C05 swap no dest_id", {"sources": ["/cp_swap_fifo"], "destination": "/dst", "expected": {"/cp_swap_fifo": swap_spec}}, 409, "conflict"),
            ("copy missing src 404", {"sources": ["/missing_copy.txt"], "destination": "/dst"}, 404, None),
            ("copy self-nest 400", {"sources": ["/dir_a"], "destination": "/dir_a"}, 400, None),
        ):
            st, _h, d = self.json_request("POST", "/_tfb/api/copy", body)
            self.assertEqual(st, exp_st, f"{label}: {d}")
            if exp_code is not None:
                self.assertEqual(d.get("code"), exp_code, f"{label}: {d}")
        self.assertEqual(list(dst.iterdir()), [])

        # ---- 4. Delete (JSON + legacy) ----
        for label, exp_obj in (
            ("empty expected", {}),
            ("dict missing kind", {"/f1.txt": {"rev": f1_spec["rev"]}}),
            ("dict blank kind", {"/f1.txt": {"kind": "  ", "rev": f1_spec["rev"]}}),
            ("dict missing rev", {"/f1.txt": {"kind": "file"}}),
            ("dict blank rev", {"/f1.txt": {"kind": "file", "rev": "  "}}),
        ):
            _assert_428(f"delete json {label}", "/_tfb/api/delete", {"paths": ["/f1.txt"], "expected": exp_obj})

        _assert_428(
            "delete json 2-item batch missing kind on item 2",
            "/_tfb/api/delete",
            {"paths": ["/f1.txt", "/f2.txt"], "expected": {"/f1.txt": f1_spec, "/f2.txt": {"rev": f2_spec["rev"]}}},
        )
        self.assertTrue(f1.exists())
        self.assertTrue(f2.exists())

        for label, body, exp_code in (
            ("delete wrong kind no rev", {"paths": ["/f1.txt"], "expected": {"/f1.txt": {"kind": "dir"}}}, "conflict"),
            ("delete wrong rev no kind", {"paths": ["/f1.txt"], "expected": {"/f1.txt": {"rev": "v1:file:wrong"}}}, "conflict"),
            ("delete quoted etag", {"paths": ["/f1.txt"], "expected": {"/f1.txt": {"rev": f1_etag}}}, "etag_not_revision"),
            ("delete bad bare typed", {"paths": ["/f1.txt"], "expected": {"/f1.txt": "v1:file:wrong"}}, "conflict"),
            ("delete untyped bare", {"paths": ["/f1.txt"], "expected": {"/f1.txt": "untyped-rev"}}, "conflict"),
        ):
            st, _h, d = self.json_request("POST", "/_tfb/api/delete", body)
            self.assertEqual(st, 409, f"{label}: {d}")
            self.assertEqual(d.get("code"), exp_code, f"{label}: {d}")

        # Legacy delete strictly rejects bare typed rev without explicit expected_kind
        for bad_kind in (None, "", "  "):
            k_qs = f"&expected_kind={quote(bad_kind, safe='')}" if bad_kind is not None else ""
            _assert_428(
                f"legacy delete query rev-only kind={bad_kind!r}",
                f"/f1.txt?action=delete&expected_rev={quote(f1_spec['rev'], safe='')}{k_qs}",
                b"",
            )
            _assert_428(
                f"legacy delete If-Match rev-only kind={bad_kind!r}",
                f"/f1.txt?action=delete{k_qs}",
                b"",
                {"If-Match": f1_spec["rev"]},
            )
        _assert_428("legacy delete kind-only", "/f1.txt?action=delete&expected_kind=file", b"")
        self.assertEqual(self.json_request("POST", "/f1.txt?action=delete&expected_rev=v1%3Afile%3Awrong", b"")[0], 409)
        self.assertEqual(self.json_request("POST", "/f1.txt?action=delete&expected_kind=dir", b"")[0], 409)

        # Positive controls: JSON bare typed shorthand works for file & dir; legacy works with both params
        short_f = self.root / "short_file.txt"
        short_f.write_text("bye", encoding="utf-8")
        short_d = self.root / "short_dir"
        short_d.mkdir()
        sf_rev = self._entry_spec("/short_file.txt")["rev"]
        sd_rev = self._entry_spec("/short_dir")["rev"]
        st_sf, _h, d_sf = self.json_request(
            "POST", "/_tfb/api/delete", {"paths": ["/short_file.txt"], "expected": {"/short_file.txt": sf_rev}}
        )
        self.assertEqual(st_sf, 200, d_sf)
        self.assertFalse(short_f.exists())
        st_sd, _h, d_sd = self.json_request(
            "POST", "/_tfb/api/delete", {"paths": ["/short_dir"], "expected": {"/short_dir": sd_rev}}
        )
        self.assertEqual(st_sd, 200, d_sd)
        self.assertFalse(short_d.exists())

        st_leg, _h, d_leg = self.json_request(
            "POST",
            f"/f1.txt?action=delete&expected_rev={quote(f1_spec['rev'], safe='')}&expected_kind=file",
            b"",
        )
        self.assertEqual(st_leg, 200, d_leg)
        self.assertFalse(f1.exists())
        # Confirm root_id stays unused-warning clean & unchanged
        self.assertEqual(self._dir_id("/"), root_id)
        self.assertTrue(dir_a.is_dir())

    def test_v225_wave2_c04_active_upload_ancestor_guards_and_external_parent_rename(self) -> None:
        import io
        import json
        import socket
        import tarfile
        import time
        import zipfile
        from urllib.parse import quote

        def _wait_for_staging(directory: Path, timeout: float = 5.0) -> Path:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                hits = [p for p in directory.iterdir() if p.name.startswith(".tfb-tmp-") and BUNDLE.is_active_staging_path(p)]
                if hits:
                    return hits[0]
                time.sleep(0.02)
            raise AssertionError(f"timed out waiting for active staging file in {directory}")

        def _wait_no_staging(directory: Path, timeout: float = 5.0) -> None:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                hits = [p for p in directory.iterdir() if p.name.startswith(".tfb-tmp-") and p.name != ".tfb-tmp-user-keep.txt"]
                if not hits:
                    return
                time.sleep(0.02)
            left = [p.name for p in directory.iterdir()]
            raise AssertionError(f"staging residue left in {directory}: {left}")

        def _open_raw_upload(dest_disp: str, dest_id: str, filename: str, total_len: int, first_chunk: bytes) -> socket.socket:
            sock = socket.create_connection((self.host, self.port), timeout=10)
            req_head = (
                f"POST /_tfb/api/upload?path={quote(dest_disp, safe='/')}&conflict=rename HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                f"X-TFB-Action: 1\r\n"
                f"X-TFB-Filename: {filename}\r\n"
                f"X-TFB-Dest-Id: {dest_id}\r\n"
                f"Content-Type: application/octet-stream\r\n"
                f"Content-Length: {total_len}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("latin-1")
            sock.sendall(req_head + first_chunk)
            return sock

        def _finish_raw_upload(sock: socket.socket, rest: bytes) -> tuple[int, dict[str, str], dict[str, object]]:
            if rest:
                sock.sendall(rest)
            raw = bytearray()
            while True:
                blk = sock.recv(65536)
                if not blk:
                    break
                raw.extend(blk)
            sock.close()
            head_b, body_b = bytes(raw).split(b"\r\n\r\n", 1)
            lines = head_b.decode("latin-1").split("\r\n")
            status = int(lines[0].split(" ")[1])
            hdrs = {k.strip().lower(): v.strip() for ln in lines[1:] if ":" in ln for k, v in [ln.split(":", 1)]}
            return status, hdrs, json.loads(body_b.decode("utf-8")) if body_b else {}

        # Part A: TFB ancestor guards across parent & grandparent on all 5 mutating routes
        gp = self.root / "gp"
        parent = gp / "parent"
        parent.mkdir(parents=True)
        mv_dst = self.root / "mv_dst"
        mv_dst.mkdir()
        mv_dst_id = self._dir_id("/mv_dst")
        parent_id = self._dir_id("/gp/parent")
        half = b"U" * (1024 * 1024)

        up_sock = _open_raw_upload("/gp/parent", parent_id, "big.bin", len(half) * 2, half)
        self.addCleanup(up_sock.close)
        _wait_for_staging(parent)

        for target_disp in ("/gp/parent", "/gp"):
            spec = self._entry_spec(target_disp)
            st_r, _h, b_r = self.json_request(
                "POST", "/_tfb/api/rename",
                {"path": target_disp, "new_name": "renamed_x", "expected_kind": "dir", "expected_rev": spec["rev"]},
            )
            self.assertEqual((st_r, b_r.get("code")), (409, "active_upload_in_parent"), f"rename {target_disp}: {b_r}")

            st_m, _h, b_m = self.json_request(
                "POST", "/_tfb/api/move",
                {"sources": [target_disp], "destination": "/mv_dst", "expected": {target_disp: spec}, "expected_dest_id": mv_dst_id},
            )
            self.assertEqual((st_m, b_m.get("code")), (409, "active_upload_in_parent"), f"move {target_disp}: {b_m}")

            st_d, _h, b_d = self.json_request(
                "POST", "/_tfb/api/delete",
                {"paths": [target_disp], "expected": {target_disp: spec}},
            )
            self.assertEqual((st_d, b_d.get("code")), (409, "active_upload_in_parent"), f"delete {target_disp}: {b_d}")

            st_lr, _h, b_lr = self.json_request(
                "POST", f"{target_disp}?action=rename",
                f"name=leg_ren&expected_kind=dir&expected_rev={quote(spec['rev'], safe='')}",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            self.assertEqual((st_lr, b_lr.get("code")), (409, "active_upload_in_parent"), f"legacy rename {target_disp}: {b_lr}")

            st_ld, _h, b_ld = self.json_request(
                "POST",
                f"{target_disp}?action=delete&expected_kind=dir&expected_rev={quote(spec['rev'], safe='')}",
                b"",
            )
            self.assertEqual((st_ld, b_ld.get("code")), (409, "active_upload_in_parent"), f"legacy delete {target_disp}: {b_ld}")

        up_st, _up_h, up_b = _finish_raw_upload(up_sock, half)
        self.assertEqual(up_st, 200, up_b)
        self.assertEqual((parent / "big.bin").stat().st_size, len(half) * 2)

        p_spec = self._entry_spec("/gp/parent")
        st_post_ren, _h, b_post_ren = self.json_request(
            "POST", "/_tfb/api/rename",
            {"path": "/gp/parent", "new_name": "parent_ok", "expected_kind": "dir", "expected_rev": p_spec["rev"]},
        )
        self.assertEqual(st_post_ren, 200, b_post_ren)

        # Part B: External parent rename hides active staging from list/search/copy/archives & cleans via dir_fd
        ext_up = self.root / "ext_up"
        ext_up.mkdir()
        (ext_up / ".tfb-tmp-user-keep.txt").write_text("user-owned", encoding="utf-8")
        ext_only = self.root / "ext_only"
        ext_only.mkdir()
        ext_up_id = self._dir_id("/ext_up")
        ext_only_id = self._dir_id("/ext_only")
        cp_out = self.root / "cp_out"
        cp_out.mkdir()
        cp_out_id = self._dir_id("/cp_out")

        s_up = _open_raw_upload("/ext_up", ext_up_id, "ext.bin", len(half) * 2, half)
        s_only = _open_raw_upload("/ext_only", ext_only_id, "only.bin", len(half) * 2, half)
        self.addCleanup(s_up.close)
        self.addCleanup(s_only.close)
        stg_up = _wait_for_staging(ext_up)
        stg_only = _wait_for_staging(ext_only)

        ext_up_moved = self.root / "ext_up_moved"
        ext_only_moved = self.root / "ext_only_moved"
        os.rename(ext_up, ext_up_moved)
        os.rename(ext_only, ext_only_moved)

        # list & search exclude active staging while keeping legitimate user .tfb-tmp-* file
        st_ls, _h, b_ls = self.json_request("GET", "/_tfb/api/list?path=/ext_up_moved")
        self.assertEqual(st_ls, 200, b_ls)
        self.assertEqual([e["name"] for e in b_ls["entries"]], [".tfb-tmp-user-keep.txt"])
        st_sr, _h, b_sr = self.json_request("GET", "/_tfb/api/search?path=/&q=.tfb-tmp-&include_hidden=1")
        self.assertEqual(st_sr, 200, b_sr)
        sr_names = [e["name"] for e in b_sr["entries"]]
        self.assertIn(".tfb-tmp-user-keep.txt", sr_names)
        self.assertNotIn(stg_up.name, sr_names)
        self.assertNotIn(stg_only.name, sr_names)

        # Copy excludes active staging & keeps user .tfb-tmp-* file
        eu_spec = self._entry_spec("/ext_up_moved")
        st_cp, _h, b_cp = self.json_request(
            "POST", "/_tfb/api/copy",
            {"sources": ["/ext_up_moved"], "destination": "/cp_out", "expected": {"/ext_up_moved": eu_spec}, "expected_dest_id": cp_out_id},
        )
        self.assertEqual(st_cp, 200, b_cp)
        self.assertEqual([p.name for p in (cp_out / "ext_up_moved").iterdir()], [".tfb-tmp-user-keep.txt"])

        # Archives exclude active staging & preserve empty dir entry when only active staging exists
        st_z1, _h, z1_bytes = self.request("GET", "/_tfb/archive/ext_up_moved?format=zip")
        self.assertEqual(st_z1, 200)
        with zipfile.ZipFile(io.BytesIO(z1_bytes)) as zf:
            self.assertEqual(zf.namelist(), ["ext_up_moved/.tfb-tmp-user-keep.txt"])

        st_z2, _h, z2_bytes = self.request("GET", "/_tfb/archive/ext_only_moved?format=zip")
        self.assertEqual(st_z2, 200)
        with zipfile.ZipFile(io.BytesIO(z2_bytes)) as zf:
            self.assertEqual(zf.namelist(), ["ext_only_moved/"])

        st_t2, _h, t2_bytes = self.request("GET", "/_tfb/archive/ext_only_moved?format=tar")
        self.assertEqual(st_t2, 200)
        with tarfile.open(fileobj=io.BytesIO(t2_bytes), mode="r:") as tf:
            self.assertEqual([m.name.rstrip("/") + "/" for m in tf.getmembers()], ["ext_only_moved/"])

        st_pa, _h, pa_bytes = self.request(
            "POST", "/_tfb/api/archive",
            body=json.dumps({"paths": ["/ext_up_moved", "/ext_only_moved"], "format": "zip"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-TFB-Action": "1"},
        )
        self.assertEqual(st_pa, 200)
        with zipfile.ZipFile(io.BytesIO(pa_bytes)) as zf:
            self.assertEqual(sorted(zf.namelist()), ["ext_only_moved/", "ext_up_moved/.tfb-tmp-user-keep.txt"])

        # Completing /ext_up returns 409 dest_changed, Connection: close, zero staging residue
        st_fin, h_fin, b_fin = _finish_raw_upload(s_up, half)
        self.assertEqual((st_fin, b_fin.get("code")), (409, "dest_changed"), b_fin)
        self.assertEqual(h_fin.get("connection", "").lower(), "close")
        _wait_no_staging(ext_up_moved)
        self.assertEqual((ext_up_moved / ".tfb-tmp-user-keep.txt").read_text(encoding="utf-8"), "user-owned")

        # Early EOF on /ext_only cleans staging via dir_fd inside /ext_only_moved
        s_only.close()
        _wait_no_staging(ext_only_moved)

        # Part C: Multipart paused upload ancestor guard + external rename cleanup, plus Save dir_fd cleanup
        mp_dir = self.root / "mp_dir"
        mp_dir.mkdir()
        mp_id = self._dir_id("/mp_dir")
        boundary = "----tfbwave2mp"
        mp_prefix = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="files"; filename="mp.bin"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
        ).encode("latin-1") + (b"M" * (1024 * 1024))
        mp_tail = (b"N" * (1024 * 1024)) + f"\r\n--{boundary}--\r\n".encode("latin-1")
        mp_sock = socket.create_connection((self.host, self.port), timeout=10)
        self.addCleanup(mp_sock.close)
        mp_sock.sendall(
            (
                f"POST /_tfb/api/upload?path=/mp_dir&conflict=rename HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                f"X-TFB-Action: 1\r\n"
                f"X-TFB-Dest-Id: {mp_id}\r\n"
                f"Content-Type: multipart/form-data; boundary={boundary}\r\n"
                f"Content-Length: {len(mp_prefix) + len(mp_tail)}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("latin-1")
            + mp_prefix
        )
        _wait_for_staging(mp_dir)
        mp_spec = self._entry_spec("/mp_dir")
        st_mpr, _h, b_mpr = self.json_request(
            "POST", "/_tfb/api/rename",
            {"path": "/mp_dir", "new_name": "mp_bad", "expected_kind": "dir", "expected_rev": mp_spec["rev"]},
        )
        self.assertEqual((st_mpr, b_mpr.get("code")), (409, "active_upload_in_parent"), b_mpr)
        mp_moved = self.root / "mp_dir_moved"
        os.rename(mp_dir, mp_moved)
        mp_sock.close()
        _wait_no_staging(mp_moved)

        # Save parent rename right before verify_fd leaves zero staging residue in renamed parent
        sv_dir = self.root / "sv_dir"
        sv_dir.mkdir()
        sv_file = sv_dir / "note.txt"
        sv_file.write_text("before-sv", encoding="utf-8")
        st_ed, _h, b_ed = self.json_request("GET", "/_tfb/api/text?path=/sv_dir/note.txt&mode=edit")
        self.assertEqual(st_ed, 200, b_ed)
        sv_moved = self.root / "sv_dir_moved"
        real_write_sec = BUNDLE.write_and_verify_secondary_data

        def _rename_parent_on_save(dst_p, sec, src_p=None):
            res = real_write_sec(dst_p, sec, src_p)
            if sv_dir.exists():
                os.rename(sv_dir, sv_moved)
            return res

        with mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=_rename_parent_on_save):
            st_sv, _h, b_sv = self.json_request(
                "POST", "/_tfb/api/save",
                {"path": "/sv_dir/note.txt", "content": "draft-kept", "expected_rev": b_ed["rev"]},
            )
        self.assertEqual((st_sv, b_sv.get("code")), (409, "conflict"), b_sv)
        self.assertEqual((sv_moved / "note.txt").read_text(encoding="utf-8"), "before-sv")
        self.assertEqual([p.name for p in sv_moved.iterdir()], ["note.txt"])

    def test_v225_wave2_a05_http_no_clobber_unsupported_all_endpoints(self) -> None:
        import errno

        root_id = self._dir_id("/")
        src_file = self.root / "a05_f.txt"
        src_file.write_text("orig-file", encoding="utf-8")
        src_dir = self.root / "a05_d"
        src_dir.mkdir()
        (src_dir / "child.txt").write_text("orig-dir", encoding="utf-8")
        dst_dir = self.root / "a05_dst"
        dst_dir.mkdir()
        dst_id = self._dir_id("/a05_dst")
        f_spec = self._entry_spec("/a05_f.txt")
        d_spec = self._entry_spec("/a05_d")

        mp_body, mp_hdrs = self.multipart([("files", "mp_nc.txt", b"mp-data")])
        existing_f = self.root / "a05_existing.txt"
        existing_f.write_text("keep-existing", encoding="utf-8")
        existing_d = self.root / "a05_existing_dir"
        existing_d.mkdir()
        (existing_d / "keep.txt").write_text("keep-existing-dir", encoding="utf-8")

        with (
            mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
            mock.patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "unsupported")),
        ):
            for pol in ("rename", "skip"):
                st_r, _h_r, b_r = self.json_request(
                    "POST",
                    f"/_tfb/api/upload?path=/&conflict={pol}",
                    b"raw-nc-data",
                    headers={
                        "Content-Type": "application/octet-stream",
                        "X-TFB-Filename": f"raw_nc_{pol}.txt",
                        "X-TFB-Dest-Id": root_id,
                    },
                )
                self.assertEqual(st_r, 200, f"raw {pol}: {b_r}")
                self.assertEqual((self.root / f"raw_nc_{pol}.txt").read_bytes(), b"raw-nc-data")

                st_m, _h_m, b_m = self.json_request(
                    "POST",
                    f"/_tfb/api/upload?path=/&conflict={pol}",
                    mp_body,
                    headers={**mp_hdrs, "X-TFB-Dest-Id": root_id},
                )
                self.assertEqual(st_m, 200, f"mp {pol}: {b_m}")

            # Colliding raw upload under skip MUST NOT clobber existing target
            st_sk, _h, b_sk = self.json_request(
                "POST",
                "/_tfb/api/upload?path=/&conflict=skip",
                b"should-not-overwrite",
                headers={
                    "Content-Type": "application/octet-stream",
                    "X-TFB-Filename": "a05_existing.txt",
                    "X-TFB-Dest-Id": root_id,
                },
            )
            self.assertEqual(st_sk, 200, b_sk)
            self.assertEqual(b_sk.get("count"), 0, b_sk)
            self.assertEqual(existing_f.read_text(encoding="utf-8"), "keep-existing")

            # Colliding raw upload under rename MUST save to "a05_existing (1).txt" without clobbering
            st_rn, _h, b_rn = self.json_request(
                "POST",
                "/_tfb/api/upload?path=/&conflict=rename",
                b"renamed-copy",
                headers={
                    "Content-Type": "application/octet-stream",
                    "X-TFB-Filename": "a05_existing.txt",
                    "X-TFB-Dest-Id": root_id,
                },
            )
            self.assertEqual(st_rn, 200, b_rn)
            self.assertEqual(existing_f.read_text(encoding="utf-8"), "keep-existing")
            self.assertEqual((self.root / "a05_existing (1).txt").read_bytes(), b"renamed-copy")

            # Explicit overwrite remains allowed
            st_ow, _h, b_ow = self.json_request(
                "POST",
                "/_tfb/api/upload?path=/&conflict=overwrite",
                b"ow-bytes",
                headers={
                    "Content-Type": "application/octet-stream",
                    "X-TFB-Filename": "ow_ok.txt",
                    "X-TFB-Dest-Id": root_id,
                },
            )
            self.assertEqual(st_ow, 200, b_ow)
            self.assertEqual((self.root / "ow_ok.txt").read_bytes(), b"ow-bytes")

            # Copy regular file & directory (before moving/renaming sources)
            for src_disp, spec in (("/a05_f.txt", f_spec), ("/a05_d", d_spec)):
                st_cp, _h, b_cp = self.json_request(
                    "POST", "/_tfb/api/copy",
                    {"sources": [src_disp], "destination": "/a05_dst", "expected": {src_disp: spec}, "expected_dest_id": dst_id},
                )
                self.assertEqual(st_cp, 200, f"copy {src_disp}: {b_cp}")
            self.assertEqual((dst_dir / "a05_f.txt").read_text(encoding="utf-8"), "orig-file")
            self.assertEqual((dst_dir / "a05_d" / "child.txt").read_text(encoding="utf-8"), "orig-dir")

            # Rename file & directory: refuse existing target (409), succeed on absent target (200)
            st_rf_c, _h, b_rf_c = self.json_request(
                "POST", "/_tfb/api/rename",
                {"path": "/a05_f.txt", "new_name": "a05_existing.txt", "expected_kind": "file", "expected_rev": f_spec["rev"]},
            )
            self.assertEqual(st_rf_c, 409, b_rf_c)
            self.assertEqual(existing_f.read_text(encoding="utf-8"), "keep-existing")

            st_rf, _h, b_rf = self.json_request(
                "POST", "/_tfb/api/rename",
                {"path": "/a05_f.txt", "new_name": "a05_f_new.txt", "expected_kind": "file", "expected_rev": f_spec["rev"]},
            )
            self.assertEqual(st_rf, 200, b_rf)
            self.assertFalse(src_file.exists())
            self.assertEqual((self.root / "a05_f_new.txt").read_text(encoding="utf-8"), "orig-file")

            st_rd_c, _h, b_rd_c = self.json_request(
                "POST", "/_tfb/api/rename",
                {"path": "/a05_d", "new_name": "a05_existing_dir", "expected_kind": "dir", "expected_rev": d_spec["rev"]},
            )
            self.assertEqual(st_rd_c, 409, b_rd_c)
            self.assertEqual((existing_d / "keep.txt").read_text(encoding="utf-8"), "keep-existing-dir")

            st_rd, _h, b_rd = self.json_request(
                "POST", "/_tfb/api/rename",
                {"path": "/a05_d", "new_name": "a05_d_new", "expected_kind": "dir", "expected_rev": d_spec["rev"]},
            )
            self.assertEqual(st_rd, 200, b_rd)
            self.assertFalse(src_dir.exists())
            self.assertEqual((self.root / "a05_d_new" / "child.txt").read_text(encoding="utf-8"), "orig-dir")

            # Move regular file: refuse existing target in /a05_dst, succeed into absent slot
            f_new_spec = self._entry_spec("/a05_f_new.txt")
            st_mv, _h, b_mv = self.json_request(
                "POST", "/_tfb/api/move",
                {"sources": ["/a05_f_new.txt"], "destination": "/a05_dst", "expected": {"/a05_f_new.txt": f_new_spec}, "expected_dest_id": dst_id},
            )
            self.assertEqual(st_mv, 200, b_mv)
            self.assertEqual((dst_dir / "a05_f_new.txt").read_text(encoding="utf-8"), "orig-file")

        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()))

    def test_v225_wave2_c08_http_save_copy_move_secondary_data_and_drift(self) -> None:
        import errno
        import sys

        has_xattr = sys.platform.startswith("linux") and hasattr(os, "setxattr")
        f_sv = self.root / "c08_sv.txt"
        f_sv.write_text("initial-text", encoding="utf-8")
        os.chmod(f_sv, 0o640)
        old_ns = (1_700_000_000_000_000_000, 1_700_000_777_000_000_000)
        f_cp = self.root / "c08_cp.txt"
        f_cp.write_text("copy-me", encoding="utf-8")
        os.utime(f_cp, ns=old_ns)
        d_cp = self.root / "c08_dir"
        d_cp.mkdir()
        (d_cp / "inner.txt").write_text("dir-inner", encoding="utf-8")
        os.utime(d_cp / "inner.txt", ns=old_ns)
        os.utime(d_cp, ns=old_ns)
        dst = self.root / "c08_dst"
        dst.mkdir()
        dst_id = self._dir_id("/c08_dst")

        if has_xattr:
            os.setxattr(f_sv, "user.marker", b"keep-sv")
            os.setxattr(f_cp, "user.marker", b"keep-cp")
            os.setxattr(d_cp / "inner.txt", "user.marker", b"keep-dir")

        # Save changed text & identical unchanged text preserve mode + xattr
        st_e1, _h, b_e1 = self.json_request("GET", "/_tfb/api/text?path=/c08_sv.txt&mode=edit")
        self.assertEqual(st_e1, 200)
        st_s1, _h, b_s1 = self.json_request("POST", "/_tfb/api/save", {"path": "/c08_sv.txt", "content": "changed-text", "expected_rev": b_e1["rev"]})
        self.assertEqual(st_s1, 200, b_s1)
        self.assertEqual(f_sv.stat().st_mode & 0o777, 0o640)
        if has_xattr:
            self.assertEqual(os.getxattr(f_sv, "user.marker"), b"keep-sv")

        st_s2, _h, b_s2 = self.json_request("POST", "/_tfb/api/save", {"path": "/c08_sv.txt", "content": "changed-text", "expected_rev": b_s1["rev"]})
        self.assertEqual(st_s2, 200, b_s2)
        if has_xattr:
            self.assertEqual(os.getxattr(f_sv, "user.marker"), b"keep-sv")

            # Pre-os.replace() secondary-data drift returns 409 conflict & preserves external xattr
            real_write_sec = BUNDLE.write_and_verify_secondary_data

            def _drift_sec(dst_p, sec, src_p=None):
                res = real_write_sec(dst_p, sec, src_p)
                os.setxattr(f_sv, "user.marker", b"external-xattr")
                return res

            with mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=_drift_sec):
                st_dr, _h, b_dr = self.json_request(
                    "POST", "/_tfb/api/save", {"path": "/c08_sv.txt", "content": "overwrite-attempt", "expected_rev": b_s2["rev"]},
                )
            self.assertEqual((st_dr, b_dr.get("code")), (409, "conflict"), b_dr)
            self.assertEqual(f_sv.read_text(encoding="utf-8"), "changed-text")
            self.assertEqual(os.getxattr(f_sv, "user.marker"), b"external-xattr")
            os.setxattr(f_sv, "user.marker", b"keep-sv")

        # Timestamp alignment + xattr preservation on file & directory Copy
        f_cp_spec = self._entry_spec("/c08_cp.txt")
        d_cp_spec = self._entry_spec("/c08_dir")
        st_cp, _h, b_cp = self.json_request(
            "POST", "/_tfb/api/copy",
            {"sources": ["/c08_cp.txt", "/c08_dir"], "destination": "/c08_dst", "expected": {"/c08_cp.txt": f_cp_spec, "/c08_dir": d_cp_spec}, "expected_dest_id": dst_id},
        )
        self.assertEqual(st_cp, 200, b_cp)
        self.assertEqual((dst / "c08_cp.txt").stat().st_mtime_ns, old_ns[1])
        self.assertEqual((dst / "c08_dir" / "inner.txt").stat().st_mtime_ns, old_ns[1])
        self.assertEqual((dst / "c08_dir").stat().st_mtime_ns, old_ns[1])
        if has_xattr:
            self.assertEqual(os.getxattr(dst / "c08_cp.txt", "user.marker"), b"keep-cp")
            self.assertEqual(os.getxattr(dst / "c08_dir" / "inner.txt", "user.marker"), b"keep-dir")

        # SecondaryDataUnsupportedError refuses Save, Copy (file & dir), and EXDEV Move (file & dir) with failed_attrs
        def _fail_sec(_dst, _sec, src_p=None):
            raise BUNDLE.SecondaryDataUnsupportedError(Path(src_p or _dst), ["user.marker"])

        st_e3, _h, b_e3 = self.json_request("GET", "/_tfb/api/text?path=/c08_sv.txt&mode=edit")
        self.assertEqual(st_e3, 200)
        real_try_rn = BUNDLE._fs_try_rename_noreplace
        with mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=_fail_sec):
            st_svf, _h, b_svf = self.json_request(
                "POST", "/_tfb/api/save", {"path": "/c08_sv.txt", "content": "lost-xattr", "expected_rev": b_e3["rev"]},
            )
            self.assertEqual((st_svf, b_svf.get("code")), (409, "secondary_data_unsupported"), b_svf)
            self.assertEqual(b_svf.get("failed_attrs"), ["user.marker"])
            self.assertEqual(f_sv.read_text(encoding="utf-8"), "changed-text")

            for src_disp, spec in (("/c08_cp.txt", f_cp_spec), ("/c08_dir", d_cp_spec)):
                st_cf, _h, b_cf = self.json_request(
                    "POST", "/_tfb/api/copy",
                    {"sources": [src_disp], "destination": "/c08_dst", "expected": {src_disp: spec}, "expected_dest_id": dst_id},
                )
                self.assertEqual((st_cf, b_cf.get("code")), (409, "secondary_data_unsupported"), b_cf)
                self.assertEqual(b_cf.get("failed_attrs"), ["user.marker"])

            mv_dst = self.root / "c08_mv_dst"
            mv_dst.mkdir()
            mv_dst_id = self._dir_id("/c08_mv_dst")
            mv_targets = {str(f_cp), str(d_cp)}

            def _exdev_mv_try_rn(s: Path, d: Path) -> bool:
                if os.path.abspath(str(s)) in mv_targets:
                    raise OSError(errno.EXDEV, "exdev")
                return real_try_rn(s, d)

            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_mv_try_rn):
                st_mf, _h, b_mf = self.json_request(
                    "POST", "/_tfb/api/move",
                    {"sources": ["/c08_cp.txt"], "destination": "/c08_mv_dst", "expected": {"/c08_cp.txt": f_cp_spec}, "expected_dest_id": mv_dst_id},
                )
                self.assertEqual((st_mf, b_mf.get("code")), (409, "secondary_data_unsupported"), b_mf)
                self.assertEqual(b_mf.get("failed_attrs"), ["user.marker"])
                self.assertTrue(f_cp.exists())

                st_md, _h, b_md = self.json_request(
                    "POST", "/_tfb/api/move",
                    {"sources": ["/c08_dir"], "destination": "/c08_mv_dst", "expected": {"/c08_dir": d_cp_spec}, "expected_dest_id": mv_dst_id},
                )
                self.assertEqual((st_md, b_md.get("code")), (409, "secondary_data_unsupported"), b_md)
                self.assertEqual(b_md.get("failed_attrs"), ["user.marker"])
                self.assertTrue(d_cp.is_dir())
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()))

    def test_v225_wave2_combined_a01_a02_c01_c08_save_integrity(self) -> None:
        import sys

        has_xattr = sys.platform.startswith("linux") and hasattr(os, "setxattr")
        fp = self.root / "combo1.txt"
        fp.write_text("AA-initial", encoding="utf-8")
        os.chmod(fp, 0o640)
        if has_xattr:
            os.setxattr(fp, "user.marker", b"v1")

        # 1. A01: listing metadata rev rejected
        list_spec = self._entry_spec("/combo1.txt")
        st_a01, _h, b_a01 = self.json_request(
            "POST", "/_tfb/api/save", {"path": "/combo1.txt", "content": "bad", "expected_rev": list_spec["rev"]},
        )
        self.assertEqual((st_a01, b_a01.get("reason")), (409, "edit_baseline_required"), b_a01)
        self.assertEqual(fp.read_text(encoding="utf-8"), "AA-initial")

        # 2. C01: same-size edit with restored timestamps rejects stale full-edit rev
        st_ed, _h, b_ed = self.json_request("GET", "/_tfb/api/text?path=/combo1.txt&mode=edit")
        self.assertEqual(st_ed, 200)
        st0 = fp.lstat()
        with open(fp, "r+b") as rw:
            rw.write(b"BB")
        os.utime(fp, ns=(st0.st_atime_ns, st0.st_mtime_ns))
        st_c01, _h, b_c01 = self.json_request(
            "POST", "/_tfb/api/save", {"path": "/combo1.txt", "content": "stale-draft", "expected_rev": b_ed["rev"]},
        )
        self.assertEqual((st_c01, b_c01.get("code")), (409, "conflict"), b_c01)
        self.assertEqual(fp.read_text(encoding="utf-8"), "BB-initial")
        if has_xattr:
            self.assertEqual(os.getxattr(fp, "user.marker"), b"v1")

        # 3. A02 + C08: mid-save external in-place edit caught before os.replace()
        st_ed2, _h, b_ed2 = self.json_request("GET", "/_tfb/api/text?path=/combo1.txt&mode=edit")
        self.assertEqual(st_ed2, 200)
        real_write_sec = BUNDLE.write_and_verify_secondary_data

        def _edit_during_save(dst_p, sec, src_p=None):
            res = real_write_sec(dst_p, sec, src_p)
            st_now = fp.lstat()
            with open(fp, "r+b") as rw:
                rw.write(b"CC")
            os.utime(fp, ns=(st_now.st_atime_ns, st_now.st_mtime_ns))
            return res

        with mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=_edit_during_save):
            st_a02, _h, b_a02 = self.json_request(
                "POST", "/_tfb/api/save", {"path": "/combo1.txt", "content": "lost-draft", "expected_rev": b_ed2["rev"]},
            )
        self.assertEqual((st_a02, b_a02.get("code")), (409, "conflict"), b_a02)
        self.assertEqual(fp.read_text(encoding="utf-8"), "CC-initial")

        # 4. C08 refusal leaves CC-initial + xattr intact
        st_ed3, _h, b_ed3 = self.json_request("GET", "/_tfb/api/text?path=/combo1.txt&mode=edit")
        with mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=BUNDLE.SecondaryDataUnsupportedError(fp, ["user.marker"])):
            st_c08, _h, b_c08 = self.json_request(
                "POST", "/_tfb/api/save", {"path": "/combo1.txt", "content": "no-xattr-save", "expected_rev": b_ed3["rev"]},
            )
        self.assertEqual((st_c08, b_c08.get("code")), (409, "secondary_data_unsupported"), b_c08)
        self.assertEqual(b_c08.get("failed_attrs"), ["user.marker"])
        self.assertEqual(fp.read_text(encoding="utf-8"), "CC-initial")

        # 5. Valid Save succeeds preserving content, mode 0640, and xattr
        st_ok, _h, b_ok = self.json_request(
            "POST", "/_tfb/api/save", {"path": "/combo1.txt", "content": "DD-final", "expected_rev": b_ed3["rev"]},
        )
        self.assertEqual(st_ok, 200, b_ok)
        self.assertEqual(fp.read_text(encoding="utf-8"), "DD-final")
        self.assertEqual(fp.stat().st_mode & 0o777, 0o640)
        if has_xattr:
            self.assertEqual(os.getxattr(fp, "user.marker"), b"v1")

    def test_v225_wave2_combined_a03_c02_c08_copy_and_exdev_move(self) -> None:
        import shutil
        import sys
        import tempfile

        has_xattr = sys.platform.startswith("linux") and hasattr(os, "setxattr")
        old_ns = (1_700_000_000_000_000_000, 1_700_000_555_000_000_000)
        tree = self.root / "combo2_tree"
        tree.mkdir()
        stable_f = tree / "stable.txt"
        stable_f.write_bytes(b"stable-ok")
        os.utime(stable_f, ns=old_ns)
        changing_f = tree / "changing.txt"
        changing_f.write_bytes(b"A" * 4096)
        if has_xattr:
            os.setxattr(stable_f, "user.tag", b"ok")
        cp_dst = self.root / "combo2_dst"
        cp_dst.mkdir()
        cp_dst_id = self._dir_id("/combo2_dst")
        tree_spec = self._entry_spec("/combo2_tree")

        # 1. C02: changing.txt mutating during Copy returns 409 file_changed (no mixed bytes)
        real_copyobj = shutil.copyfileobj
        changing_ino = changing_f.lstat().st_ino
        attempt_no = {"n": 0}

        def _mut_changing(inp, out, length=16384):
            src_stream = getattr(inp, "_src", inp)
            try:
                is_changing = os.fstat(src_stream.fileno()).st_ino == changing_ino
            except (AttributeError, OSError):
                is_changing = False
            if is_changing:
                attempt_no["n"] += 1
                out.write(inp.read(512))
                changing_f.write_bytes((b"B" if attempt_no["n"] == 1 else b"C") * 4096)
            return real_copyobj(inp, out, length=length)

        with mock.patch.object(shutil, "copyfileobj", side_effect=_mut_changing):
            st_c02, _h, b_c02 = self.json_request(
                "POST", "/_tfb/api/copy",
                {"sources": ["/combo2_tree"], "destination": "/combo2_dst", "expected": {"/combo2_tree": tree_spec}, "expected_dest_id": cp_dst_id},
            )
        self.assertEqual((st_c02, b_c02.get("code")), (409, "file_changed"), b_c02)
        self.assertGreaterEqual(attempt_no["n"], 2)
        self.assertEqual(list(cp_dst.iterdir()), [])

        # 2. A03 + C08 on real cross-device (/dev/shm when distinct st_dev)
        shm_base = Path("/dev/shm")
        use_shm = shm_base.is_dir() and os.access(shm_base, os.W_OK) and shm_base.stat().st_dev != self.root.stat().st_dev
        real_rmtree = shutil.rmtree
        real_copy_staged = BUNDLE._fs_copy_tree_staged_with_manifest
        tree_abs = os.path.abspath(str(tree))

        def _forbid_rmtree(p, *args, **kwargs):
            pa = os.path.abspath(str(p))
            if pa == tree_abs or pa.startswith(tree_abs + os.sep):
                raise AssertionError(f"shutil.rmtree must not be called on src: {p}")
            return real_rmtree(p, *args, **kwargs)

        with tempfile.TemporaryDirectory(dir=str(shm_base if use_shm else self.root)) as ex_tmp:
            ex_dir = Path(ex_tmp).resolve()
            # First verify C08 refusal leaves ALL sources intact
            with mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=BUNDLE.SecondaryDataUnsupportedError(stable_f, ["user.tag"])):
                with self.assertRaises(BUNDLE.SecondaryDataUnsupportedError):
                    BUNDLE.move_entry_exdev_verified(tree, ex_dir / "sec_fail")
            self.assertTrue(stable_f.exists())
            self.assertTrue(changing_f.exists())
            if has_xattr:
                self.assertEqual(os.getxattr(stable_f, "user.tag"), b"ok")

            # Mutate changing.txt after copy before unlink -> stable.txt moved with xattr+mtime, changing.txt retained
            def _mut_after_copy(*args, **kwargs):
                res = real_copy_staged(*args, **kwargs)
                changing_f.write_bytes(b"NEW-UNCOPIED")
                return res

            with (
                mock.patch.object(shutil, "rmtree", side_effect=_forbid_rmtree),
                mock.patch.object(BUNDLE, "_fs_copy_tree_staged_with_manifest", side_effect=_mut_after_copy),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_ex:
                    BUNDLE.move_entry_exdev_verified(tree, ex_dir / "combo2_moved")
            self.assertFalse(stable_f.exists())
            self.assertEqual(changing_f.read_bytes(), b"NEW-UNCOPIED")
            self.assertTrue(any("changing.txt" in p for p in ctx_ex.exception.retained_sources), ctx_ex.exception.retained_sources)
            self.assertEqual((ex_dir / "combo2_moved" / "stable.txt").read_bytes(), b"stable-ok")
            self.assertEqual((ex_dir / "combo2_moved" / "stable.txt").stat().st_mtime_ns, old_ns[1])
            if has_xattr:
                self.assertEqual(os.getxattr(ex_dir / "combo2_moved" / "stable.txt", "user.tag"), b"ok")

    def test_v225_wave2_combined_a04_a05_c05_c06_c07_mid_batch_shifts(self) -> None:
        import errno
        import unicodedata

        dst = self.root / "cb3_dst"
        dst.mkdir()
        dst_id = self._dir_id("/cb3_dst")

        def _make_triple(prefix: str):
            files = []
            for n in (1, 2, 3):
                p = self.root / f"{prefix}_{n}.txt"
                p.write_text(f"{prefix}-{n}", encoding="utf-8")
                files.append(p)
            exp = {f"/{p.name}": self._entry_spec(f"/{p.name}") for p in files}
            return files, [f"/{p.name}" for p in files], exp

        # 1. A04 Move & C05 Copy: swap item 2 to non-empty directory after item 1 completes
        m_files, m_srcs, m_exp = _make_triple("a04")
        real_move = BUNDLE.move_entry_no_clobber
        m_swapped = {"done": False}
        m_moved_aside = self.root / "a04_2_aside.txt"

        def _swap_m2(src_p, dst_p):
            real_move(src_p, dst_p)
            if Path(src_p) == m_files[0] and not m_swapped["done"]:
                m_swapped["done"] = True
                os.rename(m_files[1], m_moved_aside)
                m_files[1].mkdir()
                (m_files[1] / "keep.txt").write_text("unrelated-tree", encoding="utf-8")

        with mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=_swap_m2):
            st_a04, _h, b_a04 = self.json_request(
                "POST", "/_tfb/api/move", {"sources": m_srcs, "destination": "/cb3_dst", "expected": m_exp, "expected_dest_id": dst_id},
            )
        self.assertEqual(st_a04, 409, b_a04)
        self.assertEqual([r["status"] for r in b_a04["results"]], ["completed", "conflict", "unattempted"])
        self.assertTrue((m_files[1] / "keep.txt").exists())
        self.assertFalse((dst / "a04_2.txt").exists())

        c_files, c_srcs, c_exp = _make_triple("c05")
        real_pub = BUNDLE.publish_file_no_clobber
        c_swapped = {"done": False}
        c_aside = self.root / "c05_2_aside.txt"

        def _swap_c2(tmp_p, dst_p, conflict="rename"):
            res = real_pub(tmp_p, dst_p, conflict=conflict)
            if Path(dst_p).name == "c05_1.txt" and not c_swapped["done"]:
                c_swapped["done"] = True
                os.rename(c_files[1], c_aside)
                c_files[1].mkdir()
                (c_files[1] / "keep.txt").write_text("unrelated-tree", encoding="utf-8")
            return res

        with mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=_swap_c2):
            st_c05, _h, b_c05 = self.json_request(
                "POST", "/_tfb/api/copy", {"sources": c_srcs, "destination": "/cb3_dst", "expected": c_exp, "expected_dest_id": dst_id},
            )
        self.assertEqual(st_c05, 409, b_c05)
        self.assertEqual([r["status"] for r in b_c05["results"]], ["completed", "conflict", "unattempted"])
        self.assertTrue((c_files[1] / "keep.txt").exists())
        self.assertFalse((dst / "c05_2.txt").exists())

        # 2. C07: replace destination directory after item 1 completes
        d_files, d_srcs, d_exp = _make_triple("c07")
        d_swapped = {"done": False}
        dst_orig = self.root / "cb3_dst_orig"

        def _swap_dst(src_p, dst_p):
            real_move(src_p, dst_p)
            if Path(src_p) == d_files[0] and not d_swapped["done"]:
                d_swapped["done"] = True
                os.rename(dst, dst_orig)
                dst.mkdir()

        with mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=_swap_dst):
            st_c07, _h, b_c07 = self.json_request(
                "POST", "/_tfb/api/move", {"sources": d_srcs, "destination": "/cb3_dst", "expected": d_exp, "expected_dest_id": dst_id},
            )
        self.assertEqual((st_c07, b_c07.get("code")), (409, "dest_changed"), b_c07)
        self.assertEqual([r["status"] for r in b_c07["results"]], ["completed", "conflict", "unattempted"])
        self.assertEqual(list(dst.iterdir()), [])
        self.assertTrue(d_files[1].exists() and d_files[2].exists())
        os.rename(dst, self.root / "cb3_dst_rep")
        os.rename(dst_orig, dst)

        # 3. A05: NoClobberUnsupportedError on item 2
        a5_files, a5_srcs, a5_exp = _make_triple("a05b")
        a5_hit = {"done": False}

        def _fail_a5_item2(src_p, dst_p):
            if Path(src_p) == a5_files[1] and not a5_hit["done"]:
                a5_hit["done"] = True
                raise BUNDLE.NoClobberUnsupportedError("linkless")
            return real_move(src_p, dst_p)

        with mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=_fail_a5_item2):
            st_a5, _h, b_a5 = self.json_request(
                "POST", "/_tfb/api/move", {"sources": a5_srcs, "destination": "/cb3_dst", "expected": a5_exp, "expected_dest_id": dst_id},
            )
        self.assertEqual((st_a5, b_a5.get("code")), (409, "no_clobber_unsupported"), b_a5)
        self.assertEqual([r["status"] for r in b_a5["results"]], ["completed", "conflict", "unattempted"])
        self.assertTrue(a5_files[1].exists() and a5_files[2].exists())

        # 4. C06: NFC/NFD collision caught before mutating item 1 when unicode_normalizing=True
        u1 = self.root / "u1"
        u2 = self.root / "u2"
        u_dst = self.root / "u_dst"
        for d in (u1, u2, u_dst):
            d.mkdir()
        u_dst_id = self._dir_id("/u_dst")
        nfc = unicodedata.normalize("NFC", "caf\u00e9-batch.txt")
        nfd = unicodedata.normalize("NFD", "caf\u00e9-batch.txt")
        (u1 / nfc).write_text("nfc", encoding="utf-8")
        (u2 / nfd).write_text("nfd", encoding="utf-8")
        u_exp = {
            f"/u1/{nfc}": self._entry_spec(f"/u1/{nfc}"),
            f"/u2/{nfd}": self._entry_spec(f"/u2/{nfd}"),
        }
        norm_caps = {
            "case_insensitive": False,
            "unicode_normalizing": True,
            "coarse_timestamps": False,
            "supports_hardlink": True,
            "supports_rename_noreplace": True,
        }
        with mock.patch.object(BUNDLE, "get_volume_capabilities", return_value=norm_caps):
            st_c06, _h, b_c06 = self.json_request(
                "POST", "/_tfb/api/move",
                {"sources": [f"/u1/{nfc}", f"/u2/{nfd}"], "destination": "/u_dst", "expected": u_exp, "expected_dest_id": u_dst_id},
            )
        self.assertEqual(st_c06, 409, b_c06)
        self.assertEqual(list(u_dst.iterdir()), [])
        self.assertTrue((u1 / nfc).exists() and (u2 / nfd).exists())

    def test_v225_wave2d_http_move_exdev_late_child_and_copy_strict_no_clobber(self) -> None:
        import errno
        import shutil

        dst = self.root / "w2d_dst"
        dst.mkdir()
        dst_id = self._dir_id("/w2d_dst")
        real_try_rn = BUNDLE._fs_try_rename_noreplace
        real_rename = os.rename
        real_rmtree = shutil.rmtree
        real_copy_staged = BUNDLE._fs_copy_tree_staged_with_manifest

        # 1. Directory Move with EXDEV + late child 004.jpg -> 409 partial_source_retained (zero rmtree / os.rename on src)
        d_late = self.root / "w2d_late"
        d_late.mkdir()
        (d_late / "init.txt").write_bytes(b"init-http")
        d_late_abs = os.path.abspath(str(d_late))
        d_late_spec = self._entry_spec("/w2d_late")

        def _exdev_late(s: Path, d: Path) -> bool:
            if os.path.abspath(str(s)) == d_late_abs:
                raise OSError(errno.EXDEV, "cross-device")
            return real_try_rn(s, d)

        def _trap_rn_late(s, d):
            if os.path.abspath(str(s)) == d_late_abs:
                raise AssertionError(f"os.rename must not be called on src: {s}")
            return real_rename(s, d)

        def _trap_rm_late(p, *args, **kwargs):
            pa = os.path.abspath(str(p))
            if pa == d_late_abs or pa.startswith(d_late_abs + os.sep):
                raise AssertionError(f"shutil.rmtree must not be called on src: {p}")
            return real_rmtree(p, *args, **kwargs)

        def _add_late_004(*args, **kwargs):
            res = real_copy_staged(*args, **kwargs)
            (d_late / "004.jpg").write_bytes(b"LATE-HTTP-004")
            return res

        with (
            mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_late),
            mock.patch.object(os, "rename", side_effect=_trap_rn_late),
            mock.patch.object(shutil, "rmtree", side_effect=_trap_rm_late),
            mock.patch.object(BUNDLE, "_fs_copy_tree_staged_with_manifest", side_effect=_add_late_004),
        ):
            st_l, _h, b_l = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/w2d_late"],
                    "destination": "/w2d_dst",
                    "expected": {"/w2d_late": d_late_spec},
                    "expected_dest_id": dst_id,
                },
            )
        self.assertEqual((st_l, b_l.get("code")), (409, "partial_source_retained"), b_l)
        self.assertEqual(b_l["results"][0]["status"], "partial_source_retained", b_l)
        self.assertTrue(any("004.jpg" in p for p in b_l.get("retained_sources", [])), b_l)
        self.assertEqual((d_late / "004.jpg").read_bytes(), b"LATE-HTTP-004")
        self.assertEqual((dst / "w2d_late" / "init.txt").read_bytes(), b"init-http")

        # 2. v2.3.2: Directory Move with EXDEV on src and rename-noreplace unsupported -> succeeds via dir-locked fallback
        d_nc = self.root / "w2d_mv_nc"
        d_nc.mkdir()
        (d_nc / "k.txt").write_bytes(b"keep-mv-nc")
        d_nc_abs = os.path.abspath(str(d_nc))
        d_nc_spec = self._entry_spec("/w2d_mv_nc")

        def _exdev_then_unsup(s: Path, _d: Path) -> bool:
            if os.path.abspath(str(s)) == d_nc_abs:
                raise OSError(errno.EXDEV, "cross-device")
            return False

        with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_then_unsup):
            st_nc, _h, b_nc = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/w2d_mv_nc"],
                    "destination": "/w2d_dst",
                    "expected": {"/w2d_mv_nc": d_nc_spec},
                    "expected_dest_id": dst_id,
                },
            )
        self.assertEqual(st_nc, 200, b_nc)
        self.assertFalse(d_nc.exists())
        self.assertEqual((dst / "w2d_mv_nc" / "k.txt").read_bytes(), b"keep-mv-nc")
        self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in dst.iterdir()))

        # 3. Directory Move with EXDEV on src and existing target dir -> 409 conflict
        d_ex = self.root / "w2d_mv_exists"
        d_ex.mkdir()
        (d_ex / "src.txt").write_bytes(b"src-keep")
        dst_clash = dst / "w2d_mv_exists"
        dst_clash.mkdir()
        (dst_clash / "dst.txt").write_bytes(b"dst-keep")
        d_ex_abs = os.path.abspath(str(d_ex))
        d_ex_spec = self._entry_spec("/w2d_mv_exists")

        def _exdev_clash(s: Path, d: Path) -> bool:
            if os.path.abspath(str(s)) == d_ex_abs:
                raise OSError(errno.EXDEV, "cross-device")
            return real_try_rn(s, d)

        with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_clash):
            st_ex, _h, b_ex = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/w2d_mv_exists"],
                    "destination": "/w2d_dst",
                    "expected": {"/w2d_mv_exists": d_ex_spec},
                    "expected_dest_id": dst_id,
                },
            )
        self.assertEqual((st_ex, b_ex.get("code")), (409, "conflict"), b_ex)
        self.assertEqual((d_ex / "src.txt").read_bytes(), b"src-keep")
        self.assertEqual((dst_clash / "dst.txt").read_bytes(), b"dst-keep")
        self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in dst.iterdir()))

        # 4. v2.3.2: Directory Copy with rename-noreplace unsupported -> succeeds via dir-locked fallback (zero staging residue)
        d_cp = self.root / "w2d_cp_nc"
        d_cp.mkdir()
        (d_cp / "c.txt").write_bytes(b"cp-keep")
        d_cp_spec = self._entry_spec("/w2d_cp_nc")
        with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False):
            st_cp, _h, b_cp = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {
                    "sources": ["/w2d_cp_nc"],
                    "destination": "/w2d_dst",
                    "expected": {"/w2d_cp_nc": d_cp_spec},
                    "expected_dest_id": dst_id,
                },
            )
        self.assertEqual(st_cp, 200, b_cp)
        self.assertEqual((d_cp / "c.txt").read_bytes(), b"cp-keep")
        self.assertEqual((dst / "w2d_cp_nc" / "c.txt").read_bytes(), b"cp-keep")
        self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in dst.iterdir()))

        # 5. Security guard precedence: cross-site CSRF -> 403, missing expected_dest_id -> 428 before move/copy execution
        d_guard = self.root / "w2d_guard"
        d_guard.mkdir()
        (d_guard / "g.txt").write_bytes(b"guard")
        d_guard_spec = self._entry_spec("/w2d_guard")
        with (
            mock.patch.object(BUNDLE, "move_entry_no_clobber", side_effect=AssertionError("move must not execute")),
            mock.patch.object(BUNDLE, "copy_tree_staged", side_effect=AssertionError("copy must not execute")),
        ):
            for ep, spec in (("/_tfb/api/move", d_guard_spec), ("/_tfb/api/copy", d_guard_spec)):
                src_p = "/w2d_guard"
                st_csrf, _h, _b_csrf = self.json_request(
                    "POST",
                    ep,
                    {"sources": [src_p], "destination": "/w2d_dst", "expected": {src_p: spec}, "expected_dest_id": dst_id},
                    headers={"Sec-Fetch-Site": "cross-site"},
                )
                self.assertEqual(st_csrf, 403, ep)
                st_pre, _h, _b_pre = self.json_request(
                    "POST",
                    ep,
                    {"sources": [src_p], "destination": "/w2d_dst", "expected": {src_p: spec}},
                )
                self.assertEqual(st_pre, 428, ep)
        self.assertTrue(d_guard.is_dir() and d_cp.is_dir())

    def test_v225_wave3_a15_diff_unicode_separators_api_and_git_apply_roundtrip(self) -> None:
        import shutil
        import subprocess

        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin, "git binary is required for A15 git apply verification")

        def _build_unified_patch(data: dict) -> str:
            def _fmt_hdr(prefix: str, p: str) -> str:
                return prefix + p + ("\t" if any(ch.isspace() for ch in p) else "")

            eol_a = "\r\n" if data["a"]["eol"] == "CRLF" else "\n"
            eol_b = "\r\n" if data["b"]["eol"] == "CRLF" else "\n"
            total_a = int(data["a"]["lines"])
            total_b = int(data["b"]["lines"])
            a_tr = bool(data["a"]["trailing_nl"])
            b_tr = bool(data["b"]["trailing_nl"])
            hunks = list(data.get("hunks") or [])
            if data.get("trailing_nl_hunk"):
                hunks.append(data["trailing_nl_hunk"])
            out = [_fmt_hdr("--- a", data["a"]["path"]) + "\n", _fmt_hdr("+++ b", data["b"]["path"]) + "\n"]
            for h in hunks:
                out.append(h["header"] + "\n")
                dels: list[tuple[int, str]] = []
                inss: list[tuple[int, str]] = []

                def _flush() -> None:
                    for ln, txt in dels:
                        no_nl = ln == total_a and not a_tr
                        out.append("-" + txt + ("\n\\ No newline at end of file\n" if no_nl else eol_a))
                    for ln, txt in inss:
                        no_nl = ln == total_b and not b_tr
                        out.append("+" + txt + ("\n\\ No newline at end of file\n" if no_nl else eol_b))
                    dels.clear()
                    inss.clear()

                for r in h.get("rows") or []:
                    rt = r["type"]
                    if rt == "eq":
                        a_nn = r["ln_a"] == total_a and not a_tr
                        b_nn = r["ln_b"] == total_b and not b_tr
                        if a_nn != b_nn:
                            dels.append((r["ln_a"], r["text_a"]))
                            inss.append((r["ln_b"], r["text_b"]))
                        else:
                            _flush()
                            out.append(" " + r["text_a"] + ("\n\\ No newline at end of file\n" if (a_nn and b_nn) else eol_a))
                    elif rt == "del":
                        dels.append((r["ln_a"], r["text_a"]))
                    elif rt == "ins":
                        inss.append((r["ln_b"], r["text_b"]))
                    else:
                        dels.append((r["ln_a"], r["text_a"]))
                        inss.append((r["ln_b"], r["text_b"]))
                _flush()
            return "".join(out)

        def _check_apply(patch_text: str, src_bytes: bytes, dst_bytes: bytes, target_rel: str, label: str) -> None:
            with tempfile.TemporaryDirectory() as gtd:
                gdir = Path(gtd).resolve()
                target_file = gdir / target_rel.lstrip("/")
                target_file.parent.mkdir(parents=True, exist_ok=True)
                target_file.write_bytes(src_bytes)
                patch_file = gdir / "test.patch"
                patch_file.write_bytes(patch_text.encode("utf-8"))
                r_chk = subprocess.run(
                    [git_bin, "apply", "--check", "-p1", str(patch_file)],
                    cwd=str(gdir),
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(r_chk.returncode, 0, f"{label} git apply --check failed: {r_chk.stderr.decode('utf-8', 'replace')}")
                r_app = subprocess.run(
                    [git_bin, "apply", "-p1", str(patch_file)],
                    cwd=str(gdir),
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(r_app.returncode, 0, f"{label} git apply failed: {r_app.stderr.decode('utf-8', 'replace')}")
                self.assertEqual(target_file.read_bytes(), dst_bytes, f"{label} post-apply bytes mismatch")

        separators = [("U+2028", "\u2028"), ("U+2029", "\u2029"), ("NEL", "\u0085"), ("FF", "\x0c")]
        for name, sep in separators:
            for eol_label, nl in (("LF", "\n"), ("CRLF", "\r\n"), ("None", "")):
                sub_a = self.root / f"dir_a_{name}_{eol_label}"
                sub_b = self.root / f"dir_b_{name}_{eol_label}"
                sub_a.mkdir()
                sub_b.mkdir()
                bytes_a = f"abc{sep}def{nl}".encode("utf-8")
                bytes_b = f"abc{sep}xyz{nl}".encode("utf-8")
                (sub_a / "sample.txt").write_bytes(bytes_a)
                (sub_b / "sample.txt").write_bytes(bytes_b)

                rel_a = f"/{sub_a.name}/sample.txt"
                rel_b = f"/{sub_b.name}/sample.txt"
                st_ab, _h, d_ab = self.json_request("GET", f"/_tfb/api/diff?a={quote(rel_a)}&b={quote(rel_b)}")
                self.assertEqual(st_ab, 200, (name, eol_label, d_ab))
                self.assertEqual(d_ab["a"]["lines"], 1, (name, eol_label))
                self.assertEqual(d_ab["b"]["lines"], 1, (name, eol_label))
                self.assertIs(d_ab["patch_exportable"], True, (name, eol_label, d_ab.get("patch_block_reason")))
                patch_ab = _build_unified_patch(d_ab)
                _check_apply(patch_ab, bytes_a, bytes_b, rel_b, f"{name}-{eol_label}-AtoB")

                # Reverse direction B -> A
                st_ba, _h2, d_ba = self.json_request("GET", f"/_tfb/api/diff?a={quote(rel_b)}&b={quote(rel_a)}")
                self.assertEqual(st_ba, 200, (name, eol_label, d_ba))
                patch_ba = _build_unified_patch(d_ba)
                _check_apply(patch_ba, bytes_b, bytes_a, rel_a, f"{name}-{eol_label}-BtoA")

            # Gap expansion containing Unicode separators stays unsplit
            ga = self.root / f"gap_{name}_a.txt"
            gb = self.root / f"gap_{name}_b.txt"
            gap_line = f"row{sep}intact"
            body_head = [f"top_a"] + [gap_line] + [f"eq_{i}" for i in range(10)] + ["end_a"]
            body_b = [f"top_b"] + [gap_line] + [f"eq_{i}" for i in range(10)] + ["end_b"]
            ga.write_bytes(("\n".join(body_head) + "\n").encode("utf-8"))
            gb.write_bytes(("\n".join(body_b) + "\n").encode("utf-8"))
            st_d, _hd, d_d = self.json_request("GET", f"/_tfb/api/diff?a={quote(f'/{ga.name}')}&b={quote(f'/{gb.name}')}&context=0")
            self.assertEqual(st_d, 200)
            st_s, _hs, d_s = self.json_request(
                "GET",
                f"/_tfb/api/diff?a={quote(f'/{ga.name}')}&b={quote(f'/{gb.name}')}&slice_a=1:2&slice_b=1:2&rev_a={quote(d_d['a']['rev'])}&rev_b={quote(d_d['b']['rev'])}",
            )
            self.assertEqual(st_s, 200, (name, d_s))
            self.assertEqual(d_s["rows"][0]["text_a"], gap_line, name)
            self.assertEqual(d_s["rows"][0]["text_b"], gap_line, name)

    def test_v225_wave3_risk8_r6_concurrent_edits_during_checksum_and_diff_slice(self) -> None:
        import hashlib

        # 1. Concurrent in-place edit during /_tfb/api/checksum refuses inconsistent hash (409) or returns coherent post-edit digest
        chk_p = self.root / "chk_race.bin"
        buf_a = b"A" * (1024 * 1024)
        buf_b = b"B" * (1024 * 1024)
        chk_p.write_bytes(buf_a)
        sha_a = hashlib.sha256(buf_a).hexdigest()
        sha_b = hashlib.sha256(buf_b).hexdigest()

        real_sha = BUNDLE.compute_open_file_sha256
        mutated = {"done": False}

        def _mutate_during_hash(fobj, chunk_size=512 * 1024):
            if not mutated["done"]:
                mutated["done"] = True
                with chk_p.open("r+b") as fh:
                    fh.seek(0)
                    fh.write(buf_b)
                    fh.flush()
            return real_sha(fobj, chunk_size=chunk_size)

        with mock.patch.object(BUNDLE, "compute_open_file_sha256", _mutate_during_hash):
            st_c, _hc, d_c = self.json_request("GET", "/_tfb/api/checksum?path=/chk_race.bin")
        self.assertTrue(mutated["done"])
        if st_c == 200:
            digest = d_c.get("digest")
            self.assertIn(digest, (sha_a, sha_b), d_c)
            self.assertTrue(str(d_c.get("rev", "")).endswith(":" + str(digest)), d_c)
        else:
            self.assertEqual(st_c, 409, d_c)

        # 2. External edit between /_tfb/api/diff and gap expansion slice_a/rev_a returns 409 instead of mixing revisions
        da = self.root / "r6_a.txt"
        db = self.root / "r6_b.txt"
        lines_a = ["head_a"] + [f"common_{i}" for i in range(12)] + ["tail_a"]
        lines_b = ["head_b"] + [f"common_{i}" for i in range(12)] + ["tail_b"]
        da.write_text("\n".join(lines_a) + "\n", encoding="utf-8")
        db.write_text("\n".join(lines_b) + "\n", encoding="utf-8")
        st_d, _hd, d_d = self.json_request("GET", "/_tfb/api/diff?a=/r6_a.txt&b=/r6_b.txt&context=0")
        self.assertEqual(st_d, 200)
        # Modify file A in place with same length before requesting gap slice
        da.write_text("\n".join(["head_X"] + [f"common_{i}" for i in range(12)] + ["tail_a"]) + "\n", encoding="utf-8")
        st_sl, _hsl, d_sl = self.json_request(
            "GET",
            f"/_tfb/api/diff?a=/r6_a.txt&b=/r6_b.txt&slice_a=1:4&slice_b=1:4&rev_a={quote(d_d['a']['rev'])}&rev_b={quote(d_d['b']['rev'])}",
        )
        self.assertEqual(st_sl, 409, d_sl)

    def test_v230_d01_checksum_continuity_and_precondition_error_precedence(self) -> None:
        # Stationary continuity check returns 200 with 7-colon content rev sharing the 6-colon base prefix.
        small = self.root / "d01_small.bin"
        small.write_bytes(b"ALPHA-PAYLOAD-17!")
        spec_small = self._entry_spec("/d01_small.bin")
        base_prefix = ":".join(spec_small["rev"].split(":")[:7])
        st_ok, _h, d_ok = self.json_request(
            "GET",
            f"/_tfb/api/checksum?path=/d01_small.bin&expected_rev={quote(spec_small['rev'], safe='')}&expected_kind=file",
        )
        self.assertEqual(st_ok, 200, d_ok)
        self.assertTrue(str(d_ok["rev"]).startswith(base_prefix + ":"), d_ok)
        self.assertEqual(str(d_ok["rev"]).count(":"), 7, d_ok)
        self.assertEqual(d_ok["digest"], hashlib.sha256(b"ALPHA-PAYLOAD-17!").hexdigest())

        # Swap A -> B (different size AND equal length) MUST fail with 409 conflict + current_kind/current_rev.
        aside = self.root / "d01_aside.bin"
        os.rename(small, aside)
        small.write_bytes(b"BETA-DIFF-SIZE-99999")
        st_diff, _h, d_diff = self.json_request(
            "GET",
            f"/_tfb/api/checksum?path=/d01_small.bin&expected_rev={quote(spec_small['rev'], safe='')}&expected_kind=file",
        )
        self.assertEqual((st_diff, d_diff.get("code")), (409, "conflict"), d_diff)
        self.assertEqual(d_diff.get("current_kind"), "file")
        self.assertTrue(d_diff.get("current_rev"))

        small.write_bytes(b"BETA!-EQUAL-LEN!!")
        st_eq, _h, d_eq = self.json_request(
            "GET",
            f"/_tfb/api/checksum?path=/d01_small.bin&expected_rev={quote(spec_small['rev'], safe='')}&expected_kind=file",
        )
        self.assertEqual((st_eq, d_eq.get("code")), (409, "conflict"), d_eq)

        # Type change to directory and symlink MUST fail with 409 conflict.
        small.unlink()
        small.mkdir()
        st_dir, _h, d_dir = self.json_request(
            "GET",
            f"/_tfb/api/checksum?path=/d01_small.bin&expected_rev={quote(spec_small['rev'], safe='')}&expected_kind=file",
        )
        self.assertEqual((st_dir, d_dir.get("code")), (409, "conflict"), d_dir)
        self.assertEqual(d_dir.get("current_kind"), "dir")
        small.rmdir()
        os.symlink(str(aside), small)
        st_sym, _h, d_sym = self.json_request(
            "GET",
            f"/_tfb/api/checksum?path=/d01_small.bin&expected_rev={quote(spec_small['rev'], safe='')}&expected_kind=file",
        )
        self.assertEqual((st_sym, d_sym.get("code")), (409, "conflict"), d_sym)
        self.assertEqual(d_sym.get("current_kind"), "symlink")
        small.unlink()
        os.rename(aside, small)
        spec_small = self._entry_spec("/d01_small.bin")

        # Quoted download ETag rejected with 409 conflict.
        st_etag, _h, d_etag = self.json_request(
            "GET",
            f"/_tfb/api/checksum?path=/d01_small.bin&expected_rev={quote('\"fake-etag\"', safe='')}&expected_kind=file",
        )
        self.assertEqual((st_etag, d_etag.get("code")), (409, "conflict"), d_etag)

        # Mid-read Pass-1-to-Pass-2 drift returns 409 file_changed.
        real_sha = BUNDLE.compute_open_file_sha256
        calls = {"n": 0}

        def _drift_p2(fobj, chunk_size=512 * 1024):
            calls["n"] += 1
            if calls["n"] == 2:
                return ("0" * 64, os.fstat(fobj.fileno()), True)
            return real_sha(fobj, chunk_size=chunk_size)

        with mock.patch.object(BUNDLE, "compute_open_file_sha256", side_effect=_drift_p2):
            st_mid, _h, d_mid = self.json_request(
                "GET",
                f"/_tfb/api/checksum?path=/d01_small.bin&expected_rev={quote(spec_small['rev'], safe='')}&expected_kind=file",
            )
        self.assertEqual(calls["n"], 2, f"expected two SHA-256 passes, got {calls['n']}")
        self.assertEqual((st_mid, d_mid.get("code")), (409, "file_changed"), d_mid)

        # Parent-symlink escape returns 403; normalized /../etc/passwd stays confined inside root (409, never leaks host file).
        outside_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(outside_dir, ignore_errors=True))
        (outside_dir / "secret.txt").write_text("SECRET", encoding="utf-8")
        esc_link = self.root / "esc_dir"
        os.symlink(str(outside_dir), esc_link)
        st_esc, _h, _d_esc = self.json_request("GET", "/_tfb/api/checksum?path=/esc_dir/secret.txt&expected_rev=x&expected_kind=file")
        self.assertEqual(st_esc, 403)
        st_norm, _h, b_norm = self.json_request("GET", "/_tfb/api/checksum?path=/../etc/passwd&expected_rev=x&expected_kind=file")
        self.assertEqual((st_norm, b_norm.get("code")), (409, "conflict"), b_norm)

        # _http_verify_entry_precondition on > 2 MiB coarse file (v2.3.1):
        # mismatched 6-colon metadata -> 409 conflict (and batch rejects in preflight BEFORE mutating item 1);
        # matching 6-colon metadata succeeds without coarse_timestamp_unverifiable.
        big = self.root / "d01_big.bin"
        big_data = b"X" * (2 * 1024 * 1024 + 1)
        big.write_bytes(big_data)
        big_spec = self._entry_spec("/d01_big.bin")
        good_sibling = self.root / "d01_ok.txt"
        good_sibling.write_bytes(b"KEEP-UNTOUCHED")
        dst = self.root / "d01_dst"
        dst.mkdir()
        dst_id = self._dir_id("/d01_dst")

        st_parts = big_spec["rev"].split(":")
        st_parts[3] = f"{int(st_parts[3], 16) + 999:x}"
        stale_big_rev = ":".join(st_parts)

        with mock.patch.object(BUNDLE, "_fs_is_coarse_timestamp_dev", return_value=True):
            good_spec = self._entry_spec("/d01_ok.txt")
            # Rename: stale metadata -> 409 conflict; matching 6-colon metadata -> 200 (no coarse_timestamp_unverifiable)
            st_r1, _h, b_r1 = self.json_request(
                "POST", "/_tfb/api/rename",
                {"path": "/d01_big.bin", "new_name": "renamed.bin", "expected_kind": "file", "expected_rev": stale_big_rev},
            )
            self.assertEqual((st_r1, b_r1.get("code")), (409, "conflict"), b_r1)
            st_r2, _h, b_r2 = self.json_request(
                "POST", "/_tfb/api/rename",
                {"path": "/d01_big.bin", "new_name": "renamed.bin", "expected_kind": "file", "expected_rev": big_spec["rev"]},
            )
            self.assertEqual(st_r2, 200, b_r2)
            # Rename back for batch tests
            renamed_spec = self._entry_spec("/renamed.bin")
            st_rb, _h, b_rb = self.json_request(
                "POST", "/_tfb/api/rename",
                {"path": "/renamed.bin", "new_name": "d01_big.bin", "expected_kind": "file", "expected_rev": renamed_spec["rev"]},
            )
            self.assertEqual(st_rb, 200, b_rb)
            big_spec = self._entry_spec("/d01_big.bin")

            # Move / Copy / Delete batch: item 2 stale conflict rejects in preflight BEFORE mutating item 1!
            for ep, payload_mismatch in (
                (
                    "/_tfb/api/move",
                    {"sources": ["/d01_ok.txt", "/d01_big.bin"], "destination": "/d01_dst", "expected": {"/d01_ok.txt": good_spec, "/d01_big.bin": {"kind": "file", "rev": stale_big_rev}}, "expected_dest_id": dst_id},
                ),
                (
                    "/_tfb/api/copy",
                    {"sources": ["/d01_ok.txt", "/d01_big.bin"], "destination": "/d01_dst", "expected": {"/d01_ok.txt": good_spec, "/d01_big.bin": {"kind": "file", "rev": stale_big_rev}}, "expected_dest_id": dst_id},
                ),
                (
                    "/_tfb/api/delete",
                    {"paths": ["/d01_ok.txt", "/d01_big.bin"], "expected": {"/d01_ok.txt": good_spec, "/d01_big.bin": {"kind": "file", "rev": stale_big_rev}}},
                ),
            ):
                s_mm, _h, b_mm = self.json_request("POST", ep, payload_mismatch)
                self.assertEqual((s_mm, b_mm.get("code")), (409, "conflict"), (ep, b_mm))
                self.assertTrue(good_sibling.exists(), f"{ep} mutated item 1 despite preflight rejection")
                self.assertEqual(list(dst.iterdir()), [], f"{ep} wrote to dest despite preflight rejection")
                self.assertTrue(big.exists())

            # Matching 6-colon metadata succeeds on copy, move, and delete without coarse_timestamp_unverifiable
            s_cp, _h, b_cp = self.json_request(
                "POST", "/_tfb/api/copy",
                {"sources": ["/d01_big.bin"], "destination": "/d01_dst", "expected": {"/d01_big.bin": big_spec}, "expected_dest_id": dst_id},
            )
            self.assertEqual(s_cp, 200, b_cp)
            (dst / "d01_big.bin").unlink()
            dst_id = self._dir_id("/d01_dst")
            s_mv, _h, b_mv = self.json_request(
                "POST", "/_tfb/api/move",
                {"sources": ["/d01_big.bin"], "destination": "/d01_dst", "expected": {"/d01_big.bin": big_spec}, "expected_dest_id": dst_id},
            )
            self.assertEqual(s_mv, 200, b_mv)
            moved_spec = self._entry_spec("/d01_dst/d01_big.bin")
            s_dl, _h, b_dl = self.json_request(
                "POST", "/_tfb/api/delete",
                {"paths": ["/d01_dst/d01_big.bin"], "expected": {"/d01_dst/d01_big.bin": moved_spec}},
            )
            self.assertEqual(s_dl, 200, b_dl)

    def test_v230_d04_text_diff_checksum_two_pass_coherence_and_a16_contract(self) -> None:
        doc = self.root / "d04_doc.txt"
        doc.write_text("line1\nline2\nline3\n", encoding="utf-8")
        other = self.root / "d04_other.txt"
        other.write_text("line1\nlineX\nline3\n", encoding="utf-8")

        # 1. Deterministic pass-2 failure -> 409 file_changed on strict endpoints (/checksum, /text?mode=edit, /diff),
        # while read-only preview & snippet run single-pass best-effort (200) under v2.3.1.
        with mock.patch.object(BUNDLE, "verify_open_file_sha256", side_effect=lambda f, chunk_size=512 * 1024: ("0" * 64, os.fstat(f.fileno()), False)):
            st_c, _h, b_c = self.json_request("GET", "/_tfb/api/checksum?path=/d04_doc.txt")
            self.assertEqual((st_c, b_c.get("code")), (409, "file_changed"), b_c)

        with mock.patch.object(BUNDLE, "verify_open_range_sha256", return_value=False):
            for ep in (
                "/_tfb/api/text?path=/d04_doc.txt&mode=edit",
                "/_tfb/api/diff?a=/d04_doc.txt&b=/d04_other.txt",
            ):
                st_e, _h, b_e = self.json_request("GET", ep)
                self.assertEqual((st_e, b_e.get("code")), (409, "file_changed"), (ep, b_e))
            for ep in (
                "/_tfb/api/text?path=/d04_doc.txt",
                "/_tfb/api/text?path=/d04_doc.txt&snippet=1",
            ):
                st_p, _h, b_p = self.json_request("GET", ep)
                self.assertEqual(st_p, 200, (ep, b_p))
                self.assertIn("line1", b_p.get("content", ""), (ep, b_p))

        big_doc = self.root / "d04_big_a.txt"
        big_other = self.root / "d04_big_b.txt"
        big_doc.write_text(("a" * 100 + "\n") * 11000, encoding="utf-8")
        big_other.write_text(("b" * 100 + "\n") * 11000, encoding="utf-8")
        with mock.patch.object(BUNDLE, "verify_open_file_sha256", side_effect=lambda f, chunk_size=512 * 1024: ("0" * 64, os.fstat(f.fileno()), False)):
            st_ds, _h, b_ds = self.json_request("GET", "/_tfb/api/diff?a=/d04_big_a.txt&b=/d04_big_b.txt")
            self.assertEqual((st_ds, b_ds.get("code")), (409, "file_changed"), b_ds)

        # 2. A16 contract: Save with 6-colon listing rev and 8-colon coarse rev returns 409 conflict + reason edit_baseline_required.
        st_l, _h, d_l = self.json_request("GET", "/_tfb/api/list?path=/")
        self.assertEqual(st_l, 200)
        entry_doc = next(e for e in d_l["entries"] if e["name"] == "d04_doc.txt")
        listing_rev = str(entry_doc["rev"])
        coarse_rev = BUNDLE.make_coarse_entry_rev(doc.lstat(), hashlib.sha256(doc.read_bytes()).hexdigest())
        for bad_rev in (listing_rev, coarse_rev):
            st_s, _h, b_s = self.json_request(
                "POST",
                "/_tfb/api/save",
                {"path": "/d04_doc.txt", "content": "new content\n", "expected_rev": bad_rev},
            )
            self.assertEqual(st_s, 409, b_s)
            self.assertEqual(b_s.get("code"), "conflict", b_s)
            self.assertEqual(b_s.get("reason"), "edit_baseline_required", b_s)
            self.assertTrue(b_s.get("current_rev"), b_s)
            self.assertEqual(b_s.get("current_size"), len(doc.read_bytes()), b_s)
        self.assertEqual(doc.read_text(encoding="utf-8"), "line1\nline2\nline3\n")

    def test_v231_live_file_force_escape_hatch_and_best_effort_preview(self) -> None:
        dst = self.root / "v231_dst"
        dst.mkdir()
        dst_id = self._dir_id("/v231_dst")

        # 1. Live growing log (same inode, changing size/mtime): default 409 -> force=True succeeds for rename, move, delete.
        live = self.root / "live.log"
        live.write_text("line-1\n", encoding="utf-8")
        spec1 = self._entry_spec("/live.log")
        with live.open("a", encoding="utf-8") as fh:
            fh.write("line-2-appended\n")

        st_rn0, _h, b_rn0 = self.json_request(
            "POST", "/_tfb/api/rename",
            {"path": "/live.log", "new_name": "live_rn.log", "expected_kind": "file", "expected_rev": spec1["rev"]},
        )
        self.assertEqual((st_rn0, b_rn0.get("code")), (409, "conflict"), b_rn0)
        st_mv0, _h, b_mv0 = self.json_request(
            "POST", "/_tfb/api/move",
            {"sources": ["/live.log"], "destination": "/v231_dst", "expected": {"/live.log": spec1}, "expected_dest_id": dst_id},
        )
        self.assertEqual((st_mv0, b_mv0.get("code")), (409, "conflict"), b_mv0)
        st_dl0, _h, b_dl0 = self.json_request(
            "POST", "/_tfb/api/delete",
            {"paths": ["/live.log"], "expected": {"/live.log": spec1}},
        )
        self.assertEqual((st_dl0, b_dl0.get("code")), (409, "conflict"), b_dl0)

        # force=True succeeds on same inode for rename -> move -> delete
        st_rn1, _h, b_rn1 = self.json_request(
            "POST", "/_tfb/api/rename",
            {"path": "/live.log", "new_name": "live_rn.log", "expected_kind": "file", "expected_rev": spec1["rev"], "force": True},
        )
        self.assertEqual(st_rn1, 200, b_rn1)
        live_rn = self.root / "live_rn.log"
        self.assertTrue(live_rn.exists())

        spec2 = self._entry_spec("/live_rn.log")
        with live_rn.open("a", encoding="utf-8") as fh:
            fh.write("line-3-appended\n")
        st_mv1, _h, b_mv1 = self.json_request(
            "POST", "/_tfb/api/move",
            {"sources": ["/live_rn.log"], "destination": "/v231_dst", "expected": {"/live_rn.log": spec2}, "expected_dest_id": dst_id, "force": True},
        )
        self.assertEqual(st_mv1, 200, b_mv1)
        live_mv = dst / "live_rn.log"
        self.assertTrue(live_mv.exists())

        spec3 = self._entry_spec("/v231_dst/live_rn.log")
        with live_mv.open("a", encoding="utf-8") as fh:
            fh.write("line-4-appended\n")
        st_dl1, _h, b_dl1 = self.json_request(
            "POST", "/_tfb/api/delete",
            {"paths": ["/v231_dst/live_rn.log"], "expected": {"/v231_dst/live_rn.log": spec3}, "force": True},
        )
        self.assertEqual(st_dl1, 200, b_dl1)
        self.assertFalse(live_mv.exists())

        # 2. Replaced inode (different file OR file->dir): force=True MUST still reject 409 conflict!
        aside = self.root / "v231_aside"
        aside.mkdir()
        swap = self.root / "swap.log"
        swap.write_text("orig-inode\n", encoding="utf-8")
        swap_spec = self._entry_spec("/swap.log")
        swap.rename(aside / "swap_old.log")
        swap.write_text("new-inode-replacement\n", encoding="utf-8")

        for ep, body in (
            ("/_tfb/api/rename", {"path": "/swap.log", "new_name": "swap_bad.log", "expected_kind": "file", "expected_rev": swap_spec["rev"], "force": True}),
            ("/_tfb/api/move", {"sources": ["/swap.log"], "destination": "/v231_dst", "expected": {"/swap.log": swap_spec}, "expected_dest_id": dst_id, "force": True}),
            ("/_tfb/api/delete", {"paths": ["/swap.log"], "expected": {"/swap.log": swap_spec}, "force": True}),
        ):
            st_sw, _h, b_sw = self.json_request("POST", ep, body)
            self.assertEqual((st_sw, b_sw.get("code")), (409, "conflict"), (ep, b_sw))
            self.assertEqual(swap.read_text(encoding="utf-8"), "new-inode-replacement\n", ep)

        # File -> dir replacement also rejected under force=True
        swap.unlink()
        swap.mkdir()
        (swap / "keep.txt").write_text("precious", encoding="utf-8")
        st_dir, _h, b_dir = self.json_request(
            "POST", "/_tfb/api/delete",
            {"paths": ["/swap.log"], "expected": {"/swap.log": swap_spec}, "force": True},
        )
        self.assertEqual((st_dir, b_dir.get("code")), (409, "conflict"), b_dir)
        self.assertEqual((swap / "keep.txt").read_text(encoding="utf-8"), "precious")

        # 3. Best-effort read-only preview succeeds while edit + save stays strict
        doc = self.root / "edit_strict.txt"
        doc.write_text("v1\n", encoding="utf-8")
        st_ed, _h, b_ed = self.json_request("GET", "/_tfb/api/text?path=/edit_strict.txt&mode=edit")
        self.assertEqual(st_ed, 200, b_ed)
        edit_rev = str(b_ed["rev"])
        with doc.open("a", encoding="utf-8") as fh:
            fh.write("v2\n")
        st_pv, _h, b_pv = self.json_request("GET", "/_tfb/api/text?path=/edit_strict.txt")
        self.assertEqual(st_pv, 200, b_pv)
        self.assertIn("v2", b_pv.get("content", ""))
        st_sv, _h, b_sv = self.json_request(
            "POST", "/_tfb/api/save",
            {"path": "/edit_strict.txt", "content": "clobber\n", "expected_rev": edit_rev, "force": True},
        )
        self.assertEqual((st_sv, b_sv.get("code")), (409, "conflict"), b_sv)
        self.assertEqual(doc.read_text(encoding="utf-8"), "v1\nv2\n")

    def test_v230_d03_uniform_dir_xattrs_move_copy_and_fail_closed(self) -> None:
        src = self.root / "d03_src"
        nested = src / "nested"
        empty = src / "empty"
        ro_dir = src / "ro555"
        for d in (src, nested, empty, ro_dir):
            d.mkdir(parents=True)
        member = nested / "file.txt"
        member.write_bytes(b"d03-member-bytes")
        dst = self.root / "d03_dst"
        dst.mkdir()
        dst_id = self._dir_id("/d03_dst")

        if hasattr(os, "setxattr"):
            os.setxattr(src, "user.tfb.test", b"root-tag")
            os.setxattr(nested, "user.tfb.test", b"nested-tag")
            os.setxattr(empty, "user.tfb.test", b"empty-tag")
            os.setxattr(ro_dir, "user.tfb.test", b"ro555-tag")
            os.setxattr(member, "user.tfb.test", b"file-tag")
        os.chmod(ro_dir, 0o555)
        self.addCleanup(lambda: os.chmod(ro_dir, 0o755) if ro_dir.exists() else None)
        src_spec = self._entry_spec("/d03_src")

        # 1. Copy preserves directory xattrs uniformly across root, nested, empty, and 0555 dirs.
        st_cp, _h, b_cp = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {"sources": ["/d03_src"], "destination": "/d03_dst", "expected": {"/d03_src": src_spec}, "expected_dest_id": dst_id},
        )
        self.assertEqual(st_cp, 200, b_cp)
        cp_root = dst / "d03_src"
        if hasattr(os, "setxattr"):
            self.assertEqual(os.getxattr(cp_root, "user.tfb.test"), b"root-tag")
            self.assertEqual(os.getxattr(cp_root / "nested", "user.tfb.test"), b"nested-tag")
            self.assertEqual(os.getxattr(cp_root / "empty", "user.tfb.test"), b"empty-tag")
            self.assertEqual(os.getxattr(cp_root / "ro555", "user.tfb.test"), b"ro555-tag")
            self.assertEqual(os.getxattr(cp_root / "nested" / "file.txt", "user.tfb.test"), b"file-tag")
        os.chmod(cp_root / "ro555", 0o755)
        shutil.rmtree(cp_root)

        # 2. Fail-closed Copy and simulated-EXDEV Move return 409 secondary_data_unsupported with failed_attrs & failed_paths.
        real_write_sec = BUNDLE.write_and_verify_secondary_data
        real_try_rn = BUNDLE._fs_try_rename_noreplace

        def _fail_empty_dir_sec(dst_p: Path, secondary: dict[str, bytes], source_path: Path | None = None) -> None:
            if source_path is not None and Path(source_path).resolve() == empty.resolve():
                raise BUNDLE.SecondaryDataUnsupportedError(
                    source_path,
                    ["user.tfb.test"],
                    failed_paths=[str(source_path)],
                )
            return real_write_sec(dst_p, secondary, source_path)

        with mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=_fail_empty_dir_sec):
            st_cf, _h, b_cf = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/d03_src"], "destination": "/d03_dst", "expected": {"/d03_src": src_spec}, "expected_dest_id": dst_id},
            )
        self.assertEqual((st_cf, b_cf.get("code")), (409, "secondary_data_unsupported"), b_cf)
        self.assertIn("user.tfb.test", b_cf.get("failed_attrs", []), b_cf)
        self.assertTrue(any("d03_src/empty" in p for p in b_cf.get("failed_paths", [])), b_cf)
        self.assertFalse((dst / "d03_src").exists())
        self.assertTrue(member.exists())

        def _exdev_src(s: Path, d: Path) -> bool:
            if Path(s).resolve() == src.resolve():
                raise OSError(errno.EXDEV, "cross-device")
            return real_try_rn(s, d)

        with (
            mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_src),
            mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=_fail_empty_dir_sec),
        ):
            st_mf, _h, b_mf = self.json_request(
                "POST",
                "/_tfb/api/move",
                {"sources": ["/d03_src"], "destination": "/d03_dst", "expected": {"/d03_src": src_spec}, "expected_dest_id": dst_id},
            )
        self.assertEqual((st_mf, b_mf.get("code")), (409, "secondary_data_unsupported"), b_mf)
        self.assertIn("user.tfb.test", b_mf.get("failed_attrs", []), b_mf)
        self.assertTrue(any("d03_src/empty" in p for p in b_mf.get("failed_paths", [])), b_mf)
        self.assertFalse((dst / "d03_src").exists())
        self.assertTrue(src.exists() and member.exists())

        # 3. Capable simulated-EXDEV Move preserves dir xattrs and removes source cleanly.
        with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_src):
            st_mok, _h, b_mok = self.json_request(
                "POST",
                "/_tfb/api/move",
                {"sources": ["/d03_src"], "destination": "/d03_dst", "expected": {"/d03_src": src_spec}, "expected_dest_id": dst_id},
            )
        self.assertEqual(st_mok, 200, b_mok)
        self.assertFalse(src.exists())
        if hasattr(os, "setxattr"):
            self.assertEqual(os.getxattr(dst / "d03_src", "user.tfb.test"), b"root-tag")
            self.assertEqual(os.getxattr(dst / "d03_src" / "empty", "user.tfb.test"), b"empty-tag")
            self.assertEqual(os.getxattr(dst / "d03_src" / "ro555", "user.tfb.test"), b"ro555-tag")
        os.chmod(dst / "d03_src" / "ro555", 0o755)

        # 4. Save secondary_data_unsupported includes failed_paths.
        sf = self.root / "d03_save.txt"
        sf.write_text("before\n", encoding="utf-8")
        if hasattr(os, "setxattr"):
            os.setxattr(sf, "user.tfb.test", b"keep-me")
        sf_rev = self._edit_rev("/d03_save.txt")
        with mock.patch.object(
            BUNDLE,
            "write_and_verify_secondary_data",
            side_effect=BUNDLE.SecondaryDataUnsupportedError(sf, ["user.tfb.test"], failed_paths=[str(sf)]),
        ):
            st_sv, _h, b_sv = self.json_request(
                "POST", "/_tfb/api/save", {"path": "/d03_save.txt", "content": "after\n", "expected_rev": sf_rev},
            )
        self.assertEqual((st_sv, b_sv.get("code")), (409, "secondary_data_unsupported"), b_sv)
        self.assertTrue(any("d03_save.txt" in p for p in b_sv.get("failed_paths", [])), b_sv)
        self.assertEqual(sf.read_text(encoding="utf-8"), "before\n")

    def test_v230_d06_active_operation_in_parent_and_orphan_exclusion_api(self) -> None:
        orig_orphans = set(BUNDLE._INT_ORPHAN_STAGING_INODES)

        def _restore_orphans() -> None:
            with BUNDLE._FS_STAGING_LOCK:
                BUNDLE._INT_ORPHAN_STAGING_INODES.clear()
                BUNDLE._INT_ORPHAN_STAGING_INODES.update(orig_orphans)

        self.addCleanup(_restore_orphans)

        anc = self.root / "d06_anc"
        child = anc / "child"
        child.mkdir(parents=True)
        other_dst = self.root / "d06_other"
        other_dst.mkdir()
        other_dst_id = self._dir_id("/d06_other")

        # 1. Active StagingScope(kind="operation") blocks Rename/Move/Delete on target & ancestor with active_operation_in_parent.
        with BUNDLE.StagingScope(child, root=self.root, kind="operation", is_dir=True):
            anc_spec = self._entry_spec("/d06_anc")
            child_spec = self._entry_spec("/d06_anc/child")
            for path_key, spec in (("/d06_anc/child", child_spec), ("/d06_anc", anc_spec)):
                st_r, _h, b_r = self.json_request(
                    "POST", "/_tfb/api/rename",
                    {"path": path_key, "new_name": "renamed_x", "expected_kind": "dir", "expected_rev": spec["rev"]},
                )
                self.assertEqual((st_r, b_r.get("code")), (409, "active_operation_in_parent"), b_r)
                st_m, _h, b_m = self.json_request(
                    "POST", "/_tfb/api/move",
                    {"sources": [path_key], "destination": "/d06_other", "expected": {path_key: spec}, "expected_dest_id": other_dst_id},
                )
                self.assertEqual((st_m, b_m.get("code")), (409, "active_operation_in_parent"), b_m)
                st_d, _h, b_d = self.json_request(
                    "POST", "/_tfb/api/delete",
                    {"paths": [path_key], "expected": {path_key: spec}},
                )
                self.assertEqual((st_d, b_d.get("code")), (409, "active_operation_in_parent"), b_d)

        # 2. External parent rename during recursive Copy & single-file Copy returns 409 dest_changed and leaves zero residue.
        src_tree = self.root / "d06_src_tree"
        src_tree.mkdir()
        (src_tree / "m.bin").write_bytes(b"PAYLOAD-D06")
        src_tree_spec = self._entry_spec("/d06_src_tree")
        dest_p = self.root / "d06_cp_parent"
        dest_p.mkdir()
        dest_p_id = self._dir_id("/d06_cp_parent")
        moved_p = self.root / "d06_cp_parent_moved"
        real_cfv = BUNDLE.copy_file_verified

        def _rename_parent_mid_copy(src_p, dst_p, *args, **kwargs):
            res = real_cfv(src_p, dst_p, *args, **kwargs)
            if dest_p.exists() and not moved_p.exists():
                os.rename(dest_p, moved_p)
            return res

        with mock.patch.object(BUNDLE, "copy_file_verified", side_effect=_rename_parent_mid_copy):
            st_cp, _h, b_cp = self.json_request(
                "POST", "/_tfb/api/copy",
                {"sources": ["/d06_src_tree"], "destination": "/d06_cp_parent", "expected": {"/d06_src_tree": src_tree_spec}, "expected_dest_id": dest_p_id},
            )
        self.assertEqual((st_cp, b_cp.get("code")), (409, "dest_changed"), b_cp)
        self.assertEqual(list(moved_p.iterdir()), [])
        self.assertTrue((src_tree / "m.bin").exists())

        # Single-file Copy with parent rename mid-copy.
        os.rename(moved_p, dest_p)
        src_file_spec = self._entry_spec("/d06_src_tree/m.bin")
        with mock.patch.object(BUNDLE, "copy_file_verified", side_effect=_rename_parent_mid_copy):
            st_sf, _h, b_sf = self.json_request(
                "POST", "/_tfb/api/copy",
                {"sources": ["/d06_src_tree/m.bin"], "destination": "/d06_cp_parent", "expected": {"/d06_src_tree/m.bin": src_file_spec}, "expected_dest_id": dest_p_id},
            )
        self.assertEqual((st_sf, b_sf.get("code")), (409, "dest_changed"), b_sf)
        self.assertEqual(list(moved_p.iterdir()), [])

        # 3. Quarantined orphan in _INT_ORPHAN_STAGING_INODES is excluded from list, search, copy, GET/POST archive.
        import io
        import zipfile

        orphan_dir = moved_p / ".tfb-tmp-dir-orphan-1"
        orphan_dir.mkdir()
        (orphan_dir / "secret_partial.bin").write_bytes(b"ORPHAN-DATA")
        (moved_p / "legit.txt").write_bytes(b"LEGIT")
        ost = orphan_dir.lstat()
        with BUNDLE._FS_STAGING_LOCK:
            BUNDLE._INT_ORPHAN_STAGING_INODES.add((ost.st_dev, ost.st_ino))

        st_li, _h, b_li = self.json_request("GET", "/_tfb/api/list?path=/d06_cp_parent_moved")
        self.assertEqual(st_li, 200)
        self.assertEqual([e["name"] for e in b_li["entries"]], ["legit.txt"])
        st_sr, _h, b_sr = self.json_request("GET", "/_tfb/api/search?path=/d06_cp_parent_moved&q=secret")
        self.assertEqual(st_sr, 200)
        self.assertEqual(b_sr["entries"], [])
        st_cp2, _h, b_cp2 = self.json_request(
            "POST", "/_tfb/api/copy",
            {"sources": ["/d06_cp_parent_moved"], "destination": "/d06_other", "expected": {"/d06_cp_parent_moved": self._entry_spec("/d06_cp_parent_moved")}, "expected_dest_id": other_dst_id},
        )
        self.assertEqual(st_cp2, 200, b_cp2)
        self.assertEqual([p.name for p in (other_dst / "d06_cp_parent_moved").iterdir()], ["legit.txt"])

        for method, ep, body in (
            ("GET", "/_tfb/archive/d06_cp_parent_moved?format=zip", None),
            ("POST", "/_tfb/api/archive", json.dumps({"paths": ["/d06_cp_parent_moved"], "format": "zip"}).encode("utf-8")),
        ):
            hdrs = {"Content-Type": "application/json"} if method == "POST" else None
            st_a, _h, raw_a = self.request(method, ep, body=body, headers=hdrs)
            self.assertEqual(st_a, 200)
            with zipfile.ZipFile(io.BytesIO(raw_a)) as zf:
                names = zf.namelist()
            self.assertFalse(any("tfb-tmp" in n or "secret_partial" in n for n in names), names)

    def test_v230_d08_d10_and_4_1_hard_links_and_post_pub_dest_drift(self) -> None:
        # 1. D10: Same-volume batch Move, Delete, Copy of hard links A, B + C with external sibling D.
        for order_name, pair in (("AB", ("a.txt", "b.txt")), ("BA", ("b.txt", "a.txt"))):
            sub = self.root / f"d10_mv_{order_name}"
            dst = self.root / f"d10_mv_dst_{order_name}"
            sub.mkdir()
            dst.mkdir()
            fa, fb, fc, fd = sub / "a.txt", sub / "b.txt", sub / "c.txt", sub / "d_ext.txt"
            fa.write_bytes(b"SHARED-PAYLOAD-D10")
            os.link(fa, fb)
            os.link(fa, fd)
            fc.write_bytes(b"INDEP-C")
            dst_id = self._dir_id(f"/{dst.name}")
            srcs = [f"/{sub.name}/{pair[0]}", f"/{sub.name}/{pair[1]}", f"/{sub.name}/c.txt"]
            exp = {s: self._entry_spec(s) for s in srcs}
            st_m, _h, b_m = self.json_request("POST", "/_tfb/api/move", {"sources": srcs, "destination": f"/{dst.name}", "expected": exp, "expected_dest_id": dst_id})
            self.assertEqual(st_m, 200, (order_name, b_m))
            self.assertEqual((dst / "a.txt").stat().st_ino, (dst / "b.txt").stat().st_ino)
            self.assertEqual((dst / "a.txt").stat().st_ino, fd.stat().st_ino)
            self.assertEqual((dst / "c.txt").read_bytes(), b"INDEP-C")

            # Batch Delete both orders leaves external sibling D intact (nlink=1).
            dsub = self.root / f"d10_del_{order_name}"
            dsub.mkdir()
            da, db, dc, dd = dsub / "a.txt", dsub / "b.txt", dsub / "c.txt", dsub / "d_ext.txt"
            da.write_bytes(b"SHARED-DEL")
            os.link(da, db)
            os.link(da, dd)
            dc.write_bytes(b"INDEP-DEL")
            dsrcs = [f"/{dsub.name}/{pair[0]}", f"/{dsub.name}/{pair[1]}", f"/{dsub.name}/c.txt"]
            d_exp = {s: self._entry_spec(s) for s in dsrcs}
            st_dl, _h, b_dl = self.json_request("POST", "/_tfb/api/delete", {"paths": dsrcs, "expected": d_exp})
            self.assertEqual(st_dl, 200, (order_name, b_dl))
            self.assertEqual(dd.read_bytes(), b"SHARED-DEL")
            self.assertEqual(dd.stat().st_nlink, 1)

        # Intervening external unlink of D between item 1 (a.txt) and item 2 (b.txt) MUST trigger 409 conflict!
        race_d = self.root / "d10_race"
        race_d.mkdir()
        ra, rb, rc, rd = race_d / "a.txt", race_d / "b.txt", race_d / "c.txt", race_d / "d_ext.txt"
        ra.write_bytes(b"RACE-LINK")
        os.link(ra, rb)
        os.link(ra, rd)
        rc.write_bytes(b"RACE-C")
        r_srcs = [f"/d10_race/{n}" for n in ("a.txt", "b.txt", "c.txt")]
        r_exp = {s: self._entry_spec(s) for s in r_srcs}
        orig_record = BUNDLE.BatchInodeTracker.record_self_mutation
        injected = {"done": False}

        def _unlink_ext_mid_batch(self_tr, ino_key, probe_p, expected_nlink_delta=-1):
            if not injected["done"]:
                injected["done"] = True
                rd.unlink()
            return orig_record(self_tr, ino_key, probe_p, expected_nlink_delta)

        with mock.patch.object(BUNDLE.BatchInodeTracker, "record_self_mutation", _unlink_ext_mid_batch):
            st_rr, _h, b_rr = self.json_request("POST", "/_tfb/api/delete", {"paths": r_srcs, "expected": r_exp})
        self.assertEqual((st_rr, b_rr.get("code")), (409, "conflict"), b_rr)
        self.assertTrue(rb.exists() and rc.exists())

        # 2. D08: EXDEV Move of folder with 2 and 3 hard links (flat & nested).
        real_try_rn = BUNDLE._fs_try_rename_noreplace
        real_caps = BUNDLE.get_volume_capabilities
        for count in (2, 3):
            hd_src = self.root / f"d08_src_{count}"
            hd_sub = hd_src / "nested"
            hd_sub.mkdir(parents=True)
            hd_dst = self.root / f"d08_dst_{count}"
            hd_dst.mkdir()
            first = hd_src / "link0.bin"
            first.write_bytes(f"D08-DATA-{count}".encode("utf-8"))
            os.link(first, hd_src / "link1.bin")
            if count == 3:
                os.link(first, hd_sub / "link2.bin")
            hd_spec = self._entry_spec(f"/{hd_src.name}")
            hd_dst_id = self._dir_id(f"/{hd_dst.name}")

            def _exdev_hd(s: Path, d: Path, _target=hd_src) -> bool:
                if Path(s).resolve() == _target.resolve():
                    raise OSError(errno.EXDEV, "cross-device")
                return real_try_rn(s, d)

            # Unsupported hard-link destination refuses BEFORE retiring any source.
            no_hl_caps = dict(real_caps(hd_dst))
            no_hl_caps["supports_hardlink"] = False
            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_hd),
                mock.patch.object(BUNDLE, "get_volume_capabilities", return_value=no_hl_caps),
            ):
                st_u, _h, b_u = self.json_request(
                    "POST", "/_tfb/api/move",
                    {"sources": [f"/{hd_src.name}"], "destination": f"/{hd_dst.name}", "expected": {f"/{hd_src.name}": hd_spec}, "expected_dest_id": hd_dst_id},
                )
            self.assertEqual((st_u, b_u.get("code")), (409, "hard_link_cross_volume_unsupported"), b_u)
            self.assertTrue(b_u.get("groups") and b_u.get("hard_link_groups") and b_u.get("hint"), b_u)
            self.assertTrue(first.exists() and (hd_src / "link1.bin").exists())
            self.assertFalse((hd_dst / hd_src.name).exists())

            # Supported hard-link destination preserves shared inode and retires source cleanly.
            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_hd):
                st_ok, _h, b_ok = self.json_request(
                    "POST", "/_tfb/api/move",
                    {"sources": [f"/{hd_src.name}"], "destination": f"/{hd_dst.name}", "expected": {f"/{hd_src.name}": hd_spec}, "expected_dest_id": hd_dst_id},
                )
            self.assertEqual(st_ok, 200, b_ok)
            self.assertFalse(hd_src.exists())
            pub_root = hd_dst / hd_src.name
            self.assertEqual((pub_root / "link0.bin").stat().st_ino, (pub_root / "link1.bin").stat().st_ino)
            if count == 3:
                self.assertEqual((pub_root / "link0.bin").stat().st_ino, (pub_root / "nested" / "link2.bin").stat().st_ino)

        # 3. Section 4.1: Post-publication destination truncation retains source with 409 partial_source_retained.
        s41_src = self.root / "s41_file.bin"
        s41_src.write_bytes(b"Z" * 65536)
        s41_dst = self.root / "s41_dst"
        s41_dst.mkdir()
        s41_spec = self._entry_spec("/s41_file.bin")
        s41_dst_id = self._dir_id("/s41_dst")
        real_pub = BUNDLE._fs_publish_file_once_no_clobber

        def _exdev_s41(s: Path, d: Path) -> bool:
            if Path(s).resolve() == s41_src.resolve():
                raise OSError(errno.EXDEV, "cross-device")
            return real_try_rn(s, d)

        def _truncate_after_pub(tmp_p: Path, dst_p: Path) -> None:
            real_pub(tmp_p, dst_p)
            dst_p.write_bytes(b"X" * 1024)

        with (
            mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_s41),
            mock.patch.object(BUNDLE, "_fs_publish_file_once_no_clobber", side_effect=_truncate_after_pub),
        ):
            st_41, _h, b_41 = self.json_request(
                "POST", "/_tfb/api/move",
                {"sources": ["/s41_file.bin"], "destination": "/s41_dst", "expected": {"/s41_file.bin": s41_spec}, "expected_dest_id": s41_dst_id},
            )
        self.assertEqual((st_41, b_41.get("code")), (409, "partial_source_retained"), b_41)
        self.assertTrue(b_41.get("retained_sources") and b_41.get("hint"), b_41)
        self.assertEqual(s41_src.read_bytes(), b"Z" * 65536)
        self.assertEqual((s41_dst / "s41_file.bin").stat().st_size, 1024)

    def test_v232_ignore_secondary_data_escape_hatch_copy_move_save(self) -> None:
        import errno

        dst = self.root / "v232_sec_dst"
        dst.mkdir()
        dst_id = self._dir_id("/v232_sec_dst")

        # 1. Save: default 409 secondary_data_unsupported; ignore_secondary_data=True succeeds
        sv_f = self.root / "v232_sv.txt"
        sv_f.write_text("before-save\n", encoding="utf-8")
        st_e, _h, d_e = self.json_request("GET", "/_tfb/api/text?path=/v232_sv.txt&mode=edit")
        self.assertEqual(st_e, 200, d_e)
        edit_rev = d_e["rev"]

        def _fail_sec(dst_p, _sec, src_p=None):
            raise BUNDLE.SecondaryDataUnsupportedError(Path(src_p or dst_p), ["user.v232.tag"])

        with mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=_fail_sec):
            st_sv0, _h, b_sv0 = self.json_request(
                "POST",
                "/_tfb/api/save",
                {"path": "/v232_sv.txt", "content": "after-save\n", "expected_rev": edit_rev},
            )
            self.assertEqual((st_sv0, b_sv0.get("code")), (409, "secondary_data_unsupported"), b_sv0)
            self.assertEqual(sv_f.read_text(encoding="utf-8"), "before-save\n")

            st_sv1, _h, b_sv1 = self.json_request(
                "POST",
                "/_tfb/api/save",
                {
                    "path": "/v232_sv.txt",
                    "content": "after-save\n",
                    "expected_rev": edit_rev,
                    "ignore_secondary_data": True,
                },
            )
        self.assertEqual(st_sv1, 200, b_sv1)
        self.assertEqual(sv_f.read_text(encoding="utf-8"), "after-save\n")

        # 2. Copy (file & dir): default 409 secondary_data_unsupported; ignore_secondary_data=True succeeds
        cp_f = self.root / "v232_cp.txt"
        cp_f.write_bytes(b"copy-sec-bytes")
        cp_d = self.root / "v232_cp_dir"
        cp_d.mkdir()
        (cp_d / "inner.txt").write_bytes(b"copy-dir-bytes")
        cp_f_spec = self._entry_spec("/v232_cp.txt")
        cp_d_spec = self._entry_spec("/v232_cp_dir")

        with mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=_fail_sec):
            for src_p, spec in (("/v232_cp.txt", cp_f_spec), ("/v232_cp_dir", cp_d_spec)):
                st_c0, _h, b_c0 = self.json_request(
                    "POST",
                    "/_tfb/api/copy",
                    {"sources": [src_p], "destination": "/v232_sec_dst", "expected": {src_p: spec}, "expected_dest_id": dst_id},
                )
                self.assertEqual((st_c0, b_c0.get("code")), (409, "secondary_data_unsupported"), (src_p, b_c0))
                st_c1, _h, b_c1 = self.json_request(
                    "POST",
                    "/_tfb/api/copy",
                    {
                        "sources": [src_p],
                        "destination": "/v232_sec_dst",
                        "expected": {src_p: spec},
                        "expected_dest_id": dst_id,
                        "ignore_secondary_data": True,
                    },
                )
                self.assertEqual(st_c1, 200, (src_p, b_c1))
        self.assertEqual((dst / "v232_cp.txt").read_bytes(), b"copy-sec-bytes")
        self.assertEqual((dst / "v232_cp_dir" / "inner.txt").read_bytes(), b"copy-dir-bytes")

        # 3. Move (EXDEV file & dir): default 409 secondary_data_unsupported; ignore_secondary_data=True succeeds & cleans src
        mv_f = self.root / "v232_mv.txt"
        mv_f.write_bytes(b"move-sec-bytes")
        mv_d = self.root / "v232_mv_dir"
        mv_d.mkdir()
        (mv_d / "leaf.txt").write_bytes(b"move-dir-bytes")
        mv_f_spec = self._entry_spec("/v232_mv.txt")
        mv_d_spec = self._entry_spec("/v232_mv_dir")
        real_try_rn = BUNDLE._fs_try_rename_noreplace
        exdev_srcs = {os.path.abspath(str(mv_f)), os.path.abspath(str(mv_d))}

        def _exdev_mv(s: Path, d: Path) -> bool:
            if os.path.abspath(str(s)) in exdev_srcs:
                raise OSError(errno.EXDEV, "cross-device")
            return real_try_rn(s, d)

        with (
            mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_mv),
            mock.patch.object(BUNDLE, "write_and_verify_secondary_data", side_effect=_fail_sec),
        ):
            for src_p, spec in (("/v232_mv.txt", mv_f_spec), ("/v232_mv_dir", mv_d_spec)):
                st_m0, _h, b_m0 = self.json_request(
                    "POST",
                    "/_tfb/api/move",
                    {"sources": [src_p], "destination": "/v232_sec_dst", "expected": {src_p: spec}, "expected_dest_id": dst_id},
                )
                self.assertEqual((st_m0, b_m0.get("code")), (409, "secondary_data_unsupported"), (src_p, b_m0))
                st_m1, _h, b_m1 = self.json_request(
                    "POST",
                    "/_tfb/api/move",
                    {
                        "sources": [src_p],
                        "destination": "/v232_sec_dst",
                        "expected": {src_p: spec},
                        "expected_dest_id": dst_id,
                        "ignore_secondary_data": True,
                    },
                )
                self.assertEqual(st_m1, 200, (src_p, b_m1))
        self.assertFalse(mv_f.exists())
        self.assertFalse(mv_d.exists())
        self.assertEqual((dst / "v232_mv.txt").read_bytes(), b"move-sec-bytes")
        self.assertEqual((dst / "v232_mv_dir" / "leaf.txt").read_bytes(), b"move-dir-bytes")
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in dst.iterdir()))

    def test_v232_break_hard_links_escape_hatch_cross_volume_move(self) -> None:
        import errno

        src_dir = self.root / "v232_hl_src"
        (src_dir / "sub").mkdir(parents=True)
        a_p = src_dir / "a.txt"
        b_p = src_dir / "b.txt"
        a_p.write_bytes(b"hard-linked-payload")
        os.link(a_p, b_p)
        (src_dir / "sub" / "c.txt").write_bytes(b"independent-leaf")
        self.assertEqual(a_p.lstat().st_ino, b_p.lstat().st_ino)

        dst = self.root / "v232_hl_dst"
        dst.mkdir()
        dst_id = self._dir_id("/v232_hl_dst")
        src_spec = self._entry_spec("/v232_hl_src")
        src_abs = os.path.abspath(str(src_dir))
        real_try_rn = BUNDLE._fs_try_rename_noreplace

        def _exdev_hl(s: Path, d: Path) -> bool:
            if os.path.abspath(str(s)) == src_abs:
                raise OSError(errno.EXDEV, "cross-device")
            return real_try_rn(s, d)

        no_hl_caps = dict(BUNDLE.get_volume_capabilities(dst), supports_hardlink=False)

        with (
            mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_hl),
            mock.patch.object(BUNDLE, "get_volume_capabilities", return_value=no_hl_caps),
        ):
            # Default (break_hard_links=False) still returns 409 hard_link_cross_volume_unsupported
            st_0, _h, b_0 = self.json_request(
                "POST",
                "/_tfb/api/move",
                {"sources": ["/v232_hl_src"], "destination": "/v232_hl_dst", "expected": {"/v232_hl_src": src_spec}, "expected_dest_id": dst_id},
            )
            self.assertEqual((st_0, b_0.get("code")), (409, "hard_link_cross_volume_unsupported"), b_0)
            self.assertTrue(src_dir.is_dir())
            self.assertFalse((dst / "v232_hl_src").exists())

            # With break_hard_links=True: materializes independent copies and cleanly removes source directory
            st_1, _h, b_1 = self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/v232_hl_src"],
                    "destination": "/v232_hl_dst",
                    "expected": {"/v232_hl_src": src_spec},
                    "expected_dest_id": dst_id,
                    "break_hard_links": True,
                },
            )
        self.assertEqual(st_1, 200, b_1)
        self.assertFalse(src_dir.exists())
        dst_a = dst / "v232_hl_src" / "a.txt"
        dst_b = dst / "v232_hl_src" / "b.txt"
        self.assertEqual(dst_a.read_bytes(), b"hard-linked-payload")
        self.assertEqual(dst_b.read_bytes(), b"hard-linked-payload")
        self.assertNotEqual(dst_a.lstat().st_ino, dst_b.lstat().st_ino)
        self.assertEqual(dst_a.lstat().st_nlink, 1)
        self.assertEqual(dst_b.lstat().st_nlink, 1)
        self.assertEqual((dst / "v232_hl_src" / "sub" / "c.txt").read_bytes(), b"independent-leaf")
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in dst.iterdir()))

    def test_v233_conflict_409_error_strings_omit_please_refresh_while_preserving_invariants(self) -> None:
        # Static guard: no '; please refresh' remains anywhere in src/tfb/http_api_write.py.
        write_py = (REPO_ROOT / "src" / "tfb" / "http_api_write.py").read_text(encoding="utf-8")
        self.assertNotIn("; please refresh", write_py)

        dst = self.root / "v233_dst"
        dst.mkdir()
        aside = self.root / "v233_aside"
        aside.mkdir()
        dst_id = self._dir_id("/v233_dst")

        def _assert_clean_conflict(st: int, body: dict, expected_sub: str) -> None:
            self.assertEqual(st, 409, body)
            self.assertEqual(body.get("code"), "conflict", body)
            err = str(body.get("error") or "")
            self.assertIn(expected_sub, err, body)
            self.assertNotIn("; please refresh", err, body)

        # 1. Same-inode modification (without force) across delete, rename, move, copy.
        live = self.root / "v233_live.log"
        live.write_text("line1\n", encoding="utf-8")
        spec_live = self._entry_spec("/v233_live.log")
        with live.open("a", encoding="utf-8") as fh:
            fh.write("line2\n")

        _assert_clean_conflict(
            *self.json_request("POST", "/_tfb/api/delete", {"paths": ["/v233_live.log"], "expected": {"/v233_live.log": spec_live}})[0::2],
            "changed on disk",
        )
        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/rename",
                {"path": "/v233_live.log", "new_name": "v233_live_rn.log", "expected_kind": "file", "expected_rev": spec_live["rev"]},
            )[0::2],
            "changed on disk",
        )
        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/move",
                {"sources": ["/v233_live.log"], "destination": "/v233_dst", "expected": {"/v233_live.log": spec_live}, "expected_dest_id": dst_id},
            )[0::2],
            "changed on disk",
        )
        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/v233_live.log"], "destination": "/v233_dst", "expected": {"/v233_live.log": spec_live}, "expected_dest_id": dst_id},
            )[0::2],
            "changed on disk",
        )

        # 2. Different-inode file replacement WITH force=True MUST still fail 409 "was replaced on disk".
        swap = self.root / "v233_swap.txt"
        swap.write_bytes(b"orig-inode-bytes")
        spec_swap = self._entry_spec("/v233_swap.txt")
        swap.rename(aside / "v233_swap_old.txt")
        swap.write_bytes(b"replacement-bytes")

        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/delete",
                {"paths": ["/v233_swap.txt"], "expected": {"/v233_swap.txt": spec_swap}, "force": True},
            )[0::2],
            "was replaced on disk",
        )
        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/rename",
                {
                    "path": "/v233_swap.txt",
                    "new_name": "v233_swap_rn.txt",
                    "expected_kind": "file",
                    "expected_rev": spec_swap["rev"],
                    "force": True,
                },
            )[0::2],
            "was replaced on disk",
        )
        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/v233_swap.txt"],
                    "destination": "/v233_dst",
                    "expected": {"/v233_swap.txt": spec_swap},
                    "expected_dest_id": dst_id,
                    "force": True,
                },
            )[0::2],
            "was replaced on disk",
        )
        self.assertEqual(swap.read_bytes(), b"replacement-bytes")

        # 3. File -> directory kind change WITH force=True MUST still fail 409 "changed on disk".
        kswap = self.root / "v233_kind"
        kswap.write_text("file-before", encoding="utf-8")
        spec_kind = self._entry_spec("/v233_kind")
        kswap.unlink()
        kswap.mkdir()
        (kswap / "keep.txt").write_text("keep", encoding="utf-8")

        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/delete",
                {"paths": ["/v233_kind"], "expected": {"/v233_kind": spec_kind}, "force": True},
            )[0::2],
            "changed on disk",
        )
        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/rename",
                {
                    "path": "/v233_kind",
                    "new_name": "v233_kind_rn",
                    "expected_kind": "file",
                    "expected_rev": spec_kind["rev"],
                    "force": True,
                },
            )[0::2],
            "changed on disk",
        )
        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/v233_kind"],
                    "destination": "/v233_dst",
                    "expected": {"/v233_kind": spec_kind},
                    "expected_dest_id": dst_id,
                    "force": True,
                },
            )[0::2],
            "changed on disk",
        )
        self.assertEqual((kswap / "keep.txt").read_text(encoding="utf-8"), "keep")

        # 4. Inline /save stale expected_rev -> 409 conflict "changed on disk" without "; please refresh".
        ed = self.root / "v233_edit.txt"
        ed.write_text("v1\n", encoding="utf-8")
        st_txt, _h, d_txt = self.json_request("GET", "/_tfb/api/text?path=/v233_edit.txt")
        self.assertEqual(st_txt, 200, d_txt)
        stale_rev = str(d_txt["rev"])
        ed.write_text("v2-external\n", encoding="utf-8")
        _assert_clean_conflict(
            *self.json_request(
                "POST",
                "/_tfb/api/save",
                {"path": "/v233_edit.txt", "content": "my-draft\n", "eol": "lf", "bom": False, "expected_rev": stale_rev},
            )[0::2],
            "changed on disk",
        )
        self.assertEqual(ed.read_text(encoding="utf-8"), "v2-external\n")


class V221AuthAndReadOnlyApiTests(ServerCase):
    token = "secret-v221-tok"
    read_only = True

    def test_thumb_snippet_and_diff_require_auth_and_work_readonly(self) -> None:
        tiny_thumb = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
        (self.root / "t.jpg").write_bytes(_build_jpeg_with_ifd1_thumb(tiny_thumb))
        (self.root / "x.txt").write_text("alpha\n", encoding="utf-8")
        (self.root / "y.txt").write_text("beta\n", encoding="utf-8")

        for ep in (
            "/_tfb/api/thumb?path=/t.jpg",
            "/_tfb/api/text?path=/x.txt&snippet=1",
            "/_tfb/api/diff?a=/x.txt&b=/y.txt",
        ):
            self.assertEqual(self.request("GET", ep)[0], 401, ep)
            self.assertEqual(self.request("GET", ep, headers={"X-TFB-Token": self.token})[0], 200, ep)

    def test_v224_wave3_search_and_diff_slice_require_auth_and_work_readonly(self) -> None:
        (self.root / "x.txt").write_text("alpha\n", encoding="utf-8")
        (self.root / "y.txt").write_text("beta\n", encoding="utf-8")

        search_ep = "/_tfb/api/search?path=/&q=x.txt&include_hidden=0"
        self.assertEqual(self.request("GET", search_ep)[0], 401)
        st_s, _, d_s = self.json_request("GET", search_ep, headers={"X-TFB-Token": self.token})
        self.assertEqual(st_s, 200)
        self.assertEqual([str(e["path"]) for e in d_s["entries"]], ["/x.txt"])

        slice_ep = "/_tfb/api/diff?a=/x.txt&b=/y.txt&slice_a=0:1&slice_b=0:1&rev_a=stale"
        self.assertEqual(self.request("GET", slice_ep)[0], 401)
        st_d, _, d_d = self.json_request("GET", slice_ep, headers={"X-TFB-Token": self.token})
        self.assertEqual(st_d, 409)
        self.assertEqual(d_d.get("code"), "file_changed")

    def test_v240_wave1_api_search_truncation_auth_and_readonly(self) -> None:
        for idx in range(201):
            (self.root / f"authmatch-{idx:03d}.txt").write_text("m", encoding="utf-8")

        search_ep = "/_tfb/api/search?path=/&q=authmatch"
        self.assertEqual(self.request("GET", search_ep)[0], 401)
        st_s, _, d_s = self.json_request("GET", search_ep, headers={"X-TFB-Token": self.token})
        self.assertEqual(st_s, 200)
        self.assertEqual(len(d_s["entries"]), 200)
        self.assertIs(d_s["truncated"], True)
        self.assertEqual(d_s["truncation_reason"], "limit")
        self.assertEqual(d_s["result_limit"], 200)

        # POST /_tfb/api/archive remains read-only-safe behind auth + CSRF
        st_a, _, arc_bytes = self.request(
            "POST",
            "/_tfb/api/archive",
            body=json.dumps({"paths": ["/authmatch-000.txt"], "format": "zip"}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-TFB-Token": self.token,
                "X-TFB-Action": "1",
            },
        )
        self.assertEqual(st_a, 200)
        self.assertTrue(arc_bytes.startswith(b"PK"))




