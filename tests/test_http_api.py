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

    def test_atomic_two_pass_move_and_copy(self) -> None:
        (self.root / "a").mkdir()
        (self.root / "b").mkdir()
        (self.root / "dst").mkdir()
        (self.root / "a" / "ok.txt").write_text("ok", encoding="utf-8")
        (self.root / "a" / "dup.txt").write_text("a-dup", encoding="utf-8")
        (self.root / "b" / "dup.txt").write_text("b-dup", encoding="utf-8")
        (self.root / "dst" / "taken.txt").write_text("existing", encoding="utf-8")
        (self.root / "a" / "taken.txt").write_text("incoming", encoding="utf-8")

        # Item #1 valid + Item #2 409 conflict -> item #1 NOT moved on disk!
        s1, _h1, p1 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {"sources": ["/a/ok.txt", "/a/taken.txt"], "destination": "/dst"},
        )
        self.assertEqual(s1, 409)
        self.assertTrue((self.root / "a" / "ok.txt").exists())
        self.assertFalse((self.root / "dst" / "ok.txt").exists())

        # Intra-batch duplicate basenames -> 409 and both untouched
        s2, _h2, p2 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {"sources": ["/a/dup.txt", "/b/dup.txt"], "destination": "/dst"},
        )
        self.assertEqual(s2, 409)
        self.assertIn("duplicate", str(p2["error"]))
        self.assertTrue((self.root / "a" / "dup.txt").exists())
        self.assertTrue((self.root / "b" / "dup.txt").exists())

        # Item #1 valid + Item #2 real dir into itself -> 400 and item #1 untouched
        (self.root / "sub").mkdir()
        (self.root / "sub" / "child").mkdir()
        s3, _h3, _p3 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {"sources": ["/a/ok.txt", "/sub"], "destination": "/sub/child"},
        )
        self.assertEqual(s3, 400)
        self.assertTrue((self.root / "a" / "ok.txt").exists())
        self.assertFalse((self.root / "sub" / "child" / "ok.txt").exists())

        # Same-dir move returns 200 with count 0
        s4, _h4, p4 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {"sources": ["/a/ok.txt"], "destination": "/a"},
        )
        self.assertEqual(s4, 200)
        self.assertEqual(p4["count"], 0)
        self.assertTrue((self.root / "a" / "ok.txt").exists())

        # Batch copy with duplicate basenames & same-dir succeeds with (1) suffix
        s5, _h5, p5 = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {"sources": ["/a/dup.txt", "/b/dup.txt"], "destination": "/dst"},
        )
        self.assertEqual(s5, 200)
        self.assertEqual(p5["count"], 2)
        self.assertTrue((self.root / "dst" / "dup.txt").exists())
        self.assertTrue((self.root / "dst" / "dup (1).txt").exists())

        s6, _h6, p6 = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {"sources": ["/a/ok.txt"], "destination": "/a"},
        )
        self.assertEqual(s6, 200)
        self.assertEqual(p6["count"], 1)
        self.assertTrue((self.root / "a" / "ok (1).txt").exists())

        # Symlink-to-dir is allowed to move into sibling without false self-nesting error
        link_dir = self.root / "link_to_sub"
        link_dir.symlink_to(self.root / "sub")
        s7, _h7, p7 = self.json_request(
            "POST",
            "/_tfb/api/move",
            {"sources": ["/link_to_sub"], "destination": "/sub"},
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
                {"sources": ["/a/ok.txt", "/outside_dir_link/secret.txt"], "destination": "/dst"},
            )
            self.assertEqual(s8, 403)
            self.assertTrue((self.root / "a" / "ok.txt").exists())
            s9, _h9, _p9 = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/a/ok.txt", "/outside_dir_link/secret.txt"], "destination": "/dst"},
            )
            self.assertEqual(s9, 403)
            s10, _h10, _p10 = self.json_request(
                "POST",
                "/_tfb/api/move",
                {"sources": ["/a/ok.txt"], "destination": "/outside_dir_link"},
            )
            self.assertEqual(s10, 403)
            s11, _h11, _p11 = self.json_request(
                "POST",
                "/_tfb/api/copy",
                {"sources": ["/a/ok.txt"], "destination": "/outside_dir_link"},
            )
            self.assertEqual(s11, 403)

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

