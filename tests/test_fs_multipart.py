"""Unit tests for filesystem confinement, symlinks, Range parsing, and multipart parsing."""

from __future__ import annotations

import errno
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from .helpers import BUNDLE, REPO_ROOT


class FilesystemAndMultipartTests(unittest.TestCase):
    def test_version_matches_version_file(self) -> None:
        from tfb import config as tfb_config

        version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version, r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
        self.assertEqual(tfb_config.__version__, version)
        self.assertEqual(BUNDLE.__version__, version)

    def test_human_size_formats_common_units(self) -> None:
        self.assertEqual(BUNDLE.human_size(0), "0 B")
        self.assertEqual(BUNDLE.human_size(1023), "1023 B")
        self.assertEqual(BUNDLE.human_size(1024), "1.0 KB")
        self.assertEqual(BUNDLE.human_size(5 * 1024 * 1024), "5.0 MB")

    def test_safe_join_and_resolve_entry_path_symlink_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
            root = Path(tmp).resolve()
            real_dir = root / "real_dir"
            real_dir.mkdir()
            (real_dir / "keep.txt").write_text("precious", encoding="utf-8")
            inside_link = root / "link_to_real"
            inside_link.symlink_to(real_dir)

            outside_file = Path(outside_tmp).resolve() / "secret.txt"
            outside_file.write_text("secret", encoding="utf-8")
            outside_link = root / "escape_link"
            outside_link.symlink_to(outside_file)

            # Browse path follows inside symlinks and blocks outside symlinks.
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/link_to_real"), real_dir)
            self.assertIsNone(BUNDLE.resolve_browse_path(root, "/escape_link"))
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/escape_link", follow_symlinks=True), outside_file)

            # Entry path preserves final symlink WITHOUT dereferencing!
            self.assertEqual(BUNDLE.resolve_entry_path(root, "/link_to_real"), inside_link)
            self.assertTrue(BUNDLE.resolve_entry_path(root, "/link_to_real").is_symlink())
            self.assertEqual(BUNDLE.resolve_entry_path(root, "/escape_link"), outside_link)
            # Null byte injection rejected
            self.assertIsNone(BUNDLE.resolve_entry_path(root, "/bad\x00name"))

    def test_safe_child_and_safe_upload_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            uploads = root / "uploads"
            uploads.mkdir()

            self.assertEqual(BUNDLE.safe_child(root, "ok.txt"), root / "ok.txt")
            self.assertIsNone(BUNDLE.safe_child(root, ""))
            self.assertIsNone(BUNDLE.safe_child(root, "../bad.txt"))
            self.assertIsNone(BUNDLE.safe_child(root, "nested/bad.txt"))

            self.assertEqual(
                BUNDLE.safe_upload_target(root, uploads, "folder/sub file.txt"),
                uploads / "folder" / "sub file.txt",
            )
            self.assertIsNone(
                BUNDLE.safe_upload_target(root, uploads, "folder\\sub file.txt", reject_backslash=True)
            )
            self.assertIsNone(BUNDLE.safe_upload_target(root, uploads, ""))

    def test_unique_path_deduplicates_files_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "same.txt").write_text("one", encoding="utf-8")
            (root / "same (1).txt").symlink_to(root / "nonexistent")
            self.assertEqual(BUNDLE.unique_path(root / "same.txt"), root / "same (2).txt")

    def test_parse_range_header(self) -> None:
        self.assertEqual(BUNDLE.parse_range_header("bytes=0-9", 100), (0, 9))
        self.assertEqual(BUNDLE.parse_range_header("bytes=50-", 100), (50, 99))
        self.assertEqual(BUNDLE.parse_range_header("bytes=-10", 100), (90, 99))
        self.assertEqual(BUNDLE.parse_range_header("bytes=-500", 100), (0, 99))
        self.assertEqual(BUNDLE.parse_range_header("bytes=0-999", 100), (0, 99))
        self.assertEqual(BUNDLE.parse_range_header("bytes=100-120", 100), "unsatisfiable")
        self.assertEqual(BUNDLE.parse_range_header("bytes=50-10", 100), "unsatisfiable")
        self.assertEqual(BUNDLE.parse_range_header("bytes=0-0", 0), "unsatisfiable")
        self.assertIsNone(BUNDLE.parse_range_header("items=0-5", 100))
        self.assertIsNone(BUNDLE.parse_range_header("bytes=0-1, 2-3", 100))

    def test_multipart_boundary_and_rfc5987_disposition_parsing(self) -> None:
        self.assertEqual(
            BUNDLE.parse_content_type_boundary('multipart/form-data; boundary="----ABC123"; charset=utf-8'),
            "----ABC123",
        )
        self.assertEqual(
            BUNDLE.parse_content_type_boundary("multipart/form-data; boundary=XYZ; foo=bar"),
            "XYZ",
        )
        self.assertIsNone(BUNDLE.parse_content_type_boundary("text/plain; boundary=XYZ"))

        # Quoted filename with semicolon must not be truncated
        parsed_semi = BUNDLE.parse_content_disposition('form-data; name="files"; filename="report;v2.txt"')
        self.assertEqual(parsed_semi["filename"], "report;v2.txt")

        # RFC 5987 filename*= takes precedence
        parsed_rfc = BUNDLE.parse_content_disposition(
            'form-data; name="files"; filename="fallback.txt"; filename*=UTF-8\'\'hello%20%E4%B8%96%E7%95%8C.txt'
        )
        self.assertEqual(parsed_rfc["filename"], "hello 世界.txt")

    def test_v224_single_decode_path_resolution_and_staging_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pct_file = root / "a%20b.txt"
            spc_file = root / "a b.txt"
            plus_file = root / "a+b.txt"
            pct25_file = root / "100%25.txt"
            pct_dir = root / "dir%20one"
            pct_dir.mkdir()
            nested_pct = pct_dir / "sub%20file.txt"
            for fp, body in (
                (pct_file, "pct"),
                (spc_file, "spc"),
                (plus_file, "plus"),
                (pct25_file, "pct25"),
                (nested_pct, "nested"),
            ):
                fp.write_text(body, encoding="utf-8")

            # encoded=False preserves literal %20, +, and %25 without decoding
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/a%20b.txt", encoded=False), pct_file)
            self.assertEqual(BUNDLE.resolve_entry_path(root, "/a%20b.txt", encoded=False), pct_file)
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/a b.txt", encoded=False), spc_file)
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/a+b.txt", encoded=False), plus_file)
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/100%25.txt", encoded=False), pct25_file)
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/dir%20one/sub%20file.txt", encoded=False), nested_pct)

            # encoded=True performs exactly one unquote()
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/a%2520b.txt", encoded=True), pct_file)
            self.assertEqual(BUNDLE.resolve_entry_path(root, "/a%2520b.txt", encoded=True), pct_file)
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/a%20b.txt", encoded=True), spc_file)
            self.assertEqual(BUNDLE.resolve_browse_path(root, "/100%2525.txt", encoded=True), pct25_file)
            self.assertEqual(
                BUNDLE.resolve_browse_path(root, "/dir%2520one/sub%2520file.txt", encoded=True),
                nested_pct,
            )

            # NUL rejected; parent traversal is clamped inside root by posixpath.normpath
            self.assertIsNone(BUNDLE.resolve_browse_path(root, "/a%00b.txt", encoded=True))
            self.assertIsNone(BUNDLE.resolve_entry_path(root, "/a\x00b.txt", encoded=False))
            clamped = BUNDLE.resolve_browse_path(root, "/dir%20one/../../outside", encoded=False)
            self.assertEqual(clamped, root / "outside")
            self.assertTrue(BUNDLE._is_within_root(root, clamped))

            # Active staging registry hides only owned staging paths, keeping user .tfb-tmp-user.txt visible
            user_tmp = root / ".tfb-tmp-user.txt"
            user_tmp.write_text("keep visible", encoding="utf-8")
            staging = BUNDLE.make_staging_path(root)
            try:
                staging.write_text("in-flight", encoding="utf-8")
                self.assertTrue(BUNDLE.is_active_staging_path(staging))
                self.assertFalse(BUNDLE.is_active_staging_path(user_tmp))
                listed_names = {e["name"] for e in BUNDLE.list_directory(root, root)}
                self.assertIn(".tfb-tmp-user.txt", listed_names)
                self.assertNotIn(staging.name, listed_names)
                found, _ = BUNDLE.search_entries(root, root, ".tfb-tmp-")
                found_names = {e["name"] for e in found}
                self.assertIn(".tfb-tmp-user.txt", found_names)
                self.assertNotIn(staging.name, found_names)
            finally:
                staging.unlink(missing_ok=True)
                BUNDLE.unregister_staging_path(staging)
            self.assertFalse(BUNDLE.is_active_staging_path(staging))

            # Symlinked ancestor directories normalize to the same staging key.
            real_dir = root / "real_dir"
            real_dir.mkdir()
            sym_dir = root / "sym_dir"
            sym_dir.symlink_to(real_dir)
            sym_staging = BUNDLE.make_staging_path(sym_dir)
            try:
                sym_staging.write_text("sym-in-flight", encoding="utf-8")
                self.assertTrue(BUNDLE.is_active_staging_path(sym_staging))
                self.assertTrue(BUNDLE.is_active_staging_path(real_dir / sym_staging.name))
            finally:
                sym_staging.unlink(missing_ok=True)
                BUNDLE.unregister_staging_path(sym_staging)
            self.assertFalse(BUNDLE.is_active_staging_path(real_dir / sym_staging.name))

    def test_v224_revision_tokens_text_inspection_reconstruct_and_etag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f1 = root / "sample.txt"
            f1.write_bytes(b"hello\n")
            d1 = root / "sub"
            d1.mkdir()
            sym = root / "sym"
            sym.symlink_to(f1)

            st_f = f1.lstat()
            st_d = d1.lstat()
            self.assertEqual(BUNDLE.entry_kind_from_mode(st_f.st_mode), "file")
            self.assertEqual(BUNDLE.entry_kind_from_mode(st_d.st_mode), "dir")
            self.assertEqual(BUNDLE.entry_kind_from_mode(sym.lstat().st_mode), "symlink")

            rev_f = BUNDLE.make_entry_rev(f1, st_f)
            rev_d = BUNDLE.make_entry_rev(d1, st_d)
            rev_s1 = BUNDLE.make_entry_rev(sym)
            sym.unlink()
            sym.symlink_to(d1)
            rev_s2 = BUNDLE.make_entry_rev(sym)
            self.assertNotEqual(rev_s1, rev_s2)
            self.assertNotEqual(rev_f, rev_d)

            with f1.open("rb") as fh:
                digest, st_after, stable = BUNDLE.compute_open_file_sha256(fh)
            self.assertTrue(stable)
            crev = BUNDLE.make_content_rev(st_after, digest)
            self.assertTrue(BUNDLE.rev_matches_entry(crev, f1, st_after, digest))
            self.assertTrue(BUNDLE.rev_matches_entry(rev_f, f1, st_after, digest))
            self.assertFalse(BUNDLE.rev_matches_entry("", f1, st_after, digest))
            self.assertFalse(BUNDLE.rev_matches_entry("v1:file:wrong", f1, st_after, digest))
            self.assertFalse(BUNDLE.rev_matches_entry(crev, f1, st_after, "0" * 64))

            # Simulate file mutation mid-read inside compute_open_file_sha256
            orig_fstat = os.fstat
            calls = {"n": 0}

            def _mutating_fstat(fd: int):
                res = orig_fstat(fd)
                calls["n"] += 1
                if calls["n"] == 2:
                    return os.stat_result((*res[:6], res.st_size + 1, *res[7:]))
                return res

            with f1.open("rb") as fh, mock.patch.object(os, "fstat", side_effect=_mutating_fstat):
                _d2, _st2, stable2 = BUNDLE.compute_open_file_sha256(fh)
            self.assertFalse(stable2)

            # inspect_text_bytes cases
            empty_info = BUNDLE.inspect_text_bytes(b"")
            self.assertEqual((empty_info["eol"], empty_info["bom"], empty_info["trailing_nl"], empty_info["strict_editable"]), ("None", False, False, True))

            bom_crlf = BUNDLE.inspect_text_bytes(b"\xef\xbb\xbfa\r\nb\r\n")
            self.assertEqual((bom_crlf["bom"], bom_crlf["eol"], bom_crlf["trailing_nl"], bom_crlf["strict_editable"]), (True, "CRLF", True, True))
            self.assertEqual(bom_crlf["text"], "a\r\nb\r\n")

            cr_info = BUNDLE.inspect_text_bytes(b"a\rb")
            self.assertEqual((cr_info["eol"], cr_info["trailing_nl"], cr_info["strict_editable"]), ("CR", False, True))

            lf_info = BUNDLE.inspect_text_bytes(b"a\nb\n")
            self.assertEqual((lf_info["eol"], lf_info["trailing_nl"], lf_info["strict_editable"]), ("LF", True, True))

            mixed_crlf_lf = BUNDLE.inspect_text_bytes(b"a\r\nb\nc\n")
            mixed_cr_lf = BUNDLE.inspect_text_bytes(b"a\rb\nc\n")
            self.assertEqual(mixed_crlf_lf["eol"], "Mixed")
            self.assertEqual(mixed_cr_lf["eol"], "Mixed")

            nul_info = BUNDLE.inspect_text_bytes(b"abc\x00def")
            self.assertTrue(nul_info["raw_binary"])
            self.assertFalse(nul_info["strict_editable"])

            ctrl_info = BUNDLE.inspect_text_bytes(b"\x01" * 3 + b"a" * 97)
            self.assertTrue(ctrl_info["raw_binary"])
            self.assertFalse(ctrl_info["strict_editable"])

            lossy_info = BUNDLE.inspect_text_bytes(b"ok\xff\xfe")
            self.assertTrue(lossy_info["lossy"])
            self.assertFalse(lossy_info["strict_editable"])

            # reconstruct_text_bytes cases + lone surrogate rejection
            self.assertEqual(BUNDLE.reconstruct_text_bytes("a\nb\n", eol="LF", bom=False), b"a\nb\n")
            self.assertEqual(BUNDLE.reconstruct_text_bytes("a\nb\n", eol="CRLF", bom=True), b"\xef\xbb\xbfa\r\nb\r\n")
            self.assertEqual(BUNDLE.reconstruct_text_bytes("a\nb", eol="CR", bom=False), b"a\rb")
            self.assertEqual(BUNDLE.reconstruct_text_bytes("plain", eol=None, bom=True), b"\xef\xbb\xbfplain")
            with self.assertRaises(UnicodeEncodeError):
                BUNDLE.reconstruct_text_bytes("\ud800", eol="LF", bom=False)

            # make_etag includes content digest prefix and supports weak tags
            etag_a = BUNDLE.make_etag(st_after, content_sha256="a" * 64)
            etag_b = BUNDLE.make_etag(st_after, content_sha256="b" * 64)
            etag_weak = BUNDLE.make_etag(st_after, content_sha256="a" * 64, weak=True)
            self.assertNotEqual(etag_a, etag_b)
            self.assertIn("a" * 16, etag_a)
            self.assertTrue(etag_weak.startswith('W/"'))

    def test_v224_no_clobber_publish_move_fsync_and_case_alias_planning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dest = root / "target.txt"

            # publish_file_no_clobber: skip creates when absent, skips & cleans staging when present
            tmp1 = BUNDLE.make_staging_path(root)
            tmp1.write_bytes(b"first")
            self.assertEqual(BUNDLE.publish_file_no_clobber(tmp1, dest, conflict="skip"), dest)
            self.assertEqual(dest.read_bytes(), b"first")
            self.assertFalse(BUNDLE.is_active_staging_path(tmp1))

            tmp2 = BUNDLE.make_staging_path(root)
            tmp2.write_bytes(b"second")
            self.assertIsNone(BUNDLE.publish_file_no_clobber(tmp2, dest, conflict="skip"))
            self.assertFalse(tmp2.exists())
            self.assertFalse(BUNDLE.is_active_staging_path(tmp2))
            self.assertEqual(dest.read_bytes(), b"first")

            # publish_file_no_clobber: rename deduplicates without clobbering
            tmp3 = BUNDLE.make_staging_path(root)
            tmp3.write_bytes(b"renamed")
            published = BUNDLE.publish_file_no_clobber(tmp3, dest, conflict="rename")
            self.assertEqual(published, root / "target (1).txt")
            self.assertEqual(published.read_bytes(), b"renamed")
            self.assertFalse(BUNDLE.is_active_staging_path(tmp3))

            # Linkless FS fallback (EOPNOTSUPP)
            tmp4 = BUNDLE.make_staging_path(root)
            tmp4.write_bytes(b"fallback-skip")
            with mock.patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "unsupported")):
                self.assertIsNone(BUNDLE.publish_file_no_clobber(tmp4, dest, conflict="skip"))
            self.assertFalse(tmp4.exists())
            tmp5 = BUNDLE.make_staging_path(root)
            tmp5.write_bytes(b"fallback-rename")
            with mock.patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "unsupported")):
                fb_pub = BUNDLE.publish_file_no_clobber(tmp5, dest, conflict="rename")
            self.assertEqual(fb_pub, root / "target (2).txt")
            self.assertEqual(fb_pub.read_bytes(), b"fallback-rename")

            # fsync_file_and_parent succeeds cleanly
            sync_file = root / "synced.txt"
            fd = os.open(str(sync_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, b"durable")
                BUNDLE.fsync_file_and_parent(fd, root)
            finally:
                os.close(fd)
            self.assertEqual(sync_file.read_bytes(), b"durable")

            # move_entry_no_clobber succeeds when absent, raises FileExistsError when present (native & fallback)
            src = root / "mv_src.txt"
            src.write_bytes(b"from")
            dst_ok = root / "mv_dst.txt"
            BUNDLE.move_entry_no_clobber(src, dst_ok)
            self.assertFalse(src.exists())
            self.assertEqual(dst_ok.read_bytes(), b"from")

            src2 = root / "mv_src2.txt"
            src2.write_bytes(b"keep-src")
            with self.assertRaises(FileExistsError):
                BUNDLE.move_entry_no_clobber(src2, dst_ok)
            self.assertEqual(src2.read_bytes(), b"keep-src")
            self.assertEqual(dst_ok.read_bytes(), b"from")

            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False):
                with self.assertRaises(FileExistsError):
                    BUNDLE.move_entry_no_clobber(src2, dst_ok)
            self.assertEqual(src2.read_bytes(), b"keep-src")
            self.assertEqual(dst_ok.read_bytes(), b"from")

            # plan_move_operations case/Unicode alias collision detection (Witness 37, C06, A18 & R5)
            m1 = root / "m1"
            m2 = root / "m2"
            dst_dir = root / "dst_dir"
            for d in (m1, m2, dst_dir):
                d.mkdir()
            caps = BUNDLE.get_volume_capabilities(dst_dir)
            (m1 / "Cat.txt").write_text("upper", encoding="utf-8")
            if not caps["case_insensitive"]:
                (m2 / "cat.txt").write_text("lower", encoding="utf-8")
            else:
                (m2 / "CAT.txt").write_text("lower", encoding="utf-8")
            (m1 / "cafe\u0301.txt").write_text("nfd", encoding="utf-8")
            (m2 / "caf\u00e9.txt").write_text("nfc", encoding="utf-8")
            cat_second = "/m2/cat.txt" if not caps["case_insensitive"] else "/m2/CAT.txt"

            with (
                mock.patch.object(BUNDLE, "_fs_dir_is_case_insensitive", return_value=False),
                mock.patch.object(BUNDLE, "_fs_dir_is_unicode_normalizing", return_value=False),
            ):
                ops_cs, err_cs = BUNDLE.plan_move_operations(root, dst_dir, ["/m1/Cat.txt", cat_second])
                self.assertIsNone(err_cs)
                self.assertEqual(len(ops_cs), 2)

            if not caps["case_insensitive"]:
                ops_native, err_native = BUNDLE.plan_move_operations(root, dst_dir, ["/m1/Cat.txt", "/m2/cat.txt"])
                self.assertIsNone(err_native)
                self.assertEqual(len(ops_native), 2)
            else:
                ops_native, err_native = BUNDLE.plan_move_operations(root, dst_dir, ["/m1/Cat.txt", cat_second])
                self.assertEqual(ops_native, [])
                self.assertIsNotNone(err_native)
                self.assertEqual(err_native[0], 409)

            with (
                mock.patch.object(BUNDLE, "_fs_dir_is_case_insensitive", return_value=True),
                mock.patch.object(BUNDLE, "_fs_dir_is_unicode_normalizing", return_value=True),
            ):
                ops_ci, err_ci = BUNDLE.plan_move_operations(root, dst_dir, ["/m1/Cat.txt", cat_second])
                self.assertEqual(ops_ci, [])
                self.assertIsNotNone(err_ci)
                self.assertEqual(err_ci[0], 409)

                (dst_dir / "cat.txt").write_text("existing", encoding="utf-8")
                ops_ex, err_ex = BUNDLE.plan_move_operations(root, dst_dir, ["/m1/Cat.txt"])
                self.assertEqual(ops_ex, [])
                self.assertEqual(err_ex[0], 409)

                ops_uni, err_uni = BUNDLE.plan_move_operations(
                    root,
                    dst_dir,
                    ["/m1/cafe\u0301.txt", "/m2/caf\u00e9.txt"],
                )
                self.assertEqual(ops_uni, [])
                self.assertEqual(err_uni[0], 409)

    def test_v224_wave1d_safe_upload_target_default_rejects_backslashes(self) -> None:
        from tfb import fs as tfb_fs

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            uploads = root / "uploads"
            uploads.mkdir()

            bad_names = (
                "a\\b.txt",
                "\\evil.txt",
                "sub/a\\b.txt",
                "..\\escape.txt",
                "dir\\sub\\file.txt",
                "trail\\",
            )
            for name in bad_names:
                self.assertIsNone(BUNDLE.safe_upload_target(root, uploads, name), f"bundle accepted {name!r}")
                self.assertIsNone(tfb_fs.safe_upload_target(root, uploads, name), f"dev accepted {name!r}")

            # Literal percent-encoded sequence (no raw backslash) and POSIX/Unicode nested paths remain valid.
            self.assertEqual(BUNDLE.safe_upload_target(root, uploads, "a%5Cb.txt"), uploads / "a%5Cb.txt")
            self.assertEqual(tfb_fs.safe_upload_target(root, uploads, "a%5Cb.txt"), uploads / "a%5Cb.txt")
            self.assertEqual(BUNDLE.safe_upload_target(root, uploads, "a/b/c.txt"), uploads / "a" / "b" / "c.txt")
            self.assertEqual(tfb_fs.safe_upload_target(root, uploads, "a/b/c.txt"), uploads / "a" / "b" / "c.txt")
            self.assertEqual(BUNDLE.safe_upload_target(root, uploads, "目录/文件.txt"), uploads / "目录" / "文件.txt")
            self.assertEqual(tfb_fs.safe_upload_target(root, uploads, "目录/文件.txt"), uploads / "目录" / "文件.txt")

            # Explicit opt-out keeps backward-compatible separator rewriting when requested.
            self.assertEqual(
                BUNDLE.safe_upload_target(root, uploads, "a\\b.txt", reject_backslash=False),
                uploads / "a" / "b.txt",
            )

    def test_v224_wave1d_clean_relative_path_preserves_backslashes(self) -> None:
        src = (REPO_ROOT / "src" / "tfb" / "static" / "js" / "uploads-queue.js").read_text(encoding="utf-8")
        marker = "function cleanRelativePath("
        start = src.index(marker)
        end = src.index("\n}", start) + 2
        fn_src = src[start:end]
        script = (
            fn_src
            + "\nconst assert = require('node:assert/strict');"
            + "\nassert.equal(cleanRelativePath('a\\\\b.txt', 'a\\\\b.txt'), 'a\\\\b.txt');"
            + "\nassert.equal(cleanRelativePath('sub/a\\\\b.txt', 'a\\\\b.txt'), 'sub/a\\\\b.txt');"
            + "\nassert.equal(cleanRelativePath('/a//./b/../c.txt', 'c.txt'), 'a/b/c.txt');"
            + "\nassert.equal(cleanRelativePath('', 'fallback.txt'), 'fallback.txt');"
            + "\nassert.equal(cleanRelativePath('../..', 'fallback.txt'), 'fallback.txt');"
            + "\nconsole.log('OK');"
        )
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, f"node failed: stdout={res.stdout!r} stderr={res.stderr!r}")
        self.assertEqual(res.stdout.strip(), "OK")

    def test_v224_wave2_batch_overlaps_copy_tree_staged_and_exdev_helpers(self) -> None:
        import shutil
        from tfb import fs as tfb_fs

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dir_a = root / "a"
            sub_a = dir_a / "sub"
            sub_a.mkdir(parents=True)
            file_f = sub_a / "f.txt"
            file_f.write_bytes(b"nested-data")
            os.chmod(file_f, 0o640)
            link_to_a = root / "link_to_a"
            link_to_a.symlink_to(dir_a)
            sym_in_a = dir_a / "sym.txt"
            sym_in_a.symlink_to("sub/f.txt")
            user_tmp = dir_a / ".tfb-tmp-user.txt"
            user_tmp.write_bytes(b"keep-user-tmp")
            live_tmp = dir_a / ".tfb-tmp-live-upload"
            live_tmp.write_bytes(b"partial-upload")
            fifo_path = root / "pipe_entry"
            os.mkfifo(fifo_path)

            # 1. _fs_check_batch_overlaps parity across BUNDLE and tfb.fs
            for mod in (BUNDLE, tfb_fs):
                err_fwd = mod._fs_check_batch_overlaps([dir_a, file_f], "delete")
                err_rev = mod._fs_check_batch_overlaps([file_f, dir_a], "delete")
                self.assertIsNotNone(err_fwd)
                self.assertIsNotNone(err_rev)
                self.assertEqual(err_fwd[0], 400)
                self.assertEqual(err_rev[0], 400)

                err_sym_par = mod._fs_check_batch_overlaps([dir_a, link_to_a / "sub" / "f.txt"], "delete")
                self.assertIsNotNone(err_sym_par)
                self.assertEqual(err_sym_par[0], 400)

                err_dup = mod._fs_check_batch_overlaps([file_f, file_f], "copy")
                self.assertIsNotNone(err_dup)
                self.assertEqual(err_dup[0], 400)

                err_fifo = mod._fs_check_batch_overlaps([fifo_path], "delete")
                self.assertIsNotNone(err_fifo)
                self.assertEqual(err_fifo[0], 400)

                err_missing = mod._fs_check_batch_overlaps([root / "does_not_exist"], "copy")
                self.assertIsNotNone(err_missing)
                self.assertEqual(err_missing[0], 404)

                # Symlink to dir + real child inside target is allowed (unlinking symlink doesn't recurse)
                self.assertIsNone(mod._fs_check_batch_overlaps([link_to_a, file_f], "delete"))

            # 2. copy_tree_staged: preserves mode/symlinks, excludes active staging only, cleans owned staging on error
            dest_parent = root / "dest_parent"
            dest_parent.mkdir()
            preexisting_tmp = dest_parent / ".tfb-tmp-keep"
            preexisting_tmp.write_bytes(b"do-not-delete")

            BUNDLE.register_staging_path(live_tmp)
            try:
                copied = BUNDLE.copy_tree_staged(dir_a, dest_parent, "a", allow_rename=False)
                self.assertEqual(copied, dest_parent / "a")
                self.assertEqual((copied / "sub" / "f.txt").read_bytes(), b"nested-data")
                self.assertEqual((copied / "sub" / "f.txt").stat().st_mode & 0o777, 0o640)
                self.assertTrue((copied / "sym.txt").is_symlink())
                self.assertEqual(os.readlink(copied / "sym.txt"), "sub/f.txt")
                self.assertEqual((copied / ".tfb-tmp-user.txt").read_bytes(), b"keep-user-tmp")
                self.assertFalse((copied / ".tfb-tmp-live-upload").exists())
                self.assertEqual(preexisting_tmp.read_bytes(), b"do-not-delete")

                # allow_rename=False raises FileExistsError when target already exists
                with self.assertRaises(FileExistsError):
                    BUNDLE.copy_tree_staged(dir_a, dest_parent, "a", allow_rename=False)

                # Nested FIFO rejects before creating staging dir
                fifo_dir = root / "fifo_dir"
                fifo_dir.mkdir()
                os.mkfifo(fifo_dir / "nested_pipe")
                with self.assertRaises(ValueError):
                    BUNDLE.copy_tree_staged(fifo_dir, dest_parent, "fifo_dir", allow_rename=False)
                self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in dest_parent.iterdir()))

                # Mid-copy OSError removes ONLY owned staging dir and leaves pre-existing .tfb-tmp-keep intact
                with mock.patch.object(shutil, "copyfileobj", side_effect=OSError(errno.ENOSPC, "no space left")):
                    with self.assertRaises(OSError):
                        BUNDLE.copy_tree_staged(dir_a, dest_parent, "a_fail", allow_rename=False)
                self.assertFalse((dest_parent / "a_fail").exists())
                self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in dest_parent.iterdir()))
                self.assertEqual(preexisting_tmp.read_bytes(), b"do-not-delete")
                self.assertTrue(live_tmp.exists())
            finally:
                BUNDLE.unregister_staging_path(live_tmp)

            # 3. Simulated EXDEV cross-device move (file, directory, symlink) — Risk R2
            exdev_dst = root / "exdev_dst"
            exdev_dst.mkdir()
            real_link = os.link
            real_try_rn = BUNDLE._fs_try_rename_noreplace

            def _make_exdev_link(src_obj: Path):
                src_abs = os.path.abspath(str(src_obj))

                def _fake_link(s, d):
                    if os.path.abspath(str(s)) == src_abs:
                        raise OSError(errno.EXDEV, "cross-device link")
                    return real_link(s, d)

                return _fake_link

            def _make_exdev_try_rn(src_obj: Path):
                src_abs = os.path.abspath(str(src_obj))

                def _fake_try_rn(s: Path, d: Path) -> bool:
                    if os.path.abspath(str(s)) == src_abs:
                        raise OSError(errno.EXDEV, "cross-device link")
                    return real_try_rn(s, d)

                return _fake_try_rn

            # 3a. Regular file: write failure rolls back staging and keeps source
            mv_f = root / "mv_file.bin"
            mv_f.write_bytes(b"exdev-file-payload")
            os.chmod(mv_f, 0o644)
            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "link", side_effect=_make_exdev_link(mv_f)),
                mock.patch.object(shutil, "copyfileobj", side_effect=OSError(errno.ENOSPC, "disk full")),
            ):
                with self.assertRaises(OSError):
                    BUNDLE.move_entry_no_clobber(mv_f, exdev_dst / "mv_file.bin")
            self.assertEqual(mv_f.read_bytes(), b"exdev-file-payload")
            self.assertFalse((exdev_dst / "mv_file.bin").exists())
            self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in exdev_dst.iterdir()))

            # 3b. Regular file: source unlink failure raises CrossDevicePartialMoveError with both intact
            real_unlink = Path.unlink

            def _fail_src_unlink(self_path: Path, missing_ok: bool = False):
                if self_path == mv_f:
                    raise PermissionError("cannot unlink source")
                return real_unlink(self_path, missing_ok=missing_ok)

            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "link", side_effect=_make_exdev_link(mv_f)),
                mock.patch.object(Path, "unlink", _fail_src_unlink),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_f:
                    BUNDLE.move_entry_no_clobber(mv_f, exdev_dst / "mv_file.bin")
            self.assertEqual(ctx_f.exception.source, mv_f)
            self.assertEqual(ctx_f.exception.destination, exdev_dst / "mv_file.bin")
            self.assertEqual(mv_f.read_bytes(), b"exdev-file-payload")
            self.assertEqual((exdev_dst / "mv_file.bin").read_bytes(), b"exdev-file-payload")
            self.assertEqual((exdev_dst / "mv_file.bin").stat().st_mode & 0o777, 0o644)

            # 3c. Regular file: happy path EXDEV
            mv_f2 = root / "mv_file2.bin"
            mv_f2.write_bytes(b"exdev-ok")
            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "link", side_effect=_make_exdev_link(mv_f2)),
            ):
                BUNDLE.move_entry_no_clobber(mv_f2, exdev_dst / "mv_file2.bin")
            self.assertFalse(mv_f2.exists())
            self.assertEqual((exdev_dst / "mv_file2.bin").read_bytes(), b"exdev-ok")

            # 3d. Directory EXDEV: source removal failure raises CrossDevicePartialMoveError (rmdir-only), then happy path succeeds
            mv_d = root / "mv_dir"
            mv_d.mkdir()
            (mv_d / "inner.txt").write_bytes(b"dir-bytes")
            real_rmtree = shutil.rmtree
            mv_d_abs = os.path.abspath(str(mv_d))

            def _forbid_mv_d_rmtree(path_obj, *args, **kwargs):
                p_abs = os.path.abspath(str(path_obj))
                if p_abs == mv_d_abs or p_abs.startswith(mv_d_abs + os.sep):
                    raise AssertionError(f"shutil.rmtree must not be called on src: {path_obj}")
                return real_rmtree(path_obj, *args, **kwargs)

            def _fail_inner_unlink(self_path: Path, missing_ok: bool = False):
                if self_path == mv_d / "inner.txt":
                    raise PermissionError("cannot unlink source child")
                return real_unlink(self_path, missing_ok=missing_ok)

            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_make_exdev_try_rn(mv_d)),
                mock.patch.object(shutil, "rmtree", side_effect=_forbid_mv_d_rmtree),
                mock.patch.object(Path, "unlink", _fail_inner_unlink),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_d:
                    BUNDLE.move_entry_no_clobber(mv_d, exdev_dst / "mv_dir_partial")
            self.assertTrue(any("inner.txt" in p for p in ctx_d.exception.retained_sources), ctx_d.exception.retained_sources)
            self.assertEqual((mv_d / "inner.txt").read_bytes(), b"dir-bytes")
            self.assertEqual((exdev_dst / "mv_dir_partial" / "inner.txt").read_bytes(), b"dir-bytes")

            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_make_exdev_try_rn(mv_d)),
                mock.patch.object(shutil, "rmtree", side_effect=_forbid_mv_d_rmtree),
            ):
                BUNDLE.move_entry_no_clobber(mv_d, exdev_dst / "mv_dir_ok")
            self.assertFalse(mv_d.exists())
            self.assertEqual((exdev_dst / "mv_dir_ok" / "inner.txt").read_bytes(), b"dir-bytes")

            # 3e. Symlink EXDEV: partial source retained + happy path
            mv_s = root / "mv_sym"
            mv_s.symlink_to("exdev-target")

            def _fail_sym_unlink(self_path: Path, missing_ok: bool = False):
                if self_path == mv_s:
                    raise PermissionError("cannot unlink symlink")
                return real_unlink(self_path, missing_ok=missing_ok)

            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_make_exdev_try_rn(mv_s)),
                mock.patch.object(Path, "unlink", _fail_sym_unlink),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError):
                    BUNDLE.move_entry_no_clobber(mv_s, exdev_dst / "mv_sym_partial")
            self.assertTrue(mv_s.is_symlink())
            self.assertEqual(os.readlink(exdev_dst / "mv_sym_partial"), "exdev-target")

            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_make_exdev_try_rn(mv_s)):
                BUNDLE.move_entry_no_clobber(mv_s, exdev_dst / "mv_sym_ok")
            self.assertFalse(mv_s.is_symlink())
            self.assertEqual(os.readlink(exdev_dst / "mv_sym_ok"), "exdev-target")

    def test_v224_defect_copy_tree_staged_allow_rename_existing_dest(self) -> None:
        # DEF-v2.2.4-08: copy_tree_staged(allow_rename=True) must handle EEXIST from renameat2(RENAME_NOREPLACE)
        # by advancing to the next " (n)" candidate instead of raising FileExistsError.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "myfolder"
            src.mkdir()
            (src / "a.txt").write_text("hello", encoding="utf-8")

            copied = BUNDLE.copy_tree_staged(src, root, "myfolder", allow_rename=True)
            self.assertEqual(copied, root / "myfolder (1)")
            self.assertEqual((copied / "a.txt").read_text(encoding="utf-8"), "hello")
            self.assertEqual((src / "a.txt").read_text(encoding="utf-8"), "hello")
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in root.iterdir()))

            copied2 = BUNDLE.copy_tree_staged(src, root, "myfolder", allow_rename=True)
            self.assertEqual(copied2, root / "myfolder (2)")
            self.assertEqual((copied2 / "a.txt").read_text(encoding="utf-8"), "hello")
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in root.iterdir()))

            # Verify atomic _fs_try_rename_noreplace EEXIST advances cleanly from "myfolder (2)" to "myfolder (3)"
            import shutil

            shutil.rmtree(copied2)
            real_try_rn = BUNDLE._fs_try_rename_noreplace
            raised_once = {"flag": False}

            def _eexist_on_2(s: Path, d: Path) -> bool:
                if not raised_once["flag"] and Path(d).name == "myfolder (2)":
                    raised_once["flag"] = True
                    raise FileExistsError(errno.EEXIST, "file exists", str(d))
                return real_try_rn(s, d)

            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_eexist_on_2):
                copied3 = BUNDLE.copy_tree_staged(src, root, "myfolder", allow_rename=True)
            self.assertTrue(raised_once["flag"])
            self.assertEqual(copied3, root / "myfolder (3)")
            self.assertEqual((copied3 / "a.txt").read_text(encoding="utf-8"), "hello")
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in root.iterdir()))

            # v2.3.2: when atomic rename-noreplace is unavailable, dir-locked fallback advances without clobbering
            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False):
                copied4 = BUNDLE.copy_tree_staged(src, root, "myfolder", allow_rename=True, strict_no_clobber=True)
            self.assertEqual(copied4, root / "myfolder (2)")
            self.assertEqual((copied4 / "a.txt").read_text(encoding="utf-8"), "hello")
            self.assertEqual((copied / "a.txt").read_text(encoding="utf-8"), "hello")
            self.assertEqual((copied3 / "a.txt").read_text(encoding="utf-8"), "hello")
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in root.iterdir()))

    def test_v224_defect_plan_move_overlaps_and_duplicates_order_independent(self) -> None:
        # DEF-v2.2.4-09: plan_move_operations must reject overlaps (even when parent is already in dest),
        # exact duplicates (with 400, even when already in dest), and unsupported entry types before filtering no-ops.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            d = root / "dir"
            d.mkdir()
            (d / "child.txt").write_text("child", encoding="utf-8")
            (root / "dup.txt").write_text("dup", encoding="utf-8")
            dest = root / "dest"
            dest.mkdir()
            os.mkfifo(root / "pipe")

            for sources in (["/dir", "/dir/child.txt"], ["/dir/child.txt", "/dir"]):
                ops, err = BUNDLE.plan_move_operations(root, root, sources)
                self.assertEqual(ops, [], f"expected empty ops for overlap {sources}")
                self.assertIsNotNone(err, f"expected 400 error for overlap {sources}")
                self.assertEqual(err[0], 400, f"expected 400 for overlap {sources}, got {err}")

            for dst in (dest, root):
                ops, err = BUNDLE.plan_move_operations(root, dst, ["/dup.txt", "/dup.txt"])
                self.assertEqual(ops, [], f"expected empty ops for duplicate move into {dst}")
                self.assertIsNotNone(err, f"expected 400 error for duplicate move into {dst}")
                self.assertEqual(err[0], 400, f"expected 400 for duplicate move into {dst}, got {err}")

            ops_fifo, err_fifo = BUNDLE.plan_move_operations(root, root, ["/pipe"])
            self.assertEqual(ops_fifo, [])
            self.assertIsNotNone(err_fifo)
            self.assertEqual(err_fifo[0], 400, f"expected 400 for FIFO move into root, got {err_fifo}")

    def test_v224_wave3_search_entries_hidden_pruning_and_incremental_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hidden_dir = root / ".hidden_dir"
            hidden_dir.mkdir()
            for idx in range(210):
                (hidden_dir / f"match_{idx:03d}.txt").write_text("h", encoding="utf-8")
            (root / ".match_root.txt").write_text("hr", encoding="utf-8")
            (root / "visible_match.txt").write_text("v", encoding="utf-8")
            sub = root / "sub"
            sub.mkdir()
            (sub / "match_nested.txt").write_text("n", encoding="utf-8")

            # Finding 27: include_hidden=False prunes hidden subtrees before applying the 200-item cap
            vis_results, vis_trunc = BUNDLE.search_entries(root, root, "match", limit=200, include_hidden=False)
            self.assertFalse(vis_trunc)
            vis_paths = [str(r["path"]) for r in vis_results]
            self.assertEqual(vis_paths, ["/sub/match_nested.txt", "/visible_match.txt"])
            for p in vis_paths:
                self.assertFalse(any(seg.startswith(".") for seg in p.strip("/").split("/")), p)

            # Explicit include_hidden=True and default omitted include hidden matches and hit cap=200
            for kwargs in ({"include_hidden": True}, {}):
                all_results, all_trunc = BUNDLE.search_entries(root, root, "match", limit=200, **kwargs)
                self.assertTrue(all_trunc, f"expected truncation for kwargs={kwargs}")
                self.assertEqual(len(all_results), 200)
                self.assertTrue(
                    any(any(seg.startswith(".") for seg in str(r["path"]).strip("/").split("/")) for r in all_results),
                    f"expected hidden entries for kwargs={kwargs}",
                )

        # Finding 28: incremental os.scandir cooperative soft deadline + unreadable subdir resilience + no fd leak
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for idx in range(50):
                (root / f"item_{idx:02d}.txt").write_text("x", encoding="utf-8")
            locked = root / "locked_dir"
            locked.mkdir()
            (locked / "item_hidden_perm.txt").write_text("no", encoding="utf-8")
            os.chmod(locked, 0o000)
            self.addCleanup(lambda: os.chmod(locked, 0o755) if locked.exists() else None)
            ok_dir = root / "ok_dir"
            ok_dir.mkdir()
            (ok_dir / "item_ok.txt").write_text("ok", encoding="utf-8")

            ok_results, ok_trunc = BUNDLE.search_entries(root, root, "item", limit=200, max_seconds=5.0)
            self.assertFalse(ok_trunc)
            self.assertIn("/ok_dir/item_ok.txt", [str(r["path"]) for r in ok_results])

            proc_fd = Path("/proc/self/fd")
            fds_before = len(list(proc_fd.iterdir())) if proc_fd.exists() else -1
            calls = {"n": 0}

            def _fake_monotonic() -> float:
                calls["n"] += 1
                return 100.0 if calls["n"] <= 5 else 200.0

            with mock.patch.object(BUNDLE.time, "monotonic", side_effect=_fake_monotonic):
                dl_results, dl_trunc = BUNDLE.search_entries(root, root, "item", limit=200, max_seconds=1.0)
            self.assertTrue(dl_trunc)
            self.assertLess(len(dl_results), 50)
            if fds_before >= 0:
                fds_after = len(list(proc_fd.iterdir()))
                self.assertLessEqual(fds_after, fds_before, f"fd leak: before={fds_before} after={fds_after}")

    def test_v224_wave3_diff_engine_verdicts_eol_lossy_patch_gate_and_rev_stability(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()

            def _diff(name_a: str, data_a: bytes, name_b: str, data_b: bytes, **kwargs) -> dict[str, object]:
                pa = root / name_a
                pb = root / name_b
                pa.write_bytes(data_a)
                pb.write_bytes(data_b)
                return BUNDLE.compute_file_diff(root, pa, pb, **kwargs)

            # Bare CR EOL detection and patch block
            d_cr = _diff("cr_a.txt", b"a\rb\r", "cr_b.txt", b"a\rc\r")
            self.assertEqual(d_cr["a"]["eol"], "CR")
            self.assertEqual(d_cr["b"]["eol"], "CR")
            self.assertFalse(d_cr["patch_exportable"])
            self.assertTrue(d_cr["patch_block_reason"])
            self.assertEqual(d_cr["verdict"], "different")
            self.assertTrue(str(d_cr["a"]["rev"]).startswith("v1:file:"))
            self.assertEqual(str(d_cr["a"]["rev"]).count(":"), 7)
            self.assertTrue(str(d_cr["b"]["rev"]).startswith("v1:file:"))
            self.assertEqual(str(d_cr["b"]["rev"]).count(":"), 7)

            # Mixed EOL with differing line ending positions
            d_mix_diff = _diff("mix_a.txt", b"a\r\nb\nc\n", "mix_b.txt", b"a\nb\r\nc\n")
            self.assertEqual(d_mix_diff["a"]["eol"], "Mixed")
            self.assertEqual(d_mix_diff["b"]["eol"], "Mixed")
            self.assertTrue(d_mix_diff["line_endings_differ"])
            self.assertFalse(d_mix_diff["identical"])
            self.assertEqual(d_mix_diff["verdict"], "text_identical")
            self.assertFalse(d_mix_diff["patch_exportable"])

            # Identical Mixed EOL bytes
            d_mix_eq = _diff("mix_eq_a.txt", b"a\r\nb\nc\n", "mix_eq_b.txt", b"a\r\nb\nc\n")
            self.assertTrue(d_mix_eq["identical"])
            self.assertEqual(d_mix_eq["verdict"], "identical")
            self.assertFalse(d_mix_eq["line_endings_differ"])
            self.assertFalse(d_mix_eq["patch_exportable"])

            # Lossy UTF-8 decode (>8 KB valid ASCII prefix so is_binary_bytes treats file as text)
            d_lossy = _diff("lossy_a.txt", b"ok\n" * 3000 + b"\xff\xfe\n", "lossy_b.txt", b"ok\n" * 3000 + b"\xff\xfd\n")
            self.assertTrue(d_lossy["lossy_decode"])
            self.assertTrue(d_lossy["a"]["lossy"])
            self.assertTrue(d_lossy["b"]["lossy"])
            self.assertFalse(d_lossy["patch_exportable"])

            # ignore_ws whitespace-only diff vs exact identical bytes
            d_ws_eq = _diff("ws_a.txt", b"a  b\n", "ws_b.txt", b"a b\n", ignore_ws=True)
            self.assertEqual(d_ws_eq["verdict"], "equivalent_ignore_ws")
            self.assertFalse(d_ws_eq["identical"])
            self.assertTrue(d_ws_eq["text_identical"])
            self.assertFalse(d_ws_eq["patch_exportable"])

            d_ws_exact = _diff("wse_a.txt", b"a b\n", "wse_b.txt", b"a b\n", ignore_ws=True)
            self.assertEqual(d_ws_exact["verdict"], "identical")
            self.assertTrue(d_ws_exact["identical"])
            self.assertFalse(d_ws_exact["patch_exportable"])

            # BOM-only diff
            d_bom = _diff("bom_a.txt", b"\xef\xbb\xbfhello\n", "bom_b.txt", b"hello\n")
            self.assertTrue(d_bom["bom_differs"])
            self.assertFalse(d_bom["identical"])
            self.assertEqual(d_bom["verdict"], "text_identical")
            self.assertFalse(d_bom["patch_exportable"])

            # Trailing-NL-only diff
            d_tnl = _diff("tnl_a.txt", b"a\nb\n", "tnl_b.txt", b"a\nb")
            self.assertTrue(d_tnl["trailing_nl_differs"])
            self.assertFalse(d_tnl["identical"])
            self.assertEqual(d_tnl["verdict"], "text_identical")
            self.assertTrue(d_tnl["patch_exportable"])
            th = d_tnl["trailing_nl_hunk"]
            self.assertIsNotNone(th)
            self.assertEqual(th["header"], "@@ -1,2 +1,2 @@")
            self.assertEqual(th["rows"][-1]["type"], "rep")

            # Tail mode blocks patch export
            d_tail = _diff("tail_a.txt", b"a\nb\n", "tail_b.txt", b"a\nc\n", tail=True)
            self.assertFalse(d_tail["patch_exportable"])

            # slice_diff_gap revision pinning (Risk R6)
            pa = root / "sl_a.txt"
            pb = root / "sl_b.txt"
            pa.write_text("".join(f"line {i}\n" for i in range(20)), encoding="utf-8")
            pb.write_text("".join(f"line {i}\n" for i in range(20)), encoding="utf-8")
            d_sl = BUNDLE.compute_file_diff(root, pa, pb)
            rev_a = str(d_sl["a"]["rev"])
            rev_b = str(d_sl["b"]["rev"])
            self.assertTrue(rev_a.startswith("v1:file:"))
            self.assertEqual(rev_a.count(":"), 7)
            self.assertTrue(rev_b.startswith("v1:file:"))
            self.assertEqual(rev_b.count(":"), 7)
            sres, serr = BUNDLE.slice_diff_gap(pa, pb, (0, 3), (0, 3), expected_rev_a=rev_a, expected_rev_b=rev_b)
            self.assertIsNone(serr)
            self.assertEqual(len(sres["rows"]), 3)

            with self.assertRaises(BUNDLE.DiffFileChangedError):
                BUNDLE.slice_diff_gap(pa, pb, (0, 3), (0, 3), expected_rev_a="v1:file:wrong", expected_rev_b=rev_b)
            with self.assertRaises(BUNDLE.DiffFileChangedError):
                BUNDLE.slice_diff_gap(pa, pb, (0, 3), (0, 3), expected_rev_a=rev_a, expected_rev_b="v1:file:wrong")

            pa.write_text("changed\n" + "".join(f"line {i}\n" for i in range(19)), encoding="utf-8")
            with self.assertRaises(BUNDLE.DiffFileChangedError):
                BUNDLE.slice_diff_gap(pa, pb, (0, 3), (0, 3), expected_rev_a=rev_a, expected_rev_b=rev_b)

    def test_v225_wave1b_safe_child_upload_whitespace_and_dir_id(self) -> None:
        from tfb import fs as tfb_fs

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            sub = root / "sub"
            sub.mkdir()

            bad_children = (" a", "a ", " a ", "\ta", "a\n", "   ", "a/b", "a\\b")
            for name in bad_children:
                self.assertIsNone(BUNDLE.safe_child(root, name), f"bundle safe_child accepted {name!r}")
                self.assertIsNone(tfb_fs.safe_child(root, name), f"dev safe_child accepted {name!r}")

            self.assertEqual(BUNDLE.safe_child(root, "hello world.txt"), root / "hello world.txt")
            self.assertEqual(tfb_fs.safe_child(root, "hello world.txt"), root / "hello world.txt")

            bad_uploads = (" spaced.txt", "spaced.txt ", " spaced.txt ", "\ta.txt", "a.txt\n", "sub /a.txt", "sub/ a.txt", "   ")
            for name in bad_uploads:
                self.assertIsNone(BUNDLE.safe_upload_target(root, root, name), f"bundle safe_upload_target accepted {name!r}")
                self.assertIsNone(tfb_fs.safe_upload_target(root, root, name), f"dev safe_upload_target accepted {name!r}")

            self.assertEqual(BUNDLE.safe_upload_target(root, root, "my folder/my file.txt"), root / "my folder" / "my file.txt")
            self.assertEqual(tfb_fs.safe_upload_target(root, root, "my folder/my file.txt"), root / "my folder" / "my file.txt")

            # dir_id format, stability across child additions, change on replace, ValueError on regular file
            dir_id_1 = BUNDLE.make_dir_id(sub)
            self.assertTrue(dir_id_1.startswith("d1:"))
            self.assertEqual(dir_id_1.count(":"), 2)
            self.assertEqual(tfb_fs.make_dir_id(sub), dir_id_1)
            (sub / "added.txt").write_text("child", encoding="utf-8")
            self.assertEqual(BUNDLE.make_dir_id(sub), dir_id_1)

            f_reg = root / "reg.txt"
            f_reg.write_text("file", encoding="utf-8")
            with self.assertRaises(ValueError):
                BUNDLE.make_dir_id(f_reg)
            with self.assertRaises(ValueError):
                tfb_fs.make_dir_id(f_reg)

            moved = root / "sub_orig"
            sub.rename(moved)
            sub.mkdir()
            dir_id_2 = BUNDLE.make_dir_id(sub)
            self.assertNotEqual(dir_id_2, dir_id_1)

    def test_v225_wave1b_volume_capabilities_coarse_rev_and_advisory_lock(self) -> None:
        import fcntl

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dev = root.stat().st_dev
            with BUNDLE._FS_VOL_CAPS_GUARD:
                saved_vol = dict(BUNDLE._FS_VOL_CAPS_CACHE)
            with BUNDLE._FS_COARSE_TS_GUARD:
                saved_ts = dict(BUNDLE._FS_COARSE_TS_CACHE)
            try:
                with BUNDLE._FS_VOL_CAPS_GUARD:
                    BUNDLE._FS_VOL_CAPS_CACHE.pop(dev, None)
                caps = BUNDLE.get_volume_capabilities(root)
                self.assertEqual(
                    set(caps.keys()),
                    {
                        "case_insensitive",
                        "unicode_normalizing",
                        "coarse_timestamps",
                        "supports_hardlink",
                        "supports_rename_noreplace",
                    },
                )
                self.assertTrue(all(isinstance(v, bool) for v in caps.values()))
                self.assertEqual(list(root.iterdir()), [])
                # Cached call avoids re-probing
                with mock.patch.object(os, "open", side_effect=AssertionError("expected cache hit")):
                    caps2 = BUNDLE.get_volume_capabilities(root)
                self.assertEqual(caps2, caps)

                # allow_probe=False creates zero probe files even when dir mtime is forced to a whole second
                with BUNDLE._FS_COARSE_TS_GUARD:
                    BUNDLE._FS_COARSE_TS_CACHE.pop(dev, None)
                whole_sec = root / "whole_sec"
                whole_sec.mkdir()
                os.utime(whole_sec, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
                res_no_probe = BUNDLE._fs_is_coarse_timestamp_dev(whole_sec, allow_probe=False)
                self.assertIsInstance(res_no_probe, bool)
                self.assertEqual(list(whole_sec.iterdir()), [])

                # 8-colon coarse entry rev and rev_matches_entry(require_content=...)
                sample = root / "sample.txt"
                sample.write_bytes(b"hello-world")
                st = sample.lstat()
                sha = hashlib.sha256(b"hello-world").hexdigest()
                base_rev = BUNDLE._make_base_entry_rev(sample, st)
                coarse_rev = BUNDLE.make_coarse_entry_rev(st, sha)
                content_rev = BUNDLE.make_content_rev(st, sha)
                self.assertEqual(base_rev.count(":"), 6)
                self.assertEqual(content_rev.count(":"), 7)
                self.assertEqual(coarse_rev.count(":"), 8)
                self.assertIn(":h:" + sha[:16], coarse_rev)

                self.assertTrue(BUNDLE.rev_matches_entry(coarse_rev, sample, st, sha))
                self.assertFalse(BUNDLE.rev_matches_entry(coarse_rev, sample, st, "f" * 64))
                self.assertFalse(BUNDLE.rev_matches_entry(coarse_rev, sample, st, None))
                self.assertFalse(BUNDLE.rev_matches_entry(coarse_rev, sample, st, sha, require_content=True))
                self.assertFalse(BUNDLE.rev_matches_entry(base_rev, sample, st, sha, require_content=True))
                self.assertTrue(BUNDLE.rev_matches_entry(content_rev, sample, st, sha, require_content=True))
                self.assertFalse(BUNDLE.rev_matches_entry(content_rev, sample, st, None, require_content=True))

                # advisory_lock_fd acquires and releases flock cleanly
                with open(sample, "rb") as f_lock:
                    with BUNDLE.advisory_lock_fd(f_lock.fileno()):
                        with open(sample, "rb") as f_probe:
                            with self.assertRaises(BlockingIOError):
                                fcntl.flock(f_probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    with open(sample, "rb") as f_probe2:
                        fcntl.flock(f_probe2.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        fcntl.flock(f_probe2.fileno(), fcntl.LOCK_UN)
            finally:
                with BUNDLE._FS_VOL_CAPS_GUARD:
                    BUNDLE._FS_VOL_CAPS_CACHE.clear()
                    BUNDLE._FS_VOL_CAPS_CACHE.update(saved_vol)
                with BUNDLE._FS_COARSE_TS_GUARD:
                    BUNDLE._FS_COARSE_TS_CACHE.clear()
                    BUNDLE._FS_COARSE_TS_CACHE.update(saved_ts)

    def test_v225_wave1b_plan_move_independent_case_and_unicode_normalization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            s1, s2, dst = root / "s1", root / "s2", root / "dst"
            for d in (s1, s2, dst):
                d.mkdir()
            (s1 / "Kit.txt").write_text("upper", encoding="utf-8")
            (s2 / "kit.txt").write_text("lower", encoding="utf-8")
            (s1 / "caf\u00e9.txt").write_text("nfc", encoding="utf-8")
            (s2 / "cafe\u0301.txt").write_text("nfd", encoding="utf-8")

            matrix = (
                (False, False, True, True),
                (True, False, False, False),
                (False, True, True, False),
                (True, True, False, False),
            )
            for ci, uni, expect_case_ok, expect_uni_ok in matrix:
                with (
                    mock.patch.object(BUNDLE, "_fs_dir_is_case_insensitive", return_value=ci),
                    mock.patch.object(BUNDLE, "_fs_dir_is_unicode_normalizing", return_value=uni),
                ):
                    ops_c, err_c = BUNDLE.plan_move_operations(root, dst, ["/s1/Kit.txt", "/s2/kit.txt"])
                    if expect_case_ok:
                        self.assertIsNone(err_c, f"ci={ci} uni={uni}")
                        self.assertEqual(len(ops_c), 2)
                    else:
                        self.assertEqual(ops_c, [], f"ci={ci} uni={uni}")
                        self.assertEqual(err_c[0], 409)

                    for order in (["/s1/caf\u00e9.txt", "/s2/cafe\u0301.txt"], ["/s2/cafe\u0301.txt", "/s1/caf\u00e9.txt"]):
                        ops_u, err_u = BUNDLE.plan_move_operations(root, dst, order)
                        if expect_uni_ok:
                            self.assertIsNone(err_u, f"ci={ci} uni={uni} order={order}")
                            self.assertEqual(len(ops_u), 2)
                        else:
                            self.assertEqual(ops_u, [], f"ci={ci} uni={uni} order={order}")
                            self.assertEqual(err_u[0], 409)

            # Existing NFD entry in destination blocks NFC incoming item when only unicode_normalizing=True
            (dst / "cafe\u0301.txt").write_text("existing-nfd", encoding="utf-8")
            with (
                mock.patch.object(BUNDLE, "_fs_dir_is_case_insensitive", return_value=False),
                mock.patch.object(BUNDLE, "_fs_dir_is_unicode_normalizing", return_value=True),
            ):
                ops_ex, err_ex = BUNDLE.plan_move_operations(root, dst, ["/s1/caf\u00e9.txt"])
                self.assertEqual(ops_ex, [])
                self.assertEqual(err_ex[0], 409)

    def test_v225_defect_02_volume_capabilities_unwritable_dir_must_not_leak_staging(self) -> None:
        # DEF-v2.2.5-02: get_volume_capabilities() creates nfc_probe via make_staging_path()
        # before trying to open lower_probe; if lower_probe open raises OSError (e.g., 0o555 dir),
        # early return skips unregister_staging_path(nfc_probe), leaking into _FS_ACTIVE_STAGING.
        with tempfile.TemporaryDirectory() as tmp:
            ro_dir = Path(tmp).resolve() / "ro"
            ro_dir.mkdir()
            os.chmod(ro_dir, 0o555)
            dev = ro_dir.stat().st_dev
            with BUNDLE._FS_VOL_CAPS_GUARD:
                saved_vol = dict(BUNDLE._FS_VOL_CAPS_CACHE)
                BUNDLE._FS_VOL_CAPS_CACHE.pop(dev, None)
            with BUNDLE._FS_STAGING_LOCK:
                before_staging = set(BUNDLE._FS_ACTIVE_STAGING)
            orig_open = os.open

            def _deny_lower_probe(path, flags, mode=0o777, *args, **kwargs):
                if ".tfb-tmp-ci-a-" in str(path):
                    raise PermissionError("simulated unwritable directory")
                return orig_open(path, flags, mode, *args, **kwargs)

            try:
                if os.geteuid() == 0:
                    with mock.patch.object(os, "open", side_effect=_deny_lower_probe):
                        BUNDLE.get_volume_capabilities(ro_dir)
                else:
                    BUNDLE.get_volume_capabilities(ro_dir)
                with BUNDLE._FS_STAGING_LOCK:
                    after_staging = set(BUNDLE._FS_ACTIVE_STAGING)
                leaked = sorted(after_staging - before_staging)
                self.assertEqual(leaked, [], f"get_volume_capabilities leaked staging registrations on unwritable dir: {leaked}")
            finally:
                with BUNDLE._FS_STAGING_LOCK:
                    BUNDLE._FS_ACTIVE_STAGING.intersection_update(before_staging)
                with BUNDLE._FS_VOL_CAPS_GUARD:
                    BUNDLE._FS_VOL_CAPS_CACHE.clear()
                    BUNDLE._FS_VOL_CAPS_CACHE.update(saved_vol)
                os.chmod(ro_dir, 0o755)

    def test_v225_wave2_c04_inode_staging_dir_fd_unlink_and_ancestor_refcounts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            gp = root / "gp"
            parent = gp / "parent"
            child_dir = parent / "sub"
            child_dir.mkdir(parents=True)
            staged = child_dir / ".tfb-tmp-test-c04"
            fd = os.open(str(staged), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, b"in-flight-bytes")
                st_f = os.fstat(fd)
            finally:
                os.close(fd)

            dir_fd = BUNDLE.open_dir_fd(child_dir)
            self.assertGreaterEqual(dir_fd, 0)
            try:
                ino_key = BUNDLE.register_staging_inode(staged, st_f)
                self.assertEqual(ino_key, (st_f.st_dev, st_f.st_ino))
                self.assertTrue(BUNDLE.is_active_staging_path(staged))

                # Rename parent and grandparent: inode registry keeps tracking active staging file
                parent_moved = gp / "parent_moved"
                os.rename(parent, parent_moved)
                gp_moved = root / "gp_moved"
                os.rename(gp, gp_moved)
                moved_staged = gp_moved / "parent_moved" / "sub" / staged.name
                self.assertTrue(BUNDLE.is_active_staging_path(moved_staged))

                # Unlink via dir_fd removes the owned staging file even after ancestor renames
                self.assertTrue(BUNDLE.unlink_staging_by_dir_fd(dir_fd, staged.name, ino_key, staged))
                self.assertFalse(moved_staged.exists())

                BUNDLE.unregister_staging_path(staged, ino_key)
                with BUNDLE._FS_STAGING_LOCK:
                    self.assertNotIn(ino_key, BUNDLE._FS_ACTIVE_STAGING_INODES)
                    self.assertNotIn(ino_key, BUNDLE._FS_STAGING_PATH_INODES.values())
                    self.assertNotIn(BUNDLE._fs_staging_key(staged), BUNDLE._FS_ACTIVE_STAGING)

                # If an unrelated user file replaces the same .tfb-tmp-* name (different inode), dir_fd refuses unlink
                user_file = gp_moved / "parent_moved" / "sub" / ".tfb-tmp-user-same"
                user_file.write_bytes(b"unrelated-user-data")
                wrong_ino = (st_f.st_dev, st_f.st_ino + 999999)
                self.assertFalse(BUNDLE.unlink_staging_by_dir_fd(dir_fd, user_file.name, wrong_ino, staged.parent / user_file.name))
                self.assertTrue(user_file.exists())
                self.assertEqual(user_file.read_bytes(), b"unrelated-user-data")
            finally:
                BUNDLE.close_fd_quiet(dir_fd)

            # Ancestor refcount tracking for nested path root/a/b/c (excludes root)
            a_dir = root / "a"
            b_dir = a_dir / "b"
            c_dir = b_dir / "c"
            c_dir.mkdir(parents=True)
            k1 = BUNDLE.track_active_upload_ancestors(root, c_dir)
            k2 = BUNDLE.track_active_upload_ancestors(root, b_dir)
            try:
                self.assertFalse(BUNDLE.has_active_upload_in_dir(root.stat()))
                self.assertTrue(BUNDLE.has_active_upload_in_dir(a_dir.stat()))
                self.assertTrue(BUNDLE.has_active_upload_in_dir(b_dir.stat()))
                self.assertTrue(BUNDLE.has_active_upload_in_dir(c_dir.stat()))

                BUNDLE.release_active_upload_ancestors(k1)
                k1 = []
                # Shared ancestors a, b stay guarded until k2 releases; leaf c is released
                self.assertTrue(BUNDLE.has_active_upload_in_dir(a_dir.stat()))
                self.assertTrue(BUNDLE.has_active_upload_in_dir(b_dir.stat()))
                self.assertFalse(BUNDLE.has_active_upload_in_dir(c_dir.stat()))

                BUNDLE.release_active_upload_ancestors(k2)
                k2 = []
                self.assertFalse(BUNDLE.has_active_upload_in_dir(a_dir.stat()))
                self.assertFalse(BUNDLE.has_active_upload_in_dir(b_dir.stat()))
                self.assertFalse(BUNDLE.has_active_upload_in_dir(c_dir.stat()))
            finally:
                BUNDLE.release_active_upload_ancestors(k1)
                BUNDLE.release_active_upload_ancestors(k2)

    def test_v225_wave2_a05_no_clobber_primitives_and_refusal(self) -> None:
        import ctypes
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()

            # 1. Native _fs_try_rename_noreplace: move when absent, EEXIST when present, False on ENOSYS/ENOTSUP
            s1 = root / "rn_s1.txt"
            d1 = root / "rn_d1.txt"
            s1.write_bytes(b"first")
            self.assertTrue(BUNDLE._fs_try_rename_noreplace(s1, d1))
            self.assertFalse(s1.exists())
            self.assertEqual(d1.read_bytes(), b"first")

            s2 = root / "rn_s2.txt"
            s2.write_bytes(b"second")
            with self.assertRaises(FileExistsError):
                BUNDLE._fs_try_rename_noreplace(s2, d1)
            self.assertEqual(d1.read_bytes(), b"first")
            self.assertEqual(s2.read_bytes(), b"second")

            for sim_errno in (errno.ENOSYS, errno.ENOTSUP):
                calls: list[tuple[int, int]] = []

                class _FakeLibc:
                    class _Fn:
                        argtypes = None
                        restype = None

                        def __call__(self, at1, p1, at2, p2, fl):
                            calls.append((at1, fl))
                            ctypes.set_errno(sim_errno)
                            return -1

                    renameat2 = _Fn()
                    renameatx_np = _Fn()

                with mock.patch.object(ctypes, "CDLL", return_value=_FakeLibc()):
                    self.assertFalse(BUNDLE._fs_try_rename_noreplace(s2, root / "rn_none.txt"))
                self.assertTrue(calls)

            # 2. Simulated Darwin renameatx_np(AT_FDCWD=-2, RENAME_EXCL=4)
            darwin_calls: list[tuple[int, int, int]] = []
            darwin_state = {"rc": 0, "err": 0}

            class _FakeDarwinFn:
                argtypes = None
                restype = None

                def __call__(self, at1, p1, at2, p2, fl):
                    darwin_calls.append((at1, at2, fl))
                    if darwin_state["rc"] != 0:
                        ctypes.set_errno(darwin_state["err"])
                    return darwin_state["rc"]

            class _FakeDarwinLibc:
                renameatx_np = _FakeDarwinFn()

            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch.object(ctypes, "CDLL", return_value=_FakeDarwinLibc()),
            ):
                self.assertTrue(BUNDLE._fs_try_rename_noreplace(s2, root / "dw_ok.txt"))
                darwin_state["rc"], darwin_state["err"] = -1, errno.EEXIST
                with self.assertRaises(FileExistsError):
                    BUNDLE._fs_try_rename_noreplace(s2, d1)
                darwin_state["rc"], darwin_state["err"] = -1, errno.ENOTSUP
                self.assertFalse(BUNDLE._fs_try_rename_noreplace(s2, root / "dw_unsup.txt"))
            self.assertEqual(darwin_calls, [(-2, -2, 4), (-2, -2, 4), (-2, -2, 4)])

            # 3. v2.3.2: publish_file_no_clobber falls back under dir lock to os.replace when linkless + rename-noreplace absent
            replace_calls: list[tuple[str, str]] = []
            real_replace = os.replace

            def _trap_replace(src_p, dst_p):
                replace_calls.append((str(src_p), str(dst_p)))
                return real_replace(src_p, dst_p)

            tmp_skip_absent = BUNDLE.make_staging_path(root)
            tmp_skip_absent.write_bytes(b"skip-absent")
            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "unsupported")),
                mock.patch.object(os, "replace", side_effect=_trap_replace),
            ):
                pub_absent = BUNDLE.publish_file_no_clobber(tmp_skip_absent, root / "absent.txt", conflict="skip")
            self.assertEqual(pub_absent, root / "absent.txt")
            self.assertFalse(tmp_skip_absent.exists())
            self.assertEqual((root / "absent.txt").read_bytes(), b"skip-absent")
            self.assertEqual(len(replace_calls), 1)
            replace_calls.clear()

            # Existing target under conflict="skip" still returns None cleanly and preserves existing file (zero os.replace)
            existing = root / "taken.txt"
            existing.write_bytes(b"winner")
            tmp_skip_hit = BUNDLE.make_staging_path(root)
            tmp_skip_hit.write_bytes(b"loser")
            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "unsupported")),
                mock.patch.object(os, "replace", side_effect=_trap_replace),
            ):
                self.assertIsNone(BUNDLE.publish_file_no_clobber(tmp_skip_hit, existing, conflict="skip"))
            self.assertFalse(tmp_skip_hit.exists())
            self.assertEqual(existing.read_bytes(), b"winner")
            self.assertEqual(replace_calls, [])

            # conflict="rename" advances to unused "taken (1).txt" via dir-locked fallback without clobbering existing
            tmp_ren = BUNDLE.make_staging_path(root)
            tmp_ren.write_bytes(b"ren-bytes")
            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "unsupported")),
                mock.patch.object(os, "replace", side_effect=_trap_replace),
            ):
                pub_ren = BUNDLE.publish_file_no_clobber(tmp_ren, existing, conflict="rename")
            self.assertEqual(pub_ren, root / "taken (1).txt")
            self.assertFalse(tmp_ren.exists())
            self.assertEqual(existing.read_bytes(), b"winner")
            self.assertEqual((root / "taken (1).txt").read_bytes(), b"ren-bytes")
            self.assertEqual(len(replace_calls), 1)

            # 4. rename_dir_no_clobber: ok, FileExistsError, and dir-locked fallback when rename-noreplace absent
            d_src = root / "d_src"
            d_src.mkdir()
            (d_src / "f.txt").write_bytes(b"dir")
            d_dst = root / "d_dst"
            BUNDLE.rename_dir_no_clobber(d_src, d_dst)
            self.assertFalse(d_src.exists())
            self.assertEqual((d_dst / "f.txt").read_bytes(), b"dir")
            d_src2 = root / "d_src2"
            d_src2.mkdir()
            (d_src2 / "g.txt").write_bytes(b"dir2")
            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False):
                with self.assertRaises(FileExistsError):
                    BUNDLE.rename_dir_no_clobber(d_src2, d_dst)
                self.assertTrue(d_src2.is_dir())
                self.assertEqual((d_dst / "f.txt").read_bytes(), b"dir")
                BUNDLE.rename_dir_no_clobber(d_src2, root / "d_unsup")
            self.assertFalse(d_src2.exists())
            self.assertEqual((root / "d_unsup" / "g.txt").read_bytes(), b"dir2")
            # 5. v2.3.2: move_entry_no_clobber on regular file falls back under dir lock when atomic primitives absent
            mv_f = root / "mv_nc.txt"
            mv_f.write_bytes(b"keep-me")
            mv_taken = root / "mv_nc_taken.txt"
            mv_taken.write_bytes(b"do-not-clobber")
            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "unsupported")),
            ):
                with self.assertRaises(FileExistsError):
                    BUNDLE.move_entry_no_clobber(mv_f, mv_taken)
                self.assertEqual(mv_f.read_bytes(), b"keep-me")
                self.assertEqual(mv_taken.read_bytes(), b"do-not-clobber")
                BUNDLE.move_entry_no_clobber(mv_f, root / "mv_nc_dst.txt")
            self.assertFalse(mv_f.exists())
            self.assertEqual((root / "mv_nc_dst.txt").read_bytes(), b"keep-me")

            # 6. v2.3.2: copy_tree_staged(..., allow_rename=False) falls back when target absent and refuses existing
            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False):
                with self.assertRaises(FileExistsError):
                    BUNDLE.copy_tree_staged(d_dst, root, "d_dst", allow_rename=False, strict_no_clobber=True)
                pub_cp = BUNDLE.copy_tree_staged(d_dst, root, "d_copy_strict", allow_rename=False, strict_no_clobber=True)
            self.assertEqual(pub_cp, root / "d_copy_strict")
            self.assertEqual((root / "d_copy_strict" / "f.txt").read_bytes(), b"dir")
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in root.iterdir()))

    def test_v225_wave2_c08_secondary_data_linux_and_darwin_unit(self) -> None:
        import ctypes
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "sec_src.txt"
            dst = root / "sec_dst.txt"
            src.write_bytes(b"main")
            dst.write_bytes(b"main")
            sym = root / "sec_sym"
            sym.symlink_to(src)

            # _fs_read_rsrc_fork must return None on a symlink without following it
            self.assertIsNone(BUNDLE._fs_read_rsrc_fork(sym))

            # Linux real user.* xattr round-trip, symlink exclusion, mismatch, and ENOTSUP error
            if sys.platform.startswith("linux") and hasattr(os, "setxattr"):
                os.setxattr(src, "user.tfb_text", b"hello-xattr")
                os.setxattr(src, "user.tfb_bin", b"\x00\x01\xff\xfe")
                os.setxattr(src, "user.tfb_empty", b"")
                sec = BUNDLE.read_secondary_data(src)
                self.assertEqual(
                    sec,
                    {
                        "user.tfb_text": b"hello-xattr",
                        "user.tfb_bin": b"\x00\x01\xff\xfe",
                        "user.tfb_empty": b"",
                    },
                )
                self.assertEqual(BUNDLE.read_secondary_data(sym), {})
                BUNDLE.write_and_verify_secondary_data(dst, sec, src)
                self.assertEqual(BUNDLE.read_secondary_data(dst), sec)

                # Read-back mismatch raises SecondaryDataUnsupportedError with exact failed_attrs
                dst_bad = root / "sec_bad.txt"
                dst_bad.write_bytes(b"main")
                with mock.patch.object(BUNDLE, "_fs_read_single_xattr", return_value=b"corrupt"):
                    with self.assertRaises(BUNDLE.SecondaryDataUnsupportedError) as ctx_mm:
                        BUNDLE.write_and_verify_secondary_data(dst_bad, {"user.tfb_text": b"expected"}, src)
                self.assertEqual(ctx_mm.exception.failed_attrs, ["user.tfb_text"])

                # ENOTSUP from os.setxattr raises SecondaryDataUnsupportedError
                dst_en = root / "sec_en.txt"
                dst_en.write_bytes(b"main")
                with mock.patch.object(os, "setxattr", side_effect=OSError(errno.ENOTSUP, "not supported")):
                    with self.assertRaises(BUNDLE.SecondaryDataUnsupportedError) as ctx_en:
                        BUNDLE.write_and_verify_secondary_data(dst_en, {"user.a": b"1", "user.b": b"2"}, src)
                self.assertEqual(sorted(ctx_en.exception.failed_attrs), ["user.a", "user.b"])

            # Simulated macOS Darwin xattr/resource-fork filtering and verification
            excluded_keys = (
                "com.apple.quarantine",
                "com.apple.provenance",
                "com.apple.macl",
                "com.apple.decmpfs",
                "com.apple.rootless",
                "com.apple.lastuseddate#PS",
                "com.apple.security.macl",
                "com.apple.system.test",
                "com.apple.acl.test",
                "com.apple.genstore.test",
            )
            fake_store: dict[bytes, bytes] = {
                b"com.apple.ResourceFork": b"fork-bytes-123",
                b"org.example.marker": b"keep-marker",
            }
            for ek in excluded_keys:
                fake_store[ek.encode("utf-8")] = b"excluded"
            written_darwin: dict[bytes, bytes] = {}
            darwin_ctrl = {"fail_set": False, "corrupt_rsrc_fork": False}

            class _FakeDarwinXattrLibc:
                def listxattr(self, _path_b, buf, size, _opts):
                    raw = b"\x00".join(fake_store.keys()) + b"\x00"
                    if buf is None or size == 0:
                        return len(raw)
                    ctypes.memmove(buf, raw, len(raw))
                    return len(raw)

                def getxattr(self, _path_b, name_b, buf, size, _pos, _opts):
                    data = written_darwin.get(name_b) if name_b in written_darwin else fake_store.get(name_b)
                    if data is None:
                        ctypes.set_errno(93)
                        return -1
                    if buf is None or size == 0:
                        return len(data)
                    ctypes.memmove(buf, data, len(data))
                    return len(data)

                def setxattr(self, _path_b, name_b, val_b, length, _pos, _opts):
                    if darwin_ctrl["fail_set"]:
                        ctypes.set_errno(errno.ENOTSUP)
                        return -1
                    written_darwin[name_b] = bytes(val_b[:length])
                    return 0

            def _fake_rsrc_read(p: Path):
                if p.is_symlink():
                    return None
                if darwin_ctrl["corrupt_rsrc_fork"]:
                    return b"mismatched-fork"
                return written_darwin.get(b"com.apple.ResourceFork")

            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch.object(BUNDLE, "_fs_darwin_libc", return_value=_FakeDarwinXattrLibc()),
                mock.patch.object(BUNDLE, "_fs_read_rsrc_fork", side_effect=_fake_rsrc_read),
            ):
                dw_sec = BUNDLE.read_secondary_data(src)
                self.assertEqual(
                    dw_sec,
                    {
                        "com.apple.ResourceFork": b"fork-bytes-123",
                        "org.example.marker": b"keep-marker",
                    },
                )
                for ek in excluded_keys:
                    self.assertNotIn(ek, dw_sec)

                BUNDLE.write_and_verify_secondary_data(dst, dw_sec, src)
                self.assertEqual(written_darwin[b"com.apple.ResourceFork"], b"fork-bytes-123")
                self.assertEqual(written_darwin[b"org.example.marker"], b"keep-marker")

                # Mismatched ..namedfork/rsrc read-back fails loudly
                darwin_ctrl["corrupt_rsrc_fork"] = True
                with self.assertRaises(BUNDLE.SecondaryDataUnsupportedError) as ctx_rf:
                    BUNDLE.write_and_verify_secondary_data(dst, {"com.apple.ResourceFork": b"fork-bytes-123"}, src)
                self.assertEqual(ctx_rf.exception.failed_attrs, ["com.apple.ResourceFork"])

                # setxattr returning -1 fails loudly for custom xattr
                darwin_ctrl["corrupt_rsrc_fork"] = False
                darwin_ctrl["fail_set"] = True
                with self.assertRaises(BUNDLE.SecondaryDataUnsupportedError) as ctx_ds:
                    BUNDLE.write_and_verify_secondary_data(dst, {"org.example.marker": b"keep-marker"}, src)
                self.assertEqual(ctx_ds.exception.failed_attrs, ["org.example.marker"])

    def test_v225_wave2_c02_and_a03_copy_verified_and_exdev_rmdir_unit(self) -> None:
        import shutil
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "orig.bin"
            src.write_bytes(b"A" * 8192)
            os.chmod(src, 0o640)
            old_ns = (1_700_000_000_000_000_000, 1_700_000_123_000_000_000)
            os.utime(src, ns=old_ns)
            has_xattr = sys.platform.startswith("linux") and hasattr(os, "setxattr")
            if has_xattr:
                os.setxattr(src, "user.copy_tag", b"v1")

            # 1. copy_file_verified happy path preserves bytes, mode, mtime, xattrs
            dst_ok = root / "copy_ok.bin"
            st_c, sha_c, sec_c, _ = BUNDLE.copy_file_verified(src, dst_ok, chunk_size=2048)
            self.assertEqual(dst_ok.read_bytes(), b"A" * 8192)
            self.assertEqual(dst_ok.stat().st_mode & 0o777, 0o640)
            self.assertEqual(dst_ok.stat().st_mtime_ns, old_ns[1])
            self.assertEqual(sha_c, hashlib.sha256(b"A" * 8192).hexdigest())
            if has_xattr:
                self.assertEqual(sec_c, {"user.copy_tag": b"v1"})
                self.assertEqual(os.getxattr(dst_ok, "user.copy_tag"), b"v1")

            # 2. expected_st mismatch before open raises CopyCoherenceError with zero dst residue
            src_other = root / "other.bin"
            src_other.write_bytes(b"B" * 8192)
            dst_exp = root / "copy_exp.bin"
            with self.assertRaises(BUNDLE.CopyCoherenceError):
                BUNDLE.copy_file_verified(src, dst_exp, expected_st=src_other.lstat())
            self.assertFalse(dst_exp.exists())

            # 3. Forced mid-copy rewrite, truncate, and append raise CopyCoherenceError (max_retries=0)
            real_copyobj = shutil.copyfileobj
            for pattern, mutator in (
                ("rewrite", lambda p: p.write_bytes(b"B" * 8192)),
                ("truncate", lambda p: p.write_bytes(b"A" * 1024)),
                ("append", lambda p: p.write_bytes(b"A" * 8192 + b"Z" * 512)),
            ):
                p_src = root / f"mut_{pattern}.bin"
                p_src.write_bytes(b"A" * 8192)
                p_dst = root / f"mut_{pattern}_dst.bin"

                def _mutate_mid_copy(inp, out, length=16384, _p=p_src, _m=mutator):
                    out.write(inp.read(1024))
                    _m(_p)
                    return real_copyobj(inp, out, length=length)

                with mock.patch.object(shutil, "copyfileobj", side_effect=_mutate_mid_copy):
                    with self.assertRaises(BUNDLE.CopyCoherenceError, msg=pattern):
                        BUNDLE.copy_file_verified(p_src, p_dst, chunk_size=2048, max_retries=0)
                self.assertFalse(p_dst.exists(), pattern)

            # 4. max_retries=1 succeeds cleanly after a one-shot rewrite
            p_retry = root / "retry.bin"
            p_retry.write_bytes(b"A" * 8192)
            p_retry_dst = root / "retry_dst.bin"
            retry_mtime_ns = 1_700_005_000_000_000_000
            fired = {"done": False}

            def _rewrite_once(inp, out, length=16384):
                out.write(inp.read(1024))
                if not fired["done"]:
                    fired["done"] = True
                    p_retry.write_bytes(b"B" * 8192)
                    os.utime(p_retry, ns=(retry_mtime_ns, retry_mtime_ns))
                return real_copyobj(inp, out, length=length)

            with mock.patch.object(shutil, "copyfileobj", side_effect=_rewrite_once):
                BUNDLE.copy_file_verified(p_retry, p_retry_dst, chunk_size=2048, max_retries=1)
            self.assertTrue(fired["done"])
            self.assertEqual(p_retry_dst.read_bytes(), b"B" * 8192)
            self.assertEqual(p_retry_dst.stat().st_mtime_ns, retry_mtime_ns)

            # 5. Coarse-timestamp 2nd-pass SHA-256 catches same-size write with unchanged stat signature
            p_coarse = root / "coarse.bin"
            p_coarse.write_bytes(b"A" * 4096)
            p_coarse_dst = root / "coarse_dst.bin"
            pinned_sig = BUNDLE._fs_stat_sig(p_coarse.lstat())

            def _coarse_rewrite(inp, out, length=16384):
                out.write(inp.read(1024))
                with open(p_coarse, "r+b") as rw:
                    rw.seek(0)
                    rw.write(b"X" * 16)
                return real_copyobj(inp, out, length=length)

            with (
                mock.patch.object(BUNDLE, "_fs_is_coarse_timestamp_dev", return_value=True),
                mock.patch.object(BUNDLE, "_fs_stat_sig", return_value=pinned_sig),
                mock.patch.object(shutil, "copyfileobj", side_effect=_coarse_rewrite),
            ):
                with self.assertRaises(BUNDLE.CopyCoherenceError):
                    BUNDLE.copy_file_verified(p_coarse, p_coarse_dst, chunk_size=1024, max_retries=0)
            self.assertFalse(p_coarse_dst.exists())

            # 6. Secondary-data drift mid-copy triggers CopyCoherenceError
            if has_xattr:
                p_xdrift = root / "xdrift.bin"
                p_xdrift.write_bytes(b"A" * 4096)
                os.setxattr(p_xdrift, "user.marker", b"before")
                p_xdrift_dst = root / "xdrift_dst.bin"

                def _drift_xattr(inp, out, length=16384):
                    os.setxattr(p_xdrift, "user.marker", b"after")
                    return real_copyobj(inp, out, length=length)

                with mock.patch.object(shutil, "copyfileobj", side_effect=_drift_xattr):
                    with self.assertRaises(BUNDLE.CopyCoherenceError):
                        BUNDLE.copy_file_verified(p_xdrift, p_xdrift_dst, chunk_size=1024, max_retries=0)
                self.assertFalse(p_xdrift_dst.exists())

            # 7. move_entry_exdev_verified: zero shutil.rmtree(src), happy paths, late child, leaf mutation, symlink retarget
            real_rmtree = shutil.rmtree
            ex_dst = root / "ex_dst"
            ex_dst.mkdir()

            def _forbid_src_rmtree(src_root: Path):
                sr_abs = os.path.abspath(str(src_root))

                def _guard(path_obj, *args, **kwargs):
                    p_abs = os.path.abspath(str(path_obj))
                    if p_abs == sr_abs or p_abs.startswith(sr_abs + os.sep):
                        raise AssertionError(f"shutil.rmtree must not be called on src: {path_obj}")
                    return real_rmtree(path_obj, *args, **kwargs)

                return _guard

            # 7a. Happy path: file, symlink, nested dir (with xattr + mtime)
            ex_f = root / "ex_f.bin"
            ex_f.write_bytes(b"file-ex")
            os.utime(ex_f, ns=old_ns)
            if has_xattr:
                os.setxattr(ex_f, "user.ex", b"keep-f")
            with mock.patch.object(shutil, "rmtree", side_effect=_forbid_src_rmtree(ex_f)):
                BUNDLE.move_entry_exdev_verified(ex_f, ex_dst / "ex_f.bin")
            self.assertFalse(ex_f.exists())
            self.assertEqual((ex_dst / "ex_f.bin").read_bytes(), b"file-ex")
            self.assertEqual((ex_dst / "ex_f.bin").stat().st_mtime_ns, old_ns[1])
            if has_xattr:
                self.assertEqual(os.getxattr(ex_dst / "ex_f.bin", "user.ex"), b"keep-f")

            ex_s = root / "ex_s"
            ex_s.symlink_to("target-1")
            with mock.patch.object(shutil, "rmtree", side_effect=_forbid_src_rmtree(ex_s)):
                BUNDLE.move_entry_exdev_verified(ex_s, ex_dst / "ex_s")
            self.assertFalse(ex_s.is_symlink())
            self.assertEqual(os.readlink(ex_dst / "ex_s"), "target-1")

            ex_d = root / "ex_d"
            (ex_d / "sub").mkdir(parents=True)
            (ex_d / "sub" / "nested.txt").write_bytes(b"nested-data")
            (ex_d / "lnk").symlink_to("sub/nested.txt")
            os.utime(ex_d / "sub" / "nested.txt", ns=old_ns)
            if has_xattr:
                os.setxattr(ex_d / "sub" / "nested.txt", "user.ex", b"keep-n")
            with mock.patch.object(shutil, "rmtree", side_effect=_forbid_src_rmtree(ex_d)):
                BUNDLE.move_entry_exdev_verified(ex_d, ex_dst / "ex_d")
            self.assertFalse(ex_d.exists())
            self.assertEqual((ex_dst / "ex_d" / "sub" / "nested.txt").read_bytes(), b"nested-data")
            self.assertEqual(os.readlink(ex_dst / "ex_d" / "lnk"), "sub/nested.txt")
            if has_xattr:
                self.assertEqual(os.getxattr(ex_dst / "ex_d" / "sub" / "nested.txt", "user.ex"), b"keep-n")

            # 7b. Late child added inside src/sub after copy -> retained_sources contains it & file intact
            d_late = root / "d_late"
            (d_late / "sub").mkdir(parents=True)
            (d_late / "sub" / "initial.txt").write_bytes(b"init")
            real_copy_staged = BUNDLE._fs_copy_tree_staged_with_manifest

            def _add_late_child(*args, **kwargs):
                res = real_copy_staged(*args, **kwargs)
                (d_late / "sub" / "late.jpg").write_bytes(b"LATE-CHILD")
                return res

            with (
                mock.patch.object(shutil, "rmtree", side_effect=_forbid_src_rmtree(d_late)),
                mock.patch.object(BUNDLE, "_fs_copy_tree_staged_with_manifest", side_effect=_add_late_child),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_late:
                    BUNDLE.move_entry_exdev_verified(d_late, ex_dst / "d_late")
            self.assertEqual((d_late / "sub" / "late.jpg").read_bytes(), b"LATE-CHILD")
            self.assertTrue(any("late.jpg" in p for p in ctx_late.exception.retained_sources), ctx_late.exception.retained_sources)
            self.assertEqual((ex_dst / "d_late" / "sub" / "initial.txt").read_bytes(), b"init")

            # 7c. Leaf file mutated after copy before unlink -> modified leaf retained
            d_mut = root / "d_mut"
            d_mut.mkdir()
            mut_leaf = d_mut / "leaf.txt"
            mut_leaf.write_bytes(b"before-mut")

            def _mutate_leaf_after_copy(*args, **kwargs):
                res = real_copy_staged(*args, **kwargs)
                mut_leaf.write_bytes(b"after-mut-keep")
                return res

            with (
                mock.patch.object(shutil, "rmtree", side_effect=_forbid_src_rmtree(d_mut)),
                mock.patch.object(BUNDLE, "_fs_copy_tree_staged_with_manifest", side_effect=_mutate_leaf_after_copy),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_mut:
                    BUNDLE.move_entry_exdev_verified(d_mut, ex_dst / "d_mut")
            self.assertEqual(mut_leaf.read_bytes(), b"after-mut-keep")
            self.assertTrue(any("leaf.txt" in p for p in ctx_mut.exception.retained_sources), ctx_mut.exception.retained_sources)

            # 7d. Symlink retargeted after copy before unlink -> retargeted symlink retained
            s_retgt = root / "s_retgt"
            s_retgt.symlink_to("orig-target")
            real_symlink = os.symlink

            def _retarget_after_copy(tgt, dst_p):
                real_symlink(tgt, dst_p)
                if Path(dst_p) == ex_dst / "s_retgt":
                    s_retgt.unlink()
                    real_symlink("new-target", s_retgt)

            with (
                mock.patch.object(shutil, "rmtree", side_effect=_forbid_src_rmtree(s_retgt)),
                mock.patch.object(os, "symlink", side_effect=_retarget_after_copy),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_sym:
                    BUNDLE.move_entry_exdev_verified(s_retgt, ex_dst / "s_retgt")
            self.assertTrue(s_retgt.is_symlink())
            self.assertEqual(os.readlink(s_retgt), "new-target")
            self.assertEqual(os.readlink(ex_dst / "s_retgt"), "orig-target")
            self.assertTrue(any("s_retgt" in p for p in ctx_sym.exception.retained_sources), ctx_sym.exception.retained_sources)

    def test_v225_wave2_defect_c08_readonly_mode_file_with_xattr_save_copy_exdev_move(self) -> None:
        # DEF-v2.2.5-01: os.fchmod(0o444) before write_and_verify_secondary_data() causes EACCES on
        # user.* xattrs / resource forks, falsely raising SecondaryDataUnsupportedError / HTTP 409.
        import http.client
        import json
        import sys
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            has_linux_xattr = sys.platform.startswith("linux") and hasattr(os, "setxattr")
            has_darwin_xattr = sys.platform == "darwin"

            src_copy = root / "ro_copy.txt"
            src_copy.write_bytes(b"readonly-copy-data")
            src_ex = root / "ro_exdev.txt"
            src_ex.write_bytes(b"readonly-exdev-data")
            src_http = root / "ro_http.txt"
            src_http.write_bytes(b"readonly-http-data")

            if has_linux_xattr:
                for p in (src_copy, src_ex, src_http):
                    os.setxattr(p, "user.marker", b"keep-ro")
            elif has_darwin_xattr:
                for p in (src_copy, src_ex, src_http):
                    BUNDLE.write_and_verify_secondary_data(p, {"org.example.marker": b"keep-ro"}, p)

            for p in (src_copy, src_ex, src_http):
                os.chmod(p, 0o444)

            expected_sec = BUNDLE.read_secondary_data(src_copy)
            self.assertTrue(expected_sec, "expected fixture to carry a real secondary attribute")

            # 1. copy_file_verified on 0o444 file with xattr
            dst_copy = root / "ro_copy_out.txt"
            BUNDLE.copy_file_verified(src_copy, dst_copy)
            self.assertEqual(dst_copy.read_bytes(), b"readonly-copy-data")
            self.assertEqual(dst_copy.stat().st_mode & 0o777, 0o444)
            self.assertEqual(BUNDLE.read_secondary_data(dst_copy), expected_sec)

            # 2. move_entry_exdev_verified on 0o444 file with xattr (use /dev/shm when distinct st_dev)
            shm_base = Path("/dev/shm")
            use_shm = shm_base.is_dir() and os.access(shm_base, os.W_OK) and shm_base.stat().st_dev != root.stat().st_dev
            with tempfile.TemporaryDirectory(dir=str(shm_base if use_shm else root)) as ex_tmp:
                ex_dst = Path(ex_tmp).resolve() / "ro_exdev_out.txt"
                BUNDLE.move_entry_exdev_verified(src_ex, ex_dst)
                self.assertFalse(src_ex.exists())
                self.assertEqual(ex_dst.read_bytes(), b"readonly-exdev-data")
                self.assertEqual(ex_dst.stat().st_mode & 0o777, 0o444)
                self.assertEqual(BUNDLE.read_secondary_data(ex_dst), expected_sec)

            # 3. HTTP POST /_tfb/api/copy and POST /_tfb/api/save on 0o444 file with xattr
            dst_dir = root / "dst"
            dst_dir.mkdir()
            cfg = BUNDLE.ServerConfig(
                root=root,
                bind="127.0.0.1",
                port=0,
                read_only=False,
                token=None,
                follow_symlinks=False,
                ws_ping_interval=0.0,
            )
            srv = BUNDLE.ReusableTCPServer(("127.0.0.1", 0), BUNDLE.FileBrowserHandler, config=cfg)
            thr = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thr.start()
            host, port = srv.server_address[:2]

            def _http(method: str, path: str, body=None):
                conn = http.client.HTTPConnection(host, port, timeout=10)
                try:
                    payload = json.dumps(body).encode("utf-8") if isinstance(body, dict) else None
                    hdrs = {"Content-Type": "application/json"} if payload is not None else {}
                    if method == "POST":
                        hdrs["X-TFB-Action"] = "1"
                    conn.request(method, path, body=payload, headers=hdrs)
                    resp = conn.getresponse()
                    return resp.status, json.loads(resp.read().decode("utf-8"))
                finally:
                    conn.close()

            try:
                st_l, d_l = _http("GET", "/_tfb/api/list?path=/")
                self.assertEqual(st_l, 200)
                ent = next(e for e in d_l["entries"] if e["name"] == "ro_http.txt")
                dst_id = BUNDLE.make_dir_id(dst_dir)

                st_cp, b_cp = _http(
                    "POST",
                    "/_tfb/api/copy",
                    {
                        "sources": ["/ro_http.txt"],
                        "destination": "/dst",
                        "expected": {"/ro_http.txt": {"kind": ent["kind"], "rev": ent["rev"]}},
                        "expected_dest_id": dst_id,
                    },
                )
                self.assertEqual(st_cp, 200, b_cp)
                self.assertEqual((dst_dir / "ro_http.txt").stat().st_mode & 0o777, 0o444)
                self.assertEqual(BUNDLE.read_secondary_data(dst_dir / "ro_http.txt"), expected_sec)

                st_ed, d_ed = _http("GET", "/_tfb/api/text?path=/ro_http.txt&mode=edit")
                self.assertEqual(st_ed, 200, d_ed)
                st_sv, b_sv = _http(
                    "POST",
                    "/_tfb/api/save",
                    {"path": "/ro_http.txt", "content": "updated-ro", "expected_rev": d_ed["rev"]},
                )
                self.assertEqual(st_sv, 200, b_sv)
                self.assertEqual(src_http.read_bytes(), b"updated-ro")
                self.assertEqual(src_http.stat().st_mode & 0o777, 0o444)
                self.assertEqual(BUNDLE.read_secondary_data(src_http), expected_sec)
            finally:
                srv.shutdown()
                srv.server_close()
                thr.join(timeout=2)

    def test_v225_wave2d_strict_copy_tree_exdev_propagate_and_rmdir_only_lock(self) -> None:
        import ctypes
        import inspect
        import shutil
        import sys
        import types

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src_f = root / "ex_src.txt"
            dst_f = root / "ex_dst.txt"
            src_f.write_bytes(b"exdev-propagate")

            # 1. _fs_try_rename_noreplace propagates EXDEV directly on Linux & macOS; False only when unsupported
            for plat, fn_attr, expected_args in (
                ("linux", "renameat2", (-100, -100, 1)),
                ("darwin", "renameatx_np", (-2, -2, 4)),
            ):
                calls: list[tuple[int, int, int]] = []
                state = {"rc": -1, "err": errno.EXDEV}

                class _Fn:
                    argtypes = None
                    restype = None

                    def __call__(self, at1, _p1, at2, _p2, fl):
                        calls.append((at1, at2, fl))
                        if state["rc"] != 0:
                            ctypes.set_errno(state["err"])
                        return state["rc"]

                fake_libc = types.SimpleNamespace(**{fn_attr: _Fn()})
                with (
                    mock.patch.object(sys, "platform", plat),
                    mock.patch.object(ctypes, "CDLL", return_value=fake_libc),
                ):
                    with self.assertRaises(OSError) as ctx_ex:
                        BUNDLE._fs_try_rename_noreplace(src_f, dst_f)
                    self.assertEqual(ctx_ex.exception.errno, errno.EXDEV, plat)
                    self.assertEqual(src_f.read_bytes(), b"exdev-propagate")

                    state["err"] = errno.EEXIST
                    with self.assertRaises(FileExistsError):
                        BUNDLE._fs_try_rename_noreplace(src_f, dst_f)

                    unsup_errnos = (
                        errno.ENOSYS,
                        errno.EINVAL,
                        getattr(errno, "ENOTSUP", errno.EINVAL),
                        getattr(errno, "EOPNOTSUPP", errno.EINVAL),
                    )
                    for u_err in unsup_errnos:
                        state["err"] = u_err
                        self.assertFalse(BUNDLE._fs_try_rename_noreplace(src_f, dst_f), f"{plat} errno={u_err}")
                self.assertTrue(calls)
                self.assertTrue(all(c == expected_args for c in calls), calls)

            with mock.patch.object(sys, "platform", "win32"):
                self.assertFalse(BUNDLE._fs_try_rename_noreplace(src_f, dst_f))

            # 2. copy_tree_staged & _fs_copy_tree_staged_with_manifest default strict_no_clobber=True and remove os.rename fallback
            for fn in (BUNDLE.copy_tree_staged, BUNDLE._fs_copy_tree_staged_with_manifest):
                param = inspect.signature(fn).parameters.get("strict_no_clobber")
                self.assertIsNotNone(param, f"{fn.__name__} missing strict_no_clobber")
                self.assertEqual(param.kind, inspect.Parameter.KEYWORD_ONLY)
                self.assertIs(param.default, True)

            d_src = root / "strict_src"
            d_src.mkdir()
            (d_src / "a.txt").write_bytes(b"strict-copy-data")
            real_rename = os.rename

            def _trap_rename(s, d):
                raise AssertionError(f"os.rename fallback must not be called: {s} -> {d}")

            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False):
                pub_ren = BUNDLE.copy_tree_staged(d_src, root, "def_ren", allow_rename=True)
                self.assertEqual(pub_ren, root / "def_ren")
                pub_noren = BUNDLE.copy_tree_staged(d_src, root, "def_noren", allow_rename=False)
                self.assertEqual(pub_noren, root / "def_noren")
                pub_exp_ren = BUNDLE.copy_tree_staged(d_src, root, "exp_false_ren", allow_rename=True, strict_no_clobber=False)
                self.assertEqual(pub_exp_ren, root / "exp_false_ren")
                pub_exp_noren = BUNDLE.copy_tree_staged(d_src, root, "exp_false_noren", allow_rename=False, strict_no_clobber=False)
                self.assertEqual(pub_exp_noren, root / "exp_false_noren")
                pub_priv, _m, _dp = BUNDLE._fs_copy_tree_staged_with_manifest(d_src, root, "priv_false", allow_rename=False, strict_no_clobber=False)
                self.assertEqual(pub_priv, root / "priv_false")

                # Broken symlink occupying destination preserves link and raises FileExistsError / advances rename candidate
                broken = root / "broken_slot"
                broken.symlink_to(root / "does_not_exist")
                with self.assertRaises(FileExistsError):
                    BUNDLE.copy_tree_staged(d_src, root, "broken_slot", allow_rename=False)
                pub_adv = BUNDLE.copy_tree_staged(d_src, root, "broken_slot", allow_rename=True)
                self.assertEqual(pub_adv, root / "broken_slot (1)")
                self.assertTrue(broken.is_symlink())
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in root.iterdir()))

            # 3. _fs_move_exdev_no_clobber unconditionally uses rmdir-only cleanup even on same st_dev
            ex_dst = root / "ex_same_dev_dst"
            ex_dst.mkdir()
            real_rmtree = shutil.rmtree
            real_copy_staged = BUNDLE._fs_copy_tree_staged_with_manifest

            def _guard_src_rmtree(src_root: Path):
                sr_abs = os.path.abspath(str(src_root))

                def _fn(path_obj, *args, **kwargs):
                    p_abs = os.path.abspath(str(path_obj))
                    if p_abs == sr_abs or p_abs.startswith(sr_abs + os.sep):
                        raise AssertionError(f"shutil.rmtree must not be called on src: {path_obj}")
                    return real_rmtree(path_obj, *args, **kwargs)

                return _fn

            d_ok = root / "same_dev_ok"
            (d_ok / "sub").mkdir(parents=True)
            (d_ok / "sub" / "f.txt").write_bytes(b"ok-same-dev")
            with mock.patch.object(shutil, "rmtree", side_effect=_guard_src_rmtree(d_ok)):
                BUNDLE._fs_move_exdev_no_clobber(d_ok, ex_dst / "same_dev_ok")
            self.assertFalse(d_ok.exists())
            self.assertEqual((ex_dst / "same_dev_ok" / "sub" / "f.txt").read_bytes(), b"ok-same-dev")

            d_late = root / "same_dev_late"
            d_late.mkdir()
            (d_late / "init.txt").write_bytes(b"init-bytes")

            def _inject_late(*args, **kwargs):
                res = real_copy_staged(*args, **kwargs)
                (d_late / "late.jpg").write_bytes(b"LATE-SAME-DEV")
                return res

            with (
                mock.patch.object(shutil, "rmtree", side_effect=_guard_src_rmtree(d_late)),
                mock.patch.object(BUNDLE, "_fs_copy_tree_staged_with_manifest", side_effect=_inject_late),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_late:
                    BUNDLE._fs_move_exdev_no_clobber(d_late, ex_dst / "same_dev_late")
            self.assertEqual((d_late / "late.jpg").read_bytes(), b"LATE-SAME-DEV")
            self.assertTrue(any("late.jpg" in p for p in ctx_late.exception.retained_sources), ctx_late.exception.retained_sources)
            self.assertEqual((ex_dst / "same_dev_late" / "init.txt").read_bytes(), b"init-bytes")

            d_mut = root / "same_dev_mut"
            d_mut.mkdir()
            mut_leaf = d_mut / "leaf.txt"
            mut_leaf.write_bytes(b"before")

            def _inject_mut(*args, **kwargs):
                res = real_copy_staged(*args, **kwargs)
                mut_leaf.write_bytes(b"after-keep")
                return res

            with (
                mock.patch.object(shutil, "rmtree", side_effect=_guard_src_rmtree(d_mut)),
                mock.patch.object(BUNDLE, "_fs_copy_tree_staged_with_manifest", side_effect=_inject_mut),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_mut:
                    BUNDLE._fs_move_exdev_no_clobber(d_mut, ex_dst / "same_dev_mut")
            self.assertEqual(mut_leaf.read_bytes(), b"after-keep")
            self.assertTrue(any("leaf.txt" in p for p in ctx_mut.exception.retained_sources), ctx_mut.exception.retained_sources)

            d_nc = root / "same_dev_nc"
            d_nc.mkdir()
            (d_nc / "k.txt").write_bytes(b"keep-nc")
            d_nc_taken = ex_dst / "same_dev_nc_taken"
            d_nc_taken.mkdir()
            (d_nc_taken / "orig.txt").write_bytes(b"stay-taken")
            with mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False):
                with self.assertRaises(FileExistsError):
                    BUNDLE._fs_move_exdev_no_clobber(d_nc, d_nc_taken)
                self.assertEqual((d_nc / "k.txt").read_bytes(), b"keep-nc")
                self.assertEqual((d_nc_taken / "orig.txt").read_bytes(), b"stay-taken")
                BUNDLE._fs_move_exdev_no_clobber(d_nc, ex_dst / "same_dev_nc")
            self.assertFalse(d_nc.exists())
            self.assertEqual((ex_dst / "same_dev_nc" / "k.txt").read_bytes(), b"keep-nc")
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in ex_dst.iterdir()))

            # 4. move_entry_no_clobber direct EXDEV & distinct-st_dev routing + error propagation outside try/except
            real_try_rn = BUNDLE._fs_try_rename_noreplace
            real_link = os.link
            mv_f = root / "rt_file.txt"
            mv_f.write_bytes(b"rt-f")
            mv_d = root / "rt_dir"
            mv_d.mkdir()
            (mv_d / "inner.txt").write_bytes(b"rt-d")
            mv_s = root / "rt_sym"
            mv_s.symlink_to("rt-target")

            for src_obj, dst_name, label in (
                (mv_f, "rt_file.txt", "file"),
                (mv_d, "rt_dir", "dir"),
                (mv_s, "rt_sym", "symlink"),
            ):
                s_abs = os.path.abspath(str(src_obj))

                def _exdev_on_src(s: Path, d: Path, _sa=s_abs) -> bool:
                    if os.path.abspath(str(s)) == _sa:
                        raise OSError(errno.EXDEV, "cross-device")
                    return real_try_rn(s, d)

                def _trap_link_src(s, d, _sa=s_abs):
                    if os.path.abspath(str(s)) == _sa:
                        raise AssertionError(f"os.link must not be called on {label}")
                    return real_link(s, d)

                def _trap_rn_src(s, d, _sa=s_abs):
                    if os.path.abspath(str(s)) == _sa:
                        raise AssertionError(f"os.rename must not be called on {label}")
                    return real_rename(s, d)

                with (
                    mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=_exdev_on_src),
                    mock.patch.object(os, "link", side_effect=_trap_link_src),
                    mock.patch.object(os, "rename", side_effect=_trap_rn_src),
                    mock.patch.object(shutil, "rmtree", side_effect=_guard_src_rmtree(src_obj)),
                ):
                    BUNDLE.move_entry_no_clobber(src_obj, ex_dst / dst_name)
                self.assertFalse(src_obj.exists() or src_obj.is_symlink(), label)
            self.assertEqual((ex_dst / "rt_file.txt").read_bytes(), b"rt-f")
            self.assertEqual((ex_dst / "rt_dir" / "inner.txt").read_bytes(), b"rt-d")
            self.assertEqual(os.readlink(ex_dst / "rt_sym"), "rt-target")

            # Non-EXDEV OSError from _fs_try_rename_noreplace propagates without invoking _fs_move_exdev_no_clobber
            eacces_src = root / "eacces.txt"
            eacces_src.write_bytes(b"stay")
            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", side_effect=PermissionError(errno.EACCES, "denied")),
                mock.patch.object(BUNDLE, "_fs_move_exdev_no_clobber", side_effect=AssertionError("must not call exdev")),
            ):
                with self.assertRaises(PermissionError):
                    BUNDLE.move_entry_no_clobber(eacces_src, ex_dst / "eacces.txt")
            self.assertEqual(eacces_src.read_bytes(), b"stay")

            # Distinct st_dev when _fs_try_rename_noreplace returns False routes dir & symlink outside try/except OSError
            real_lstat = Path.lstat
            for is_dir in (True, False):
                xd_src = root / ("xd_dir" if is_dir else "xd_sym")
                if is_dir:
                    xd_src.mkdir()
                else:
                    xd_src.symlink_to("xd-tgt")
                xd_dst = ex_dst / xd_src.name

                def _fake_lstat(self_p: Path, _target=xd_src):
                    st = real_lstat(self_p)
                    if self_p == _target:
                        attrs = {k: getattr(st, k) for k in dir(st) if k.startswith("st_")}
                        attrs["st_dev"] = st.st_dev + 99999
                        return types.SimpleNamespace(**attrs)
                    return st

                with (
                    mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                    mock.patch.object(Path, "lstat", _fake_lstat),
                    mock.patch.object(os, "rename", side_effect=_trap_rename),
                    mock.patch.object(BUNDLE, "_fs_move_exdev_no_clobber") as mock_exdev,
                ):
                    BUNDLE.move_entry_no_clobber(xd_src, xd_dst)
                    mock_exdev.assert_called_once_with(xd_src, xd_dst)

                # Errors raised by _fs_move_exdev_no_clobber MUST propagate (never swallowed by st_dev guard)
                for err_obj in (
                    OSError(errno.ENOSPC, "disk full"),
                    BUNDLE.NoClobberUnsupportedError("no-clobber"),
                    BUNDLE.CrossDevicePartialMoveError(xd_src, xd_dst, "partial", retained_sources=[str(xd_src)]),
                ):
                    with (
                        mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                        mock.patch.object(Path, "lstat", _fake_lstat),
                        mock.patch.object(os, "rename", side_effect=_trap_rename),
                        mock.patch.object(BUNDLE, "_fs_move_exdev_no_clobber", side_effect=err_obj),
                    ):
                        with self.assertRaises(type(err_obj)):
                            BUNDLE.move_entry_no_clobber(xd_src, xd_dst)

    def test_v225_wave3_move_entry_no_clobber_removes_same_dev_os_rename_fallback(self) -> None:
        import ast
        from tfb import fs as tfb_fs

        # v2.3.2: os.rename fallback is permitted ONLY inside the dir-locked non-atomic mount fallback functions.
        fs_src_text = (REPO_ROOT / "src" / "tfb" / "fs.py").read_text(encoding="utf-8")
        tree = ast.parse(fs_src_text)
        allowed_funcs = {"_fs_copy_tree_staged_with_manifest", "rename_dir_no_clobber", "move_entry_no_clobber"}
        unexpected_os_rename: list[tuple[str, int]] = []
        for fn in tree.body:
            if isinstance(fn, ast.FunctionDef):
                for node in ast.walk(fn):
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id == "os"
                        and node.func.attr == "rename"
                        and fn.name not in allowed_funcs
                    ):
                        unexpected_os_rename.append((fn.name, node.lineno))
        self.assertEqual(unexpected_os_rename, [], f"unexpected os.rename() calls in src/tfb/fs.py: {unexpected_os_rename}")

        base_dir = "/dev/shm" if (Path("/dev/shm").is_dir() and os.access("/dev/shm", os.W_OK)) else None
        for label, mod in (("bundle", BUNDLE), ("modular", tfb_fs)):
            with tempfile.TemporaryDirectory(dir=base_dir) as tmp:
                root = Path(tmp).resolve()
                # Same-device directory: refuses existing occupant, falls back on absent target
                d_src = root / "d_src"
                d_src.mkdir()
                (d_src / "inside.txt").write_bytes(b"keep-dir")
                d_dst_absent = root / "d_dst_absent"
                d_dst_exists = root / "d_dst_exists"
                d_dst_exists.mkdir()
                (d_dst_exists / "stay.txt").write_bytes(b"stay-dir")
                with mock.patch.object(mod, "_fs_try_rename_noreplace", return_value=False):
                    with self.assertRaises(FileExistsError):
                        mod.move_entry_no_clobber(d_src, d_dst_exists)
                    self.assertTrue(d_src.is_dir(), label)
                    self.assertEqual((d_dst_exists / "stay.txt").read_bytes(), b"stay-dir", label)
                    mod.move_entry_no_clobber(d_src, d_dst_absent)
                    self.assertFalse(d_src.exists(), label)
                    self.assertEqual((d_dst_absent / "inside.txt").read_bytes(), b"keep-dir", label)

                # Same-device symlink: refuses existing occupant, falls back on absent target
                target_f = root / "target.txt"
                target_f.write_bytes(b"target-bytes")
                sym_src = root / "sym_src"
                sym_src.symlink_to("target.txt")
                sym_dst_absent = root / "sym_dst_absent"
                sym_dst_exists = root / "sym_dst_exists"
                sym_dst_exists.write_bytes(b"existing-occupant")
                self.assertEqual(sym_src.lstat().st_dev, sym_dst_absent.parent.stat().st_dev, f"{label}: expected single st_dev dir")
                with mock.patch.object(mod, "_fs_try_rename_noreplace", return_value=False):
                    with self.assertRaises(FileExistsError):
                        mod.move_entry_no_clobber(sym_src, sym_dst_exists)
                    self.assertTrue(sym_src.is_symlink(), label)
                    self.assertEqual(sym_dst_exists.read_bytes(), b"existing-occupant", label)
                    mod.move_entry_no_clobber(sym_src, sym_dst_absent)
                    self.assertFalse(sym_src.is_symlink(), label)
                    self.assertTrue(sym_dst_absent.is_symlink(), label)
                    self.assertEqual(os.readlink(sym_dst_absent), "target.txt", label)

                # Same-device regular file with os.link returning ENOTSUP: refuses existing occupant, falls back on absent
                f_src = root / "f_src.txt"
                f_src.write_bytes(b"file-bytes")
                f_dst_absent = root / "f_dst_absent.txt"
                f_dst_exists = root / "f_dst_exists.txt"
                f_dst_exists.write_bytes(b"existing-file")
                no_link_err = getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)
                with (
                    mock.patch.object(mod, "_fs_try_rename_noreplace", return_value=False),
                    mock.patch.object(os, "link", side_effect=OSError(no_link_err, "not supported")),
                ):
                    with self.assertRaises(FileExistsError):
                        mod.move_entry_no_clobber(f_src, f_dst_exists)
                    self.assertEqual(f_src.read_bytes(), b"file-bytes", label)
                    self.assertEqual(f_dst_exists.read_bytes(), b"existing-file", label)
                    mod.move_entry_no_clobber(f_src, f_dst_absent)
                    self.assertFalse(f_src.exists(), label)
                    self.assertEqual(f_dst_absent.read_bytes(), b"file-bytes", label)

    def test_v225_wave3_diff_split_lines_unicode_separators_unit(self) -> None:
        self.assertEqual(BUNDLE._diff_split_lines(""), ([], []))
        self.assertEqual(BUNDLE._diff_split_lines("a\nb\n"), (["a", "b"], ["\n", "\n"]))
        self.assertEqual(BUNDLE._diff_split_lines("a\r\nb\r\n"), (["a", "b"], ["\r\n", "\r\n"]))
        self.assertEqual(BUNDLE._diff_split_lines("a\rb"), (["a", "b"], ["\r", ""]))
        self.assertEqual(BUNDLE._diff_split_lines("a\r\nb\nc\rd"), (["a", "b", "c", "d"], ["\r\n", "\n", "\r", ""]))
        self.assertEqual(BUNDLE._diff_split_lines("solo"), (["solo"], [""]))

        separators = [
            ("U+2028", "\u2028"),
            ("U+2029", "\u2029"),
            ("NEL", "\u0085"),
            ("FF", "\x0c"),
            ("VT", "\x0b"),
            ("FS", "\x1c"),
            ("GS", "\x1d"),
            ("RS", "\x1e"),
        ]
        for label, sep in separators:
            sample = f"abc{sep}def"
            lines, ends = BUNDLE._diff_split_lines(sample + "\n")
            self.assertEqual(lines, [sample], label)
            self.assertEqual(ends, ["\n"], label)

        text_separators = [
            ("U+2028", "\u2028"),
            ("U+2029", "\u2029"),
            ("NEL", "\u0085"),
            ("FF", "\x0c"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for label, sep in text_separators:
                for eol_name, nl in (("LF", "\n"), ("CRLF", "\r\n"), ("None", ""), ("CR", "\r")):
                    pa = root / f"{label}_{eol_name}_a.txt"
                    pb = root / f"{label}_{eol_name}_b.txt"
                    pa.write_bytes(f"abc{sep}def{nl}".encode("utf-8"))
                    pb.write_bytes(f"abc{sep}xyz{nl}".encode("utf-8"))
                    res = BUNDLE.compute_file_diff(root, pa, pb)
                    self.assertEqual(res["mode"], "text", (label, eol_name))
                    self.assertEqual(res["a"]["lines"], 1, (label, eol_name))
                    self.assertEqual(res["b"]["lines"], 1, (label, eol_name))
                    expected_export = eol_name in ("LF", "CRLF", "None")
                    self.assertIs(res["patch_exportable"], expected_export, (label, eol_name, res.get("patch_block_reason")))

                # Mixed EOL stays unexportable and preserves separators inside lines
                ma = root / f"{label}_mix_a.txt"
                mb = root / f"{label}_mix_b.txt"
                ma.write_bytes(f"a{sep}1\r\nb{sep}2\n".encode("utf-8"))
                mb.write_bytes(f"a{sep}1\r\nb{sep}3\n".encode("utf-8"))
                res_m = BUNDLE.compute_file_diff(root, ma, mb)
                self.assertEqual(res_m["a"]["lines"], 2, label)
                self.assertIs(res_m["patch_exportable"], False, label)

                # slice_diff_gap keeps Unicode separator intact on one line
                ga = root / f"{label}_gap_a.txt"
                gb = root / f"{label}_gap_b.txt"
                gap_line = f"mid{sep}keep"
                ga.write_bytes((f"head\n{gap_line}\n" + "\n".join(f"eq{i}" for i in range(10)) + "\ntail_a\n").encode("utf-8"))
                gb.write_bytes((f"head\n{gap_line}\n" + "\n".join(f"eq{i}" for i in range(10)) + "\ntail_b\n").encode("utf-8"))
                sliced, err = BUNDLE.slice_diff_gap(ga, gb, (1, 2), (1, 2))
                self.assertIsNone(err, label)
                self.assertEqual(sliced["rows"][0]["text_a"], gap_line, label)
                self.assertEqual(sliced["rows"][0]["text_b"], gap_line, label)

    def test_v225_wave3_risk_matrix_r1_r2_enospc_flush_and_eio_unlink_boundaries(self) -> None:
        import http.client
        import json
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            # Risk #1/#2 (R1, R2): ENOSPC during fsync_file_and_parent in HTTP Save leaves prior file intact & zero staging residue
            doc = root / "important.txt"
            doc.write_text("original-committed\n", encoding="utf-8")
            cfg = BUNDLE.ServerConfig(
                root=root,
                bind="127.0.0.1",
                port=0,
                read_only=False,
                token=None,
                follow_symlinks=False,
                ws_ping_interval=0.0,
            )
            srv = BUNDLE.ReusableTCPServer(("127.0.0.1", 0), BUNDLE.FileBrowserHandler, config=cfg)
            thr = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thr.start()
            host, port = srv.server_address[:2]

            def _http(method: str, path: str, body=None, hdrs=None):
                conn = http.client.HTTPConnection(host, port, timeout=10)
                try:
                    payload = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
                    h = dict(hdrs or {})
                    if method == "POST":
                        h.setdefault("X-TFB-Action", "1")
                    if isinstance(body, dict):
                        h.setdefault("Content-Type", "application/json")
                    conn.request(method, path, body=payload, headers=h)
                    resp = conn.getresponse()
                    return resp.status, json.loads(resp.read().decode("utf-8"))
                finally:
                    conn.close()

            try:
                st_e, d_e = _http("GET", "/_tfb/api/text?path=/important.txt&mode=edit")
                self.assertEqual(st_e, 200)
                with mock.patch.object(BUNDLE, "fsync_file_and_parent", side_effect=OSError(errno.ENOSPC, "No space left on device")):
                    st_s, d_s = _http(
                        "POST",
                        "/_tfb/api/save",
                        {"path": "/important.txt", "content": "should-not-replace\n", "expected_rev": d_e["rev"]},
                    )
                self.assertGreaterEqual(st_s, 400, d_s)
                self.assertFalse(d_s.get("ok"), d_s)
                self.assertEqual(doc.read_text(encoding="utf-8"), "original-committed\n")
                self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in root.iterdir()))

                # Also verify ENOSPC during raw upload leaves zero staging residue and existing file untouched
                with mock.patch.object(BUNDLE, "fsync_file_and_parent", side_effect=OSError(errno.ENOSPC, "No space left on device")):
                    st_u, d_u = _http(
                        "POST",
                        "/_tfb/api/upload?path=/&conflict=overwrite",
                        body=b"new-upload-bytes",
                        hdrs={
                            "Content-Type": "application/octet-stream",
                            "X-TFB-Filename": "important.txt",
                            "X-TFB-Dest-Id": BUNDLE.make_dir_id(root),
                        },
                    )
                self.assertGreaterEqual(st_u, 400, d_u)
                self.assertEqual(doc.read_text(encoding="utf-8"), "original-committed\n")
                self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in root.iterdir()))
            finally:
                srv.shutdown()
                srv.server_close()
                thr.join(timeout=2)

            # Risk #3 (R2): Simulated EIO on source unlink during EXDEV move retains source & raises CrossDevicePartialMoveError
            src_eio = root / "src_eio.bin"
            dst_eio = root / "dst_eio.bin"
            src_eio.write_bytes(b"eio-payload-data")
            real_unlink = Path.unlink

            def _fail_unlink(self_path: Path, *args, **kwargs):
                if self_path.resolve() == src_eio.resolve():
                    raise OSError(errno.EIO, "Input/output error")
                return real_unlink(self_path, *args, **kwargs)

            with mock.patch.object(Path, "unlink", _fail_unlink):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError) as ctx_eio:
                    BUNDLE.move_entry_exdev_verified(src_eio, dst_eio)
            self.assertEqual(src_eio.read_bytes(), b"eio-payload-data")
            self.assertEqual(dst_eio.read_bytes(), b"eio-payload-data")
            self.assertTrue(
                any("src_eio.bin" in p for p in ctx_eio.exception.retained_sources),
                ctx_eio.exception.retained_sources,
            )

    def test_v230_integrity_coarse_timestamp_and_double_pass_policy(self) -> None:
        import io
        import time
        import types

        # Clean caches per synthetic device key via addCleanup.
        orig_ts_cache = dict(BUNDLE._FS_COARSE_TS_CACHE)

        def _restore_ts_cache() -> None:
            with BUNDLE._FS_COARSE_TS_GUARD:
                BUNDLE._FS_COARSE_TS_CACHE.clear()
                BUNDLE._FS_COARSE_TS_CACHE.update(orig_ts_cache)

        self.addCleanup(_restore_ts_cache)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fake_dev = 987654321

            def _mk_st(*, dev: int = fake_dev, mtime_ns: int, ctime_ns: int, size: int = 128, nlink: int = 1, ino: int = 42):
                return types.SimpleNamespace(
                    st_mode=0o100644,
                    st_ino=ino,
                    st_dev=dev,
                    st_nlink=nlink,
                    st_uid=0,
                    st_gid=0,
                    st_size=size,
                    st_atime_ns=0,
                    st_mtime_ns=mtime_ns,
                    st_ctime_ns=ctime_ns,
                )

            # allow_probe=False MUST conservatively require BOTH mtime_ns and ctime_ns to have sub-ms components.
            with BUNDLE._FS_COARSE_TS_GUARD:
                BUNDLE._FS_COARSE_TS_CACHE.pop(fake_dev, None)
            st_both_coarse = _mk_st(mtime_ns=1_700_000_000_000_000_000, ctime_ns=1_700_000_000_000_000_000)
            st_only_ctime_fine = _mk_st(mtime_ns=1_700_000_000_000_000_000, ctime_ns=1_700_000_000_123_456_789)
            st_only_mtime_fine = _mk_st(mtime_ns=1_700_000_000_123_456_789, ctime_ns=1_700_000_000_000_000_000)
            st_both_fine = _mk_st(mtime_ns=1_700_000_000_123_456_789, ctime_ns=1_700_000_000_234_567_891)

            for st_val, expected in (
                (st_both_coarse, True),
                (st_only_ctime_fine, True),
                (st_only_mtime_fine, True),
                (st_both_fine, False),
            ):
                with mock.patch.object(Path, "stat", return_value=st_val):
                    res = BUNDLE._fs_is_coarse_timestamp_dev(root, allow_probe=False)
                self.assertIs(res, expected, f"allow_probe=False mismatch for {st_val}")
                with BUNDLE._FS_COARSE_TS_GUARD:
                    self.assertNotIn(fake_dev, BUNDLE._FS_COARSE_TS_CACHE, "unprobed result must never be cached")

            # should_double_pass_verify policy across coarse, <= 64 MiB, recent < 5s, and fine aged > 64 MiB.
            now_ns = time.time_ns()
            aged_ns = now_ns - (60 * 1_000_000_000)
            big_size = 64 * 1024 * 1024 + 1
            small_size = 64 * 1024 * 1024
            st_aged_big = _mk_st(mtime_ns=aged_ns, ctime_ns=aged_ns, size=big_size)
            st_aged_64m = _mk_st(mtime_ns=aged_ns, ctime_ns=aged_ns, size=small_size)
            st_recent_big = _mk_st(mtime_ns=now_ns - 1_000_000_000, ctime_ns=aged_ns, size=big_size)
            st_recent_ctime_big = _mk_st(mtime_ns=aged_ns, ctime_ns=now_ns - 1_000_000_000, size=big_size)

            with mock.patch.object(BUNDLE, "_fs_is_coarse_timestamp_dev", return_value=True):
                self.assertTrue(BUNDLE.should_double_pass_verify(st_aged_big, root, allow_probe=False))
            with mock.patch.object(BUNDLE, "_fs_is_coarse_timestamp_dev", return_value=False):
                self.assertTrue(BUNDLE.should_double_pass_verify(st_aged_64m, root, allow_probe=False))
                self.assertTrue(BUNDLE.should_double_pass_verify(st_recent_big, root, allow_probe=False))
                self.assertTrue(BUNDLE.should_double_pass_verify(st_recent_ctime_big, root, allow_probe=False))
                self.assertFalse(BUNDLE.should_double_pass_verify(st_aged_big, root, allow_probe=False))

            # verify_open_file_sha256 MUST invoke compute_open_file_sha256 twice and fail on pass-2 drift.
            sample = root / "two_pass.bin"
            sample.write_bytes(b"A" * 65536)
            real_sha_fn = BUNDLE.compute_open_file_sha256
            calls = {"n": 0}

            def _flip_pass2(fobj, chunk_size=512 * 1024):
                calls["n"] += 1
                if calls["n"] == 2:
                    return ("0" * 64, os.fstat(fobj.fileno()), True)
                return real_sha_fn(fobj, chunk_size=chunk_size)

            with sample.open("rb", buffering=0) as f:
                with mock.patch.object(BUNDLE, "compute_open_file_sha256", side_effect=_flip_pass2):
                    _dig, _st, ok = BUNDLE.verify_open_file_sha256(f, chunk_size=16384)
            self.assertEqual(calls["n"], 2)
            self.assertFalse(ok)

            # Matching 2-pass succeeds and calls twice.
            calls["n"] = 10
            with sample.open("rb", buffering=0) as f:
                with mock.patch.object(BUNDLE, "compute_open_file_sha256", side_effect=_flip_pass2):
                    dig_ok, _st_ok, ok_match = BUNDLE.verify_open_file_sha256(f, chunk_size=16384)
            self.assertTrue(ok_match)
            self.assertEqual(dig_ok, hashlib.sha256(b"A" * 65536).hexdigest())

            # verify_open_range_sha256 reads O(length) only on sparse 4 GiB + 20 B file.
            sparse_p = root / "sparse_4g.bin"
            offset_4g = 4 * 1024 * 1024 * 1024
            tail_bytes = b"SPARSE-TAIL-4G-20B!!"
            with sparse_p.open("wb") as sf:
                sf.seek(offset_4g)
                sf.write(tail_bytes)
            st_sparse = sparse_p.stat()
            self.assertEqual(st_sparse.st_size, offset_4g + 20)
            tail_sha = hashlib.sha256(tail_bytes).hexdigest()

            class _CountingReader:
                def __init__(self, raw) -> None:
                    self._raw = raw
                    self.read_bytes = 0

                def fileno(self) -> int:
                    return self._raw.fileno()

                def seek(self, off: int) -> int:
                    return self._raw.seek(off)

                def read(self, n: int = -1) -> bytes:
                    data = self._raw.read(n)
                    self.read_bytes += len(data)
                    return data

            with sparse_p.open("rb", buffering=0) as raw_f:
                cr = _CountingReader(raw_f)
                self.assertTrue(
                    BUNDLE.verify_open_range_sha256(cr, offset_4g, 20, tail_sha, st_sparse, chunk_size=4096)
                )
                self.assertEqual(cr.read_bytes, 20)
                self.assertFalse(
                    BUNDLE.verify_open_range_sha256(cr, offset_4g, 20, "f" * 64, st_sparse, chunk_size=4096)
                )
                # Benign nlink decrement (1 -> 0) from atomic pathname replacement stays valid.
                replaced_p = root / "replace_target.bin"
                replaced_p.write_bytes(b"REPLACE-ME-12345")
                st_rep = replaced_p.stat()
                rep_sha = hashlib.sha256(b"REPLACE-ME-12345").hexdigest()
                with replaced_p.open("rb", buffering=0) as rf:
                    os.unlink(replaced_p)
                    self.assertTrue(BUNDLE.verify_open_range_sha256(rf, 0, 16, rep_sha, st_rep, chunk_size=4096))
            # Negative bounds checks.
            self.assertFalse(BUNDLE.verify_open_range_sha256(io.BytesIO(b"x"), -1, 1, tail_sha, st_sparse))

    def test_v230_integrity_staging_scope_0555_cleanup_and_orphan_isolation(self) -> None:
        import shutil

        orig_orphans = set(BUNDLE._INT_ORPHAN_STAGING_INODES)

        def _restore_orphans() -> None:
            with BUNDLE._FS_STAGING_LOCK:
                BUNDLE._INT_ORPHAN_STAGING_INODES.clear()
                BUNDLE._INT_ORPHAN_STAGING_INODES.update(orig_orphans)

        self.addCleanup(_restore_orphans)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            sub = root / "parent"
            sub.mkdir()
            user_tmp = sub / ".tfb-tmp-user-owned"
            user_tmp.write_bytes(b"KEEP-USER-FILE")

            # 1. File StagingScope with root=None vs explicit root, upload vs operation kind.
            with BUNDLE.StagingScope(sub, root=None, kind="operation", is_dir=False) as sc_none:
                fd = sc_none.open_file()
                os.write(fd, b"staged")
                os.close(fd)
                self.assertEqual(BUNDLE.has_active_staging_in_dir(sub.stat()), "operation")
                self.assertFalse(BUNDLE.has_active_upload_in_dir(sub.stat()))
                self.assertTrue(BUNDLE.is_active_staging_path(sc_none.path))
                self.assertTrue(sc_none.verify_parent_unchanged())
            self.assertFalse(sc_none.path.exists())
            self.assertIsNone(BUNDLE.has_active_staging_in_dir(sub.stat()))

            with BUNDLE.StagingScope(sub, root=root, kind="upload", is_dir=False) as sc_up:
                fd = sc_up.open_file()
                os.close(fd)
                self.assertEqual(BUNDLE.has_active_staging_in_dir(sub.stat()), "upload")
                self.assertTrue(BUNDLE.has_active_upload_in_dir(sub.stat()))
            self.assertIsNone(BUNDLE.has_active_staging_in_dir(sub.stat()))

            # 2. Parent movement detection (external rename + recreate old parent).
            moved_sub = root / "parent_moved"
            with BUNDLE.StagingScope(sub, root=root, kind="operation", is_dir=True) as sc_dir:
                nested_ro = sc_dir.path / "ro_sub"
                nested_ro.mkdir(mode=0o755)
                (nested_ro / "payload.bin").write_bytes(b"nested-payload")
                os.chmod(nested_ro, 0o555)
                os.chmod(sc_dir.path, 0o555)
                self.assertTrue(sc_dir.verify_parent_unchanged())
                os.rename(sub, moved_sub)
                self.assertFalse(sc_dir.verify_parent_unchanged())
                sub.mkdir()
                self.assertFalse(sc_dir.verify_parent_unchanged())
            # dir_fd-anchored rmtree_staging_by_dir_fd cleaned nested 0555 dir inside moved_sub!
            self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in moved_sub.iterdir()))
            self.assertFalse(sc_dir.cleanup_failed)
            self.assertEqual((moved_sub / ".tfb-tmp-user-owned").read_bytes(), b"KEEP-USER-FILE")

            # Restore parent dir name for subsequent checks.
            shutil.rmtree(sub)
            os.rename(moved_sub, sub)

            # 3. Mismatched inode refusal in rmtree_staging_by_dir_fd.
            victim = sub / ".tfb-tmp-victim"
            victim.mkdir()
            (victim / "keep.txt").write_bytes(b"SAFE")
            pfd = BUNDLE.open_dir_fd(sub)
            try:
                self.assertFalse(BUNDLE.rmtree_staging_by_dir_fd(pfd, victim.name, (0, 999999999)))
            finally:
                BUNDLE.close_fd_quiet(pfd)
            self.assertEqual((victim / "keep.txt").read_bytes(), b"SAFE")
            shutil.rmtree(victim)

            # 4. Orphan quarantine when cleanup fails.
            with mock.patch.object(BUNDLE, "rmtree_staging_by_dir_fd", return_value=False):
                with BUNDLE.StagingScope(sub, root=root, kind="operation", is_dir=True) as sc_orphan:
                    orphan_path = sc_orphan.path
                    orphan_ino = sc_orphan.ino_key
                    self.assertIsNotNone(orphan_ino)
            self.assertTrue(sc_orphan.cleanup_failed)
            self.assertIn(orphan_ino, BUNDLE._INT_ORPHAN_STAGING_INODES)
            self.assertTrue(BUNDLE.is_active_staging_path(orphan_path))
            # Even after external rename of the orphan directory, inode stays permanently isolated.
            renamed_orphan = root / "renamed_orphan_dir"
            os.rename(orphan_path, renamed_orphan)
            self.assertTrue(BUNDLE.is_active_staging_path(renamed_orphan))
            shutil.rmtree(renamed_orphan)
            self.assertEqual(user_tmp.read_bytes(), b"KEEP-USER-FILE")

    def test_v230_integrity_uniform_dir_secondary_data_and_appledouble_classifier(self) -> None:
        import inspect

        # Check exact signatures preserved.
        self.assertEqual(list(inspect.signature(BUNDLE.read_secondary_data).parameters), ["path"])
        self.assertEqual(
            list(inspect.signature(BUNDLE.write_and_verify_secondary_data).parameters),
            ["dst", "secondary", "source_path"],
        )

        # Capabilities dict (5 keys) vs VolumeCapabilities record (6 fields).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            caps = BUNDLE.get_volume_capabilities(root)
            self.assertEqual(
                set(caps.keys()),
                {"case_insensitive", "unicode_normalizing", "coarse_timestamps", "supports_hardlink", "supports_rename_noreplace"},
            )
            rec = BUNDLE.get_volume_capabilities_record(root)
            self.assertIsInstance(rec, BUNDLE.VolumeCapabilities)
            self.assertIsInstance(rec.uses_appledouble_xattrs, bool)

            # OS-managed exclusion list.
            for excluded in (
                "com.apple.quarantine",
                "com.apple.provenance",
                "com.apple.macl",
                "com.apple.decmpfs",
                "com.apple.rootless",
                "com.apple.lastuseddate#PS",
                "com.apple.security.foo",
                "com.apple.system.bar",
                "com.apple.acl.baz",
                "com.apple.genstore.qux",
            ):
                self.assertFalse(BUNDLE._fs_should_preserve_xattr(excluded), excluded)
            self.assertTrue(BUNDLE._fs_should_preserve_xattr("user.tfb.test"))
            if sys.platform == "darwin":
                self.assertTrue(BUNDLE._fs_should_preserve_xattr("org.example.tfb.test"))
                self.assertTrue(BUNDLE._fs_should_preserve_xattr("com.apple.metadata:_kMDItemUserTags"))
            else:
                self.assertFalse(BUNDLE._fs_should_preserve_xattr("org.example.tfb.test"))

            # Uniform read/write on file, root/nested/empty/0555 dirs (Linux user.* xattrs when supported).
            reg_f = root / "reg.txt"
            reg_f.write_bytes(b"hello")
            d_root = root / "d_root"
            d_empty = d_root / "empty"
            d_nested = d_root / "nested"
            d_ro = d_root / "ro555"
            for d in (d_root, d_empty, d_nested, d_ro):
                d.mkdir(parents=True)
            if hasattr(os, "setxattr"):
                os.setxattr(reg_f, "user.tfb.kind", b"file-val")
                for d, tag in ((d_root, b"root"), (d_empty, b"empty"), (d_nested, b"nested"), (d_ro, b"ro555")):
                    os.setxattr(d, "user.tfb.kind", tag)
                os.chmod(d_ro, 0o555)
                try:
                    self.assertEqual(BUNDLE.read_secondary_data(reg_f).get("user.tfb.kind"), b"file-val")
                    self.assertEqual(BUNDLE.read_secondary_data(d_empty).get("user.tfb.kind"), b"empty")
                    self.assertEqual(BUNDLE.read_secondary_data(d_ro).get("user.tfb.kind"), b"ro555")
                    dst_empty = root / "dst_empty"
                    dst_empty.mkdir()
                    BUNDLE.write_and_verify_secondary_data(dst_empty, {"user.tfb.kind": b"empty"}, d_empty)
                    self.assertEqual(BUNDLE.read_secondary_data(dst_empty).get("user.tfb.kind"), b"empty")
                finally:
                    os.chmod(d_ro, 0o755)

            # SecondaryDataUnsupportedError carries failed_attrs and failed_paths.
            with (
                mock.patch.object(BUNDLE, "_fs_read_single_xattr", return_value=b"mismatch"),
                mock.patch.object(BUNDLE, "_fs_darwin_getxattr", return_value=b"mismatch"),
            ):
                with self.assertRaises(BUNDLE.SecondaryDataUnsupportedError) as ctx:
                    BUNDLE.write_and_verify_secondary_data(d_empty, {"user.tfb.test": b"expected"}, d_root)
            self.assertEqual(ctx.exception.failed_attrs, ["user.tfb.test"])
            self.assertEqual(ctx.exception.failed_paths, [str(d_root)])

            # Directory with com.apple.ResourceFork MUST never read/write ..namedfork/rsrc.
            with mock.patch.object(BUNDLE, "_fs_read_rsrc_fork", side_effect=AssertionError("must not read rsrc on dir")):
                _ = BUNDLE.read_secondary_data(d_empty)
            if sys.platform == "darwin":
                with self.assertRaises(BUNDLE.SecondaryDataUnsupportedError) as rsrc_ctx:
                    BUNDLE.write_and_verify_secondary_data(d_empty, {"com.apple.ResourceFork": b"fork"}, d_empty)
                self.assertIn("com.apple.ResourceFork", rsrc_ctx.exception.failed_attrs)

            # 3-condition AppleDouble classifier (file & subdir companions vs literal / orphan / symlink / uses_ad=False).
            ad_magic = b"\x00\x05\x16\x07\x00\x02\x00\x00"
            (root / "c.txt").write_bytes(b"data")
            ad_file = root / "._c.txt"
            ad_file.write_bytes(ad_magic + b"\x00" * 16)
            sub_dir = root / "tagged_sub"
            sub_dir.mkdir()
            ad_dir = root / "._tagged_sub"
            ad_dir.write_bytes(ad_magic + b"\x00" * 16)
            orphan_ad = root / "._orphan"
            orphan_ad.write_bytes(ad_magic + b"\x00" * 16)
            literal_dot = root / "._notes"
            literal_dot.write_bytes(b"user literal file")
            (root / "notes").write_bytes(b"sibling exists but not magic")
            ad_sym = root / "._c.sym"
            (root / "c.sym").write_bytes(b"x")
            os.symlink(str(ad_file), ad_sym)
            sibs = {p.name for p in root.iterdir()}

            self.assertTrue(BUNDLE.is_darwin_appledouble_sidecar(ad_file, root, sibs, True))
            self.assertTrue(BUNDLE.is_darwin_appledouble_sidecar(ad_dir, root, sibs, True))
            self.assertFalse(BUNDLE.is_darwin_appledouble_sidecar(ad_file, root, sibs, False))
            self.assertFalse(BUNDLE.is_darwin_appledouble_sidecar(orphan_ad, root, sibs, True))
            self.assertFalse(BUNDLE.is_darwin_appledouble_sidecar(literal_dot, root, sibs, True))
            self.assertFalse(BUNDLE.is_darwin_appledouble_sidecar(ad_sym, root, sibs, True))

    def test_v230_integrity_batch_inode_tracker_plan_hard_links_and_dest_verify(self) -> None:
        import sys
        import types

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            a = root / "a.bin"
            b = root / "b.bin"
            c = root / "c.bin"
            a.write_bytes(b"LINK-SHARED-DATA")
            os.link(a, b)
            c.write_bytes(b"SINGLETON")
            st_a = a.lstat()
            st_b = b.lstat()
            st_c = c.lstat()
            ino_ab = (st_a.st_dev, st_a.st_ino)
            tracker = BUNDLE.BatchInodeTracker([(a, st_a), (b, st_b), (c, st_c)])
            self.assertTrue(tracker.is_tracked_shared(st_a))
            self.assertFalse(tracker.is_tracked_shared(st_c))

            # Simulate self unlink of a -> nlink drops 2 -> 1, ctime_ns advances.
            st_after_unlink = types.SimpleNamespace(
                st_mode=st_b.st_mode,
                st_ino=st_b.st_ino,
                st_dev=st_b.st_dev,
                st_nlink=st_b.st_nlink - 1,
                st_uid=st_b.st_uid,
                st_gid=st_b.st_gid,
                st_size=st_b.st_size,
                st_atime_ns=st_b.st_atime_ns,
                st_mtime_ns=st_b.st_mtime_ns,
                st_ctime_ns=st_b.st_ctime_ns + 1_000_000,
            )
            self.assertTrue(tracker.expected_after_self_unlink(st_b, st_after_unlink))
            self.assertTrue(tracker.matches_tracked_stat(st_b, st_after_unlink))

            # adjusted_expected_rev rewrites only ctime_ns field for 6/7/8-colon revs.
            sha_hex = hashlib.sha256(b"LINK-SHARED-DATA").hexdigest()
            rev_6 = BUNDLE._make_base_entry_rev(b, st_b)
            rev_7 = BUNDLE.make_content_rev(st_b, sha_hex)
            rev_8 = BUNDLE.make_coarse_entry_rev(st_b, sha_hex)
            for orig_rev in (rev_6, rev_7, rev_8):
                adj = tracker.adjusted_expected_rev(orig_rev, st_b, st_after_unlink)
                self.assertIsNotNone(adj, orig_rev)
                parts_old = orig_rev.split(":")
                parts_new = adj.split(":")
                self.assertEqual(parts_old[:6], parts_new[:6])
                self.assertEqual(parts_old[7:], parts_new[7:])
                self.assertEqual(parts_new[6], f"{st_after_unlink.st_ctime_ns:x}")

            # External size/mtime/mode/nlink drift MUST be rejected.
            st_size_drift = types.SimpleNamespace(
                st_mode=st_b.st_mode,
                st_ino=st_b.st_ino,
                st_dev=st_b.st_dev,
                st_nlink=st_b.st_nlink - 1,
                st_uid=st_b.st_uid,
                st_gid=st_b.st_gid,
                st_size=st_b.st_size + 1,
                st_atime_ns=st_b.st_atime_ns,
                st_mtime_ns=st_b.st_mtime_ns,
                st_ctime_ns=st_b.st_ctime_ns + 1_000_000,
            )
            self.assertFalse(tracker.matches_tracked_stat(st_b, st_size_drift))
            self.assertIsNone(tracker.adjusted_expected_rev(rev_7, st_b, st_size_drift))

            # Real record_self_mutation check (delta=-1 and delta=0).
            d = root / "d.bin"
            os.link(a, d)
            st_a3 = a.lstat()
            st_b3 = b.lstat()
            tr2 = BUNDLE.BatchInodeTracker([(a, st_a3), (b, st_b3)])
            a.unlink()
            self.assertTrue(tr2.record_self_mutation(ino_ab, b, expected_nlink_delta=-1))
            moved_b = root / "b_moved.bin"
            os.rename(b, moved_b)
            self.assertTrue(tr2.record_self_mutation(ino_ab, moved_b, expected_nlink_delta=0))
            self.assertFalse(tr2.record_self_mutation(ino_ab, d, expected_nlink_delta=-1))

            # plan_tree_hard_links detects flat & nested 2- and 3-link groups while ignoring singletons & symlinks & staging.
            tree = root / "hl_tree"
            nested = tree / "sub"
            nested.mkdir(parents=True)
            g1_a = tree / "g1_a.bin"
            g1_b = nested / "g1_b.bin"
            g1_c = nested / "g1_c.bin"
            g1_a.write_bytes(b"GROUP1")
            os.link(g1_a, g1_b)
            os.link(g1_a, g1_c)
            (tree / "solo.bin").write_bytes(b"SOLO")
            os.symlink(str(g1_a), tree / "sym_g1")
            stg = tree / ".tfb-tmp-stg"
            stg2 = tree / ".tfb-tmp-stg2"
            stg.write_bytes(b"STAGING-INODE")
            os.link(stg, stg2)
            BUNDLE.register_staging_path(stg)
            try:
                groups = BUNDLE.plan_tree_hard_links(tree)
            finally:
                BUNDLE.unregister_staging_path(stg)
                stg.unlink()
                stg2.unlink()
            self.assertEqual(len(groups), 1)
            found = sorted(p.relative_to(tree).as_posix() for p in next(iter(groups.values())))
            self.assertEqual(found, ["g1_a.bin", "sub/g1_b.bin", "sub/g1_c.bin"])

            # verify_published_dest_intact: benign os.link nlink/ctime bump OK, truncation/drift/swap rejected.
            pub = root / "pub.bin"
            pub.write_bytes(b"PUBLISHED-CONTENT-64")
            pub_st = pub.lstat()
            pub_sha = hashlib.sha256(b"PUBLISHED-CONTENT-64").hexdigest()
            self.assertTrue(BUNDLE.verify_published_dest_intact(pub, pub_st, pub_sha, {}, is_dir=False))
            pub_link = root / "pub_link.bin"
            os.link(pub, pub_link)
            self.assertTrue(BUNDLE.verify_published_dest_intact(pub, pub_st, pub_sha, {}, is_dir=False))
            pub.write_bytes(b"TRUNC")
            self.assertFalse(BUNDLE.verify_published_dest_intact(pub, pub_st, pub_sha, {}, is_dir=False))
            pub_dir = root / "pub_dir"
            pub_dir.mkdir()
            if hasattr(os, "setxattr"):
                os.setxattr(pub_dir, "user.tfb.tag", b"v1")
                pd_st = pub_dir.lstat()
                self.assertTrue(BUNDLE.verify_published_dest_intact(pub_dir, pd_st, None, {"user.tfb.tag": b"v1"}, is_dir=True))
                os.setxattr(pub_dir, "user.tfb.tag", b"v2")
                self.assertFalse(BUNDLE.verify_published_dest_intact(pub_dir, pd_st, None, {"user.tfb.tag": b"v1"}, is_dir=True))
            else:
                pd_st = pub_dir.lstat()
                self.assertTrue(BUNDLE.verify_published_dest_intact(pub_dir, pd_st, None, {}, is_dir=True))
                os.rename(pub_dir, root / "pub_dir_old")
                pub_dir.mkdir()
                self.assertFalse(BUNDLE.verify_published_dest_intact(pub_dir, pd_st, None, {}, is_dir=True))

    def test_v230_dir_fd_compat_and_readonly_appledouble_probe(self) -> None:
        # 1. Python <= 3.12.10 macOS compat: os.lstat absent from os.supports_dir_fd
        # while os.stat/open/unlink/rmdir/mkdir remain supported.
        orig_orphans = set(BUNDLE._INT_ORPHAN_STAGING_INODES)
        orig_ad_cache = dict(BUNDLE._INT_APPLEDOUBLE_CACHE)

        def _restore_globals() -> None:
            with BUNDLE._FS_STAGING_LOCK:
                BUNDLE._INT_ORPHAN_STAGING_INODES.clear()
                BUNDLE._INT_ORPHAN_STAGING_INODES.update(orig_orphans)
            with BUNDLE._INT_APPLEDOUBLE_GUARD:
                BUNDLE._INT_APPLEDOUBLE_CACHE.clear()
                BUNDLE._INT_APPLEDOUBLE_CACHE.update(orig_ad_cache)

        self.addCleanup(_restore_globals)

        reduced_supports_dir_fd = frozenset(os.supports_dir_fd) - {os.lstat}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            parent = root / "parent"
            moved_parent = root / "parent_moved"
            parent.mkdir()

            with mock.patch.object(os, "supports_dir_fd", reduced_supports_dir_fd):
                with BUNDLE.StagingScope(parent, root=root, is_dir=True, kind="operation", prefix=".tfb-tmp-dir-") as scope:
                    ro_sub = scope.path / "ro555"
                    ro_sub.mkdir()
                    (ro_sub / "inner.txt").write_bytes(b"cleanup-me")
                    os.chmod(ro_sub, 0o555)
                    # Rename parent externally before __exit__ to force strictly dir_fd cleanup.
                    os.rename(parent, moved_parent)
                self.assertFalse(scope.cleanup_failed)
                self.assertEqual(list(moved_parent.iterdir()), [])
                self.assertEqual(set(BUNDLE._INT_ORPHAN_STAGING_INODES), orig_orphans)

            # Direct rmtree_staging_by_dir_fd call with reduced supports_dir_fd.
            direct_stg = moved_parent / ".tfb-tmp-direct"
            direct_ro = direct_stg / "ro555"
            direct_ro.mkdir(parents=True)
            (direct_ro / "f.bin").write_bytes(b"abc")
            os.chmod(direct_ro, 0o555)
            d_st = direct_stg.lstat()
            pfd = BUNDLE.open_dir_fd(moved_parent)
            self.assertGreaterEqual(pfd, 0)
            try:
                with mock.patch.object(os, "supports_dir_fd", reduced_supports_dir_fd):
                    ok = BUNDLE.rmtree_staging_by_dir_fd(pfd, direct_stg.name, (d_st.st_dev, d_st.st_ino))
            finally:
                BUNDLE.close_fd_quiet(pfd)
            self.assertTrue(ok)
            self.assertFalse(direct_stg.exists())

            # 2. Read-only uses_appledouble_xattrs(allow_probe=False) never writes to disk or mutates timestamps.
            ad_magic = b"\x00\x05\x16\x07\x00\x02\x00\x00"
            ro_ad = root / "ro_ad"
            ro_ad.mkdir()
            (ro_ad / "doc.txt").write_bytes(b"doc")
            (ro_ad / "._doc.txt").write_bytes(ad_magic + b"\x00" * 16)
            os.chmod(ro_ad, 0o555)
            self.addCleanup(lambda: os.chmod(ro_ad, 0o755) if ro_ad.exists() else None)

            orphan_only = root / "orphan_only"
            orphan_only.mkdir()
            (orphan_only / "._orphan").write_bytes(ad_magic + b"\x00" * 16)

            literal_only = root / "literal_only"
            literal_only.mkdir()
            (literal_only / "notes").write_bytes(b"plain")
            (literal_only / "._notes").write_bytes(b"user literal file")

            st_before = ro_ad.lstat()
            real_open = os.open

            def _no_write_open(p, flags, *args, **kwargs):
                if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
                    raise AssertionError(f"unexpected write open during read-only check: {p}")
                return real_open(p, flags, *args, **kwargs)

            with mock.patch("os.open", side_effect=_no_write_open):
                self.assertFalse(BUNDLE.uses_appledouble_xattrs(ro_ad, allow_probe=False))
            st_after = ro_ad.lstat()
            self.assertEqual((st_after.st_mtime_ns, st_after.st_ctime_ns), (st_before.st_mtime_ns, st_before.st_ctime_ns))

            # Simulate Darwin native getattrlist capability True / False / None fallback.
            dev = ro_ad.stat().st_dev
            with mock.patch.object(sys, "platform", "darwin"):
                with BUNDLE._INT_APPLEDOUBLE_GUARD:
                    BUNDLE._INT_APPLEDOUBLE_CACHE.pop(dev, None)
                with mock.patch.object(BUNDLE, "_int_darwin_native_xattrs_capable", return_value=True):
                    self.assertFalse(BUNDLE.uses_appledouble_xattrs(ro_ad, allow_probe=False))
                self.assertIs(BUNDLE._INT_APPLEDOUBLE_CACHE.get(dev), False)

                with BUNDLE._INT_APPLEDOUBLE_GUARD:
                    BUNDLE._INT_APPLEDOUBLE_CACHE.pop(dev, None)
                with mock.patch.object(BUNDLE, "_int_darwin_native_xattrs_capable", return_value=False):
                    self.assertTrue(BUNDLE.uses_appledouble_xattrs(ro_ad, allow_probe=False))
                self.assertIs(BUNDLE._INT_APPLEDOUBLE_CACHE.get(dev), True)

                with BUNDLE._INT_APPLEDOUBLE_GUARD:
                    BUNDLE._INT_APPLEDOUBLE_CACHE.pop(dev, None)
                with (
                    mock.patch.object(BUNDLE, "_int_darwin_native_xattrs_capable", return_value=None),
                    mock.patch("os.open", side_effect=_no_write_open),
                ):
                    self.assertTrue(BUNDLE.uses_appledouble_xattrs(ro_ad, allow_probe=False))
                    self.assertFalse(BUNDLE.uses_appledouble_xattrs(orphan_only, allow_probe=False))
                    self.assertFalse(BUNDLE.uses_appledouble_xattrs(literal_only, allow_probe=False))

    def test_v240_wave1_search_entries_truncation_reason_and_boundaries(self) -> None:
        # Empty / whitespace query
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.assertEqual(BUNDLE.search_entries(root, root, ""), ([], False))
            self.assertEqual(BUNDLE.search_entries(root, root, "   "), ([], False))
            self.assertEqual(BUNDLE.search_entries(root, root, "", return_reason=True), ([], False, None))
            self.assertEqual(BUNDLE.search_entries(root, root, "   ", return_reason=True), ([], False, None))

        # Exact limit boundaries: limit-1, ==limit, >limit
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for idx in range(4):
                (root / f"bnd_{idx}.txt").write_text("x", encoding="utf-8")
            r2, t2 = BUNDLE.search_entries(root, root, "bnd_", limit=5, return_reason=False)
            self.assertEqual(len(r2), 4)
            self.assertFalse(t2)
            r3, t3, reason3 = BUNDLE.search_entries(root, root, "bnd_", limit=5, return_reason=True)
            self.assertEqual(len(r3), 4)
            self.assertFalse(t3)
            self.assertIsNone(reason3)

            (root / "bnd_4.txt").write_text("x", encoding="utf-8")
            r_eq, t_eq, reason_eq = BUNDLE.search_entries(root, root, "bnd_", limit=5, return_reason=True)
            self.assertEqual(len(r_eq), 5)
            self.assertTrue(t_eq)
            self.assertEqual(reason_eq, "limit")

            for idx in range(5, 8):
                (root / f"bnd_{idx}.txt").write_text("x", encoding="utf-8")
            r_gt2, t_gt2 = BUNDLE.search_entries(root, root, "bnd_", limit=5, return_reason=False)
            self.assertEqual(len(r_gt2), 5)
            self.assertTrue(t_gt2)
            r_gt3, t_gt3, reason_gt3 = BUNDLE.search_entries(root, root, "bnd_", limit=5, return_reason=True)
            self.assertEqual(len(r_gt3), 5)
            self.assertTrue(t_gt3)
            self.assertEqual(reason_gt3, "limit")

        # Hidden-subtree pruning with return_reason=True
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hidden_dir = root / ".hidden_sub"
            hidden_dir.mkdir()
            for idx in range(210):
                (hidden_dir / f"match_{idx:03d}.txt").write_text("h", encoding="utf-8")
            (root / "visible_a.txt").write_text("v", encoding="utf-8")
            sub = root / "sub"
            sub.mkdir()
            (sub / "match_visible.txt").write_text("v", encoding="utf-8")
            (root / "match_root.txt").write_text("v", encoding="utf-8")

            vis_res, vis_trunc, vis_reason = BUNDLE.search_entries(
                root, root, "match", limit=200, include_hidden=False, return_reason=True
            )
            self.assertEqual(len(vis_res), 2)
            self.assertFalse(vis_trunc)
            self.assertIsNone(vis_reason)

            all_res, all_trunc, all_reason = BUNDLE.search_entries(
                root, root, "match", limit=200, include_hidden=True, return_reason=True
            )
            self.assertEqual(len(all_res), 200)
            self.assertTrue(all_trunc)
            self.assertEqual(all_reason, "limit")

        # Immediate timeout (max_seconds=0.0) and mid-scan timeout with no fd leak
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
            root = Path(tmp).resolve()
            outside = Path(outside_tmp).resolve()
            (outside / "tout_outside.txt").write_text("o", encoding="utf-8")
            (root / "ext_link").symlink_to(outside)
            for idx in range(50):
                (root / f"tout_{idx:02d}.txt").write_text("x", encoding="utf-8")

            imm_res, imm_trunc, imm_reason = BUNDLE.search_entries(
                root, root, "tout_", limit=200, max_seconds=0.0, return_reason=True
            )
            self.assertEqual(imm_res, [])
            self.assertTrue(imm_trunc)
            self.assertEqual(imm_reason, "timeout")

            proc_fd = Path("/proc/self/fd")
            fds_before = len(list(proc_fd.iterdir())) if proc_fd.exists() else -1
            calls = {"n": 0}

            def _fake_monotonic() -> float:
                calls["n"] += 1
                return 100.0 if calls["n"] <= 5 else 200.0

            with mock.patch.object(BUNDLE.time, "monotonic", side_effect=_fake_monotonic):
                mid_res, mid_trunc, mid_reason = BUNDLE.search_entries(
                    root, root, "tout_", limit=200, max_seconds=1.0, return_reason=True
                )
            self.assertLess(len(mid_res), 50)
            self.assertTrue(mid_trunc)
            self.assertEqual(mid_reason, "timeout")
            if fds_before >= 0:
                fds_after = len(list(proc_fd.iterdir()))
                self.assertLessEqual(fds_after, fds_before, f"fd leak: before={fds_before} after={fds_after}")

            # Symlink confinement and active staging exclusion stay intact with return_reason=True
            with BUNDLE.StagingScope(root, root=root, kind="upload", is_dir=False) as sc:
                fd = sc.open_file()
                os.write(fd, b"staged")
                os.close(fd)
                stg_res, stg_trunc, stg_reason = BUNDLE.search_entries(
                    root, root, ".tfb-tmp-", limit=200, return_reason=True
                )
                self.assertEqual(stg_res, [])
                self.assertFalse(stg_trunc)
                self.assertIsNone(stg_reason)
                sym_res, sym_trunc, sym_reason = BUNDLE.search_entries(
                    root, root, "tout_outside", limit=200, follow_symlinks=False, return_reason=True
                )
                self.assertEqual(sym_res, [])
                self.assertFalse(sym_trunc)
                self.assertIsNone(sym_reason)


