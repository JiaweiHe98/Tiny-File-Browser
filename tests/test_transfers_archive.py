"""Tests for HTTP/1.1 Range/HEAD/ETag downloads, CSP inline preview, atomic uploads, and streaming ZIP/TAR."""

from __future__ import annotations

import io
import json
import os
import socket
import tarfile
import threading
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
                    {"Content-Type": "application/octet-stream", "X-TFB-Filename": target_name},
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
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": "skip_race.bin"},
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
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "script.sh"},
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
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "sticky.txt"},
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
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "hl_a.txt"},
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
        st_mp, _h, d_mp = self.json_request("POST", "/_tfb/api/upload?path=/&conflict=overwrite", mp_body, mp_hdrs)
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
                {"Content-Type": "application/octet-stream", "X-TFB-Filename": raw_hdr},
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
            {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a%255Cb.txt"},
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
        rfc_hdrs = {"Content-Type": f"multipart/form-data; boundary={boundary}"}

        mp_file_body, mp_file_hdrs = self.multipart([("files", "a\\b.txt", b"bad")])
        mp_dir_body, mp_dir_hdrs = self.multipart([("empty_dirs", None, json.dumps(["bad\\dir"]).encode("utf-8"))])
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
        st_bad_json, _hb, d_bad_json = self.json_request("POST", "/_tfb/api/upload?path=/", bad_json_body, bad_json_hdrs)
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
                        {"Content-Type": "application/octet-stream", "X-TFB-Filename": bad_name},
                    )
                    self.assertEqual(st_inv, 400, f"expected 400 for {bad_name!r}: {d_inv}")
                    self.assertEqual(d_inv.get("error"), "invalid upload filename")
                    self.assertEqual(h_inv.get("connection", "").lower(), "close")
            finally:
                esc.unlink()

    def test_v224_defect_upload_empty_dirs_backslash_must_not_mutate_disk(self) -> None:
        # DEF-v2.2.4-06: empty_dirs must validate every entry for backslashes before mkdir().
        for endpoint, good_name in (
            ("/_tfb/api/upload?path=/", "created_before_bad"),
            ("/?action=upload", "legacy_before_bad"),
            ("/_tfb/api/upload?path=/", "nested/good_dir"),
        ):
            body, hdrs = self.multipart([
                ("empty_dirs", None, json.dumps([good_name, "bad\\dir"]).encode("utf-8")),
            ])
            st, rh, data = self.json_request("POST", endpoint, body, hdrs)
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


