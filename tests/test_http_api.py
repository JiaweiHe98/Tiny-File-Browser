"""End-to-end tests for JSON API, file operations, symlink safety, text preview/edit, and search."""

from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile

from .helpers import BUNDLE, ServerCase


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
        r_status, _h, r_payload = self.json_request(
            "POST", "/_tfb/api/rename", {"path": "/alias_dir", "new_name": "renamed_link"}
        )
        self.assertEqual(r_status, 200)
        self.assertTrue(r_payload["ok"])
        self.assertTrue((self.root / "renamed_link").is_symlink())
        self.assertTrue(real_dir.is_dir())

        # Delete symlink -> unlinks symlink ONLY, target directory remains intact!
        d_status, _h, d_payload = self.json_request("POST", "/_tfb/api/delete", {"paths": ["/renamed_link"]})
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
        s_cp, _h, p_cp = self.json_request(
            "POST", "/_tfb/api/copy", {"sources": ["/a.txt"], "destination": "/folderA"}
        )
        self.assertEqual(s_cp, 200)
        self.assertEqual(p_cp["count"], 1)
        self.assertTrue((self.root / "a.txt").exists())
        self.assertEqual((self.root / "folderA" / "a.txt").read_text(encoding="utf-8"), "alpha")

        # prevent moving folder into itself
        (self.root / "folderA" / "sub").mkdir()
        s_self, _h, _p = self.json_request(
            "POST", "/_tfb/api/move", {"sources": ["/folderA"], "destination": "/folderA/sub"}
        )
        self.assertEqual(s_self, 400)

        # move a.txt into folderB
        s_mv, _h, p_mv = self.json_request(
            "POST", "/_tfb/api/move", {"sources": ["/a.txt"], "destination": "/folderB"}
        )
        self.assertEqual(s_mv, 200)
        self.assertFalse((self.root / "a.txt").exists())
        self.assertTrue((self.root / "folderB" / "a.txt").exists())

        # batch delete
        s_del, _h, p_del = self.json_request("POST", "/_tfb/api/delete", {"paths": ["/folderA", "/folderB"]})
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
            "POST", "/_tfb/api/save", {"path": "/config.ini", "content": "key=new\n"}
        )
        self.assertEqual(s_save, 200)
        self.assertTrue(p_save["ok"])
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
        s_ren, _h, p_ren = self.json_request(
            "POST",
            "/old.txt?action=rename",
            "name=new.txt",
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(s_ren, 200)
        self.assertTrue(p_ren["ok"])
        self.assertTrue((self.root / "new.txt").exists())

        s_del, _h, p_del = self.json_request("POST", "/new.txt?action=delete")
        self.assertEqual(s_del, 200)
        self.assertFalse((self.root / "new.txt").exists())
