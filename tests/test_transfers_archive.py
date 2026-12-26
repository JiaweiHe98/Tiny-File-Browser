"""Tests for HTTP/1.1 Range/HEAD/ETag downloads, CSP inline preview, atomic uploads, and streaming ZIP/TAR."""

from __future__ import annotations

import io
import json
import socket
import tarfile
import zipfile

from .helpers import ServerCase


class TransferAndArchiveTests(ServerCase):
    def test_head_range_etag_304_and_416_downloads(self) -> None:
        content = bytes(range(256)) * 4  # 1024 bytes
        (self.root / "blob.bin").write_bytes(content)

        # HEAD
        s_head, h_head, b_head = self.request("HEAD", "/_tfb/download/blob.bin")
        self.assertEqual(s_head, 200)
        self.assertEqual(b_head, b"")
        self.assertEqual(h_head["content-length"], "1024")
        self.assertEqual(h_head["accept-ranges"], "bytes")
        etag = h_head["etag"]
        self.assertTrue(etag.startswith('"'))

        # Conditional 304
        s_304, _h, b_304 = self.request("GET", "/_tfb/download/blob.bin", headers={"If-None-Match": etag})
        self.assertEqual(s_304, 304)
        self.assertEqual(b_304, b"")

        # Partial 206 prefix, open-ended, suffix
        s_p1, h_p1, b_p1 = self.request("GET", "/_tfb/download/blob.bin", headers={"Range": "bytes=10-19"})
        self.assertEqual(s_p1, 206)
        self.assertEqual(h_p1["content-range"], "bytes 10-19/1024")
        self.assertEqual(b_p1, content[10:20])

        s_p2, h_p2, b_p2 = self.request("GET", "/_tfb/download/blob.bin", headers={"Range": "bytes=1000-"})
        self.assertEqual(s_p2, 206)
        self.assertEqual(h_p2["content-range"], "bytes 1000-1023/1024")
        self.assertEqual(b_p2, content[1000:])

        s_p3, h_p3, b_p3 = self.request("GET", "/_tfb/download/blob.bin", headers={"Range": "bytes=-16"})
        self.assertEqual(s_p3, 206)
        self.assertEqual(h_p3["content-range"], "bytes 1008-1023/1024")
        self.assertEqual(b_p3, content[-16:])

        # If-Range mismatch serves full 200
        s_ir, _h_ir, b_ir = self.request(
            "GET", "/_tfb/download/blob.bin", headers={"Range": "bytes=0-9", "If-Range": '"stale"'}
        )
        self.assertEqual(s_ir, 200)
        self.assertEqual(len(b_ir), 1024)

        # Unsatisfiable 416
        s_416, h_416, _b_416 = self.request("GET", "/_tfb/download/blob.bin", headers={"Range": "bytes=5000-"})
        self.assertEqual(s_416, 416)
        self.assertEqual(h_416["content-range"], "bytes */1024")

    def test_inline_raw_sets_csp_sandbox_for_html_and_svg(self) -> None:
        (self.root / "xss.svg").write_text("<svg onload='alert(1)'/>", encoding="utf-8")
        s, h, body = self.request("GET", "/_tfb/raw/xss.svg")
        self.assertEqual(s, 200)
        self.assertIn("inline", h["content-disposition"])
        self.assertEqual(h["content-security-policy"], "sandbox")
        self.assertEqual(h["x-content-type-options"], "nosniff")
        self.assertIn(b"<svg", body)

    def test_raw_single_file_upload_and_conflict_policies(self) -> None:
        # Initial upload
        s1, _h, p1 = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=rename",
            b"version1",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "dir/app.conf"},
        )
        self.assertEqual(s1, 200)
        self.assertEqual(p1["saved"], ["/dir/app.conf"])

        # Conflict: skip
        s2, _h, p2 = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=skip",
            b"version2",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "dir/app.conf"},
        )
        self.assertEqual(s2, 200)
        self.assertEqual(p2["skipped"], ["/dir/app.conf"])
        self.assertEqual((self.root / "dir" / "app.conf").read_bytes(), b"version1")

        # Conflict: rename
        s3, _h, p3 = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=rename",
            b"version3",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "dir/app.conf"},
        )
        self.assertEqual(s3, 200)
        self.assertEqual(p3["saved"], ["/dir/app (1).conf"])
        self.assertEqual((self.root / "dir" / "app (1).conf").read_bytes(), b"version3")

        # Conflict: overwrite
        s4, _h, p4 = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=overwrite",
            b"version4",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "dir/app.conf"},
        )
        self.assertEqual(s4, 200)
        self.assertEqual(p4["saved"], ["/dir/app.conf"])
        self.assertEqual((self.root / "dir" / "app.conf").read_bytes(), b"version4")

    def test_aborted_upload_leaves_no_partial_or_temp_files(self) -> None:
        # Send truncated raw upload over raw TCP socket and close abruptly.
        sock = socket.create_connection((self.host, self.port), timeout=5)
        req = (
            "POST /_tfb/api/upload?path=/ HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Content-Type: application/octet-stream\r\n"
            "X-TFB-Filename: aborted.bin\r\n"
            "Content-Length: 100000\r\n\r\n"
        ).encode("ascii") + (b"partial" * 50)
        sock.sendall(req)
        sock.close()

        # Verify server finishes cleaning up by issuing a follow-up list request.
        s, _h, payload = self.json_request("GET", "/_tfb/api/list?path=/")
        self.assertEqual(s, 200)
        self.assertEqual(payload["entries"], [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_multipart_upload_empty_dirs_and_large_file(self) -> None:
        large = b"Z" * (2 * 1024 * 1024)
        body, headers = self.multipart([
            ("empty_dirs", None, json.dumps(["empty_a/empty_b"]).encode("utf-8")),
            ("files", "nested/big.bin", large),
        ])
        s, _h, p = self.json_request("POST", "/_tfb/api/upload?path=/", body, headers)
        self.assertEqual(s, 200)
        self.assertTrue((self.root / "empty_a" / "empty_b").is_dir())
        self.assertEqual((self.root / "nested" / "big.bin").stat().st_size, len(large))

    def test_multipart_upload_empty_dirs_only(self) -> None:
        body, headers = self.multipart([
            ("empty_dirs", None, json.dumps(["empty_only/nested"]).encode("utf-8")),
        ])
        s, _h, p = self.json_request("POST", "/_tfb/api/upload?path=/", body, headers)
        self.assertEqual(s, 200)
        self.assertTrue(p["ok"])
        self.assertTrue(p.get("created_dirs"), f"Expected created_dirs in response: {p}")
        self.assertTrue((self.root / "empty_only" / "nested").is_dir())

    def test_streaming_zip_and_tar_folder_and_bulk_archives(self) -> None:
        proj = self.root / "project"
        (proj / "src").mkdir(parents=True)
        (proj / "empty_dir").mkdir()
        (proj / "src" / "main.py").write_text("print('ok')\n", encoding="utf-8")
        (self.root / "notes.txt").write_text("hello", encoding="utf-8")

        # GET folder ZIP
        s_zip, h_zip, zip_bytes = self.request("GET", "/_tfb/archive/project?format=zip")
        self.assertEqual(s_zip, 200)
        self.assertEqual(h_zip["content-type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("project/src/main.py", names)
            self.assertIn("project/empty_dir/", names)
            self.assertEqual(zf.read("project/src/main.py"), b"print('ok')\n")

        # GET folder TAR.GZ
        s_tar, h_tar, tar_bytes = self.request("GET", "/_tfb/archive/project?format=tar&compress=1")
        self.assertEqual(s_tar, 200)
        self.assertEqual(h_tar["content-type"], "application/gzip")
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
            names = set(tf.getnames())
            self.assertIn("project/src/main.py", names)
            self.assertIn("project/empty_dir", names)

        # POST multi-select ZIP
        s_bulk, _hb, bulk_bytes = self.request(
            "POST",
            "/_tfb/api/archive",
            json.dumps({"paths": ["/project/src/main.py", "/notes.txt"], "format": "zip"}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(s_bulk, 200)
        with zipfile.ZipFile(io.BytesIO(bulk_bytes), "r") as zf:
            self.assertEqual(set(zf.namelist()), {"main.py", "notes.txt"})
            self.assertEqual(zf.read("notes.txt"), b"hello")
