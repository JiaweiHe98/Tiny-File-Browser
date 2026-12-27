"""Unit tests for filesystem confinement, symlinks, Range parsing, and multipart parsing."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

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
                BUNDLE.safe_upload_target(root, uploads, "folder\\sub file.txt"),
                uploads / "folder" / "sub file.txt",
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
