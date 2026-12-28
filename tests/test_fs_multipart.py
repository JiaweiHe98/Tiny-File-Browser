"""Unit tests for filesystem confinement, symlinks, Range parsing, and multipart parsing."""

from __future__ import annotations

import errno
import hashlib
import os
from pathlib import Path
import subprocess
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
            real_rename = os.rename

            def _make_exdev_link(src_obj: Path):
                src_abs = os.path.abspath(str(src_obj))

                def _fake_link(s, d):
                    if os.path.abspath(str(s)) == src_abs:
                        raise OSError(errno.EXDEV, "cross-device link")
                    return real_link(s, d)

                return _fake_link

            def _make_exdev_rename(src_obj: Path):
                src_abs = os.path.abspath(str(src_obj))

                def _fake_rename(s, d):
                    if os.path.abspath(str(s)) == src_abs:
                        raise OSError(errno.EXDEV, "cross-device link")
                    return real_rename(s, d)

                return _fake_rename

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

            # 3d. Directory EXDEV: rmtree failure raises CrossDevicePartialMoveError, then happy path succeeds
            mv_d = root / "mv_dir"
            mv_d.mkdir()
            (mv_d / "inner.txt").write_bytes(b"dir-bytes")
            real_rmtree = shutil.rmtree

            def _fail_src_rmtree(path_obj, *args, **kwargs):
                if Path(path_obj) == mv_d:
                    raise PermissionError("cannot remove source dir")
                return real_rmtree(path_obj, *args, **kwargs)

            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "rename", side_effect=_make_exdev_rename(mv_d)),
                mock.patch.object(shutil, "rmtree", side_effect=_fail_src_rmtree),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError):
                    BUNDLE.move_entry_no_clobber(mv_d, exdev_dst / "mv_dir_partial")
            self.assertEqual((mv_d / "inner.txt").read_bytes(), b"dir-bytes")
            self.assertEqual((exdev_dst / "mv_dir_partial" / "inner.txt").read_bytes(), b"dir-bytes")

            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "rename", side_effect=_make_exdev_rename(mv_d)),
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
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "rename", side_effect=_make_exdev_rename(mv_s)),
                mock.patch.object(Path, "unlink", _fail_sym_unlink),
            ):
                with self.assertRaises(BUNDLE.CrossDevicePartialMoveError):
                    BUNDLE.move_entry_no_clobber(mv_s, exdev_dst / "mv_sym_partial")
            self.assertTrue(mv_s.is_symlink())
            self.assertEqual(os.readlink(exdev_dst / "mv_sym_partial"), "exdev-target")

            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "rename", side_effect=_make_exdev_rename(mv_s)),
            ):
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

            # Verify fallback os.rename ENOTEMPTY advances cleanly from "myfolder (2)" to "myfolder (3)"
            import shutil

            shutil.rmtree(copied2)
            real_rename = os.rename
            raised_once = {"flag": False}

            def _enotempty_on_2(s, d):
                if not raised_once["flag"] and Path(d).name == "myfolder (2)":
                    raised_once["flag"] = True
                    raise OSError(errno.ENOTEMPTY, "directory not empty")
                return real_rename(s, d)

            with (
                mock.patch.object(BUNDLE, "_fs_try_rename_noreplace", return_value=False),
                mock.patch.object(os, "rename", side_effect=_enotempty_on_2),
            ):
                copied3 = BUNDLE.copy_tree_staged(src, root, "myfolder", allow_rename=True)
            self.assertTrue(raised_once["flag"])
            self.assertEqual(copied3, root / "myfolder (3)")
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




