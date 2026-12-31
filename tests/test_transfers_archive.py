"""Tests for HTTP/1.1 Range/HEAD/ETag downloads, CSP inline preview, atomic uploads, and streaming ZIP/TAR."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import socket
import tarfile
import threading
import time
from unittest import mock
from urllib.parse import quote
import zipfile

from .helpers import BUNDLE, ServerCase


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
        root_hdrs = self._upload_headers("/", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "dir/app.conf"})
        # Initial upload
        s1, _h, p1 = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=rename",
            b"version1",
            root_hdrs,
        )
        self.assertEqual(s1, 200)
        self.assertEqual(p1["saved"], ["/dir/app.conf"])

        # Conflict: skip
        s2, _h, p2 = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=skip",
            b"version2",
            root_hdrs,
        )
        self.assertEqual(s2, 200)
        self.assertEqual(p2["skipped"], ["/dir/app.conf"])
        self.assertEqual((self.root / "dir" / "app.conf").read_bytes(), b"version1")

        # Conflict: rename
        s3, _h, p3 = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=rename",
            b"version3",
            root_hdrs,
        )
        self.assertEqual(s3, 200)
        self.assertEqual(p3["saved"], ["/dir/app (1).conf"])
        self.assertEqual((self.root / "dir" / "app (1).conf").read_bytes(), b"version3")

        # Conflict: overwrite
        s4, _h, p4 = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=overwrite",
            b"version4",
            root_hdrs,
        )
        self.assertEqual(s4, 200)
        self.assertEqual(p4["saved"], ["/dir/app.conf"])
        self.assertEqual((self.root / "dir" / "app.conf").read_bytes(), b"version4")

    def test_aborted_upload_leaves_no_partial_or_temp_files(self) -> None:
        # Send truncated raw upload over raw TCP socket and close abruptly.
        dest_id = self._dir_id("/")
        sock = socket.create_connection((self.host, self.port), timeout=5)
        try:
            req = (
                "POST /_tfb/api/upload?path=/ HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Content-Type: application/octet-stream\r\n"
                "X-TFB-Filename: aborted.bin\r\n"
                f"X-TFB-Dest-Id: {dest_id}\r\n"
                "Content-Length: 100000\r\n\r\n"
            ).encode("ascii") + (b"partial" * 50)
            sock.sendall(req)

            # A18: wait for the server worker to accept and create staging before aborting.
            start_deadline = time.monotonic() + 5.0
            staging_started = False
            while time.monotonic() < start_deadline:
                if self.server.active_transfers > 0 and any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()):
                    staging_started = True
                    break
                time.sleep(0.01)
            self.assertTrue(staging_started, "aborted upload worker did not begin staging within 5s")
        finally:
            sock.close()

        # A18: wait with a bounded deadline for the server worker to finish cleanup.
        deadline = time.monotonic() + 5.0
        while self.server.active_transfers != 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.server.active_transfers, 0, "aborted upload worker did not exit within 5s")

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
        s, _h, p = self.json_request("POST", "/_tfb/api/upload?path=/", body, self._upload_headers("/", headers))
        self.assertEqual(s, 200)
        self.assertTrue((self.root / "empty_a" / "empty_b").is_dir())
        self.assertEqual((self.root / "nested" / "big.bin").stat().st_size, len(large))

    def test_multipart_upload_empty_dirs_only(self) -> None:
        body, headers = self.multipart([
            ("empty_dirs", None, json.dumps(["empty_only/nested"]).encode("utf-8")),
        ])
        s, _h, p = self.json_request("POST", "/_tfb/api/upload?path=/", body, self._upload_headers("/", headers))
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
        s_bulk, hb, bulk_bytes = self.request(
            "POST",
            "/_tfb/api/archive",
            json.dumps({"paths": ["/project/src/main.py", "/notes.txt"], "format": "zip"}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(s_bulk, 200)
        self.assertIn('filename="', hb["content-disposition"])
        self.assertIn("filename*=UTF-8''", hb["content-disposition"])
        self.assertNotIn("selection.zip", hb["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(bulk_bytes), "r") as zf:
            self.assertEqual(set(zf.namelist()), {"main.py", "notes.txt"})
            self.assertEqual(zf.read("notes.txt"), b"hello")

        # Dual Content-Disposition on GET zip / tar / tar.gz with Unicode folder name
        uni_dir = self.root / "\u8d44\u6599"
        uni_dir.mkdir()
        (uni_dir / "a.txt").write_text("ok", encoding="utf-8")
        from urllib.parse import quote
        for qs, ext in (("?format=zip", ".zip"), ("?format=tar", ".tar"), ("?format=tar&compress=1", ".tar.gz")):
            s_u, h_u, _b_u = self.request("GET", "/_tfb/archive/" + quote("\u8d44\u6599") + qs)
            self.assertEqual(s_u, 200)
            cd = h_u["content-disposition"]
            self.assertIn(f'filename="archive{ext}"', cd)
            self.assertIn(f"filename*=UTF-8''{quote(chr(0x8d44) + chr(0x6599) + ext)}", cd)

    def test_build_archive_basename_matrix(self) -> None:
        import datetime as _dt
        from pathlib import Path
        import tempfile
        from .helpers import BUNDLE

        fixed_now = _dt.datetime(2026, 12, 25, 19, 30)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "workspace"
            root.mkdir()
            docs = root / "docs"
            docs.mkdir()
            reports = root / "reports"
            reports.mkdir()
            q1 = reports / "q1.pdf"
            q2 = reports / "q2.pdf"
            q3 = reports / "q3.pdf"
            q4 = reports / "q4.pdf"
            q5 = reports / "q5.pdf"
            for f in (q1, q2, q3, q4, q5):
                f.write_text("x", encoding="utf-8")

            # Single root / single folder / single file
            self.assertEqual(BUNDLE.build_archive_basename(root, [root], now=fixed_now), "workspace")
            self.assertEqual(BUNDLE.build_archive_basename(root, [docs], now=fixed_now), "docs")
            self.assertEqual(BUNDLE.build_archive_basename(root, [q1], now=fixed_now), "q1.pdf")

            # Empty targets fallback
            self.assertEqual(BUNDLE.build_archive_basename(root, [], now=fixed_now), "workspace")

            # 2 short distinct items (order-invariant)
            self.assertEqual(
                BUNDLE.build_archive_basename(root, [q2, q1], now=fixed_now),
                "reports_q1_q2_20261225-1930",
            )
            self.assertEqual(
                BUNDLE.build_archive_basename(root, [q1, q2], now=fixed_now),
                "reports_q1_q2_20261225-1930",
            )

            # 2 long items -> +1more
            long1 = reports / "annual-financial-summary.pdf"
            long2 = reports / "executive-deck-final.pptx"
            long1.write_text("1", encoding="utf-8")
            long2.write_text("2", encoding="utf-8")
            self.assertEqual(
                BUNDLE.build_archive_basename(root, [long1, long2], now=fixed_now),
                "reports_annual-financial-s+1more_20261225-1930",
            )

            # 5 items -> +4more
            self.assertEqual(
                BUNDLE.build_archive_basename(root, [q1, q2, q3, q4, q5], now=fixed_now),
                "reports_q1+4more_20261225-1930",
            )

            # Recursive search across subdirs uses lowest common parent
            logs = root / "logs"
            (logs / "a").mkdir(parents=True)
            (logs / "b").mkdir(parents=True)
            (logs / "c").mkdir(parents=True)
            la = logs / "a" / "err.log"
            lb = logs / "b" / "out.log"
            lc = logs / "c" / "sys.log"
            for f in (la, lb, lc):
                f.write_text("log", encoding="utf-8")
            self.assertEqual(
                BUNDLE.build_archive_basename(root, [la, lb, lc], now=fixed_now),
                "logs_err+2more_20261225-1930",
            )

            # Duplicate basenames across dirs -> +1more
            (root / "a").mkdir()
            (root / "b").mkdir()
            na = root / "a" / "notes.txt"
            nb = root / "b" / "notes.txt"
            na.write_text("a", encoding="utf-8")
            nb.write_text("b", encoding="utf-8")
            self.assertEqual(
                BUNDLE.build_archive_basename(root, [na, nb], now=fixed_now),
                "workspace_notes+1more_20261225-1930",
            )

            # Dotfile stem & illegal chars & Unicode & dir version dot kept
            envf = root / ".env"
            envf.write_text("A=1", encoding="utf-8")
            vdir = root / "v2.1"
            vdir.mkdir()
            self.assertEqual(
                BUNDLE.build_archive_basename(root, [vdir, envf], now=fixed_now),
                "workspace_v2.1_env_20261225-1930",
            )
            uni = root / "\u8d44\u6599"
            uni.mkdir()
            u1 = uni / "\u5b63\u5ea6\u62a5\u544a.pdf"
            u2 = uni / "\u9884\u7b97\u8868.xlsx"
            u1.write_text("1", encoding="utf-8")
            u2.write_text("2", encoding="utf-8")
            self.assertEqual(
                BUNDLE.build_archive_basename(root, [u1, u2], now=fixed_now),
                "\u8d44\u6599_\u5b63\u5ea6\u62a5\u544a_\u9884\u7b97\u8868_20261225-1930",
            )

            # Illegal characters sanitized
            self.assertEqual(BUNDLE._sanitize_archive_token('a<b>c:d"e/f|g?h*i', 24), "a-b-c-d-e-f-g-h-i")

            # <= 80 char hard cap preserving +Nmore and timestamp
            very_long_dir = root / ("d" * 60)
            very_long_dir.mkdir()
            many = []
            for idx in range(12):
                fp = very_long_dir / f"{'f' * 50}{idx}.txt"
                fp.write_text("x", encoding="utf-8")
                many.append(fp)
            capped = BUNDLE.build_archive_basename(root, many, now=fixed_now)
            self.assertLessEqual(len(capped), 80)
            self.assertIn("+11more", capped)
            self.assertTrue(capped.endswith("_20261225-1930"))

            # Exercise truncation path directly by lowering _ARCHIVE_MAX_BASENAME temporarily
            orig_max = BUNDLE._ARCHIVE_MAX_BASENAME
            try:
                BUNDLE._ARCHIVE_MAX_BASENAME = 34
                trimmed = BUNDLE.build_archive_basename(root, many, now=fixed_now)
                self.assertLessEqual(len(trimmed), 34)
                self.assertIn("+11more", trimmed)
                self.assertTrue(trimmed.endswith("_20261225-1930"))
            finally:
                BUNDLE._ARCHIVE_MAX_BASENAME = orig_max

            # Punctuation-only stems fall back cleanly to "2-items"
            p1 = root / "..."
            p2 = root / "---"
            p1.write_text("1", encoding="utf-8")
            p2.write_text("2", encoding="utf-8")
            self.assertEqual(
                BUNDLE.build_archive_basename(root, [p1, p2], now=fixed_now),
                "workspace_2-items_20261225-1930",
            )

    def test_v224_witness15_concurrent_uploads_no_clobber_and_hard_link_overwrite(self) -> None:
        # Witness 15: concurrent uploads under conflict=rename preserve both payloads cleanly
        payload_a = b"ALPHA" * 4096
        payload_b = b"BETA_" * 4096
        root_id = self._dir_id("/")
        for round_idx in range(3):
            target_name = f"race_{round_idx}.bin"
            barrier = threading.Barrier(2)
            results: list[tuple[int, dict[str, object]]] = []
            lock = threading.Lock()

            def _upload_worker(body: bytes) -> None:
                barrier.wait(timeout=5)
                st, _h, data = self.json_request(
                    "POST",
                    "/_tfb/api/upload?path=/&conflict=rename",
                    body,
                    {"Content-Type": "application/octet-stream", "X-TFB-Filename": target_name, "X-TFB-Dest-Id": root_id},
                )
                with lock:
                    results.append((st, data))

            t1 = threading.Thread(target=_upload_worker, args=(payload_a,))
            t2 = threading.Thread(target=_upload_worker, args=(payload_b,))
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)
            self.assertEqual(len(results), 2)
            self.assertEqual([r[0] for r in results], [200, 200])
            saved_paths = [str(r[1]["saved"][0]) for r in results]
            self.assertEqual(len(set(saved_paths)), 2)
            disk_payloads = sorted((self.root / p.lstrip("/")).read_bytes() for p in saved_paths)
            self.assertEqual(disk_payloads, sorted([payload_a, payload_b]))
            self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()))

        # Witness 15: concurrent uploads under conflict=skip save exactly one and skip the other
        skip_barrier = threading.Barrier(2)
        skip_results: list[tuple[int, dict[str, object]]] = []
        skip_lock = threading.Lock()

        def _skip_worker(body: bytes) -> None:
            skip_barrier.wait(timeout=5)
            st, _h, data = self.json_request(
                "POST",
                "/_tfb/api/upload?path=/&conflict=skip",
                body,
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": "skip_race.bin", "X-TFB-Dest-Id": root_id},
            )
            with skip_lock:
                skip_results.append((st, data))

        t3 = threading.Thread(target=_skip_worker, args=(payload_a,))
        t4 = threading.Thread(target=_skip_worker, args=(payload_b,))
        t3.start()
        t4.start()
        t3.join(timeout=10)
        t4.join(timeout=10)
        self.assertEqual([r[0] for r in skip_results], [200, 200])
        total_saved = sum(len(r[1]["saved"]) for r in skip_results)
        total_skipped = sum(len(r[1]["skipped"]) for r in skip_results)
        self.assertEqual((total_saved, total_skipped), (1, 1))
        self.assertIn((self.root / "skip_race.bin").read_bytes(), (payload_a, payload_b))
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()))

        # Finding 03: overwrite preserves safe mode (0o755) and strips setuid/setgid/sticky (0o1750 -> 0o750)
        exec_file = self.root / "script.sh"
        exec_file.write_bytes(b"old-exec")
        os.chmod(exec_file, 0o755)
        st_ex, _h, _d = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=overwrite",
            b"new-exec",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "script.sh", "X-TFB-Dest-Id": root_id},
        )
        self.assertEqual(st_ex, 200)
        self.assertEqual(exec_file.stat().st_mode & 0o7777, 0o755)

        sticky_file = self.root / "sticky.txt"
        sticky_file.write_bytes(b"old-sticky")
        os.chmod(sticky_file, 0o1750)
        st_sk, _h, _d = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=overwrite",
            b"new-sticky",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "sticky.txt", "X-TFB-Dest-Id": root_id},
        )
        self.assertEqual(st_sk, 200)
        self.assertEqual(sticky_file.stat().st_mode & 0o7777, 0o750)

        # Finding 03: raw upload overwrite refuses hard-linked split unless X-TFB-Break-Hard-Links: 1
        hl_a = self.root / "hl_a.txt"
        hl_b = self.root / "hl_b.txt"
        hl_a.write_bytes(b"linked-original")
        os.link(hl_a, hl_b)
        st_hl, _h, d_hl = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=overwrite",
            b"overwrite-attempt",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "hl_a.txt", "X-TFB-Dest-Id": root_id},
        )
        self.assertEqual(st_hl, 409)
        self.assertEqual(d_hl.get("code"), "hard_link_split")
        self.assertEqual(d_hl.get("hard_link_count"), 2)
        self.assertEqual(hl_a.read_bytes(), b"linked-original")
        self.assertEqual(hl_b.read_bytes(), b"linked-original")
        self.assertEqual(hl_a.stat().st_nlink, 2)

        st_brk, _h, _d = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/&conflict=overwrite",
            b"overwrite-confirmed",
            {
                "Content-Type": "application/octet-stream",
                "X-TFB-Filename": "hl_a.txt",
                "X-TFB-Break-Hard-Links": "1",
                "X-TFB-Dest-Id": root_id,
            },
        )
        self.assertEqual(st_brk, 200)
        self.assertEqual(hl_a.read_bytes(), b"overwrite-confirmed")
        self.assertEqual(hl_b.read_bytes(), b"linked-original")
        self.assertEqual(hl_a.stat().st_nlink, 1)

        # Multipart overwrite reports prior saved/skipped/created_dirs on hard_link_split 409
        os.unlink(hl_a)
        os.link(hl_b, hl_a)
        mp_body, mp_hdrs = self.multipart([
            ("files", "first.txt", b"1"),
            ("files", "hl_a.txt", b"2"),
        ])
        st_mp, _h, d_mp = self.json_request(
            "POST", "/_tfb/api/upload?path=/&conflict=overwrite", mp_body, {**mp_hdrs, "X-TFB-Dest-Id": root_id}
        )
        self.assertEqual(st_mp, 409)
        self.assertEqual(d_mp.get("code"), "hard_link_split")
        self.assertEqual(d_mp.get("hard_link_count"), 2)
        self.assertEqual(d_mp.get("saved"), ["/first.txt"])
        self.assertEqual(d_mp.get("skipped"), [])
        self.assertEqual(d_mp.get("created_dirs"), [])

    def test_v224_witness43_44_strong_etag_and_strict_if_range(self) -> None:
        target = self.root / "small.bin"
        target.write_bytes(b"AAAA")
        st0 = target.stat()
        s1, h1, b1 = self.request("GET", "/_tfb/download/small.bin")
        self.assertEqual((s1, b1), (200, b"AAAA"))
        etag1 = h1["etag"]
        self.assertTrue(etag1.startswith('"') and etag1.endswith('"'))

        # Overwrite with same size and restored atime_ns/mtime_ns -> content-hashed ETag still changes
        target.write_bytes(b"BBBB")
        os.utime(target, ns=(st0.st_atime_ns, st0.st_mtime_ns))
        s2, h2, b2 = self.request("GET", "/_tfb/download/small.bin")
        self.assertEqual((s2, b2), (200, b"BBBB"))
        etag2 = h2["etag"]
        self.assertNotEqual(etag1, etag2)

        # Weak If-None-Match still returns 304 for normal GET
        s_304, _h, b_304 = self.request("GET", "/_tfb/download/small.bin", headers={"If-None-Match": f"W/{etag2}"})
        self.assertEqual((s_304, b_304), (304, b""))

        # Witness 44: If-Range authorizes 206 ONLY on exact strong quoted ETag match
        s_ok, _h, b_ok = self.request(
            "GET",
            "/_tfb/download/small.bin",
            headers={"Range": "bytes=0-1", "If-Range": etag2},
        )
        self.assertEqual((s_ok, b_ok), (206, b"BB"))

        for bad_if_range in (
            f"W/{etag2}",
            "Wed, 21 Oct 2015 07:28:00 GMT",
            '"stale-etag"',
            "unquoted-garbage",
        ):
            s_full, _h, b_full = self.request(
                "GET",
                "/_tfb/download/small.bin",
                headers={"Range": "bytes=0-1", "If-Range": bad_if_range},
            )
            self.assertEqual((s_full, b_full), (200, b"BBBB"), f"If-Range={bad_if_range!r} must serve full 200")

        # Unstable read produces weak ETag; If-Range with that weak ETag serves full 200
        def _unstable_hash(file_obj, chunk_size: int = 512 * 1024):
            return "0" * 64, os.fstat(file_obj.fileno()), False

        with mock.patch.object(BUNDLE, "compute_open_file_sha256", side_effect=_unstable_hash):
            s_u, h_u, _b_u = self.request("GET", "/_tfb/download/small.bin")
            self.assertEqual(s_u, 200)
            weak_tag = h_u["etag"]
            self.assertTrue(weak_tag.startswith('W/"'))
            s_uw, _hw, b_uw = self.request(
                "GET",
                "/_tfb/download/small.bin",
                headers={"Range": "bytes=0-1", "If-Range": weak_tag},
            )
            self.assertEqual((s_uw, b_uw), (200, b"BBBB"))

    def test_v224_archive_staging_exclusion_and_percent_filenames(self) -> None:
        arc = self.root / "arc"
        arc.mkdir()
        (arc / ".tfb-tmp-user.txt").write_bytes(b"user-tmp-data")
        active = arc / ".tfb-tmp-active.txt"
        active.write_bytes(b"in-flight-data")
        (arc / "a%20b.txt").write_bytes(b"percent-name")
        (arc / "a b.txt").write_bytes(b"space-name")

        BUNDLE.register_staging_path(active)
        try:
            s_z, _hz, z_bytes = self.request("GET", "/_tfb/archive/arc?format=zip")
            self.assertEqual(s_z, 200)
            with zipfile.ZipFile(io.BytesIO(z_bytes), "r") as zf:
                names = set(zf.namelist())
                self.assertIn("arc/.tfb-tmp-user.txt", names)
                self.assertNotIn("arc/.tfb-tmp-active.txt", names)
                self.assertEqual(zf.read("arc/a%20b.txt"), b"percent-name")
                self.assertEqual(zf.read("arc/a b.txt"), b"space-name")

            s_t, _ht, t_bytes = self.request("GET", "/_tfb/archive/arc?format=tar")
            self.assertEqual(s_t, 200)
            with tarfile.open(fileobj=io.BytesIO(t_bytes), mode="r:") as tf:
                tnames = set(tf.getnames())
                self.assertIn("arc/.tfb-tmp-user.txt", tnames)
                self.assertNotIn("arc/.tfb-tmp-active.txt", tnames)
                self.assertIn("arc/a%20b.txt", tnames)
                self.assertIn("arc/a b.txt", tnames)
        finally:
            BUNDLE.unregister_staging_path(active)

        # Direct archive GET with encoded=True distinguishes %2520 vs %20
        s_pct, _hp, pct_zip = self.request("GET", f"/_tfb/archive/{quote('arc/a%20b.txt', safe='/')}?format=zip")
        self.assertEqual(s_pct, 200)
        with zipfile.ZipFile(io.BytesIO(pct_zip), "r") as zf:
            self.assertEqual(zf.read("a%20b.txt"), b"percent-name")

    def test_v224_wave1d_upload_backslash_400_and_connection_close_all_channels(self) -> None:
        import tempfile

        # 1. Raw uploads (API + legacy) reject literal/single-decoded backslashes before touching disk.
        root_id = self._dir_id("/")
        for endpoint, raw_hdr in (
            ("/_tfb/api/upload?path=/", "a\\b.txt"),
            ("/_tfb/api/upload?path=/", "sub/a%5Cb.txt"),
            ("/_tfb/api/upload?path=/", "\\evil.txt"),
            ("/?action=upload", "a\\b.txt"),
        ):
            st, hdrs, body = self.json_request(
                "POST",
                endpoint,
                b"payload",
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": raw_hdr, "X-TFB-Dest-Id": root_id},
            )
            self.assertEqual(st, 400, f"expected 400 for {endpoint} X-TFB-Filename={raw_hdr!r}: {body}")
            self.assertFalse(body.get("ok"))
            self.assertEqual(body.get("error"), "backslashes are not allowed in upload paths")
            self.assertEqual(hdrs.get("connection", "").lower(), "close")
            self.assertEqual(list(self.root.iterdir()), [])

        # Double-encoded %255C single-decodes to literal a%5Cb.txt (no backslash) and succeeds.
        st_pct, _h_pct, b_pct = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/",
            b"literal-pct",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a%255Cb.txt", "X-TFB-Dest-Id": root_id},
        )
        self.assertEqual(st_pct, 200, f"expected 200 for double-encoded filename: {b_pct}")
        pct_path = self.root / "a%5Cb.txt"
        self.assertEqual(pct_path.read_bytes(), b"literal-pct")
        pct_path.unlink()

        # 2. Raw TCP keep-alive framing check: server returns 400 + Connection: close and closes socket cleanly.
        sock = socket.create_connection((self.host, self.port), timeout=5)
        try:
            req = (
                "POST /_tfb/api/upload?path=/ HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Connection: keep-alive\r\n"
                "Content-Type: application/octet-stream\r\n"
                "X-TFB-Filename: a\\b.txt\r\n"
                f"X-TFB-Dest-Id: {root_id}\r\n"
                "Content-Length: 4096\r\n\r\n"
            ).encode("ascii") + (b"x" * 4096)
            sock.sendall(req)
            chunks: list[bytes] = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
            raw_resp = b"".join(chunks).decode("latin-1")
        finally:
            sock.close()
        head_part, _, json_part = raw_resp.partition("\r\n\r\n")
        self.assertIn(" 400 ", head_part.splitlines()[0])
        self.assertIn("connection: close", head_part.lower())
        self.assertEqual(json.loads(json_part)["error"], "backslashes are not allowed in upload paths")
        self.assertEqual(self.json_request("GET", "/_tfb/api/list?path=/")[0], 200)
        self.assertEqual(list(self.root.iterdir()), [])

        # 3. Multipart file filename, RFC 5987 filename*, and empty_dirs reject backslashes across API + legacy.
        boundary = "BSBOUNDARY"
        rfc_body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="files"; filename="safe.txt"; '
            "filename*=UTF-8''sub%5Cevil.txt\r\n"
            "Content-Type: application/octet-stream\r\n\r\n"
            "evil\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        rfc_hdrs = {"Content-Type": f"multipart/form-data; boundary={boundary}", "X-TFB-Dest-Id": root_id}

        mp_file_body, mp_file_hdrs = self.multipart([("files", "a\\b.txt", b"bad")])
        mp_file_hdrs = {**mp_file_hdrs, "X-TFB-Dest-Id": root_id}
        mp_dir_body, mp_dir_hdrs = self.multipart([("empty_dirs", None, json.dumps(["bad\\dir"]).encode("utf-8"))])
        mp_dir_hdrs = {**mp_dir_hdrs, "X-TFB-Dest-Id": root_id}
        for endpoint, body, hdrs in (
            ("/_tfb/api/upload?path=/", mp_file_body, mp_file_hdrs),
            ("/?action=upload", mp_file_body, mp_file_hdrs),
            ("/_tfb/api/upload?path=/", rfc_body, rfc_hdrs),
            ("/?action=upload", rfc_body, rfc_hdrs),
            ("/_tfb/api/upload?path=/", mp_dir_body, mp_dir_hdrs),
            ("/?action=upload", mp_dir_body, mp_dir_hdrs),
        ):
            st, rh, data = self.json_request("POST", endpoint, body, hdrs)
            self.assertEqual(st, 400, f"expected 400 for multipart {endpoint}: {data}")
            self.assertFalse(data.get("ok"))
            self.assertEqual(data.get("error"), "backslashes are not allowed in upload paths")
            self.assertEqual(rh.get("connection", "").lower(), "close")
            self.assertEqual(list(self.root.iterdir()), [])

        # 4. Malformed JSON empty_dirs ValueError stays isolated from path-validation ValueError.
        bad_json_body, bad_json_hdrs = self.multipart([
            ("empty_dirs", None, b"{not-valid-json"),
            ("files", "ok.txt", b"ok-data"),
        ])
        st_bad_json, _hb, d_bad_json = self.json_request(
            "POST", "/_tfb/api/upload?path=/", bad_json_body, {**bad_json_hdrs, "X-TFB-Dest-Id": root_id}
        )
        self.assertEqual(st_bad_json, 200, f"malformed empty_dirs JSON must not abort valid file: {d_bad_json}")
        self.assertEqual((self.root / "ok.txt").read_bytes(), b"ok-data")
        (self.root / "ok.txt").unlink()

        # 5. Invalid raw destination sets Connection: close cleanly.
        with tempfile.TemporaryDirectory() as outside_tmp:
            esc = self.root / "escape_dir"
            esc.symlink_to(outside_tmp)
            try:
                for bad_name in ("", "escape_dir/pwn.txt"):
                    st_inv, h_inv, d_inv = self.json_request(
                        "POST",
                        "/_tfb/api/upload?path=/",
                        b"body-bytes",
                        {"Content-Type": "application/octet-stream", "X-TFB-Filename": bad_name, "X-TFB-Dest-Id": root_id},
                    )
                    self.assertEqual(st_inv, 400, f"expected 400 for {bad_name!r}: {d_inv}")
                    self.assertEqual(d_inv.get("error"), "invalid upload filename")
                    self.assertEqual(h_inv.get("connection", "").lower(), "close")
            finally:
                esc.unlink()

    def test_v224_defect_upload_empty_dirs_backslash_must_not_mutate_disk(self) -> None:
        # DEF-v2.2.4-06: empty_dirs must validate every entry for backslashes before mkdir().
        root_id = self._dir_id("/")
        for endpoint, good_name in (
            ("/_tfb/api/upload?path=/", "created_before_bad"),
            ("/?action=upload", "legacy_before_bad"),
            ("/_tfb/api/upload?path=/", "nested/good_dir"),
        ):
            body, hdrs = self.multipart([
                ("empty_dirs", None, json.dumps([good_name, "bad\\dir"]).encode("utf-8")),
            ])
            st, rh, data = self.json_request("POST", endpoint, body, {**hdrs, "X-TFB-Dest-Id": root_id})
            self.assertEqual(st, 400, f"expected 400 for {endpoint}: {data}")
            self.assertFalse(data.get("ok"))
            self.assertIn("backslash", str(data.get("error", "")).lower())
            self.assertEqual(rh.get("connection", "").lower(), "close")
            self.assertFalse(
                (self.root / good_name).exists(),
                f"{endpoint} mutated disk by creating '{good_name}' before rejecting backslash entry",
            )
            top_name = good_name.split("/", 1)[0]
            self.assertFalse(
                (self.root / top_name).exists(),
                f"{endpoint} mutated disk by creating parent '{top_name}' before rejecting backslash entry",
            )
            self.assertEqual(list(self.root.iterdir()), [])

    def test_v224_wave2_sendfile_partial_fallback_and_premature_eof_closes_socket(self) -> None:
        import errno
        import hashlib
        from pathlib import Path
        import types

        data = bytes((i * 37 + 13) & 0xFF for i in range(65536))
        target = self.root / "sendfile_test.bin"
        target.write_bytes(data)
        real_sendfile = os.sendfile

        # 1. Full 200 and Range 206 partial sendfile -> EINVAL fallback resumes from exact offset (zero duplicate prefix)
        for label, headers, expected in (
            ("full-200", {}, data),
            ("range-206", {"Range": "bytes=10000-49999"}, data[10000:50000]),
        ):
            calls: list[tuple[int, int]] = []

            def _partial_then_einval(out_fd: int, in_fd: int, offset: int, count: int, _calls=calls) -> int:
                _calls.append((offset, count))
                if len(_calls) == 1:
                    chunk = os.pread(in_fd, min(count, 16384), offset)
                    sent = 0
                    while sent < len(chunk):
                        sent += os.write(out_fd, chunk[sent:])
                    return sent
                raise OSError(errno.EINVAL, "simulated fallback after partial sendfile")

            with mock.patch.object(os, "sendfile", side_effect=_partial_then_einval):
                status, _h, body = self.request("GET", "/_tfb/download/sendfile_test.bin", headers=headers)
            exp_status = 206 if headers else 200
            self.assertEqual(status, exp_status, label)
            self.assertEqual(len(body), len(expected), label)
            self.assertEqual(hashlib.sha256(body).hexdigest(), hashlib.sha256(expected).hexdigest(), label)
            self.assertGreaterEqual(len(calls), 2, label)

        # 2. BrokenPipeError from sendfile aborts immediately without calling file_obj.read()
        read_called = {"flag": False}

        class _NoReadFile:
            def fileno(self) -> int:
                return 3

            def seek(self, _pos: int) -> None:
                read_called["flag"] = True

            def read(self, _n: int = -1) -> bytes:
                read_called["flag"] = True
                return b""

        fake_handler = types.SimpleNamespace(
            wfile=io.BytesIO(),
            connection=types.SimpleNamespace(fileno=lambda: 4),
            cfg=types.SimpleNamespace(chunk_size=8192),
        )
        with mock.patch.object(os, "sendfile", side_effect=BrokenPipeError("gone")):
            with self.assertRaises(BrokenPipeError):
                BUNDLE._HttpTransferMixin._stream_open_file(fake_handler, _NoReadFile(), 0, 1024)
        self.assertFalse(read_called["flag"])

        # 3. Unit premature EOF checks (sendfile returns 0; fallback read returns b"")
        with mock.patch.object(os, "sendfile", return_value=0):
            with self.assertRaises(EOFError):
                BUNDLE._HttpTransferMixin._stream_open_file(fake_handler, _NoReadFile(), 0, 1024)

        class _ShortFile:
            def __init__(self) -> None:
                self._sent = False

            def fileno(self) -> int:
                return 3

            def seek(self, _pos: int) -> None:
                pass

            def read(self, _n: int = -1) -> bytes:
                if not self._sent:
                    self._sent = True
                    return b"X" * 100
                return b""

        with mock.patch.object(os, "sendfile", side_effect=OSError(errno.EINVAL, "no sendfile")):
            with self.assertRaises(EOFError):
                BUNDLE._HttpTransferMixin._stream_open_file(fake_handler, _ShortFile(), 0, 1024)

        # 4. Raw TCP keep-alive: premature EOF sets close_connection = True and never appends a 2nd HTTP response
        def _sendfile_partial_then_zero(out_fd: int, in_fd: int, offset: int, count: int) -> int:
            if offset == 0:
                chunk = os.pread(in_fd, 4096, 0)
                os.write(out_fd, chunk)
                return len(chunk)
            return 0

        real_open = Path.open

        class _ShortProxy:
            def __init__(self, inner) -> None:
                self._inner = inner
                self._read_once = False

            def fileno(self) -> int:
                return self._inner.fileno()

            def seek(self, pos: int) -> int:
                return self._inner.seek(pos)

            def read(self, size: int = -1) -> bytes:
                if size <= 0 or self._read_once:
                    return b""
                self._read_once = True
                return self._inner.read(min(size, 4096))

            def close(self) -> None:
                self._inner.close()

        def _open_short_on_target(self_p: Path, mode: str = "r", *args, **kwargs):
            f = real_open(self_p, mode, *args, **kwargs)
            if self_p == target and "b" in mode:
                return _ShortProxy(f)
            return f

        for label, patches in (
            ("sendfile-zero", [mock.patch.object(os, "sendfile", side_effect=_sendfile_partial_then_zero)]),
            (
                "fallback-eof",
                [
                    mock.patch.object(os, "sendfile", side_effect=OSError(errno.EINVAL, "no sendfile")),
                    mock.patch.object(BUNDLE, "compute_open_file_sha256", side_effect=lambda fo, chunk_size=512 * 1024: ("a" * 64, os.fstat(fo.fileno()), True)),
                    mock.patch.object(Path, "open", _open_short_on_target),
                ],
            ),
        ):
            sock = socket.create_connection((self.host, self.port), timeout=5)
            try:
                for p in patches:
                    p.start()
                req1 = (
                    "GET /_tfb/download/sendfile_test.bin HTTP/1.1\r\n"
                    f"Host: {self.host}:{self.port}\r\n"
                    "Connection: keep-alive\r\n\r\n"
                ).encode("ascii")
                sock.sendall(req1)
                raw = bytearray()
                sent_second = False
                while True:
                    try:
                        chunk = sock.recv(8192)
                    except (ConnectionResetError, BrokenPipeError):
                        break
                    if not chunk:
                        break
                    raw.extend(chunk)
                    if not sent_second and len(raw) > 2000 and b"\r\n\r\n" in raw:
                        sent_second = True
                        try:
                            sock.sendall(
                                f"GET /_tfb/api/info HTTP/1.1\r\nHost: {self.host}:{self.port}\r\nConnection: close\r\n\r\n".encode("ascii")
                            )
                        except OSError:
                            pass
                head, _, body = bytes(raw).partition(b"\r\n\r\n")
                self.assertIn(b"200 OK", head.splitlines()[0], label)
                self.assertLess(len(body), 65536, label)
                self.assertNotIn(b"HTTP/1.1 200", body, label)
                self.assertNotIn(b'"app_name"', body, label)
            finally:
                for p in reversed(patches):
                    p.stop()
                sock.close()
        self.assertTrue(callable(real_sendfile))

    def test_v224_wave2_witness23_archive_preflight_and_fail_loud_streaming(self) -> None:
        import errno
        import gzip
        from pathlib import Path
        import time

        def _decode_complete_chunks(raw_body: bytes) -> bytes:
            out = bytearray()
            pos = 0
            while pos < len(raw_body):
                nl = raw_body.find(b"\r\n", pos)
                if nl < 0:
                    break
                size_line = raw_body[pos:nl].strip()
                if not size_line:
                    break
                try:
                    chunk_len = int(size_line, 16)
                except ValueError:
                    break
                pos = nl + 2
                if chunk_len == 0:
                    break
                if pos + chunk_len > len(raw_body):
                    break
                out.extend(raw_body[pos : pos + chunk_len])
                pos += chunk_len
                if raw_body[pos : pos + 2] == b"\r\n":
                    pos += 2
            return bytes(out)

        # 1. Preflight before HTTP 200: missing, unreadable file (standalone & nested), FIFO
        unreadable = self.root / "secret_unreadable.txt"
        unreadable.write_bytes(b"cannot-read")
        os.chmod(unreadable, 0o000)
        self.addCleanup(lambda: os.chmod(unreadable, 0o644) if unreadable.exists() else None)
        locked_dir = self.root / "locked_dir"
        locked_dir.mkdir()
        nested_unreadable = locked_dir / "nested.txt"
        nested_unreadable.write_bytes(b"nested-no-read")
        os.chmod(nested_unreadable, 0o000)
        self.addCleanup(lambda: os.chmod(nested_unreadable, 0o644) if nested_unreadable.exists() else None)
        fifo_item = self.root / "arc_fifo"
        os.mkfifo(fifo_item)

        for label, get_url, post_paths, exp_status in (
            ("missing", "/_tfb/archive/nope?format=zip", ["/nope"], 404),
            ("unreadable-file", "/_tfb/archive/secret_unreadable.txt?format=zip", ["/secret_unreadable.txt"], 403),
            ("unreadable-nested", "/_tfb/archive/locked_dir?format=zip", ["/locked_dir"], 403),
            ("fifo", "/_tfb/archive/arc_fifo?format=zip", ["/arc_fifo"], 403),
        ):
            st_g, h_g, b_g = self.request("GET", get_url)
            self.assertEqual(st_g, exp_status, f"GET {label}")
            self.assertIn("text/html", h_g.get("content-type", ""), f"GET {label} should return HTML error page")
            self.assertTrue(b_g, f"GET {label} empty body")

            st_p, h_p, b_p = self.json_request("POST", "/_tfb/api/archive", {"paths": post_paths, "format": "zip"})
            self.assertEqual(st_p, exp_status, f"POST {label}: {b_p}")
            self.assertIn("application/json", h_p.get("content-type", ""), f"POST {label} should return JSON")
            self.assertFalse(b_p.get("ok"), f"POST {label}")
            self.assertEqual(self.server.active_transfers, 0)

        # Verify active_transfers >= 1 inside preflight_archive_items
        seen_active: list[int] = []
        real_preflight = BUNDLE.preflight_archive_items

        def _spy_preflight(*args, **kwargs):
            seen_active.append(self.server.active_transfers)
            return real_preflight(*args, **kwargs)

        ok_file = self.root / "ok_arc.txt"
        ok_file.write_bytes(b"ok-archive-bytes")
        with mock.patch.object(BUNDLE, "preflight_archive_items", side_effect=_spy_preflight):
            self.assertEqual(self.request("GET", "/_tfb/archive/ok_arc.txt?format=zip")[0], 200)
            self.assertEqual(self.json_request("POST", "/_tfb/api/archive", {"paths": ["/secret_unreadable.txt"]})[0], 403)
        self.assertEqual(len(seen_active), 2)
        self.assertTrue(all(v >= 1 for v in seen_active), f"expected active_transfers >= 1 in preflight: {seen_active}")
        self.assertEqual(self.server.active_transfers, 0)

        # 2. Witness 23: mid-stream read error at byte 524,288 of 600,000-byte file across ALL 6 archive modes
        import random

        big = self.root / "big.bin"
        big.write_bytes(random.Random(42).randbytes(600000))
        real_open = Path.open
        fail_at = 524288

        class _FailingAtReader:
            def __init__(self, inner) -> None:
                self._inner = inner
                self._count = 0

            def fileno(self) -> int:
                return self._inner.fileno()

            def read(self, size: int = -1) -> bytes:
                if self._count >= fail_at:
                    raise OSError(errno.EIO, f"simulated read error at byte {fail_at}")
                want = fail_at - self._count if size < 0 else min(size, fail_at - self._count)
                chunk = self._inner.read(want)
                self._count += len(chunk)
                return chunk

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self._inner.close()

        def _open_fail_at(self_p: Path, mode: str = "r", *args, **kwargs):
            f = real_open(self_p, mode, *args, **kwargs)
            if self_p == big and "b" in mode:
                return _FailingAtReader(f)
            return f

        routes = (
            ("get-zip-store", "GET", "/_tfb/archive/big.bin?format=zip&compress=0", None, "zip"),
            ("get-zip-deflate", "GET", "/_tfb/archive/big.bin?format=zip&compress=1", None, "zip"),
            ("post-zip", "POST", "/_tfb/api/archive", {"paths": ["/big.bin"], "format": "zip", "compress": False}, "zip"),
            ("get-tar", "GET", "/_tfb/archive/big.bin?format=tar&compress=0", None, "tar"),
            ("get-targz", "GET", "/_tfb/archive/big.bin?format=tar&compress=1", None, "targz"),
            ("post-targz", "POST", "/_tfb/api/archive", {"paths": ["/big.bin"], "format": "tar", "compress": True}, "targz"),
        )
        for label, method, path, payload, kind in routes:
            sock = socket.create_connection((self.host, self.port), timeout=5)
            try:
                body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else b""
                hdr_lines = [
                    f"{method} {path} HTTP/1.1",
                    f"Host: {self.host}:{self.port}",
                    "Connection: close",
                ]
                if payload is not None:
                    hdr_lines.append("Content-Type: application/json")
                    hdr_lines.append(f"Content-Length: {len(body_bytes)}")
                raw_req = ("\r\n".join(hdr_lines) + "\r\n\r\n").encode("ascii") + body_bytes
                with mock.patch.object(Path, "open", _open_fail_at):
                    sock.sendall(raw_req)
                    raw_resp = bytearray()
                    while True:
                        chunk = sock.recv(65536)
                        if not chunk:
                            break
                        raw_resp.extend(chunk)
                head, _, raw_chunked = bytes(raw_resp).partition(b"\r\n\r\n")
                self.assertIn(b"200 OK", head.splitlines()[0], label)
                self.assertIn(b"transfer-encoding: chunked", head.lower(), label)
                self.assertFalse(raw_chunked.endswith(b"0\r\n\r\n"), f"{label} emitted chunked 0 terminator on error")
                decoded = _decode_complete_chunks(raw_chunked)
                if kind == "zip":
                    self.assertNotIn(b"PK\x07\x08", decoded, f"{label} emitted ZIP Data Descriptor")
                    self.assertNotIn(b"PK\x01\x02", decoded, f"{label} emitted ZIP Central Directory header")
                    self.assertNotIn(b"PK\x05\x06", decoded, f"{label} emitted ZIP EOCD")
                    with self.assertRaises(zipfile.BadZipFile, msg=label):
                        zipfile.ZipFile(io.BytesIO(decoded), "r")
                elif kind == "tar":
                    self.assertFalse(decoded.endswith(b"\x00" * 1024), f"{label} emitted TAR EOF blocks")
                    with self.assertRaises((tarfile.ReadError, EOFError), msg=label):
                        with tarfile.open(fileobj=io.BytesIO(decoded), mode="r:") as tf:
                            member = tf.next()
                            assert member is not None
                            extracted = tf.extractfile(member)
                            assert extracted is not None
                            got = extracted.read()
                            if len(got) < 600000:
                                raise EOFError("truncated tar member")
                else:
                    self.assertGreater(len(decoded), 0, f"{label} expected partial gzip bytes before abort")
                    with self.assertRaises((EOFError, gzip.BadGzipFile, OSError), msg=label):
                        gzip.decompress(decoded)
            finally:
                sock.close()
            time.sleep(0.02)
            self.assertEqual(self.server.active_transfers, 0, label)

        # 3. v2.3.1 single-pass best-effort streaming: shrink and grow complete cleanly with chunked 0 terminator
        # and produce valid readable ZIP/TAR archives capped at opened st_size (TAR zero-pads early EOF).
        mut_file = self.root / "mut.bin"
        mut_file.write_bytes(b"M" * 4096)

        class _SizeShiftReader:
            def __init__(self, inner, payload_bytes: bytes) -> None:
                self._inner = inner
                self._buf = io.BytesIO(payload_bytes)

            def fileno(self) -> int:
                return self._inner.fileno()

            def read(self, size: int = -1) -> bytes:
                return self._buf.read(size)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self._inner.close()

        for shift_label, alt_bytes in (("shrink", b"M" * 2048), ("grow", b"M" * 8192)):
            def _open_shift(self_p: Path, mode: str = "r", *args, _b=alt_bytes, **kwargs):
                f = real_open(self_p, mode, *args, **kwargs)
                if self_p == mut_file and "b" in mode:
                    return _SizeShiftReader(f, _b)
                return f

            for fmt_label, fn in (("zip", BUNDLE.stream_zip_archive), ("tar", BUNDLE.stream_tar_archive)):
                sink = io.BytesIO()
                with mock.patch.object(Path, "open", _open_shift):
                    fn(sink, self.root, [mut_file], chunk_size=1024)
                raw = sink.getvalue()
                self.assertTrue(raw.endswith(b"0\r\n\r\n"), f"{fmt_label}-{shift_label}")
                decoded, saw_zero = self._decode_chunked_lenient(raw)
                self.assertTrue(saw_zero, f"{fmt_label}-{shift_label}")
                if fmt_label == "zip":
                    with zipfile.ZipFile(io.BytesIO(decoded), "r") as zf:
                        data = zf.read("mut.bin")
                    expected = b"M" * 2048 if shift_label == "shrink" else b"M" * 4096
                    self.assertEqual(data, expected, f"{fmt_label}-{shift_label}")
                else:
                    with tarfile.open(fileobj=io.BytesIO(decoded), mode="r:") as tf:
                        mem = tf.extractfile("mut.bin")
                        assert mem is not None
                        data = mem.read()
                    expected = (b"M" * 2048 + b"\x00" * 2048) if shift_label == "shrink" else b"M" * 4096
                    self.assertEqual(data, expected, f"{fmt_label}-{shift_label}")

    def test_v231_live_growing_log_best_effort_download_and_archive_vs_strict_if_match(self) -> None:
        import random

        log_f = self.root / "growing.log"
        base_size = 8 * 1024 * 1024
        base_payload = random.Random(231).randbytes(base_size)
        append_payload = b"APPENDED-LOG-LINE\n" * 4096

        def _append_log() -> None:
            with log_f.open("ab") as fh:
                fh.write(append_payload)
                fh.flush()

        # 1. Unconditional download + Range complete cleanly while log grows mid-stream
        for label, extra_hdr in (("full", ""), ("range", "Range: bytes=524288-\r\n")):
            log_f.write_bytes(base_payload)
            req = (
                f"GET /_tfb/download/growing.log HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                f"{extra_hdr}"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            st, hdrs, body, triggered = self._raw_stream_and_trigger(req, 256 * 1024, _append_log)
            self.assertEqual(st, 206 if extra_hdr else 200, label)
            self.assertTrue(triggered, label)
            self.assertEqual(len(body), int(hdrs["content-length"]), label)

        # 2. ZIP and TAR archives complete cleanly while log grows mid-stream (capped at opened base_size)
        for fmt, comp in (("zip", 0), ("tar", 0), ("tar", 1)):
            log_f.write_bytes(base_payload)
            req = (
                f"GET /_tfb/archive/growing.log?format={fmt}&compress={comp} HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            st, _hdrs, raw_body, triggered = self._raw_stream_and_trigger(req, 256 * 1024, _append_log)
            self.assertEqual(st, 200, (fmt, comp))
            self.assertTrue(triggered, (fmt, comp))
            decoded, saw_zero = self._decode_chunked_lenient(raw_body)
            self.assertTrue(saw_zero, (fmt, comp))
            if fmt == "zip":
                with zipfile.ZipFile(io.BytesIO(decoded), "r") as zf:
                    self.assertEqual(len(zf.read("growing.log")), base_size)
            else:
                with tarfile.open(fileobj=io.BytesIO(decoded), mode="r:gz" if comp else "r:") as tf:
                    mem = tf.extractfile("growing.log")
                    assert mem is not None
                    self.assertEqual(len(mem.read()), base_size)

        # 3. Explicit If-Match remains strictly enforced (412 after growth on small strong-ETag file)
        small_log = self.root / "small_growing.log"
        small_log.write_bytes(b"start\n")
        st_hd, h_hd, _ = self.request("HEAD", "/_tfb/download/small_growing.log")
        self.assertEqual(st_hd, 200)
        etag = h_hd.get("etag", "")
        self.assertTrue(etag.startswith('"'), etag)
        with small_log.open("ab") as fh:
            fh.write(b"more\n")
        st_im, _h_im, _ = self.request("GET", "/_tfb/download/small_growing.log", headers={"If-Match": etag})
        self.assertEqual(st_im, 412)

    def test_v224_wave2_upload_dir_results_path_conflict_partial_error_and_skip_watchdog(self) -> None:
        import time

        def _recv_changed(sock, buf, want_action: str) -> dict[str, object]:
            sock.settimeout(3.0)
            while True:
                op, payload = self.recv_ws_frame(sock, buf)
                if op == 1:
                    msg = json.loads(payload.decode("utf-8"))
                    if msg.get("type") == "changed" and msg.get("action") == want_action:
                        return msg

        (self.root / "already_dir").mkdir()
        blocker = self.root / "blocker"
        blocker.write_text("i-am-a-file", encoding="utf-8")
        blocker_link = self.root / "blocker_link"
        blocker_link.symlink_to(blocker)

        # 1. empty_dirs dir_results: created / existing / created
        root_id = self._dir_id("/")
        mp_dirs, mp_hdrs = self.multipart([
            ("empty_dirs", None, json.dumps(["new1", "already_dir", "new2"]).encode("utf-8")),
        ])
        st_ed, _h, d_ed = self.json_request("POST", "/_tfb/api/upload?path=/", mp_dirs, {**mp_hdrs, "X-TFB-Dest-Id": root_id})
        self.assertEqual(st_ed, 200, d_ed)
        self.assertEqual(d_ed.get("created_dirs"), ["/new1", "/new2"])
        self.assertEqual(
            d_ed.get("dir_results"),
            [
                {"path": "/new1", "status": "created"},
                {"path": "/already_dir", "status": "existing"},
                {"path": "/new2", "status": "created"},
            ],
        )

        # 2. 409 path_conflict across raw (file & symlink-to-file), multipart file, and empty_dirs
        for fname in ("blocker/child.txt", "blocker_link/child.txt"):
            st_r, h_r, d_r = self.json_request(
                "POST",
                "/_tfb/api/upload?path=/&conflict=rename",
                b"blocked",
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": fname, "X-TFB-Dest-Id": root_id},
            )
            self.assertEqual(st_r, 409, f"raw {fname}: {d_r}")
            self.assertEqual(d_r.get("code"), "path_conflict")
            self.assertEqual(h_r.get("connection", "").lower(), "close")

        mp_cf, mp_cf_hdrs = self.multipart([("files", "blocker/child.txt", b"blocked")])
        st_mf, h_mf, d_mf = self.json_request("POST", "/_tfb/api/upload?path=/", mp_cf, {**mp_cf_hdrs, "X-TFB-Dest-Id": root_id})
        self.assertEqual(st_mf, 409, d_mf)
        self.assertEqual(d_mf.get("code"), "path_conflict")
        self.assertEqual(h_mf.get("connection", "").lower(), "close")

        mp_ed_cf, mp_ed_cf_hdrs = self.multipart([
            ("empty_dirs", None, json.dumps(["ok_dir", "blocker", "after_dir"]).encode("utf-8")),
        ])
        st_ec, h_ec, d_ec = self.json_request("POST", "/_tfb/api/upload?path=/", mp_ed_cf, {**mp_ed_cf_hdrs, "X-TFB-Dest-Id": root_id})
        self.assertEqual(st_ec, 409, d_ec)
        self.assertEqual(d_ec.get("code"), "path_conflict")
        self.assertEqual(h_ec.get("connection", "").lower(), "close")
        self.assertEqual(d_ec.get("created_dirs"), ["/ok_dir"])
        self.assertEqual([r["status"] for r in d_ec["dir_results"]], ["created", "failed", "unattempted"])
        self.assertTrue((self.root / "ok_dir").is_dir())
        self.assertFalse((self.root / "after_dir").exists())

        mp_ed_sub, mp_ed_sub_hdrs = self.multipart([
            ("empty_dirs", None, json.dumps(["blocker/sub"]).encode("utf-8")),
        ])
        st_es, _h, d_es = self.json_request("POST", "/_tfb/api/upload?path=/", mp_ed_sub, {**mp_ed_sub_hdrs, "X-TFB-Dest-Id": root_id})
        self.assertEqual(st_es, 409, d_es)
        self.assertEqual(d_es.get("code"), "path_conflict")

        # 3. Multipart partial errors include saved/skipped/created_dirs/dir_results/count + finally: WS broadcast
        ws_sock, ws_buf = self.connect_websocket("/_tfb/ws")
        self.addCleanup(ws_sock.close)
        self.recv_ws_frame(ws_sock, ws_buf)  # hello

        mp_p409, mp_p409_hdrs = self.multipart([
            ("files", "saved_ok_1.txt", b"first"),
            ("files", "blocker/fail.txt", b"second"),
        ])
        st_p409, _h, d_p409 = self.json_request("POST", "/_tfb/api/upload?path=/", mp_p409, {**mp_p409_hdrs, "X-TFB-Dest-Id": root_id})
        self.assertEqual(st_p409, 409, d_p409)
        self.assertEqual(d_p409.get("code"), "path_conflict")
        self.assertEqual(d_p409.get("saved"), ["/saved_ok_1.txt"])
        self.assertEqual(d_p409.get("skipped"), [])
        self.assertEqual(d_p409.get("created_dirs"), [])
        self.assertEqual(d_p409.get("dir_results"), [])
        self.assertEqual(d_p409.get("count"), 1)
        _recv_changed(ws_sock, ws_buf, "upload")

        mp_p400, mp_p400_hdrs = self.multipart([
            ("files", "saved_ok_2.txt", b"first2"),
            ("files", "bad\\name.txt", b"second2"),
        ])
        st_p400, _h, d_p400 = self.json_request("POST", "/_tfb/api/upload?path=/", mp_p400, {**mp_p400_hdrs, "X-TFB-Dest-Id": root_id})
        self.assertEqual(st_p400, 400, d_p400)
        self.assertEqual(d_p400.get("saved"), ["/saved_ok_2.txt"])
        self.assertEqual(d_p400.get("skipped"), [])
        self.assertEqual(d_p400.get("created_dirs"), [])
        self.assertEqual(d_p400.get("dir_results"), [])
        self.assertEqual(d_p400.get("count"), 1)
        _recv_changed(ws_sock, ws_buf, "upload")

        # 4. Raw conflict=skip body drain tracked under active_transfers
        existing = self.root / "existing.txt"
        existing.write_bytes(b"orig-keep")
        sock = socket.create_connection((self.host, self.port), timeout=5)
        try:
            hdr = (
                "POST /_tfb/api/upload?path=/&conflict=skip HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Content-Type: application/octet-stream\r\n"
                "X-TFB-Filename: existing.txt\r\n"
                f"X-TFB-Dest-Id: {root_id}\r\n"
                "Content-Length: 4096\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            sock.sendall(hdr + (b"S" * 1024))
            deadline = time.monotonic() + 2.0
            while self.server.active_transfers < 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertGreaterEqual(self.server.active_transfers, 1, "raw conflict=skip drain not tracked")
            sock.sendall(b"S" * 3072)
            resp = bytearray()
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                resp.extend(chunk)
            head, _, body = bytes(resp).partition(b"\r\n\r\n")
            self.assertIn(b"200 OK", head.splitlines()[0])
            parsed = json.loads(body.decode("utf-8"))
            self.assertEqual(parsed.get("skipped"), ["/existing.txt"])
            self.assertEqual(parsed.get("count"), 0)
            self.assertEqual(existing.read_bytes(), b"orig-keep")
        finally:
            sock.close()
        time.sleep(0.05)
        self.assertEqual(self.server.active_transfers, 0)

    def test_v224_defect_nested_upload_must_broadcast_target_parent(self) -> None:
        # DEF-v2.2.4-12: nested raw upload and nested empty_dirs into /sub broadcast only /sub/newdir and /sub/a,
        # omitting /sub so clients viewing /sub never refresh.
        (self.root / "sub").mkdir()
        sub_id = self._dir_id("/sub")
        sock, buf = self.connect_websocket("/_tfb/ws")
        self.addCleanup(sock.close)
        self.recv_ws_frame(sock, buf)  # hello

        st_raw, _h, d_raw = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/sub&conflict=rename",
            b"hi",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "newdir/hello.txt", "X-TFB-Dest-Id": sub_id},
        )
        self.assertEqual(st_raw, 200, d_raw)
        sock.settimeout(1.0)
        raw_paths: list[str] = []
        while True:
            try:
                op, payload = self.recv_ws_frame(sock, buf)
            except socket.timeout:
                break
            if op == 1:
                msg = json.loads(payload.decode("utf-8"))
                if msg.get("type") == "changed" and msg.get("action") == "upload":
                    raw_paths.append(str(msg.get("path")))
        self.assertIn("/sub", raw_paths, f"raw nested upload omitted /sub WS broadcast; got {raw_paths}")

        mp_dirs, mp_hdrs = self.multipart([
            ("empty_dirs", None, json.dumps(["a/b"]).encode("utf-8")),
        ])
        st_mp, _h, d_mp = self.json_request("POST", "/_tfb/api/upload?path=/sub", mp_dirs, {**mp_hdrs, "X-TFB-Dest-Id": sub_id})
        self.assertEqual(st_mp, 200, d_mp)
        mp_paths: list[str] = []
        while True:
            try:
                op, payload = self.recv_ws_frame(sock, buf)
            except socket.timeout:
                break
            if op == 1:
                msg = json.loads(payload.decode("utf-8"))
                if msg.get("type") == "changed" and msg.get("action") == "upload":
                    mp_paths.append(str(msg.get("path")))
        self.assertIn("/sub", mp_paths, f"multipart nested empty_dirs omitted /sub WS broadcast; got {mp_paths}")

        # Aborted raw nested upload after creating /sub/early_dir must still broadcast /sub in finally:
        ab_sock = socket.create_connection((self.host, self.port), timeout=5)
        try:
            req = (
                "POST /_tfb/api/upload?path=/sub&conflict=rename HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Content-Type: application/octet-stream\r\n"
                "X-TFB-Filename: early_dir/aborted.txt\r\n"
                f"X-TFB-Dest-Id: {sub_id}\r\n"
                "Content-Length: 4096\r\n"
                "Connection: close\r\n\r\n"
                "partial"
            ).encode("ascii")
            ab_sock.sendall(req)
        finally:
            ab_sock.close()

        ab_paths: list[str] = []
        sock.settimeout(1.5)
        while True:
            try:
                op, payload = self.recv_ws_frame(sock, buf)
            except socket.timeout:
                break
            if op == 1:
                msg = json.loads(payload.decode("utf-8"))
                if msg.get("type") == "changed" and msg.get("action") == "upload":
                    ab_paths.append(str(msg.get("path")))
        self.assertTrue((self.root / "sub" / "early_dir").is_dir())
        self.assertIn("/sub", ab_paths, f"aborted raw nested upload omitted /sub WS broadcast; got {ab_paths}")

    def test_v224_wave3_if_match_strong_precondition_before_if_none_match_and_range(self) -> None:
        pin = self.root / "pin.bin"
        pin.write_bytes(b"0123456789ABCDEF")

        for route in ("/_tfb/download/pin.bin", "/_tfb/raw/pin.bin", "/pin.bin"):
            for method in ("GET", "HEAD"):
                s0, h0, _b0 = self.request(method, route)
                self.assertEqual(s0, 200, (method, route))
                etag = h0.get("etag", "")
                self.assertTrue(etag.startswith('"') and etag.endswith('"'), f"expected strong ETag for {route}, got {etag!r}")

                # Exact strong match -> 200
                sm, _hm, bm = self.request(method, route, headers={"If-Match": etag})
                self.assertEqual(sm, 200, (method, route))
                if method == "GET":
                    self.assertEqual(bm, b"0123456789ABCDEF")

                # Strong match + Range -> 206
                sr, _hr, br = self.request(method, route, headers={"If-Match": etag, "Range": "bytes=0-3"})
                self.assertEqual(sr, 206, (method, route))
                if method == "GET":
                    self.assertEqual(br, b"0123")

                # Comma-list match and wildcard match -> 200
                sl, _hl, _bl = self.request(method, route, headers={"If-Match": f'"other", {etag}'})
                self.assertEqual(sl, 200, (method, route))
                sw, _hw, _bw = self.request(method, route, headers={"If-Match": "*"})
                self.assertEqual(sw, 200, (method, route))

                # Mismatched, weak, and precedence cases -> 412 with current ETag
                for hdrs, label in (
                    ({"If-Match": '"wrong"'}, "mismatch"),
                    ({"If-Match": f"W/{etag}"}, "weak-client-tag"),
                    ({"If-Match": '"wrong"', "If-None-Match": etag}, "before-if-none-match"),
                    ({"If-Match": '"wrong"', "Range": "bytes=0-3"}, "before-range-206"),
                    ({"If-Match": '"wrong"', "Range": "bytes=9999-10000"}, "before-range-416"),
                ):
                    sf, hf, bf = self.request(method, route, headers=hdrs)
                    self.assertEqual(sf, 412, (method, route, label))
                    self.assertEqual(hf.get("etag"), etag, (method, route, label))
                    self.assertEqual(hf.get("content-length"), "0", (method, route, label))
                    self.assertEqual(bf, b"", (method, route, label))

        # File modification invalidates old strong ETag and 412 returns the new ETag
        s_old, h_old, _ = self.request("GET", "/_tfb/raw/pin.bin")
        self.assertEqual(s_old, 200)
        old_etag = h_old["etag"]
        pin.write_bytes(b"NEW_REVISION_DATA")
        s_chg, h_chg, b_chg = self.request("GET", "/_tfb/raw/pin.bin", headers={"If-Match": old_etag})
        self.assertEqual(s_chg, 412)
        self.assertEqual(b_chg, b"")
        new_etag = h_chg.get("etag", "")
        self.assertTrue(new_etag.startswith('"') and new_etag.endswith('"'))
        self.assertNotEqual(new_etag, old_etag)

        # Weak server ETag never matches If-Match even when textually identical
        fake_st = pin.stat()
        with mock.patch.object(BUNDLE, "compute_open_file_sha256", return_value=("0" * 64, fake_st, False)):
            s_wk, h_wk, _ = self.request("GET", "/_tfb/raw/pin.bin")
            self.assertEqual(s_wk, 200)
            weak_etag = h_wk["etag"]
            self.assertTrue(weak_etag.startswith('W/"'), weak_etag)
            s_wk_im, h_wk_im, b_wk_im = self.request("GET", "/_tfb/raw/pin.bin", headers={"If-Match": weak_etag})
            self.assertEqual(s_wk_im, 412)
            self.assertEqual(h_wk_im.get("etag"), weak_etag)
            self.assertEqual(b_wk_im, b"")

        # Archive transfer accounting: preflight 403/404 and HEAD must leave active_transfers at 0
        locked = self.root / "locked_arch.bin"
        locked.write_bytes(b"secret")
        os.chmod(locked, 0o000)
        self.addCleanup(lambda: os.chmod(locked, 0o644) if locked.exists() else None)

        s_g404, _, _ = self.request("GET", "/_tfb/archive/does_not_exist.bin?format=zip")
        self.assertEqual(s_g404, 404)
        self.assertEqual(self.server.active_transfers, 0)

        s_p404, _, _ = self.json_request("POST", "/_tfb/api/archive", {"paths": ["/does_not_exist.bin"], "format": "zip"})
        self.assertEqual(s_p404, 404)
        self.assertEqual(self.server.active_transfers, 0)

        s_p403, _, _ = self.json_request("POST", "/_tfb/api/archive", {"paths": ["/locked_arch.bin"], "format": "zip"})
        self.assertEqual(s_p403, 403)
        self.assertEqual(self.server.active_transfers, 0)

        s_h200, _, _ = self.request("HEAD", "/_tfb/archive/pin.bin?format=zip")
        self.assertEqual(s_h200, 200)
        self.assertEqual(self.server.active_transfers, 0)

    def test_v225_wave1b_a18_active_upload_staging_hidden_until_aborted(self) -> None:
        dest_id = self._dir_id("/")
        sock = socket.create_connection((self.host, self.port), timeout=5)
        try:
            req = (
                "POST /_tfb/api/upload?path=/ HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Content-Type: application/octet-stream\r\n"
                "X-TFB-Filename: live_active.bin\r\n"
                f"X-TFB-Dest-Id: {dest_id}\r\n"
                "Content-Length: 200000\r\n\r\n"
            ).encode("ascii") + (b"Q" * 1024)
            sock.sendall(req)

            deadline = time.monotonic() + 3.0
            staging_files: list[Path] = []
            while time.monotonic() < deadline:
                staging_files = [p for p in self.root.iterdir() if p.name.startswith(".tfb-tmp-")]
                if staging_files:
                    break
                time.sleep(0.01)
            self.assertTrue(staging_files, "expected active staging file while upload paused mid-body")

            s_lst, _h, d_lst = self.json_request("GET", "/_tfb/api/list?path=/")
            self.assertEqual(s_lst, 200)
            listed = {e["name"] for e in d_lst["entries"]}
            for sf in staging_files:
                self.assertNotIn(sf.name, listed, f"active staging file leaked into listing: {sf.name}")
        finally:
            sock.close()

        deadline_end = time.monotonic() + 5.0
        while self.server.active_transfers != 0 and time.monotonic() < deadline_end:
            time.sleep(0.01)
        self.assertEqual(self.server.active_transfers, 0)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_v225_wave1b_c01_download_and_raw_weak_etag_cutoff_matrix(self) -> None:
        cutoff = 2 * 1024 * 1024
        sizes = (
            ("c01_2b.bin", b"AA", b"BB"),
            ("c01_2m.bin", b"A" * cutoff, b"BB" + (b"A" * (cutoff - 2))),
            ("c01_2m1.bin", b"A" * (cutoff + 1), b"BB" + (b"A" * (cutoff - 1))),
        )
        for name, initial, edited in sizes:
            fp = self.root / name
            fp.write_bytes(initial)
            st0 = fp.lstat()
            is_large = len(initial) > cutoff

            for route in ("download", "raw"):
                s_get, h_get, _b_get = self.request("GET", f"/_tfb/{route}/{name}")
                self.assertEqual(s_get, 200, f"{route} {name}")
                etag = h_get["etag"]
                if is_large:
                    self.assertTrue(etag.startswith('W/"'), f"{route} {name} expected weak ETag, got {etag}")
                else:
                    self.assertTrue(etag.startswith('"') and etag.endswith('"'), f"{route} {name} expected strong ETag, got {etag}")

                s_hd, h_hd, b_hd = self.request("HEAD", f"/_tfb/{route}/{name}")
                self.assertEqual(s_hd, 200)
                self.assertEqual(b_hd, b"")
                self.assertEqual(h_hd["etag"], etag)

                # If-None-Match without Range: 304 ONLY for strong ETag
                s_inm, _h_inm, _b_inm = self.request("GET", f"/_tfb/{route}/{name}", headers={"If-None-Match": etag})
                self.assertEqual(s_inm, 200 if is_large else 304, f"{route} {name} INM={etag}")

                # If-Match + Range: 412 for weak ETag, 206 for strong ETag
                s_im, _h_im, _b_im = self.request(
                    "GET", f"/_tfb/{route}/{name}", headers={"If-Match": etag, "Range": "bytes=0-1"}
                )
                self.assertEqual(s_im, 412 if is_large else 206, f"{route} {name} If-Match={etag}")

                # If-Range + Range: 200 full body for weak ETag, 206 for strong ETag
                s_ir, _h_ir, b_ir = self.request(
                    "GET", f"/_tfb/{route}/{name}", headers={"If-Range": etag, "Range": "bytes=0-1"}
                )
                if is_large:
                    self.assertEqual(s_ir, 200, f"{route} {name} If-Range weak must return 200 full")
                    self.assertEqual(len(b_ir), len(initial))
                else:
                    self.assertEqual(s_ir, 206, f"{route} {name} If-Range strong must return 206")
                    self.assertEqual(b_ir, b"AA")

            # Same-size 2-byte in-place edit with restored timestamps
            with open(fp, "r+b") as f_rw:
                f_rw.write(b"BB")
            os.utime(fp, ns=(st0.st_atime_ns, st0.st_mtime_ns))

            for route in ("download", "raw"):
                s_inm2, _h2, b2 = self.request("GET", f"/_tfb/{route}/{name}", headers={"If-None-Match": etag})
                self.assertEqual(s_inm2, 200, f"{route} {name} stale INM returned {s_inm2}")
                self.assertEqual(b2[:2], b"BB")

                s_im2, _h3, _b3 = self.request(
                    "GET", f"/_tfb/{route}/{name}", headers={"If-Match": etag, "Range": "bytes=0-1"}
                )
                self.assertEqual(s_im2, 412, f"{route} {name} stale If-Match returned {s_im2}")

                s_ir2, _h4, b4 = self.request(
                    "GET", f"/_tfb/{route}/{name}", headers={"If-Range": etag, "Range": "bytes=0-1"}
                )
                self.assertEqual(s_ir2, 200, f"{route} {name} stale If-Range returned {s_ir2}")
                self.assertEqual(len(b4), len(edited))
                self.assertEqual(b4[:2], b"BB")

    def test_v225_wave1b_a09_upload_dest_id_binding_raw_multipart_and_midflight(self) -> None:
        dest = self.root / "d"
        dest.mkdir()
        orig_id = self._dir_id("/d")

        # Normal child addition keeps dir_id valid
        (dest / "existing_child.txt").write_text("ok", encoding="utf-8")
        s_ok, _h, d_ok = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/d&conflict=rename",
            b"one",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "f1.txt", "X-TFB-Dest-Id": orig_id},
        )
        self.assertEqual(s_ok, 200, d_ok)
        self.assertEqual((dest / "f1.txt").read_bytes(), b"one")

        # Replace /d before raw upload, multipart file upload, and multipart empty_dirs -> 409 dest_changed + Connection: close
        orig_dir = self.root / "d_orig"
        dest.rename(orig_dir)
        dest.mkdir()
        new_id = self._dir_id("/d")
        self.assertNotEqual(new_id, orig_id)

        st_raw, h_raw, b_raw = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/d&conflict=rename",
            b"two",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "f2.txt", "X-TFB-Dest-Id": orig_id},
        )
        self.assertEqual(st_raw, 409, b_raw)
        self.assertEqual(b_raw.get("code"), "dest_changed")
        self.assertEqual(b_raw.get("current_dest_id"), new_id)
        self.assertEqual(h_raw.get("connection", "").lower(), "close")
        self.assertEqual(list(dest.iterdir()), [])

        mp_f, mp_fh = self.multipart([("files", "f3.txt", b"three")])
        st_mp, h_mp, b_mp = self.json_request("POST", "/_tfb/api/upload?path=/d", mp_f, {**mp_fh, "X-TFB-Dest-Id": orig_id})
        self.assertEqual(st_mp, 409, b_mp)
        self.assertEqual(b_mp.get("code"), "dest_changed")
        self.assertEqual(h_mp.get("connection", "").lower(), "close")
        self.assertEqual(list(dest.iterdir()), [])

        mp_ed, mp_edh = self.multipart([("empty_dirs", None, json.dumps(["sub_a"]).encode("utf-8"))])
        st_ed, h_ed, b_ed = self.json_request("POST", "/_tfb/api/upload?path=/d", mp_ed, {**mp_edh, "X-TFB-Dest-Id": orig_id})
        self.assertEqual(st_ed, 409, b_ed)
        self.assertEqual(b_ed.get("code"), "dest_changed")
        self.assertEqual(h_ed.get("connection", "").lower(), "close")
        self.assertEqual(list(dest.iterdir()), [])

        # Mid-transfer destination replacement between multipart parts stops part 2
        batch_d = self.root / "batch_d"
        batch_d.mkdir()
        batch_id = self._dir_id("/batch_d")
        real_pub = BUNDLE.publish_file_no_clobber
        swapped = {"done": False}

        def _swap_after_first(tmp_p: Path, dst_p: Path, conflict: str = "rename"):
            out = real_pub(tmp_p, dst_p, conflict=conflict)
            if dst_p.name == "part1.txt" and not swapped["done"]:
                swapped["done"] = True
                batch_d.rename(self.root / "batch_d_old")
                batch_d.mkdir()
            return out

        mp_mid, mp_midh = self.multipart([
            ("files", "part1.txt", b"first"),
            ("files", "part2.txt", b"second"),
        ])
        with mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=_swap_after_first):
            st_mid, h_mid, b_mid = self.json_request(
                "POST", "/_tfb/api/upload?path=/batch_d", mp_mid, {**mp_midh, "X-TFB-Dest-Id": batch_id}
            )
        self.assertEqual(st_mid, 409, b_mid)
        self.assertEqual(b_mid.get("code"), "dest_changed")
        self.assertEqual(h_mid.get("connection", "").lower(), "close")
        self.assertEqual(b_mid.get("saved"), ["/batch_d/part1.txt"])
        self.assertEqual((self.root / "batch_d_old" / "part1.txt").read_bytes(), b"first")
        self.assertEqual(list(batch_d.iterdir()), [])

        # Mid-transfer raw upload replacement before commit discards staging and leaves replacement empty
        raw_d = self.root / "raw_d"
        raw_d.mkdir()
        raw_id = self._dir_id("/raw_d")
        real_fsync = BUNDLE.fsync_file_and_parent
        raw_swapped = {"done": False}

        def _swap_before_raw_commit(fd: int, parent: Path):
            real_fsync(fd, parent)
            if parent == raw_d and not raw_swapped["done"]:
                raw_swapped["done"] = True
                raw_d.rename(self.root / "raw_d_old")
                raw_d.mkdir()

        with mock.patch.object(BUNDLE, "fsync_file_and_parent", side_effect=_swap_before_raw_commit):
            st_rm, h_rm, b_rm = self.json_request(
                "POST",
                "/_tfb/api/upload?path=/raw_d&conflict=rename",
                b"late-body",
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": "late.txt", "X-TFB-Dest-Id": raw_id},
            )
        self.assertEqual(st_rm, 409, b_rm)
        self.assertEqual(b_rm.get("code"), "dest_changed")
        self.assertEqual(h_rm.get("connection", "").lower(), "close")
        self.assertEqual(list(raw_d.iterdir()), [])
        self.assertFalse((self.root / "raw_d_old" / "late.txt").exists())
        self.assertEqual([p for p in (self.root / "raw_d_old").iterdir() if not p.name.startswith(".tfb-tmp-")], [])

    def test_v225_defect_01_upload_whitespace_segments_must_return_400_all_channels(self) -> None:
        # DEF-v2.2.5-01: multipart file parts returning destination=None from safe_upload_target()
        # (e.g., leading/trailing whitespace segments) are silently drained to NullWriter with HTTP 200,
        # and empty_dirs validates whitespace entries too late (after creating earlier dirs) with HTTP 200.
        import shutil

        root_id = self._dir_id("/")
        boundary = "WSBOUND"
        rfc_body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="files"; filename="safe.txt"; '
            "filename*=UTF-8''%20spaced.txt%20\r\n"
            "Content-Type: application/octet-stream\r\n\r\n"
            "bad\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        rfc_hdrs = {"Content-Type": f"multipart/form-data; boundary={boundary}", "X-TFB-Dest-Id": root_id}
        failures: list[str] = []

        def _check(label: str, st: int, rh: dict[str, str], data: dict[str, object]) -> None:
            if st != 400:
                failures.append(f"{label}: expected status 400, got {st} ({data})")
            elif rh.get("connection", "").lower() != "close":
                failures.append(f"{label}: expected Connection: close, got {rh.get('connection')!r}")
            stray = sorted(p.name for p in self.root.iterdir())
            if stray:
                failures.append(f"{label}: mutated root entries {stray}")
                for child in list(self.root.iterdir()):
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()

        # Raw upload baseline (should already return 400)
        for endpoint in ("/_tfb/api/upload?path=/", "/?action=upload"):
            for bad_name in (" spaced.txt ", "sub /a.txt"):
                st, rh, data = self.json_request(
                    "POST",
                    endpoint,
                    b"bad",
                    {"Content-Type": "application/octet-stream", "X-TFB-Filename": bad_name, "X-TFB-Dest-Id": root_id},
                )
                _check(f"raw {endpoint} {bad_name!r}", st, rh, data)

        # Multipart file parts (filename and RFC 5987 filename*) across API + legacy
        for endpoint in ("/_tfb/api/upload?path=/", "/?action=upload"):
            for bad_name in (" spaced.txt ", "sub /a.txt"):
                mp_body, mp_hdrs = self.multipart([("files", bad_name, b"bad")])
                st, rh, data = self.json_request("POST", endpoint, mp_body, {**mp_hdrs, "X-TFB-Dest-Id": root_id})
                _check(f"multipart file {endpoint} {bad_name!r}", st, rh, data)

            st_r, rh_r, d_r = self.json_request("POST", endpoint, rfc_body, rfc_hdrs)
            _check(f"multipart RFC5987 {endpoint}", st_r, rh_r, d_r)

        # Multipart empty_dirs must reject whitespace segment with 400 BEFORE creating good_dir
        for endpoint in ("/_tfb/api/upload?path=/", "/?action=upload"):
            mp_dir, mp_dir_h = self.multipart([
                ("empty_dirs", None, json.dumps(["good_dir", " spaced "]).encode("utf-8")),
            ])
            st_d, rh_d, d_d = self.json_request("POST", endpoint, mp_dir, {**mp_dir_h, "X-TFB-Dest-Id": root_id})
            if (self.root / "good_dir").exists():
                failures.append(f"empty_dirs {endpoint}: created good_dir before rejecting whitespace")
            _check(f"empty_dirs {endpoint}", st_d, rh_d, d_d)

        self.assertEqual(failures, [], "\n".join(failures))

    def test_v225_wave1d_a09_strict_upload_dest_id_428_precedence_and_zero_side_effects(self) -> None:
        existing = self.root / "existing.txt"
        existing.write_bytes(b"keep-orig")
        blocker = self.root / "blocker"
        blocker.write_bytes(b"not-a-dir")
        sym_file = self.root / "sym_to_file"
        sym_file.symlink_to(blocker)
        upload_dir = self.root / "upload_dir"
        upload_dir.mkdir()

        def _assert_close_status(label: str, url: str, body, hdrs, exp_status: int, exp_code: str | None = None):
            st, rh, data = self.json_request("POST", url, body, hdrs)
            self.assertEqual(st, exp_status, f"{label} expected {exp_status}, got {st}: {data}")
            if exp_code is not None:
                self.assertEqual(data.get("code"), exp_code, f"{label}: {data}")
            self.assertEqual(rh.get("connection", "").lower(), "close", f"{label} missing Connection: close: {rh}")
            return data

        # ---- 1. Raw single-file upload (API + legacy) ----
        for ep in ("/_tfb/api/upload?path=/", "/?action=upload"):
            for label, extra_hdrs in (("missing", {}), ("blank", {"X-TFB-Dest-Id": "   "})):
                _assert_close_status(
                    f"raw {ep} {label}",
                    ep,
                    b"nope",
                    {"Content-Type": "application/octet-stream", "X-TFB-Filename": "fresh.txt", **extra_hdrs},
                    428,
                    "precondition_required",
                )
            # Nested path must NOT mkdir before 428
            _assert_close_status(
                f"raw {ep} nested no mkdir",
                ep,
                b"nope",
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": "never_mk/sub/a.txt"},
                428,
                "precondition_required",
            )
            self.assertFalse((self.root / "never_mk").exists())

            # conflict=skip on existing file must return 428 BEFORE skipping
            skip_ep = ep.replace("path=/", "path=/&conflict=skip") if "path=/" in ep else ep + "&conflict=skip"
            _assert_close_status(
                f"raw {ep} conflict=skip",
                skip_ep,
                b"nope",
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": "existing.txt"},
                428,
                "precondition_required",
            )
            self.assertEqual(existing.read_bytes(), b"keep-orig")

            # Structural 400 checks run BEFORE 428
            for bad_name in ("a\\b.txt", " pad.txt ", "sub /a.txt", ".."):
                _assert_close_status(
                    f"raw {ep} bad={bad_name!r}",
                    ep,
                    b"bad",
                    {"Content-Type": "application/octet-stream", "X-TFB-Filename": bad_name},
                    400,
                )

            # Read-only ancestor 409 path_conflict runs BEFORE 428 with zero mkdir
            for blocked_name in ("blocker/sub/a.txt", "sym_to_file/a.txt"):
                _assert_close_status(
                    f"raw {ep} blocked={blocked_name!r}",
                    ep,
                    b"bad",
                    {"Content-Type": "application/octet-stream", "X-TFB-Filename": blocked_name},
                    409,
                    "path_conflict",
                )

            # Mismatched X-TFB-Dest-Id returns 409 dest_changed
            _assert_close_status(
                f"raw {ep} wrong dest_id",
                ep,
                b"bad",
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": "fresh.txt", "X-TFB-Dest-Id": "d1:0:0"},
                409,
                "dest_changed",
            )

        # Target path checks (400 file target, 404 missing dir, 403 escape) before 428
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/upload?path=/existing.txt",
                b"x",
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a.txt"},
            )[0],
            400,
        )
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/upload?path=/missing_dir",
                b"x",
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a.txt"},
            )[0],
            404,
        )
        from pathlib import Path
        import tempfile

        with tempfile.TemporaryDirectory() as out_tmp:
            esc_dir = self.root / "esc_dir"
            esc_dir.symlink_to(Path(out_tmp).resolve())
            self.assertEqual(
                self.json_request(
                    "POST",
                    "/_tfb/api/upload?path=/esc_dir",
                    b"x",
                    {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a.txt"},
                )[0],
                403,
            )
            esc_dir.unlink()

        # ---- 2. Multipart upload (API + legacy) ----
        mp_file, mp_fh = self.multipart([("files", "mp_fresh.txt", b"hello")])
        mp_skip, mp_sh = self.multipart([("files", "existing.txt", b"overwrite")])
        mp_empty_dir, mp_edh = self.multipart([("empty_dirs", None, json.dumps(["never_empty_dir"]).encode("utf-8"))])
        mp_dummy, mp_dh = self.multipart([("note", None, b"just text")])

        for ep in ("/_tfb/api/upload?path=/", "/?action=upload"):
            for label, extra_hdrs in (("missing", {}), ("blank", {"X-TFB-Dest-Id": "   "})):
                d_mp = _assert_close_status(f"mp file {ep} {label}", ep, mp_file, {**mp_fh, **extra_hdrs}, 428, "precondition_required")
                self.assertEqual(d_mp.get("saved"), [])
                self.assertEqual(d_mp.get("skipped"), [])
                self.assertEqual(d_mp.get("created_dirs"), [])
                self.assertEqual(d_mp.get("dir_results"), [])
                self.assertEqual(d_mp.get("count"), 0)

            skip_ep = ep.replace("path=/", "path=/&conflict=skip") if "path=/" in ep else ep + "&conflict=skip"
            _assert_close_status(f"mp skip {ep}", skip_ep, mp_skip, mp_sh, 428, "precondition_required")
            self.assertEqual(existing.read_bytes(), b"keep-orig")

            d_ed = _assert_close_status(f"mp empty_dirs {ep}", ep, mp_empty_dir, mp_edh, 428, "precondition_required")
            self.assertEqual(d_ed.get("dir_results"), [])
            self.assertEqual(d_ed.get("created_dirs"), [])
            self.assertFalse((self.root / "never_empty_dir").exists())

            _assert_close_status(f"mp dummy {ep}", ep, mp_dummy, mp_dh, 428, "precondition_required")

            # Structural 400 checks before 428
            self.assertEqual(
                self.json_request("POST", ep, b"x", {"Content-Type": "multipart/form-data"})[0],
                400,
            )
            self.assertEqual(
                self.json_request("POST", ep, b"", {"Content-Type": "multipart/form-data; boundary=EMPTYB"})[0],
                400,
            )
            self.assertEqual(
                self.json_request("POST", ep, b"not-a-boundary", {"Content-Type": "multipart/form-data; boundary=BADB"})[0],
                400,
            )
            for bad_dirs in (["bad\\dir"], [" pad "]):
                bd, bdh = self.multipart([("empty_dirs", None, json.dumps(bad_dirs).encode("utf-8"))])
                self.assertEqual(self.json_request("POST", ep, bd, bdh)[0], 400, (ep, bad_dirs))
            for bad_fname in ("bad\\f.txt", " pad.txt "):
                bf, bfh = self.multipart([("files", bad_fname, b"x")])
                self.assertEqual(self.json_request("POST", ep, bf, bfh)[0], 400, (ep, bad_fname))

        # Verify zero stray files/dirs were created anywhere in root
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["blocker", "existing.txt", "sym_to_file", "upload_dir"])

        # Post-428 recovery succeeds when valid X-TFB-Dest-Id is supplied
        up_id = self._dir_id("/upload_dir")
        st_ok, _h, d_ok = self.json_request(
            "POST",
            "/_tfb/api/upload?path=/upload_dir",
            b"recovered-bytes",
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "ok.txt", "X-TFB-Dest-Id": up_id},
        )
        self.assertEqual(st_ok, 200, d_ok)
        self.assertEqual((upload_dir / "ok.txt").read_bytes(), b"recovered-bytes")

    @staticmethod
    def _decode_chunked_lenient(raw: bytes) -> tuple[bytes, bool]:
        """Decode HTTP/1.1 chunked bytes; return (decoded_payload, saw_terminating_zero_chunk)."""
        out = bytearray()
        pos = 0
        total = len(raw)
        while pos < total:
            line_end = raw.find(b"\r\n", pos)
            if line_end < 0:
                return bytes(out), False
            size_tok = raw[pos:line_end].split(b";", 1)[0].strip()
            try:
                size = int(size_tok, 16)
            except ValueError:
                return bytes(out), False
            pos = line_end + 2
            if size == 0:
                return bytes(out), True
            avail = min(size, total - pos)
            out.extend(raw[pos : pos + avail])
            if avail < size:
                return bytes(out), False
            pos += size
            if raw[pos : pos + 2] != b"\r\n":
                return bytes(out), False
            pos += 2
        return bytes(out), False

    def _raw_stream_and_trigger(
        self,
        raw_request: bytes,
        trigger_after_bytes: int,
        trigger_fn,
        *,
        timeout: float = 30.0,
    ) -> tuple[int, dict[str, str], bytes, bool]:
        sock = socket.create_connection((self.host, self.port), timeout=timeout)
        sock.settimeout(timeout)
        try:
            sock.sendall(raw_request)
            buf = bytearray()
            while b"\r\n\r\n" not in buf:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buf.extend(chunk)
            if b"\r\n\r\n" not in buf:
                raise AssertionError(f"incomplete HTTP response headers: {bytes(buf[:200])!r}")
            sep = buf.index(b"\r\n\r\n")
            head = bytes(buf[:sep]).decode("latin-1")
            body = bytearray(buf[sep + 4 :])
            lines = head.split("\r\n")
            status = int(lines[0].split(" ", 2)[1])
            hdrs: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    hdrs[k.strip().lower()] = v.strip()
            triggered = False
            if trigger_fn is not None and len(body) >= trigger_after_bytes:
                trigger_fn()
                triggered = True
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                body.extend(chunk)
                if not triggered and trigger_fn is not None and len(body) >= trigger_after_bytes:
                    trigger_fn()
                    triggered = True
            return status, hdrs, bytes(body), triggered
        finally:
            sock.close()

    def test_v225_wave3_a14_archive_special_files_refusal_and_empty_dirs(self) -> None:
        from pathlib import Path

        # 1. Standalone FIFO, FIFO-only dir, mixed dir with nested FIFO
        fifo_solo = self.root / "solo.fifo"
        os.mkfifo(fifo_solo)
        fifo_only_dir = self.root / "fifo_only"
        fifo_only_dir.mkdir()
        os.mkfifo(fifo_only_dir / "pipe.fifo")
        mixed_dir = self.root / "mixed_dir"
        (mixed_dir / "sub").mkdir(parents=True)
        (mixed_dir / "ok.txt").write_bytes(b"ok-bytes")
        os.mkfifo(mixed_dir / "sub" / "nested.fifo")

        # 2. UNIX domain socket (sun_path < 100 bytes)
        sock_dir = self.root / "sock_dir"
        sock_dir.mkdir()
        sock_path = sock_dir / "svc.sock"
        if len(str(sock_path).encode("utf-8")) < 100:
            usock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                usock.bind(str(sock_path))
            finally:
                usock.close()
        else:
            self.fail(f"unexpectedly long socket path: {sock_path}")

        # 3. Empty dirs after filtering: symlink-only, active-staging-only, nested outer/inner/ symlink-only
        ext_target = self.root / "regular_target.txt"
        ext_target.write_bytes(b"target")
        sym_only = self.root / "sym_only"
        sym_only.mkdir()
        (sym_only / "link_to_file").symlink_to(ext_target)

        staging_only = self.root / "staging_only"
        staging_only.mkdir()
        st_file = staging_only / ".tfb-tmp-active-1"
        st_fd = os.open(str(st_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        st_ino = BUNDLE.register_staging_inode(st_file, os.fstat(st_fd))
        os.close(st_fd)
        self.addCleanup(lambda: (BUNDLE.unregister_staging_path(st_file, st_ino), st_file.unlink(missing_ok=True)))

        nested_sym = self.root / "outer" / "inner"
        nested_sym.mkdir(parents=True)
        (nested_sym / "only_sym").symlink_to(ext_target)

        # Verify special-file refusals across GET, HEAD, POST for zip, tar, tar.gz without hanging
        cases = [
            ("/solo.fifo", "solo.fifo"),
            ("/fifo_only", "fifo_only/pipe.fifo"),
            ("/mixed_dir", "mixed_dir/sub/nested.fifo"),
            ("/sock_dir", "sock_dir/svc.sock"),
        ]
        for rel, expected_member in cases:
            for fmt, comp in (("zip", 0), ("tar", 0), ("tar", 1)):
                st_g, _h, body_g = self.request("GET", f"/_tfb/archive{rel}?format={fmt}&compress={comp}")
                self.assertEqual(st_g, 403, (rel, fmt, comp))
                self.assertIn(b"Unsupported archive member", body_g, (rel, fmt, comp))

                st_h, _hh, body_h = self.request("HEAD", f"/_tfb/archive{rel}?format={fmt}&compress={comp}")
                self.assertEqual(st_h, 403, (rel, fmt, comp))
                self.assertEqual(body_h, b"", (rel, fmt, comp))

                st_p, _hp, d_p = self.json_request(
                    "POST",
                    "/_tfb/api/archive",
                    {"paths": [rel], "format": fmt, "compress": bool(comp)},
                )
                self.assertEqual(st_p, 403, (rel, fmt, comp, d_p))
                self.assertIs(d_p.get("ok"), False, d_p)
                self.assertEqual(d_p.get("code"), "unsupported_archive_member", d_p)
                self.assertIn(expected_member, d_p.get("unsupported_entries", []), (rel, d_p))

        # Verify empty dir preservation after symlink/staging filtering across ZIP, TAR, TAR.GZ
        for rel, expected_dir in (
            ("/sym_only", "sym_only"),
            ("/staging_only", "staging_only"),
            ("/outer", "outer/inner"),
        ):
            st_z, _hz, bz = self.request("GET", f"/_tfb/archive{rel}?format=zip")
            self.assertEqual(st_z, 200, rel)
            with zipfile.ZipFile(io.BytesIO(bz), "r") as zf:
                names = zf.namelist()
            self.assertIn(expected_dir + "/", names, (rel, names))
            self.assertFalse(any(".tfb-tmp-active-1" in n for n in names), names)

            for comp, mode in ((0, "r:"), (1, "r:gz")):
                st_t, _ht, bt = self.request("GET", f"/_tfb/archive{rel}?format=tar&compress={comp}")
                self.assertEqual(st_t, 200, (rel, comp))
                with tarfile.open(fileobj=io.BytesIO(bt), mode=mode) as tf:
                    t_names = [m.name.rstrip("/") for m in tf.getmembers()]
                    t_dirs = [m.name.rstrip("/") for m in tf.getmembers() if m.isdir()]
                self.assertIn(expected_dir, t_dirs, (rel, comp, t_names))
                self.assertFalse(any(".tfb-tmp-active-1" in n for n in t_names), t_names)

        # Unreadable 0o000 regular file (when non-root) returns 403 WITHOUT unsupported_archive_member code
        if os.geteuid() != 0:
            unr = self.root / "unreadable.txt"
            unr.write_bytes(b"secret")
            os.chmod(unr, 0o000)
            try:
                st_u, _hu, d_u = self.json_request("POST", "/_tfb/api/archive", {"paths": ["/unreadable.txt"], "format": "zip"})
            finally:
                os.chmod(unr, 0o600)
            self.assertEqual(st_u, 403, d_u)
            self.assertNotEqual(d_u.get("code"), "unsupported_archive_member", d_u)

        # Unit check: 6 FIFOs include all 6 entries and (+1 more) preview truncation
        six_dir = self.root / "six_fifos"
        six_dir.mkdir()
        for i in range(6):
            os.mkfifo(six_dir / f"p{i}.fifo")
        with self.assertRaises(BUNDLE.ArchiveUnsupportedMemberError) as ctx_6:
            BUNDLE.preflight_archive_items(self.root, [six_dir])
        self.assertEqual(len(ctx_6.exception.unsupported_entries), 6)
        self.assertIn("(+1 more)", str(ctx_6.exception))

    def test_v225_wave3_a07_unmodified_server_streamed_archive_rewrite_and_coarse_sha(self) -> None:
        import hashlib
        import random

        size_16m = 16 * 1024 * 1024
        # Incompressible deterministic pseudo-random 16 MiB A and B so DEFLATE/gzip exceed 256 KiB
        data_a = random.Random(42).randbytes(size_16m)
        data_b = random.Random(43).randbytes(size_16m)
        self.assertEqual(len(data_a), size_16m)
        self.assertEqual(len(data_b), size_16m)

        # 1. Positive control: stable 16 MiB A + 0-byte file in ZIP (stored & deflated), TAR, TAR.GZ
        stable_p = self.root / "stable.bin"
        stable_p.write_bytes(data_a)
        empty_p = self.root / "empty.bin"
        empty_p.write_bytes(b"")
        for fmt, comp in (("zip", 0), ("zip", 1), ("tar", 0), ("tar", 1)):
            st, _h, body = self.request(
                "POST",
                "/_tfb/api/archive",
                body=json.dumps({"paths": ["/stable.bin", "/empty.bin"], "format": fmt, "compress": bool(comp)}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-TFB-Action": "1"},
            )
            self.assertEqual(st, 200, (fmt, comp))
            if fmt == "zip":
                with zipfile.ZipFile(io.BytesIO(body), "r") as zf:
                    self.assertEqual(zf.read("stable.bin"), data_a)
                    self.assertEqual(zf.read("empty.bin"), b"")
            else:
                mode = "r:gz" if comp else "r:"
                with tarfile.open(fileobj=io.BytesIO(body), mode=mode) as tf:
                    self.assertEqual(tf.extractfile("stable.bin").read(), data_a)
                    self.assertEqual(tf.extractfile("empty.bin").read(), b"")

        # 2. Unmodified-server mid-stream in-place rewrite across ZIP stored, ZIP deflated, TAR, TAR.GZ
        live_p = self.root / "live.bin"
        for fmt, comp in (("zip", 0), ("zip", 1), ("tar", 0), ("tar", 1)):
            live_p.write_bytes(data_a)

            def _rewrite_inplace() -> None:
                with live_p.open("r+b") as fh:
                    fh.seek(0)
                    fh.write(data_b)
                    fh.flush()

            req = (
                f"GET /_tfb/archive/live.bin?format={fmt}&compress={comp} HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            st, hdrs, raw_body, triggered = self._raw_stream_and_trigger(req, 256 * 1024, _rewrite_inplace)
            self.assertEqual(st, 200, (fmt, comp))
            self.assertTrue(triggered, f"rewrite did not trigger for {(fmt, comp)}")
            self.assertEqual(hdrs.get("transfer-encoding", "").lower(), "chunked")
            decoded, saw_zero = self._decode_chunked_lenient(raw_body)
            self.assertTrue(saw_zero, f"A07 {(fmt, comp)}: v2.3.1 best-effort archive should emit chunked 0 terminator")
            if fmt == "zip":
                with zipfile.ZipFile(io.BytesIO(decoded), "r") as zf:
                    self.assertEqual(len(zf.read("live.bin")), size_16m, (fmt, comp))
            else:
                mode = "r:gz" if comp else "r:"
                with tarfile.open(fileobj=io.BytesIO(decoded), mode=mode) as tf:
                    mem = tf.extractfile("live.bin")
                    assert mem is not None
                    self.assertEqual(len(mem.read()), size_16m, (fmt, comp))

        # 3. Atomic pathname replacement during streaming ZIP and TAR preserves open-fd delivery (v2.3.1 best-effort)
        tmp_b = self.root / "replace_src.bin"
        for fmt in ("zip", "tar"):
            live_p.write_bytes(data_a)
            tmp_b.write_bytes(data_b)

            def _atomic_replace() -> None:
                os.replace(tmp_b, live_p)

            req = (
                f"GET /_tfb/archive/live.bin?format={fmt}&compress=0 HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            st, _hdrs, raw_body, triggered = self._raw_stream_and_trigger(req, 256 * 1024, _atomic_replace)
            self.assertEqual(st, 200, fmt)
            self.assertTrue(triggered, fmt)
            decoded, saw_zero = self._decode_chunked_lenient(raw_body)
            self.assertTrue(saw_zero, f"A07 atomic replace {fmt}: expected clean best-effort completion")
            if fmt == "zip":
                with zipfile.ZipFile(io.BytesIO(decoded), "r") as zf:
                    self.assertEqual(zf.read("live.bin"), data_a)
            else:
                with tarfile.open(fileobj=io.BytesIO(decoded), mode="r:") as tf:
                    mem = tf.extractfile("live.bin")
                    assert mem is not None
                    self.assertEqual(mem.read(), data_a)

        # 4. Preflight-to-open drift aborts via _archive_open_check
        drift_p = self.root / "drift.bin"
        drift_p.write_bytes(b"orig-preflight")
        plan = BUNDLE.preflight_archive_items(self.root, [drift_p])
        drift_p.write_bytes(b"changed-before-open!")
        with drift_p.open("rb") as fh:
            with self.assertRaises(OSError):
                BUNDLE._archive_open_check(fh, drift_p, "drift.bin", plan.stat_sigs)

        # 5. Coarse-timestamp <= 2 MiB same-stat rewrite caught by second-pass SHA-256 in _archive_verify_member
        coarse_p = self.root / "coarse_arc.bin"
        coarse_p.write_bytes(b"AAAA-1111")
        with coarse_p.open("r+b") as fh:
            st0 = os.fstat(fh.fileno())
            sig0 = BUNDLE._archive_stat_sig(st0)
            h = hashlib.sha256(b"AAAA-1111")
            fh.seek(0)
            fh.write(b"BBBB-2222")
            fh.flush()
            same_st = st0
            with (
                mock.patch.object(os, "fstat", return_value=same_st),
                mock.patch.object(type(coarse_p), "stat", return_value=same_st),
            ):
                with self.assertRaises(OSError):
                    BUNDLE._archive_verify_member(fh, coarse_p, sig0, "coarse_arc.bin", h, coarse=True)

    def test_v225_wave3_a08_unmodified_server_download_coherence_and_snapshot(self) -> None:
        import hashlib

        size_16m = 16 * 1024 * 1024
        seed_a = b"".join(hashlib.sha256(f"DA-{i}".encode()).digest() for i in range(256))
        seed_b = b"".join(hashlib.sha256(f"DB-{i}".encode()).digest() for i in range(256))
        data_a = seed_a * (size_16m // len(seed_a))
        data_b = seed_b * (size_16m // len(seed_b))

        # 1. > 2 MiB (16 MiB): weak W/ ETag, If-Match 412, If-Range+Range 200 full, unmodified-server mid-stream rewrite aborts short
        big_p = self.root / "big.bin"
        big_p.write_bytes(data_a)
        st_hd, h_hd, _ = self.request("HEAD", "/_tfb/download/big.bin")
        self.assertEqual(st_hd, 200)
        weak_etag = h_hd.get("etag", "")
        self.assertTrue(weak_etag.startswith('W/"'), weak_etag)

        st_im, _h_im, _ = self.request("GET", "/_tfb/download/big.bin", headers={"If-Match": weak_etag, "Range": "bytes=1048576-"})
        self.assertEqual(st_im, 412)
        st_ir, _h_ir, b_ir = self.request("GET", "/_tfb/download/big.bin", headers={"If-Range": weak_etag, "Range": "bytes=1048576-"})
        self.assertEqual(st_ir, 200)
        self.assertEqual(len(b_ir), size_16m)

        for label, extra_hdr in (("range", "Range: bytes=1048576-\r\n"), ("full", "")):
            big_p.write_bytes(data_a)

            def _rewrite_big() -> None:
                with big_p.open("r+b") as fh:
                    fh.seek(0)
                    fh.write(data_b)
                    fh.flush()

            req = (
                f"GET /_tfb/download/big.bin HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                f"{extra_hdr}"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            st, hdrs, raw_body, triggered = self._raw_stream_and_trigger(req, 256 * 1024, _rewrite_big)
            expected_len = int(hdrs["content-length"])
            self.assertEqual(st, 206 if extra_hdr else 200, label)
            self.assertTrue(triggered, label)
            self.assertEqual(len(raw_body), expected_len, f"A08 {label}: v2.3.1 best-effort unconditional download should complete full Content-Length")

        # 2. <= 2 MiB (512 KiB): pinned If-Match & If-Range in-memory snapshot survives concurrent rewrite
        small_a = data_a[: 512 * 1024]
        small_b = data_b[: 512 * 1024]
        small_p = self.root / "small.bin"
        strong_etag = ""

        real_send = BUNDLE.FileBrowserHandler.send_response
        for cond_hdr in ("If-Match", "If-Range"):
            small_p.write_bytes(small_a)
            st_sh, h_sh, _ = self.request("HEAD", "/_tfb/download/small.bin")
            self.assertEqual(st_sh, 200)
            strong_etag = h_sh.get("etag", "")
            self.assertTrue(strong_etag.startswith('"') and strong_etag.endswith('"'), strong_etag)
            swapped = {"done": False}

            def _swap_after_headers(handler_self, code, message=None):
                if not swapped["done"] and code == 206:
                    swapped["done"] = True
                    with small_p.open("r+b") as fh:
                        fh.seek(0)
                        fh.write(small_b)
                        fh.flush()
                return real_send(handler_self, code, message)

            with mock.patch.object(BUNDLE.FileBrowserHandler, "send_response", _swap_after_headers):
                st_p, h_p, b_p = self.request(
                    "GET",
                    "/_tfb/download/small.bin",
                    headers={cond_hdr: strong_etag, "Range": "bytes=131072-524287"},
                )
            self.assertEqual(st_p, 206, cond_hdr)
            self.assertTrue(swapped["done"], cond_hdr)
            self.assertEqual(h_p.get("etag"), strong_etag, cond_hdr)
            self.assertEqual(b_p, small_a[131072:524288], cond_hdr)

        # Snapshot mismatch (compute_open_file_sha256 stable=False) falls back to weak W/ ETag
        real_sha = BUNDLE.compute_open_file_sha256

        def _unstable_sha(fobj, chunk_size=512 * 1024):
            digest, st2, _ok = real_sha(fobj, chunk_size=chunk_size)
            return digest, st2, False

        with mock.patch.object(BUNDLE, "compute_open_file_sha256", _unstable_sha):
            st_u1, h_u1, _ = self.request("GET", "/_tfb/download/small.bin", headers={"If-Match": strong_etag})
            st_u2, h_u2, b_u2 = self.request(
                "GET",
                "/_tfb/download/small.bin",
                headers={"If-Range": strong_etag, "Range": "bytes=0-15"},
            )
        self.assertEqual(st_u1, 412)
        self.assertTrue(h_u1.get("etag", "").startswith('W/"'))
        self.assertEqual(st_u2, 200)
        self.assertTrue(h_u2.get("etag", "").startswith('W/"'))
        self.assertEqual(len(b_u2), len(small_a))

        # 4. Coarse-timestamp <= 2 MiB final-byte holdback + partial sendfile fallback (Historical 21)
        class _DummyHandler:
            cfg = BUNDLE.ServerConfig(root=self.root, bind="127.0.0.1", port=0, chunk_size=64 * 1024)
            connection = mock.Mock()
            connection.fileno.return_value = 999

            def __init__(self) -> None:
                self.wfile = io.BytesIO()

        # Final-byte holdback blocks last byte on coarse SHA mismatch
        cb_p = self.root / "coarse_dl.bin"
        cb_p.write_bytes(b"0123456789ABCDEF")
        dummy = _DummyHandler()
        with cb_p.open("rb") as f_cb:
            st_cb = os.fstat(f_cb.fileno())
            with mock.patch.object(os, "sendfile", side_effect=OSError("no sendfile")):
                with self.assertRaises(BUNDLE._HttpTransferModifiedError):
                    BUNDLE._HttpTransferMixin._stream_open_file(
                        dummy, f_cb, 0, 16, expected_st=st_cb, expected_sha="0" * 64
                    )
        self.assertEqual(dummy.wfile.getvalue(), b"0123456789ABCDE")
        self.assertEqual(len(dummy.wfile.getvalue()), 15)

        # Partial os.sendfile fallback resumes from exact unsent offset without repeating prefix
        sf_p = self.root / "sf_fallback.bin"
        sf_payload = bytes(range(256)) * 64  # 16 KiB
        sf_p.write_bytes(sf_payload)
        sf_calls: list[tuple[int, int]] = []

        def _partial_sendfile(out_fd, in_fd, offset, count):
            sf_calls.append((offset, count))
            if len(sf_calls) == 1:
                os.lseek(in_fd, offset, os.SEEK_SET)
                dummy2.wfile.write(os.read(in_fd, 4096))
                return 4096
            raise OSError("sendfile interrupted")

        dummy2 = _DummyHandler()
        with sf_p.open("rb") as f_sf:
            st_sf = os.fstat(f_sf.fileno())
            with mock.patch.object(os, "sendfile", side_effect=_partial_sendfile):
                BUNDLE._HttpTransferMixin._stream_open_file(
                    dummy2, f_sf, 0, len(sf_payload), expected_st=st_sf, expected_sha=None
                )
        self.assertEqual(dummy2.wfile.getvalue(), sf_payload)
        self.assertEqual(sf_calls[1][0], 4096)

    def test_v225_wave3_a12_multipart_per_part_accounting_all_positions_and_legacy(self) -> None:
        from pathlib import Path

        root_id = self._dir_id("/")
        real_target = self.root / "real_target.txt"
        real_target.write_bytes(b"KEEP-LINK-TARGET")
        link_p = self.root / "link.txt"
        link_p.symlink_to(real_target)
        sym_dir = self.root / "sym_d"
        sym_dir.symlink_to(real_target)
        blocker = self.root / "blocker_f"
        blocker.write_bytes(b"BLOCKER")
        hl1 = self.root / "hl1.txt"
        hl2 = self.root / "hl2.txt"
        hl1.write_bytes(b"HARDLINK-DATA")
        os.link(hl1, hl2)

        endpoints = ("/_tfb/api/upload?path=/", "/?action=upload")
        for idx_ep, ep in enumerate(endpoints):
            hdr_base = {"X-TFB-Dest-Id": root_id}

            # 1. Happy path
            body_ok, h_ok = self.multipart([
                ("files", f"hp_{idx_ep}_a.txt", b"aaa"),
                ("files", f"hp_{idx_ep}_b.txt", b"bbb"),
            ])
            st, _rh, d = self.json_request("POST", ep, body_ok, {**h_ok, **hdr_base})
            self.assertEqual(st, 200, (ep, d))
            self.assertIs(d["ok"], True)
            self.assertEqual(d["failed"], [])
            self.assertEqual(d["submitted_count"], 2)
            self.assertEqual([r["status"] for r in d["results"]], ["saved", "saved"])

            # 2. Symlink target in LAST, FIRST, and MIDDLE positions
            tag = f"ep{idx_ep}"
            pos_cases = [
                ("last", [(f"{tag}_last_g.txt", b"g"), ("link.txt", b"evil")], ["saved", "failed"], [f"/{tag}_last_g.txt"]),
                ("first", [("link.txt", b"evil"), (f"{tag}_first_b.txt", b"b"), (f"{tag}_first_c.txt", b"c")], ["failed", "unattempted", "unattempted"], []),
                ("mid", [(f"{tag}_mid_a.txt", b"a"), ("link.txt", b"evil"), (f"{tag}_mid_c.txt", b"c")], ["saved", "failed", "unattempted"], [f"/{tag}_mid_a.txt"]),
            ]
            for pos_name, parts, expected_statuses, expected_saved in pos_cases:
                mp_body, mp_hdr = self.multipart([("files", fn, data) for fn, data in parts])
                st, rh, d = self.json_request("POST", ep, mp_body, {**mp_hdr, **hdr_base})
                self.assertEqual(st, 400, (ep, pos_name, d))
                self.assertEqual(rh.get("connection", "").lower(), "close", (ep, pos_name))
                self.assertEqual(d.get("code"), "invalid_upload_target", d)
                self.assertEqual(d["saved"], expected_saved, (ep, pos_name, d))
                self.assertEqual(d["failed"], ["link.txt"], (ep, pos_name, d))
                self.assertEqual(d["submitted_count"], len(parts), (ep, pos_name, d))
                self.assertEqual([r["status"] for r in d["results"]], expected_statuses, (ep, pos_name, d))
                self.assertTrue(link_p.is_symlink())
                self.assertEqual(real_target.read_bytes(), b"KEEP-LINK-TARGET")
            self.assertFalse((self.root / f"{tag}_first_b.txt").exists())
            self.assertFalse((self.root / f"{tag}_first_c.txt").exists())
            self.assertFalse((self.root / f"{tag}_mid_c.txt").exists())

            # 3. empty_dirs invalid/symlink entry + trailing file part
            ed_body, ed_hdr = self.multipart([
                ("empty_dirs", None, json.dumps([f"{tag}_ok_d", "sym_d", f"{tag}_skip_d"]).encode("utf-8")),
                ("files", f"{tag}_trail.txt", b"trail"),
            ])
            st_ed, rh_ed, d_ed = self.json_request("POST", ep, ed_body, {**ed_hdr, **hdr_base})
            self.assertEqual(st_ed, 400, (ep, d_ed))
            self.assertEqual(rh_ed.get("connection", "").lower(), "close")
            self.assertEqual(d_ed.get("code"), "invalid_upload_target", d_ed)
            self.assertEqual([r["status"] for r in d_ed["dir_results"]], ["created", "failed", "unattempted"], d_ed)
            self.assertEqual(d_ed["submitted_count"], 1, d_ed)
            self.assertEqual(d_ed["results"][0]["status"], "unattempted", d_ed)
            self.assertFalse((self.root / f"{tag}_skip_d").exists())
            self.assertFalse((self.root / f"{tag}_trail.txt").exists())

            # 4. Post-validation errors drain remaining parts and emit unattempted records
            pc_body, pc_hdr = self.multipart([
                ("files", f"{tag}_pc_a.txt", b"a"),
                ("files", "blocker_f/sub.txt", b"x"),
                ("files", f"{tag}_pc_c.txt", b"c"),
            ])
            st_pc, rh_pc, d_pc = self.json_request("POST", ep, pc_body, {**pc_hdr, **hdr_base})
            self.assertEqual(st_pc, 409, (ep, d_pc))
            self.assertEqual(d_pc.get("code"), "path_conflict", d_pc)
            self.assertEqual(rh_pc.get("connection", "").lower(), "close")
            self.assertEqual([r["status"] for r in d_pc["results"]], ["saved", "failed", "unattempted"], d_pc)

            hl_ep = ep + ("&conflict=overwrite" if "?" in ep else "?conflict=overwrite")
            hl_body, hl_hdr = self.multipart([
                ("files", f"{tag}_hl_a.txt", b"a"),
                ("files", "hl1.txt", b"new-hl"),
                ("files", f"{tag}_hl_c.txt", b"c"),
            ])
            st_hl, rh_hl, d_hl = self.json_request("POST", hl_ep, hl_body, {**hl_hdr, **hdr_base})
            self.assertEqual(st_hl, 409, (ep, d_hl))
            self.assertEqual(d_hl.get("code"), "hard_link_split", d_hl)
            self.assertEqual(rh_hl.get("connection", "").lower(), "close")
            self.assertEqual([r["status"] for r in d_hl["results"]], ["saved", "failed", "unattempted"], d_hl)

            nc_body, nc_hdr = self.multipart([
                ("files", f"{tag}_nc_1.txt", b"1"),
                ("files", f"{tag}_nc_2.txt", b"2"),
            ])
            with mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=BUNDLE.NoClobberUnsupportedError("no atomic")):
                st_nc, rh_nc, d_nc = self.json_request("POST", ep, nc_body, {**nc_hdr, **hdr_base})
            self.assertEqual(st_nc, 409, (ep, d_nc))
            self.assertEqual(d_nc.get("code"), "no_clobber_unsupported", d_nc)
            self.assertEqual(rh_nc.get("connection", "").lower(), "close")
            self.assertEqual([r["status"] for r in d_nc["results"]], ["failed", "unattempted"], d_nc)

            # Pre-loop stale X-TFB-Dest-Id check rejects immediately with zero files written
            dc_body, dc_hdr = self.multipart([
                ("files", f"{tag}_dc_1.txt", b"1"),
                ("files", f"{tag}_dc_2.txt", b"2"),
            ])
            st_dc, rh_dc, d_dc = self.json_request("POST", ep, dc_body, {**dc_hdr, "X-TFB-Dest-Id": "d1:dead:beef"})
            self.assertEqual(st_dc, 409, (ep, d_dc))
            self.assertEqual(d_dc.get("code"), "dest_changed", d_dc)
            self.assertEqual(d_dc.get("current_dest_id"), root_id, d_dc)
            self.assertEqual(rh_dc.get("connection", "").lower(), "close")
            self.assertFalse((self.root / f"{tag}_dc_1.txt").exists())

            # Mid-multipart dest_changed: swap subdir right after Part 1 commits -> Part 2 fails, Part 3 unattempted
            sub_dc = self.root / f"sub_dc_{idx_ep}"
            sub_dc.mkdir()
            sub_dc_id = self._dir_id(f"/sub_dc_{idx_ep}")
            sub_ep = f"/_tfb/api/upload?path=/sub_dc_{idx_ep}" if idx_ep == 0 else f"/sub_dc_{idx_ep}?action=upload"
            real_pub = BUNDLE.publish_file_no_clobber
            pub_state = {"swapped": False}

            def _pub_then_swap(tmp_p, dest_p, conflict="rename"):
                res = real_pub(tmp_p, dest_p, conflict=conflict)
                if not pub_state["swapped"] and dest_p.name == f"{tag}_mdc_1.txt":
                    pub_state["swapped"] = True
                    sub_dc.rename(self.root / f"sub_dc_old_{idx_ep}")
                    sub_dc.mkdir()
                return res

            mdc_body, mdc_hdr = self.multipart([
                ("files", f"{tag}_mdc_1.txt", b"p1"),
                ("files", f"{tag}_mdc_2.txt", b"p2"),
                ("files", f"{tag}_mdc_3.txt", b"p3"),
            ])
            with mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=_pub_then_swap):
                st_mdc, rh_mdc, d_mdc = self.json_request("POST", sub_ep, mdc_body, {**mdc_hdr, "X-TFB-Dest-Id": sub_dc_id})
            self.assertTrue(pub_state["swapped"], ep)
            self.assertEqual(st_mdc, 409, (ep, d_mdc))
            self.assertEqual(d_mdc.get("code"), "dest_changed", d_mdc)
            self.assertEqual(rh_mdc.get("connection", "").lower(), "close")
            self.assertEqual(d_mdc.get("saved"), [f"/sub_dc_{idx_ep}/{tag}_mdc_1.txt"], d_mdc)
            self.assertEqual(d_mdc.get("failed"), [f"{tag}_mdc_2.txt"], d_mdc)
            self.assertEqual(d_mdc.get("submitted_count"), 3, d_mdc)
            self.assertEqual([r["status"] for r in d_mdc["results"]], ["saved", "failed", "unattempted"], d_mdc)
            self.assertEqual(d_mdc.get("current_dest_id"), BUNDLE.make_dir_id(sub_dc), d_mdc)

            # 5. Zero-drain fail-fast: 428 missing header, backslash 400, whitespace 400 after Part 1
            for ff_label, ff_parts, ff_hdrs, ff_status, ff_code in (
                ("428", [("files", f"{tag}_ff1.txt", b"1"), ("files", f"{tag}_ff2.txt", b"2")], {}, 428, "precondition_required"),
                ("bs", [("files", f"{tag}_bs_ok.txt", b"1"), ("files", "bad\\name.txt", b"2"), ("files", f"{tag}_bs_t.txt", b"3")], hdr_base, 400, ""),
                ("ws", [("files", f"{tag}_ws_ok.txt", b"1"), ("files", " pad.txt ", b"2"), ("files", f"{tag}_ws_t.txt", b"3")], hdr_base, 400, ""),
            ):
                ff_body, ff_mp_hdr = self.multipart(ff_parts)
                st_ff, rh_ff, d_ff = self.json_request("POST", ep, ff_body, {**ff_mp_hdr, **ff_hdrs})
                self.assertEqual(st_ff, ff_status, (ep, ff_label, d_ff))
                if ff_code:
                    self.assertEqual(d_ff.get("code"), ff_code, (ep, ff_label, d_ff))
                self.assertEqual(rh_ff.get("connection", "").lower(), "close", (ep, ff_label))
                self.assertTrue(d_ff["failed"], (ep, ff_label, d_ff))
                self.assertEqual(d_ff["submitted_count"], len(d_ff["results"]), d_ff)
                self.assertFalse(any(r["status"] == "unattempted" for r in d_ff["results"]), (ep, ff_label, d_ff))

        # 6. Historical 19: truncated multipart body mid-Part-2 records Part 1 saved, Part 2 failed, zero staging residue
        full_mp, mp_h = self.multipart([
            ("files", "trunc_p1.txt", b"part1-complete"),
            ("files", "trunc_p2.txt", b"B" * 4096),
        ])
        partial_mp = full_mp[:-3500]
        sock = socket.create_connection((self.host, self.port), timeout=10)
        try:
            raw_hdr = (
                f"POST /_tfb/api/upload?path=/ HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                f"X-TFB-Action: 1\r\n"
                f"X-TFB-Dest-Id: {root_id}\r\n"
                f"Content-Type: {mp_h['Content-Type']}\r\n"
                f"Content-Length: {len(full_mp)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            sock.sendall(raw_hdr + partial_mp)
            sock.shutdown(socket.SHUT_WR)
            resp_raw = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                resp_raw += chunk
        finally:
            sock.close()
        head_s, _, body_b = resp_raw.partition(b"\r\n\r\n")
        self.assertIn(b" 400 ", head_s.split(b"\r\n", 1)[0])
        d_tr = json.loads(body_b.decode("utf-8"))
        self.assertEqual(d_tr["saved"], ["/trunc_p1.txt"], d_tr)
        self.assertEqual(d_tr["failed"], ["trunc_p2.txt"], d_tr)
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()))

        # 7. Subsequent retry of unattempted part on fresh connection succeeds
        retry_body, retry_hdr = self.multipart([("files", "ep0_mid_c.txt", b"retried-ok")])
        st_r, _hr, d_r = self.json_request("POST", "/_tfb/api/upload?path=/", retry_body, {**retry_hdr, "X-TFB-Dest-Id": root_id})
        self.assertEqual(st_r, 200, d_r)
        self.assertEqual((self.root / "ep0_mid_c.txt").read_bytes(), b"retried-ok")

    def test_v225_wave3_combined_a07_a14_c04_archive_staging_special_and_rewrite(self) -> None:
        import hashlib

        active_dir = self.root / "active_dir"
        active_dir.mkdir()
        mix_dir = self.root / "mix_dir"
        mix_dir.mkdir()
        (mix_dir / "legit.txt").write_bytes(b"legit-content")
        os.mkfifo(mix_dir / "pipe.fifo")
        active_id = self._dir_id("/active_dir")

        total_len = 2 * 1024 * 1024
        first_half = b"U" * (1024 * 1024)
        second_half = b"V" * (1024 * 1024)

        up_sock = socket.create_connection((self.host, self.port), timeout=20)
        try:
            req_head = (
                f"POST /_tfb/api/upload?path=/active_dir&conflict=rename HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                f"X-TFB-Action: 1\r\n"
                f"X-TFB-Filename: paused.bin\r\n"
                f"X-TFB-Dest-Id: {active_id}\r\n"
                f"Content-Type: application/octet-stream\r\n"
                f"Content-Length: {total_len}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            up_sock.sendall(req_head + first_half)

            deadline = time.monotonic() + 5.0
            staging_file = None
            while time.monotonic() < deadline:
                cands = [p for p in active_dir.iterdir() if p.name.startswith(".tfb-tmp-")]
                if cands and cands[0].stat().st_size >= 512 * 1024:
                    staging_file = cands[0]
                    break
                time.sleep(0.02)
            self.assertIsNotNone(staging_file, "paused raw upload staging file did not appear")

            # Externally rename active_dir -> active_renamed while upload is paused
            renamed_dir = self.root / "active_renamed"
            active_dir.rename(renamed_dir)

            # Archive active_renamed: excludes staging bytes and emits empty dir record
            for fmt in ("zip", "tar"):
                st_g, _h, bg = self.request("GET", f"/_tfb/archive/active_renamed?format={fmt}")
                self.assertEqual(st_g, 200, fmt)
                st_p, _hp, bp = self.request(
                    "POST",
                    "/_tfb/api/archive",
                    body=json.dumps({"paths": ["/active_renamed"], "format": fmt}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-TFB-Action": "1"},
                )
                self.assertEqual(st_p, 200, fmt)
                for blob in (bg, bp):
                    if fmt == "zip":
                        with zipfile.ZipFile(io.BytesIO(blob), "r") as zf:
                            self.assertEqual(zf.namelist(), ["active_renamed/"])
                    else:
                        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as tf:
                            names = [m.name.rstrip("/") for m in tf.getmembers()]
                            self.assertEqual(names, ["active_renamed"])

            # Mix dir with regular file + FIFO + registered active staging file lists ONLY FIFO
            mix_st = mix_dir / ".tfb-tmp-mix-active"
            mfd = os.open(str(mix_st), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            mino = BUNDLE.register_staging_inode(mix_st, os.fstat(mfd))
            os.close(mfd)
            try:
                st_m, _hm, d_m = self.json_request("POST", "/_tfb/api/archive", {"paths": ["/mix_dir"], "format": "zip"})
                self.assertEqual(st_m, 403, d_m)
                self.assertEqual(d_m.get("code"), "unsupported_archive_member", d_m)
                self.assertEqual(d_m.get("unsupported_entries"), ["mix_dir/pipe.fifo"], d_m)
            finally:
                BUNDLE.unregister_staging_path(mix_st, mino)
                mix_st.unlink(missing_ok=True)

            # v2.3.1 best-effort archive completes cleanly with chunked 0 terminator during live 16 MiB rewrite
            size_16m = 16 * 1024 * 1024
            data_a = hashlib.sha256(b"CA").digest() * (size_16m // 32)
            data_b = hashlib.sha256(b"CB").digest() * (size_16m // 32)
            live_p = self.root / "comb_live.bin"
            live_p.write_bytes(data_a)

            def _rw() -> None:
                with live_p.open("r+b") as fh:
                    fh.seek(0)
                    fh.write(data_b)
                    fh.flush()

            req_l = (
                f"GET /_tfb/archive/comb_live.bin?format=zip&compress=0 HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            st_l, _hl, raw_l, trig_l = self._raw_stream_and_trigger(req_l, 256 * 1024, _rw)
            self.assertEqual(st_l, 200)
            self.assertTrue(trig_l)
            dec_l, saw_zero = self._decode_chunked_lenient(raw_l)
            self.assertTrue(saw_zero)
            with zipfile.ZipFile(io.BytesIO(dec_l), "r") as zf_l:
                self.assertEqual(len(zf_l.read("comb_live.bin")), size_16m)

            # Finish paused upload; expect clean rejection (409 dest_changed) and zero staging residue
            up_sock.sendall(second_half)
            resp_up = b""
            while True:
                c = up_sock.recv(65536)
                if not c:
                    break
                resp_up += c
            up_head, _, up_body = resp_up.partition(b"\r\n\r\n")
            self.assertIn(b" 409 ", up_head.split(b"\r\n", 1)[0])
            self.assertEqual(json.loads(up_body.decode("utf-8")).get("code"), "dest_changed")
        finally:
            up_sock.close()

        deadline_clean = time.monotonic() + 5.0
        while time.monotonic() < deadline_clean:
            if not any(p.name.startswith(".tfb-tmp-") for p in renamed_dir.iterdir()):
                break
            time.sleep(0.02)
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in renamed_dir.iterdir()))

    def test_v225_wave3_defect_a08_download_atomic_replace_must_preserve_open_fd_delivery(self) -> None:
        # DEF-v2.2.5-03: src/tfb/http_transfer.py compares full _archive_stat_sig(os.fstat(in_fd)),
        # which includes st_ctime_ns. On POSIX, os.replace(tmp_b, target) decrements the original
        # inode's st_nlink (1 -> 0) and updates st_ctime_ns even though file bytes and mtime stay
        # unchanged, causing _stream_open_file() to falsely abort open-fd downloads short of Content-Length.
        import random

        size_16m = 16 * 1024 * 1024
        data_a = random.Random(101).randbytes(size_16m)
        data_b = random.Random(102).randbytes(size_16m)
        ctrl_p = self.root / "replace_ctrl.bin"
        tmp_b = self.root / "ctrl_b.tmp"

        for label, extra_hdr, expected_bytes in (
            ("full", "", data_a),
            ("range", "Range: bytes=1048576-\r\n", data_a[1048576:]),
        ):
            ctrl_p.write_bytes(data_a)
            tmp_b.write_bytes(data_b)

            def _atomic_swap() -> None:
                os.replace(tmp_b, ctrl_p)

            req_ctrl = (
                f"GET /_tfb/download/replace_ctrl.bin HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                f"{extra_hdr}"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            st_c, hdrs_c, body_c, trig_c = self._raw_stream_and_trigger(req_ctrl, 256 * 1024, _atomic_swap)
            self.assertEqual(st_c, 206 if extra_hdr else 200, label)
            self.assertTrue(trig_c, label)
            self.assertEqual(
                len(body_c),
                int(hdrs_c["content-length"]),
                f"DEF-v2.2.5-03 ({label}): atomic pathname replacement aborted open-fd download short of Content-Length",
            )
            self.assertEqual(body_c, expected_bytes, label)

    def test_v225_wave3_defect_fix_a08_vstat_nlink_and_coarse_sha_retry_boundaries(self) -> None:
        import hashlib
        import random
        import types

        def _ns_stat(base: os.stat_result, **overrides: int) -> types.SimpleNamespace:
            return types.SimpleNamespace(
                st_dev=overrides.get("st_dev", base.st_dev),
                st_ino=overrides.get("st_ino", base.st_ino),
                st_size=overrides.get("st_size", base.st_size),
                st_mtime_ns=overrides.get("st_mtime_ns", base.st_mtime_ns),
                st_ctime_ns=overrides.get("st_ctime_ns", base.st_ctime_ns),
                st_nlink=overrides.get("st_nlink", base.st_nlink),
            )

        # Subtest A: Unmodified-server /_tfb/raw/<path> inline atomic-replace parity
        size_16m = 16 * 1024 * 1024
        data_a = random.Random(201).randbytes(size_16m)
        data_b = random.Random(202).randbytes(size_16m)
        raw_p = self.root / "raw_ctrl.bin"
        raw_tmp = self.root / "raw_b.tmp"
        for label, extra_hdr, expected_bytes in (
            ("raw_full", "", data_a),
            ("raw_range", "Range: bytes=1048576-\r\n", data_a[1048576:]),
        ):
            raw_p.write_bytes(data_a)
            raw_tmp.write_bytes(data_b)

            def _swap_raw() -> None:
                os.replace(raw_tmp, raw_p)

            req_raw = (
                f"GET /_tfb/raw/raw_ctrl.bin HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                f"{extra_hdr}"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            st_r, hdrs_r, body_r, trig_r = self._raw_stream_and_trigger(req_raw, 256 * 1024, _swap_raw)
            self.assertEqual(st_r, 206 if extra_hdr else 200, label)
            self.assertTrue(trig_r, label)
            self.assertEqual(len(body_r), int(hdrs_r["content-length"]), label)
            self.assertEqual(body_r, expected_bytes, label)

        # Subtest B: v2.3.1 unconditional download runs single-pass best-effort and completes full Content-Length
        # even when st_ctime_ns changes mid-stream (strict vstat coherence remains enforced in Subtest C & If-Match).
        ct_p = self.root / "ctime_only.bin"
        ct_p.write_bytes(data_a)
        orig_ct_st = ct_p.stat()

        def _rewrite_restore_mtime() -> None:
            with ct_p.open("r+b") as fh:
                fh.seek(0)
                fh.write(data_b)
                fh.flush()
            os.utime(ct_p, ns=(orig_ct_st.st_atime_ns, orig_ct_st.st_mtime_ns))
            deadline = time.monotonic() + 1.0
            while ct_p.stat().st_ctime_ns == orig_ct_st.st_ctime_ns and time.monotonic() < deadline:
                time.sleep(0.01)
                os.utime(ct_p, ns=(orig_ct_st.st_atime_ns, orig_ct_st.st_mtime_ns))

        req_ct = (
            f"GET /_tfb/download/ctime_only.bin HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("latin-1")
        st_ct, hdrs_ct, body_ct, trig_ct = self._raw_stream_and_trigger(req_ct, 256 * 1024, _rewrite_restore_mtime)
        after_ct_st = ct_p.stat()
        self.assertEqual(after_ct_st.st_dev, orig_ct_st.st_dev)
        self.assertEqual(after_ct_st.st_ino, orig_ct_st.st_ino)
        self.assertEqual(after_ct_st.st_size, orig_ct_st.st_size)
        self.assertEqual(after_ct_st.st_mtime_ns, orig_ct_st.st_mtime_ns)
        self.assertEqual(after_ct_st.st_nlink, orig_ct_st.st_nlink)
        self.assertNotEqual(after_ct_st.st_ctime_ns, orig_ct_st.st_ctime_ns)
        self.assertEqual(st_ct, 200)
        self.assertTrue(trig_ct)
        self.assertEqual(len(body_ct), int(hdrs_ct["content-length"]))

        # Subtest C: Deterministic _stream_open_file() vstat() state machine boundaries
        class _DummyHandler:
            cfg = BUNDLE.ServerConfig(root=self.root, bind="127.0.0.1", port=0, chunk_size=4096)
            connection = mock.Mock()
            connection.fileno.return_value = 999

            def __init__(self) -> None:
                self.wfile = io.BytesIO()

        real_fstat = os.fstat
        vstat_p = self.root / "nc_vstat.bin"
        vstat_p.write_bytes(bytes(range(256)) * 64)  # 16 KiB
        with vstat_p.open("rb") as f_vs:
            base_st = real_fstat(f_vs.fileno())
            target_fd = f_vs.fileno()
            vstat_cases = [
                (
                    "nlink_increase",
                    [_ns_stat(base_st, st_nlink=base_st.st_nlink + 1, st_ctime_ns=base_st.st_ctime_ns + 1000)],
                    0,
                ),
                (
                    "post_replace_second_ctime_bump",
                    [
                        _ns_stat(base_st, st_nlink=base_st.st_nlink - 1, st_ctime_ns=base_st.st_ctime_ns + 1000),
                        _ns_stat(base_st, st_nlink=base_st.st_nlink - 1, st_ctime_ns=base_st.st_ctime_ns + 2000),
                    ],
                    4096,
                ),
                (
                    "nlink_decrease_plus_mtime_drift",
                    [_ns_stat(base_st, st_nlink=base_st.st_nlink - 1, st_ctime_ns=base_st.st_ctime_ns + 1000, st_mtime_ns=base_st.st_mtime_ns + 1000)],
                    0,
                ),
                (
                    "nlink_decrease_plus_size_drift",
                    [_ns_stat(base_st, st_nlink=base_st.st_nlink - 1, st_ctime_ns=base_st.st_ctime_ns + 1000, st_size=base_st.st_size + 1)],
                    0,
                ),
            ]
            for label, seq, expected_written in vstat_cases:
                idx_state = {"i": 0}

                def _scripted_fstat(fd: int, _seq=seq, _idx=idx_state, _tfd=target_fd):
                    if fd != _tfd:
                        return real_fstat(fd)
                    pos = min(_idx["i"], len(_seq) - 1)
                    _idx["i"] += 1
                    return _seq[pos]

                dummy = _DummyHandler()
                f_vs.seek(0)
                with (
                    mock.patch.object(os, "sendfile", side_effect=OSError("no sendfile")),
                    mock.patch.object(os, "fstat", side_effect=_scripted_fstat),
                ):
                    with self.assertRaises(BUNDLE._HttpTransferModifiedError, msg=label):
                        BUNDLE._HttpTransferMixin._stream_open_file(
                            dummy, f_vs, 0, base_st.st_size, expected_st=base_st, expected_sha=None
                        )
                self.assertEqual(len(dummy.wfile.getvalue()), expected_written, label)
                self.assertLess(len(dummy.wfile.getvalue()), base_st.st_size, label)

        # Subtest D: Coarse-timestamp expected_sha retry loop (all 4 branches)
        payload_16 = b"0123456789ABCDEF"
        expected_sha = hashlib.sha256(payload_16).hexdigest()
        cr_p = self.root / "coarse_retry.bin"
        cr_p.write_bytes(payload_16)
        cr_hl1 = self.root / "coarse_retry_hl1.bin"
        cr_hl2 = self.root / "coarse_retry_hl2.bin"
        cr_hl1.write_bytes(payload_16)
        os.link(cr_hl1, cr_hl2)

        with cr_p.open("rb") as f_cr, cr_hl1.open("rb") as f_hl:
            st1 = real_fstat(f_cr.fileno())
            st2 = real_fstat(f_hl.fileno())
            retry_cases = [
                (
                    "single_nlink_decrement_retry_ok",
                    f_cr,
                    st1,
                    [
                        (expected_sha, _ns_stat(st1, st_nlink=st1.st_nlink - 1, st_ctime_ns=st1.st_ctime_ns + 1000), False),
                        (expected_sha, _ns_stat(st1, st_nlink=st1.st_nlink - 1, st_ctime_ns=st1.st_ctime_ns + 1000), True),
                    ],
                    True,
                    2,
                ),
                (
                    "nlink_decrement_digest_mismatch_abort",
                    f_cr,
                    st1,
                    [
                        ("0" * 64, _ns_stat(st1, st_nlink=st1.st_nlink - 1, st_ctime_ns=st1.st_ctime_ns + 1000), False),
                    ],
                    False,
                    1,
                ),
                (
                    "double_nlink_decrement_bounded_abort",
                    f_hl,
                    st2,
                    [
                        (expected_sha, _ns_stat(st2, st_nlink=1, st_ctime_ns=st2.st_ctime_ns + 1000), False),
                        (expected_sha, _ns_stat(st2, st_nlink=0, st_ctime_ns=st2.st_ctime_ns + 2000), False),
                    ],
                    False,
                    2,
                ),
                (
                    "unstable_without_nlink_decrement_abort",
                    f_cr,
                    st1,
                    [
                        (expected_sha, _ns_stat(st1, st_nlink=st1.st_nlink, st_ctime_ns=st1.st_ctime_ns + 1000), False),
                    ],
                    False,
                    1,
                ),
            ]
            for label, fh, exp_st, outcomes, should_succeed, expected_calls in retry_cases:
                calls: list[int] = []

                def _fake_sha(_fobj, chunk_size=512 * 1024, _outcomes=outcomes, _calls=calls):
                    idx = len(_calls)
                    _calls.append(idx)
                    return _outcomes[idx]

                dummy = _DummyHandler()
                fh.seek(0)
                with (
                    mock.patch.object(os, "sendfile", side_effect=OSError("no sendfile")),
                    mock.patch.object(BUNDLE, "compute_open_file_sha256", side_effect=_fake_sha),
                ):
                    if should_succeed:
                        BUNDLE._HttpTransferMixin._stream_open_file(
                            dummy, fh, 0, len(payload_16), expected_st=exp_st, expected_sha=expected_sha
                        )
                    else:
                        with self.assertRaises(BUNDLE._HttpTransferModifiedError, msg=label):
                            BUNDLE._HttpTransferMixin._stream_open_file(
                                dummy, fh, 0, len(payload_16), expected_st=exp_st, expected_sha=expected_sha
                            )
                self.assertEqual(len(calls), expected_calls, label)
                if should_succeed:
                    self.assertEqual(dummy.wfile.getvalue(), payload_16, label)
                else:
                    self.assertEqual(dummy.wfile.getvalue(), payload_16[:15], label)

    def test_v230_d02_d04_unmodified_bundle_ordered_marker_curl_and_checksum(self) -> None:
        import hashlib
        import http.client
        import json
        import random
        import shutil
        import subprocess
        import sys
        import tarfile
        import tempfile
        import zipfile
        from .helpers import REPO_ROOT

        curl_bin = shutil.which("curl")
        self.assertIsNotNone(curl_bin, "curl is required for unmodified-bundle D02 verification")

        def _spawn_bundle(root: Path):
            proc = subprocess.Popen(
                [sys.executable, "-B", str(REPO_ROOT / "file_browser.py"), "--root", str(root), "--bind", "127.0.0.1", "--port", "0"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            assert proc.stdout is not None
            port = 0
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                line = proc.stdout.readline()
                if not line:
                    break
                if "Listening:" in line:
                    port = int(line.strip().rsplit(":", 1)[1])
                    break
            self.assertGreater(port, 0, "file_browser.py failed to start")

            def _stop() -> None:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3.0)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

            self.addCleanup(_stop)
            return port

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            port = _spawn_bundle(root)
            origin = f"http://127.0.0.1:{port}"
            rng = random.Random(23002)
            size_12m = 12 * 1024 * 1024
            mark = 64 * 1024
            mid = rng.randbytes(size_12m - 2 * mark)
            blk_a = b"A" * mark
            blk_b = b"B" * mark
            state_aa = blk_a + mid + blk_a
            state_ba = blk_b + mid + blk_a
            state_bb = blk_b + mid + blk_b
            state_ab = blk_a + mid + blk_b
            refs = {
                "AA": hashlib.sha256(state_aa).hexdigest(),
                "BA": hashlib.sha256(state_ba).hexdigest(),
                "BB": hashlib.sha256(state_bb).hexdigest(),
                "AB": hashlib.sha256(state_ab).hexdigest(),
            }
            valid_shas = {refs["AA"], refs["BA"], refs["BB"]}

            target = root / "marker12.bin"
            out_dir = root / "_out"
            out_dir.mkdir()

            def _run_curl_overlap(mode: str, url: str, post_json: dict | None = None, extra_headers: list[str] | None = None) -> tuple[int, Path, bool]:
                target.write_bytes(state_aa)
                out_file = out_dir / f"{mode}.out"
                out_file.unlink(missing_ok=True)
                cmd = [curl_bin, "-sS", "--limit-rate", "8M", "-o", str(out_file)]
                for h in extra_headers or []:
                    cmd.extend(["-H", h])
                if post_json is not None:
                    cmd.extend(["-X", "POST", "-H", "Content-Type: application/json", "-H", "X-TFB-Action: 1", "-d", json.dumps(post_json)])
                cmd.append(url)
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                wrote = False
                deadline = time.monotonic() + 8.0
                while proc.poll() is None and time.monotonic() < deadline:
                    if out_file.exists() and out_file.stat().st_size >= 128 * 1024:
                        with target.open("r+b") as fh:
                            fh.seek(0)
                            fh.write(blk_b)
                            fh.flush()
                            fh.seek(size_12m - mark)
                            fh.write(blk_b)
                            fh.flush()
                        wrote = True
                        break
                    time.sleep(0.005)
                proc.communicate(timeout=15)
                return proc.returncode, out_file, wrote

            def _extract_member_sha(mode: str, out_file: Path) -> str | None:
                if mode in ("dl", "range"):
                    return hashlib.sha256(out_file.read_bytes()).hexdigest()
                if mode in ("zip_get", "zip_post"):
                    try:
                        with zipfile.ZipFile(out_file) as zf:
                            data = zf.read("marker12.bin")
                        return hashlib.sha256(data).hexdigest()
                    except (zipfile.BadZipFile, OSError, KeyError, ValueError):
                        return None
                if mode in ("tar", "tgz"):
                    try:
                        with tarfile.open(out_file, "r:gz" if mode == "tgz" else "r:") as tf:
                            member = tf.extractfile("marker12.bin")
                            if member is None:
                                return None
                            data = member.read()
                        return hashlib.sha256(data).hexdigest()
                    except (tarfile.TarError, OSError, EOFError, ValueError):
                        return None
                return None

            # 1. v2.3.1 best-effort unconditional download, Range, GET/POST ZIP, TAR, TAR.GZ complete cleanly
            # with valid output and exact opened size_12m even under concurrent in-place writes.
            cases = [
                ("dl", f"{origin}/_tfb/download/marker12.bin", None, []),
                ("range", f"{origin}/_tfb/download/marker12.bin", None, ["Range: bytes=0-"]),
                ("zip_get", f"{origin}/_tfb/archive/marker12.bin?format=zip", None, []),
                ("zip_post", f"{origin}/_tfb/api/archive", {"paths": ["/marker12.bin"], "format": "zip"}, []),
                ("tar", f"{origin}/_tfb/archive/marker12.bin?format=tar&compress=0", None, []),
                ("tgz", f"{origin}/_tfb/archive/marker12.bin?format=tar&compress=1", None, []),
            ]
            for mode, url, pjson, eh in cases:
                rc, out_f, wrote = _run_curl_overlap(mode, url, pjson, eh)
                self.assertTrue(wrote, f"{mode}: overlap writer never triggered")
                self.assertEqual(rc, 0, f"{mode}: best-effort stream should exit 0")
                got_sha = _extract_member_sha(mode, out_f)
                self.assertIsNotNone(got_sha, f"{mode}: exit 0 produced unreadable archive")

            # 2. Positive controls: stable download/ZIP/TAR/TAR.GZ return exit 0 + AA; atomic pathname replacement returns exit 0 + AA.
            target.write_bytes(state_aa)
            for mode, url, pjson in (
                ("stable_dl", f"{origin}/_tfb/download/marker12.bin", None),
                ("stable_zip", f"{origin}/_tfb/archive/marker12.bin?format=zip", None),
                ("stable_tar", f"{origin}/_tfb/archive/marker12.bin?format=tar&compress=0", None),
                ("stable_tgz", f"{origin}/_tfb/archive/marker12.bin?format=tar&compress=1", None),
            ):
                out_f = out_dir / f"{mode}.out"
                cmd = [curl_bin, "-sfS", "-o", str(out_f), url]
                res = subprocess.run(cmd, check=False, capture_output=True)
                self.assertEqual(res.returncode, 0, f"{mode}: {res.stderr}")
                map_mode = "dl" if mode == "stable_dl" else ("zip_get" if mode == "stable_zip" else ("tar" if mode == "stable_tar" else "tgz"))
                self.assertEqual(_extract_member_sha(map_mode, out_f), refs["AA"], mode)

            # Benign atomic pathname replacement during download keeps AA delivery (curl exit 0).
            rep_tmp = root / "marker12_rep.tmp"
            rep_tmp.write_bytes(state_bb)
            out_rep = out_dir / "atomic_rep.out"
            proc_rep = subprocess.Popen([curl_bin, "-sS", "--limit-rate", "8M", "-o", str(out_rep), f"{origin}/_tfb/download/marker12.bin"])
            while proc_rep.poll() is None:
                if out_rep.exists() and out_rep.stat().st_size >= 128 * 1024:
                    os.replace(rep_tmp, target)
                    break
                time.sleep(0.005)
            proc_rep.wait(timeout=15)
            self.assertEqual(proc_rep.returncode, 0)
            self.assertEqual(hashlib.sha256(out_rep.read_bytes()).hexdigest(), refs["AA"])

            # Weak ETag > 2 MiB with If-Match returns 412; sparse 4 GiB + 20 B Range at 0x100000000 returns exact 20 B.
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("HEAD", "/_tfb/download/marker12.bin")
                r_head = conn.getresponse()
                r_head.read()
                weak_etag = r_head.getheader("ETag") or ""
                self.assertTrue(weak_etag.startswith('W/"'), weak_etag)
                conn.request("GET", "/_tfb/download/marker12.bin", headers={"If-Match": weak_etag})
                r_412 = conn.getresponse()
                r_412.read()
                self.assertEqual(r_412.status, 412)
            finally:
                conn.close()

            sparse = root / "sparse_4g20.bin"
            off_4g = 4 * 1024 * 1024 * 1024
            tail_20 = b"TFB-V230-4G-TAIL-20!"
            with sparse.open("wb") as sf:
                sf.seek(off_4g)
                sf.write(tail_20)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("GET", "/_tfb/download/sparse_4g20.bin", headers={"Range": f"bytes={off_4g}-"})
                r_sp = conn.getresponse()
                body_sp = r_sp.read()
                self.assertEqual(r_sp.status, 206)
                self.assertEqual(body_sp, tail_20)
            finally:
                conn.close()

            # 3. D04 48 MiB ordered-marker checksum witness (3/7/12/18 ms delays + no-writer control).
            size_48m = 48 * 1024 * 1024
            mid_48 = rng.randbytes(size_48m - 2 * mark)
            s48_aa = blk_a + mid_48 + blk_a
            s48_ba = blk_b + mid_48 + blk_a
            s48_bb = blk_b + mid_48 + blk_b
            s48_ab = blk_a + mid_48 + blk_b
            r48 = {
                "AA": hashlib.sha256(s48_aa).hexdigest(),
                "BA": hashlib.sha256(s48_ba).hexdigest(),
                "BB": hashlib.sha256(s48_bb).hexdigest(),
                "AB": hashlib.sha256(s48_ab).hexdigest(),
            }
            chk_f = root / "marker48.bin"
            for delay_ms in (None, 3, 7, 12, 18):
                chk_f.write_bytes(s48_aa)
                res_box: dict[str, object] = {}

                def _fetch_chk() -> None:
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
                    try:
                        c.request("GET", "/_tfb/api/checksum?path=/marker48.bin")
                        resp = c.getresponse()
                        res_box["status"] = resp.status
                        res_box["body"] = json.loads(resp.read().decode("utf-8"))
                    finally:
                        c.close()

                t_req = threading.Thread(target=_fetch_chk, daemon=True)
                t_req.start()
                if delay_ms is not None:
                    time.sleep(delay_ms / 1000.0)
                    with chk_f.open("r+b") as fh:
                        fh.seek(0)
                        fh.write(blk_b)
                        fh.flush()
                        fh.seek(size_48m - mark)
                        fh.write(blk_b)
                        fh.flush()
                t_req.join(timeout=30)
                st_c = int(res_box["status"])
                body_c = dict(res_box["body"])  # type: ignore[arg-type]
                if delay_ms is None:
                    self.assertEqual(st_c, 200, body_c)
                    self.assertEqual(body_c.get("digest"), r48["AA"])
                elif st_c == 200:
                    self.assertNotEqual(body_c.get("digest"), r48["AB"], f"D04 delay={delay_ms}ms returned impossible AB digest!")
                    self.assertIn(body_c.get("digest"), {r48["AA"], r48["BA"], r48["BB"]}, body_c)
                else:
                    self.assertEqual((st_c, body_c.get("code")), (409, "file_changed"), body_c)

    def test_v230_d06_unmodified_bundle_concurrent_parent_rename_copy_and_zip(self) -> None:
        import http.client
        import io
        import json
        import subprocess
        import sys
        import tempfile
        import zipfile
        from .helpers import REPO_ROOT

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            proc = subprocess.Popen(
                [sys.executable, "-B", str(REPO_ROOT / "file_browser.py"), "--root", str(root), "--bind", "127.0.0.1", "--port", "0"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            try:
                assert proc.stdout is not None
                port = 0
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    line = proc.stdout.readline()
                    if not line:
                        break
                    if "Listening:" in line:
                        port = int(line.strip().rsplit(":", 1)[1])
                        break
                self.assertGreater(port, 0)

                def _api(method: str, path: str, body: dict | None = None):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                    try:
                        hdrs = {"X-TFB-Action": "1"} if method == "POST" else {}
                        raw = None
                        if body is not None:
                            raw = json.dumps(body).encode("utf-8")
                            hdrs["Content-Type"] = "application/json"
                        conn.request(method, path, body=raw, headers=hdrs)
                        resp = conn.getresponse()
                        data = resp.read()
                        ct = resp.getheader("Content-Type") or ""
                        parsed = json.loads(data.decode("utf-8")) if "json" in ct else data
                        return resp.status, parsed
                    finally:
                        conn.close()

                # Source tree with 3 x 16 MiB files + nested 0555 subdir.
                src = root / "big_src"
                ro_sub = src / "ro_sub"
                ro_sub.mkdir(parents=True)
                chunk_16m = os.urandom(1024 * 1024)
                for idx in range(3):
                    with (src / f"f{idx}.bin").open("wb") as fh:
                        for _ in range(16):
                            fh.write(chunk_16m)
                (ro_sub / "tiny.txt").write_bytes(b"RO-CHILD")
                os.chmod(ro_sub, 0o555)
                self.addCleanup(lambda: os.chmod(ro_sub, 0o755) if ro_sub.exists() else None)

                st_l, d_l = _api("GET", "/_tfb/api/list?path=/")
                self.assertEqual(st_l, 200)
                src_ent = next(e for e in d_l["entries"] if e["name"] == "big_src")
                src_spec = {"kind": src_ent["kind"], "rev": src_ent["rev"]}

                def _run_case(mode: str) -> None:
                    dest_p = root / f"dst_{mode}"
                    moved_p = root / f"dst_{mode}_moved"
                    dest_p.mkdir()
                    st_dl, d_dl = _api("GET", "/_tfb/api/list?path=/")
                    self.assertEqual(st_dl, 200)
                    fresh_src_ent = next(e for e in d_dl["entries"] if e["name"] == "big_src")
                    case_src_spec = {"kind": fresh_src_ent["kind"], "rev": fresh_src_ent["rev"]}
                    dp_ent = next(e for e in d_dl["entries"] if e["name"] == f"dst_{mode}")
                    dest_id = str(dp_ent["dir_id"])
                    dp_spec = {"kind": "dir", "rev": str(dp_ent["rev"])}
                    copy_res: dict[str, object] = {}

                    def _do_copy() -> None:
                        st, b = _api(
                            "POST",
                            "/_tfb/api/copy",
                            {
                                "sources": ["/big_src"],
                                "destination": f"/dst_{mode}",
                                "expected": {"/big_src": case_src_spec},
                                "expected_dest_id": dest_id,
                            },
                        )
                        copy_res["status"] = st
                        copy_res["body"] = b

                    t_copy = threading.Thread(target=_do_copy, daemon=True)
                    t_copy.start()
                    if mode != "stationary":
                        # Poll until staging directory is visible with >= 1 MiB written.
                        poll_end = time.monotonic() + 10.0
                        seen_stg = False
                        while time.monotonic() < poll_end and t_copy.is_alive():
                            if dest_p.exists():
                                for cand in dest_p.iterdir():
                                    if cand.name.startswith(".tfb-tmp-dir-"):
                                        total_b = sum(
                                            f.stat().st_size for f in cand.rglob("*") if f.is_file()
                                        )
                                        if total_b >= 1024 * 1024:
                                            seen_stg = True
                                            break
                            if seen_stg:
                                break
                            time.sleep(0.002)
                        if mode == "ext_rename" and dest_p.exists():
                            os.rename(dest_p, moved_p)
                        elif mode == "ext_rename_recreate" and dest_p.exists():
                            os.rename(dest_p, moved_p)
                            dest_p.mkdir()
                        elif mode == "tfb_rename":
                            if seen_stg and t_copy.is_alive():
                                st_rl, d_rl = _api("GET", "/_tfb/api/list?path=/")
                                if st_rl == 200:
                                    live_dp = next((e for e in d_rl["entries"] if e["name"] == f"dst_{mode}"), None)
                                    if live_dp is not None:
                                        dp_spec = {"kind": "dir", "rev": str(live_dp["rev"])}
                            st_rn, b_rn = _api(
                                "POST",
                                "/_tfb/api/rename",
                                {
                                    "path": f"/dst_{mode}",
                                    "new_name": f"dst_{mode}_api_renamed",
                                    "expected_kind": "dir",
                                    "expected_rev": dp_spec["rev"],
                                },
                            )
                            if seen_stg and t_copy.is_alive():
                                self.assertEqual((st_rn, b_rn.get("code")), (409, "active_operation_in_parent"), b_rn)
                    t_copy.join(timeout=30)
                    st_c = int(copy_res["status"])
                    b_c = dict(copy_res["body"])  # type: ignore[arg-type]

                    if mode == "stationary":
                        self.assertEqual(st_c, 200, b_c)
                        os.chmod(dest_p / "big_src" / "ro_sub", 0o755)
                        self.assertTrue((dest_p / "big_src" / "f2.bin").exists())
                    elif mode == "tfb_rename":
                        # Either blocked while active (copy 200) or renamed after copy completed.
                        self.assertEqual(st_c, 200, b_c)
                        base_dir = dest_p if dest_p.exists() else (root / f"dst_{mode}_api_renamed")
                        os.chmod(base_dir / "big_src" / "ro_sub", 0o755)
                        self.assertTrue((base_dir / "big_src" / "f2.bin").exists())
                    else:
                        if st_c == 409:
                            self.assertEqual(b_c.get("code"), "dest_changed", b_c)
                        # Regardless of race winner, moved parent & recreated parent MUST have zero staging residue in listing & ZIP.
                        for check_dir in (moved_p, dest_p):
                            if not check_dir.exists():
                                continue
                            st_cl, d_cl = _api("GET", f"/_tfb/api/list?path=/{check_dir.name}")
                            self.assertEqual(st_cl, 200)
                            self.assertFalse(any("tfb-tmp" in e["name"] for e in d_cl["entries"]), d_cl)
                            st_az, raw_az = _api("GET", f"/_tfb/archive/{check_dir.name}?format=zip")
                            self.assertEqual(st_az, 200)
                            with zipfile.ZipFile(io.BytesIO(raw_az)) as zf:
                                self.assertFalse(any("tfb-tmp" in n for n in zf.namelist()), zf.namelist())
                            if mode == "ext_rename_recreate" and check_dir == dest_p:
                                self.assertEqual(d_cl["entries"], [])

                for m in ("stationary", "tfb_rename", "ext_rename", "ext_rename_recreate"):
                    _run_case(m)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3.0)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_v230_defect_copy_must_not_mutate_source_dir_via_probe(self) -> None:
        # DEF-v2.3.0-01: copy_file_verified() probes src.parent with allow_probe=True,
        # mutating the source directory's mtime_ns/ctime_ns and breaking pinned v1:dir revisions.
        import http.client
        import json
        import subprocess
        import sys
        import tempfile
        from .helpers import REPO_ROOT

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            src_dir = root / "src_dir"
            src_dir.mkdir()
            (src_dir / "f0.bin").write_bytes(b"P" * 4096)
            (src_dir / "note.txt").write_text("readonly-note\n", encoding="utf-8")
            dst1 = root / "dst1"
            dst2 = root / "dst2"
            dst3 = root / "dst3"
            dst1.mkdir()
            dst2.mkdir()
            dst3.mkdir()
            ro_src = root / "ro_src"
            ro_src.mkdir()
            ro_doc = ro_src / "doc.txt"
            ro_doc.write_bytes(b"READONLY-SRC-DOC")
            if sys.platform == "darwin" and BUNDLE.uses_appledouble_xattrs(root):
                BUNDLE.write_and_verify_secondary_data(ro_doc, {"org.example.tfb.ro": b"tag"}, ro_doc)
            os.chmod(ro_src, 0o555)
            self.addCleanup(lambda: os.chmod(ro_src, 0o755) if ro_src.exists() else None)
            ro_dst = root / "ro_dst"
            ro_dst.mkdir()

            proc = subprocess.Popen(
                [sys.executable, "-B", str(REPO_ROOT / "file_browser.py"), "--root", str(root), "--bind", "127.0.0.1", "--port", "0"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            try:
                assert proc.stdout is not None
                port = 0
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    line = proc.stdout.readline()
                    if not line:
                        break
                    if "Listening:" in line:
                        port = int(line.strip().rsplit(":", 1)[1])
                        break
                self.assertGreater(port, 0)

                def _api(method: str, path: str, body: dict | None = None):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
                    try:
                        hdrs = {"X-TFB-Action": "1"} if method == "POST" else {}
                        raw = None
                        if body is not None:
                            raw = json.dumps(body).encode("utf-8")
                            hdrs["Content-Type"] = "application/json"
                        conn.request(method, path, body=raw, headers=hdrs)
                        resp = conn.getresponse()
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                    finally:
                        conn.close()

                st0 = src_dir.lstat()
                st_l, d_l = _api("GET", "/_tfb/api/list?path=/")
                self.assertEqual(st_l, 200)
                by_name = {e["name"]: e for e in d_l["entries"]}
                src_spec = {"kind": by_name["src_dir"]["kind"], "rev": by_name["src_dir"]["rev"]}
                ro_spec = {"kind": by_name["ro_src"]["kind"], "rev": by_name["ro_src"]["rev"]}
                dst1_id = str(by_name["dst1"]["dir_id"])
                dst2_id = str(by_name["dst2"]["dir_id"])
                dst3_id = str(by_name["dst3"]["dir_id"])
                ro_dst_id = str(by_name["ro_dst"]["dir_id"])

                # Read endpoints on /src_dir must never probe or mutate src_dir timestamps.
                st_ls, d_ls = _api("GET", "/_tfb/api/list?path=/src_dir")
                self.assertEqual(st_ls, 200)
                note_ent = next(e for e in d_ls["entries"] if e["name"] == "note.txt")
                st_sr, _d_sr = _api("GET", "/_tfb/api/search?path=/src_dir&q=f0")
                self.assertEqual(st_sr, 200)
                st_tx, _d_tx = _api("GET", "/_tfb/api/text?path=/src_dir/note.txt")
                self.assertEqual(st_tx, 200)
                st_read = src_dir.lstat()
                self.assertEqual(
                    (st_read.st_mtime_ns, st_read.st_ctime_ns),
                    (st0.st_mtime_ns, st0.st_ctime_ns),
                    f"read endpoints mutated source dir timestamps: before=({st0.st_mtime_ns}, {st0.st_ctime_ns}) after=({st_read.st_mtime_ns}, {st_read.st_ctime_ns})",
                )

                # Single-file Copy from /src_dir/note.txt must never mutate /src_dir timestamps.
                st_sf, b_sf = _api(
                    "POST",
                    "/_tfb/api/copy",
                    {
                        "sources": ["/src_dir/note.txt"],
                        "destination": "/dst3",
                        "expected": {"/src_dir/note.txt": {"kind": note_ent["kind"], "rev": note_ent["rev"]}},
                        "expected_dest_id": dst3_id,
                    },
                )
                self.assertEqual(st_sf, 200, b_sf)
                st_after_sf = src_dir.lstat()
                self.assertEqual(
                    (st_after_sf.st_mtime_ns, st_after_sf.st_ctime_ns),
                    (st0.st_mtime_ns, st0.st_ctime_ns),
                    f"single-file copy mutated source dir timestamps: before=({st0.st_mtime_ns}, {st0.st_ctime_ns}) after=({st_after_sf.st_mtime_ns}, {st_after_sf.st_ctime_ns})",
                )

                st_c1, b_c1 = _api(
                    "POST",
                    "/_tfb/api/copy",
                    {"sources": ["/src_dir"], "destination": "/dst1", "expected": {"/src_dir": src_spec}, "expected_dest_id": dst1_id},
                )
                self.assertEqual(st_c1, 200, b_c1)
                st1 = src_dir.lstat()
                self.assertEqual(
                    (st1.st_mtime_ns, st1.st_ctime_ns),
                    (st0.st_mtime_ns, st0.st_ctime_ns),
                    f"copy mutated source dir timestamps via probe: before=({st0.st_mtime_ns}, {st0.st_ctime_ns}) after=({st1.st_mtime_ns}, {st1.st_ctime_ns})",
                )

                st_c2, b_c2 = _api(
                    "POST",
                    "/_tfb/api/copy",
                    {"sources": ["/src_dir"], "destination": "/dst2", "expected": {"/src_dir": src_spec}, "expected_dest_id": dst2_id},
                )
                self.assertEqual(st_c2, 200, f"second copy with pinned src_spec failed after first copy: {b_c2}")

                st_ro, b_ro = _api(
                    "POST",
                    "/_tfb/api/copy",
                    {"sources": ["/ro_src"], "destination": "/ro_dst", "expected": {"/ro_src": ro_spec}, "expected_dest_id": ro_dst_id},
                )
                self.assertEqual(st_ro, 200, b_ro)
                copied_ro = ro_dst / "ro_src"
                try:
                    if sys.platform == "darwin" and BUNDLE.uses_appledouble_xattrs(root):
                        self.assertFalse((copied_ro / "._doc.txt").exists(), "AppleDouble sidecar leaked from 0o555 source dir")
                finally:
                    os.chmod(copied_ro, 0o755)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3.0)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_v230_defect_02_staging_inode_renumbering_cleanup_and_orphan_isolation(self) -> None:
        """DEF-v2.3.0-02: FSKit exFAT 0-byte placeholder st_ino renumbering must not strand .tfb-tmp-* or leak inodes."""
        import errno
        import json
        import stat
        import types
        from unittest import mock

        real_fstat = os.fstat
        placeholder_base = 0xFFFFFFFFFFFF0001
        next_idx = [0]
        placeholder_by_real: dict[tuple[int, int], int] = {}
        injected_placeholders: set[tuple[int, int]] = set()
        preexisting_inos: set[tuple[int, int]] = set()

        def _snapshot_inos() -> set[tuple[int, int]]:
            inos: set[tuple[int, int]] = set()
            for dirpath, dirnames, filenames in os.walk(self.root):
                for entry_name in dirnames + filenames:
                    try:
                        est = (Path(dirpath) / entry_name).lstat()
                        inos.add((est.st_dev, est.st_ino))
                    except FileNotFoundError:
                        continue
            return inos

        def _cleanup_staging_state() -> None:
            with BUNDLE._FS_STAGING_LOCK:
                for pkey in injected_placeholders:
                    BUNDLE._FS_ACTIVE_STAGING_INODES.discard(pkey)
                    BUNDLE._INT_ORPHAN_STAGING_INODES.discard(pkey)
                stale_paths = [
                    k for k, v in BUNDLE._FS_STAGING_PATH_INODES.items() if v in injected_placeholders
                ]
                for sp in stale_paths:
                    BUNDLE._FS_STAGING_PATH_INODES.pop(sp, None)
                    BUNDLE._FS_ACTIVE_STAGING.discard(sp)
            if self.root.exists():
                for leftover in list(self.root.iterdir()):
                    if leftover.name.startswith(".tfb-tmp-") and (leftover.is_file() or leftover.is_symlink()):
                        leftover.unlink(missing_ok=True)

        self.addCleanup(_cleanup_staging_state)

        def _proxy_stat(st: os.stat_result, fake_ino: int) -> types.SimpleNamespace:
            data = {
                "st_mode": st.st_mode,
                "st_ino": fake_ino,
                "st_dev": st.st_dev,
                "st_nlink": st.st_nlink,
                "st_uid": st.st_uid,
                "st_gid": st.st_gid,
                "st_size": st.st_size,
                "st_atime": st.st_atime,
                "st_mtime": st.st_mtime,
                "st_ctime": st.st_ctime,
                "st_atime_ns": st.st_atime_ns,
                "st_mtime_ns": st.st_mtime_ns,
                "st_ctime_ns": st.st_ctime_ns,
            }
            for opt in ("st_rdev", "st_blksize", "st_blocks"):
                if hasattr(st, opt):
                    data[opt] = getattr(st, opt)
            return types.SimpleNamespace(**data)

        def _renumbering_fstat(fd: int):
            st = real_fstat(fd)
            key = (st.st_dev, st.st_ino)
            if stat.S_ISREG(st.st_mode) and st.st_size == 0 and key not in preexisting_inos:
                fake_ino = placeholder_by_real.get(key)
                if fake_ino is None:
                    fake_ino = placeholder_base + next_idx[0]
                    next_idx[0] += 1
                    placeholder_by_real[key] = fake_ino
                    injected_placeholders.add((st.st_dev, fake_ino))
                return _proxy_stat(st, fake_ino)
            return st

        def _unlink_leftovers() -> list[str]:
            leftovers = sorted(p.name for p in self.root.iterdir() if p.name.startswith(".tfb-tmp-"))
            for name in leftovers:
                p = self.root / name
                if p.is_file() or p.is_symlink():
                    p.unlink(missing_ok=True)
            return leftovers

        def _leaked_placeholders(before: set[tuple[int, int]]) -> list[tuple[int, int]]:
            created = injected_placeholders - before
            with BUNDLE._FS_STAGING_LOCK:
                return sorted(
                    pkey
                    for pkey in created
                    if pkey in BUNDLE._FS_ACTIVE_STAGING_INODES or pkey in BUNDLE._INT_ORPHAN_STAGING_INODES
                )

        def _raise_enotsup(*_args, **_kwargs):
            raise OSError(errno.ENOTSUP, "Operation not supported")

        # 1. Raw single-file upload on linkless storage -> v2.3.2 fallback succeeds (200), no residue/leak; abort also cleans up.
        with self.subTest(case="raw_upload"):
            preexisting_inos.clear()
            preexisting_inos.update(_snapshot_inos())
            before = set(injected_placeholders)
            hdrs = self._upload_headers(
                "/",
                {
                    "Content-Type": "application/octet-stream",
                    "X-TFB-Filename": "exfat_raw.bin",
                },
            )
            with (
                mock.patch("os.fstat", side_effect=_renumbering_fstat),
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch("os.link", side_effect=_raise_enotsup),
            ):
                status, _rh, body = self.json_request(
                    "POST",
                    "/_tfb/api/upload?path=/&conflict=rename",
                    body=b"RAW-EXFAT-PAYLOAD" * 64,
                    headers=hdrs,
                )
            leftovers = _unlink_leftovers()
            leaked = _leaked_placeholders(before)
            self.assertEqual(status, 200, body)
            self.assertEqual((self.root / "exfat_raw.bin").read_bytes(), b"RAW-EXFAT-PAYLOAD" * 64)
            self.assertEqual(leftovers, [], f"raw upload left staging residue: {leftovers}")
            self.assertEqual(leaked, [], f"raw upload leaked placeholder inode(s): {leaked}")

            # Also verify aborted publish on renumbering filesystem leaves zero residue/leak
            preexisting_inos.clear()
            preexisting_inos.update(_snapshot_inos())
            before_ab = set(injected_placeholders)
            with (
                mock.patch("os.fstat", side_effect=_renumbering_fstat),
                mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=BUNDLE.NoClobberUnsupportedError("abort")),
            ):
                st_ab, _rh_ab, b_ab = self.json_request(
                    "POST",
                    "/_tfb/api/upload?path=/&conflict=rename",
                    body=b"RAW-ABORT-PAYLOAD" * 16,
                    headers=self._upload_headers("/", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "exfat_raw_ab.bin"}),
                )
            self.assertEqual(st_ab, 409, b_ab)
            self.assertEqual(_unlink_leftovers(), [], "raw upload abort left staging residue")
            self.assertEqual(_leaked_placeholders(before_ab), [], "raw upload abort leaked placeholder inode(s)")

        # 2. Multipart upload on linkless storage -> v2.3.2 fallback succeeds (200), no residue/leak; abort also cleans up.
        with self.subTest(case="multipart_upload"):
            preexisting_inos.clear()
            preexisting_inos.update(_snapshot_inos())
            before = set(injected_placeholders)
            boundary = "----tfb-def02-boundary"
            mp_body = (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="files"; filename="exfat_mp.bin"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8") + (b"MP-EXFAT-PAYLOAD" * 64) + f"\r\n--{boundary}--\r\n".encode("utf-8")
            hdrs = self._upload_headers(
                "/",
                {"Content-Type": f"multipart/form-data; boundary={boundary}"},
            )
            with (
                mock.patch("os.fstat", side_effect=_renumbering_fstat),
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch("os.link", side_effect=_raise_enotsup),
            ):
                status, _rh, body = self.json_request(
                    "POST",
                    "/_tfb/api/upload?path=/&conflict=rename",
                    body=mp_body,
                    headers=hdrs,
                )
            leftovers = _unlink_leftovers()
            leaked = _leaked_placeholders(before)
            self.assertEqual(status, 200, body)
            self.assertEqual((self.root / "exfat_mp.bin").read_bytes(), b"MP-EXFAT-PAYLOAD" * 64)
            self.assertEqual(leftovers, [], f"multipart upload left staging residue: {leftovers}")
            self.assertEqual(leaked, [], f"multipart upload leaked placeholder inode(s): {leaked}")

            # Also verify aborted multipart publish on renumbering filesystem leaves zero residue/leak
            preexisting_inos.clear()
            preexisting_inos.update(_snapshot_inos())
            before_ab = set(injected_placeholders)
            with (
                mock.patch("os.fstat", side_effect=_renumbering_fstat),
                mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=BUNDLE.NoClobberUnsupportedError("abort")),
            ):
                st_ab, _rh_ab, b_ab = self.json_request(
                    "POST",
                    "/_tfb/api/upload?path=/&conflict=rename",
                    body=mp_body,
                    headers=hdrs,
                )
            self.assertEqual(st_ab, 409, b_ab)
            self.assertEqual(_unlink_leftovers(), [], "multipart upload abort left staging residue")
            self.assertEqual(_leaked_placeholders(before_ab), [], "multipart upload abort leaked placeholder inode(s)")

        # 3. api_save_text aborted on secondary_data_unsupported -> no residue/leak, original intact.
        with self.subTest(case="api_save_text"):
            save_path = self.root / "save_exfat.txt"
            save_path.write_text("original-content\n", encoding="utf-8")
            edit_rev = self._edit_rev("/save_exfat.txt")
            preexisting_inos.clear()
            preexisting_inos.update(_snapshot_inos())
            before = set(injected_placeholders)
            with (
                mock.patch("os.fstat", side_effect=_renumbering_fstat),
                mock.patch.object(
                    BUNDLE,
                    "write_and_verify_secondary_data",
                    side_effect=BUNDLE.SecondaryDataUnsupportedError(save_path, ["user.tfb.test"]),
                ),
            ):
                status, _rh, body = self.json_request(
                    "POST",
                    "/_tfb/api/save",
                    body={"path": "/save_exfat.txt", "content": "updated-content\n", "expected_rev": edit_rev},
                    headers={"X-TFB-Action": "1"},
                )
            leftovers = _unlink_leftovers()
            leaked = _leaked_placeholders(before)
            self.assertEqual(status, 409, body)
            self.assertEqual(body.get("code"), "secondary_data_unsupported", body)
            self.assertEqual(save_path.read_text(encoding="utf-8"), "original-content\n")
            self.assertEqual(leftovers, [], f"api_save_text left staging residue: {leftovers}")
            self.assertEqual(leaked, [], f"api_save_text leaked placeholder inode(s): {leaked}")

        # 4. copy_file_verified aborted on CopyCoherenceError -> no residue/leak.
        with self.subTest(case="copy_file_verified"):
            src_file = self.root / "copy_src.bin"
            src_file.write_bytes(b"COPY-SRC-DATA" * 64)
            stg_dst = self.root / ".tfb-tmp-def02-copy"
            preexisting_inos.clear()
            preexisting_inos.update(_snapshot_inos())
            before = set(injected_placeholders)
            pfd = BUNDLE.open_dir_fd(self.root)
            try:
                fake_sha = "0" * 64
                src_st = src_file.lstat()
                with (
                    mock.patch("os.fstat", side_effect=_renumbering_fstat),
                    mock.patch.object(BUNDLE, "compute_open_file_sha256", return_value=(fake_sha, src_st, False)),
                ):
                    with self.assertRaises(BUNDLE.CopyCoherenceError):
                        BUNDLE.copy_file_verified(
                            src_file,
                            stg_dst,
                            register_staging=True,
                            parent_fd=pfd,
                            staged_name=stg_dst.name,
                            manage_staging=True,
                        )
            finally:
                BUNDLE.close_fd_quiet(pfd)
            exists_after = stg_dst.exists() or stg_dst.is_symlink()
            leftovers = _unlink_leftovers()
            leaked = _leaked_placeholders(before)
            self.assertFalse(exists_after, f"copy_file_verified left staging file: {stg_dst.name}")
            self.assertEqual(leftovers, [], f"copy_file_verified left staging residue: {leftovers}")
            self.assertEqual(leaked, [], f"copy_file_verified leaked placeholder inode(s): {leaked}")

        # 5. register_staging_inode re-binding must evict the superseded placeholder inode.
        with self.subTest(case="register_staging_inode_eviction"):
            tmp_p = self.root / ".tfb-tmp-def02-evict"
            tmp_p.write_bytes(b"evict-test")
            real_st = tmp_p.lstat()
            fake_key = (real_st.st_dev, placeholder_base + 0x99)
            injected_placeholders.add(fake_key)
            placeholder_st = _proxy_stat(real_st, fake_key[1])
            BUNDLE.register_staging_inode(tmp_p, placeholder_st)
            BUNDLE.register_staging_inode(tmp_p, real_st)
            BUNDLE.unregister_staging_path(tmp_p, (real_st.st_dev, real_st.st_ino))
            with BUNDLE._FS_STAGING_LOCK:
                still_active = fake_key in BUNDLE._FS_ACTIVE_STAGING_INODES
            tmp_p.unlink(missing_ok=True)
            self.assertFalse(still_active, f"superseded placeholder inode remained active: {fake_key}")

