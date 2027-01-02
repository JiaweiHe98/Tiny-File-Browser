"""Comprehensive edge-case, error-path, CLI, archive, WebSocket, and dev/bundle parity tests."""

from __future__ import annotations

import ast
import io
import json
import os
from pathlib import Path
import socket
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

from .helpers import BUNDLE, REPO_ROOT, ServerCase


class DevBundleParityAndHelpersTests(unittest.TestCase):
    def test_dev_package_matches_bundled_file_browser_html_and_version(self) -> None:
        import importlib.util
        import tfb
        from tfb import assets as dev_assets

        version_file = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(tfb.__version__, version_file)
        self.assertEqual(BUNDLE.__version__, version_file)

        dev_html = dev_assets.render_shell_html(tfb.APP_NAME, tfb.__version__)
        bundle_html = BUNDLE.render_shell_html(BUNDLE.APP_NAME, BUNDLE.__version__)

        # Dev shell stays unminified and readable; bundle shell is compiled and significantly smaller.
        self.assertIn("[hidden] { display: none !important; }", dev_html)
        self.assertLess(len(bundle_html), int(len(dev_html) * 0.75))

        # Compiling the dev static files through scripts/build.py must match the bundle byte-for-byte.
        build_spec = importlib.util.spec_from_file_location("tfb_build_mod", REPO_ROOT / "scripts" / "build.py")
        assert build_spec and build_spec.loader
        build_mod = importlib.util.module_from_spec(build_spec)
        build_spec.loader.exec_module(build_mod)
        index_raw, css_raw, js_raw = build_mod.load_static_assets()
        compiled_dev_html = build_mod.compile_shell_html(index_raw, css_raw, js_raw, tfb.APP_NAME, tfb.__version__)
        self.assertEqual(compiled_dev_html, bundle_html)

        import re

        self.assertIn("[hidden]{display:none!important}", bundle_html)
        self.assertIn("Wrap: On", bundle_html)
        self.assertNotIn("<select", bundle_html)
        self.assertIn('id="conflict-dropdown"', bundle_html)
        self.assertIn("dropdown-panel", bundle_html)
        self.assertIn('id="confirm-dialog"', bundle_html)
        self.assertIn('id="picker-dialog"', bundle_html)
        self.assertIn('id="preview-sha-bar"', bundle_html)
        self.assertIn('id="name-tooltip"', bundle_html)
        self.assertIn('id="preview-fullscreen-btn"', bundle_html)
        self.assertIn("preview-exif-drawer", bundle_html)
        self.assertIn('id="floating-dock"', bundle_html)
        for required_id in (
            'id="diff-dialog"',
            'id="diff-summary-bar"',
            'id="diff-stale-banner"',
            'id="diff-minimap"',
            'id="card-grid-view"',
            'id="marquee-box"',
            'id="view-toggle"',
            'id="preview-hex-btn"',
            'id="preview-cancel-edit-btn"',
            'id="preview-dirty-badge"',
            'id="confirm-alt-btn"',
            'id="drop-pill"',
            'sort-control-group',
            'id="sort-dir-btn"',
            'sort-dir-label',
        ):
            self.assertIn(required_id, bundle_html)

        self.assertNotIn("selection.zip", js_raw)
        js_no_comments = re.sub(r"//.*|/\*[\s\S]*?\*/", "", js_raw)
        native_calls = re.findall(r"\b(?:window\.)?(?:confirm|prompt|alert)\s*\(", js_no_comments)
        self.assertEqual(native_calls, [], f"Unexpected native browser dialogs in js/*.js: {native_calls}")

    def test_v233_static_ui_contracts_neutral_focus_dead_code_removal_and_bundle_parity(self) -> None:
        import importlib.util
        import re
        import tfb
        from tfb import assets as dev_assets

        dev_html = dev_assets.render_shell_html(tfb.APP_NAME, tfb.__version__)
        bundle_html = BUNDLE.render_shell_html(BUNDLE.APP_NAME, BUNDLE.__version__)

        build_spec = importlib.util.spec_from_file_location("tfb_build_mod_v233", REPO_ROOT / "scripts" / "build.py")
        assert build_spec and build_spec.loader
        build_mod = importlib.util.module_from_spec(build_spec)
        build_spec.loader.exec_module(build_mod)
        index_raw, css_raw, js_raw = build_mod.load_static_assets()
        self.assertEqual(build_mod.compile_shell_html(index_raw, css_raw, js_raw, tfb.APP_NAME, tfb.__version__), bundle_html)

        # #26: Neutral tabindex="-1" focus targets on preview, diff, and help dialogs ONLY.
        for dlg_id in ("preview-dialog", "diff-dialog", "help-dialog"):
            m_dev = re.search(rf'<dialog[^>]*\bid="{dlg_id}"[^>]*>', dev_html)
            m_bun = re.search(rf'<dialog[^>]*\bid="{dlg_id}"[^>]*>', bundle_html)
            self.assertIsNotNone(m_dev, f"missing dev dialog {dlg_id}")
            self.assertIsNotNone(m_bun, f"missing bundle dialog {dlg_id}")
            assert m_dev is not None and m_bun is not None
            self.assertIn('tabindex="-1"', m_dev.group(0))
            self.assertIn('tabindex="-1"', m_bun.group(0))
        for dlg_id in ("picker-dialog", "prompt-dialog", "confirm-dialog"):
            m_dev = re.search(rf'<dialog[^>]*\bid="{dlg_id}"[^>]*>', dev_html)
            m_bun = re.search(rf'<dialog[^>]*\bid="{dlg_id}"[^>]*>', bundle_html)
            self.assertIsNotNone(m_dev, f"missing dev dialog {dlg_id}")
            self.assertIsNotNone(m_bun, f"missing bundle dialog {dlg_id}")
            assert m_dev is not None and m_bun is not None
            self.assertNotIn("tabindex=", m_dev.group(0))
            self.assertNotIn("tabindex=", m_bun.group(0))

        # CSS invariants: .modal:focus outline reset and #footer-stats tabular-nums in dev and compiled bundle.
        self.assertRegex(dev_html, r"\.modal:focus\s*\{\s*outline:\s*none;?\s*\}")
        self.assertRegex(bundle_html, r"\.modal:focus\{outline:none\}")
        self.assertRegex(dev_html, r"#footer-stats\s*\{\s*font-variant-numeric:\s*tabular-nums;?\s*\}")
        self.assertRegex(bundle_html, r"#footer-stats\{font-variant-numeric:tabular-nums\}")

        # Part B.1: compact bulk buttons keep short labels with full "Move to..." / "Copy to..." titles.
        for btn_id, expected_title, expected_label in (
            ("bulk-move-btn", "Move to...", "Move"),
            ("bulk-copy-btn", "Copy to...", "Copy"),
        ):
            pat = rf'<button[^>]*\bid="{btn_id}"[^>]*>{expected_label}</button>'
            m_dev = re.search(pat, dev_html)
            m_bun = re.search(pat, bundle_html)
            self.assertIsNotNone(m_dev, f"missing {btn_id} in dev HTML")
            self.assertIsNotNone(m_bun, f"missing {btn_id} in bundle HTML")
            assert m_dev is not None and m_bun is not None
            self.assertIn(f'title="{expected_title}"', m_dev.group(0))
            self.assertIn(f'title="{expected_title}"', m_bun.group(0))

        # Part B.2 & B.11: removed dead v2.3.0 coarse scaffolding and obsolete menu/picker hooks.
        for removed_tok in (
            'id="picker-notice"',
            ".picker-notice",
            ".menu-item-meta",
            ".menu-item-text",
            "menu-item-meta",
            "menu-item-text",
            "_verifyCoarseFileContinuity",
            "formatCoarseVerificationNotice",
        ):
            self.assertNotIn(removed_tok, dev_html, f"dev shell retains removed token {removed_tok!r}")
            self.assertNotIn(removed_tok, bundle_html, f"bundle shell retains removed token {removed_tok!r}")
            self.assertNotIn(removed_tok, index_raw + css_raw + js_raw, f"raw assets retain {removed_tok!r}")

        # Zero <select> and zero native dialog calls in both dev and bundle shells.
        self.assertNotIn("<select", dev_html.lower())
        self.assertNotIn("<select", bundle_html.lower())
        js_no_comments = re.sub(r"//.*|/\*[\s\S]*?\*/", "", js_raw)
        native_calls = re.findall(r"\b(?:window\.)?(?:confirm|prompt|alert)\s*\(", js_no_comments)
        self.assertEqual(native_calls, [], f"Unexpected native browser dialogs: {native_calls}")

    def test_http_handler_flat_mixin_split_dev_bundle_parity(self) -> None:
        import importlib.util
        import tfb.http_handler as dev_http_handler

        build_spec = importlib.util.spec_from_file_location("tfb_build_mod_mixins", REPO_ROOT / "scripts" / "build.py")
        assert build_spec and build_spec.loader
        build_mod = importlib.util.module_from_spec(build_spec)
        build_spec.loader.exec_module(build_mod)

        expected_modules = [
            "http_base.py",
            "http_api_read.py",
            "http_api_write.py",
            "http_transfer.py",
            "http_upload.py",
            "http_handler.py",
        ]
        for fname in expected_modules:
            self.assertTrue((REPO_ROOT / "src" / "tfb" / fname).is_file(), fname)
        module_indices = [build_mod.MODULE_ORDER.index(fname) for fname in expected_modules]
        self.assertEqual(module_indices, sorted(module_indices))

        mro_names = [cls.__name__ for cls in dev_http_handler.FileBrowserHandler.__mro__]
        expected_mro_prefix = [
            "FileBrowserHandler",
            "_HttpReadApiMixin",
            "_HttpWriteApiMixin",
            "_HttpTransferMixin",
            "_HttpUploadMixin",
            "_HttpBaseMixin",
            "BaseHTTPRequestHandler",
        ]
        self.assertEqual(mro_names[: len(expected_mro_prefix)], expected_mro_prefix)

        def _custom_methods(cls: type) -> set[str]:
            methods: set[str] = set()
            for base in cls.__mro__:
                if base.__name__ == "BaseHTTPRequestHandler":
                    break
                for name, val in base.__dict__.items():
                    if not name.startswith("__") and callable(val):
                        methods.add(name)
            return methods

        dev_methods = _custom_methods(dev_http_handler.FileBrowserHandler)
        bundle_methods = _custom_methods(BUNDLE.FileBrowserHandler)
        self.assertEqual(dev_methods, bundle_methods)
        self.assertIn("_route_get", dev_methods)
        self.assertIn("_route_post", dev_methods)

        handler_tree = ast.parse(
            (REPO_ROOT / "src" / "tfb" / "http_handler.py").read_text(encoding="utf-8"),
            filename="src/tfb/http_handler.py",
        )
        handler_cls = next(
            node for node in handler_tree.body if isinstance(node, ast.ClassDef) and node.name == "FileBrowserHandler"
        )
        direct_methods = {n.name for n in handler_cls.body if isinstance(n, ast.FunctionDef)}
        self.assertIn("_route_get", direct_methods)
        self.assertIn("_route_post", direct_methods)

    def test_is_binary_bytes_matrix_and_expanded_preview_kinds(self) -> None:
        self.assertFalse(BUNDLE.is_binary_bytes(b""))
        self.assertTrue(BUNDLE.is_binary_bytes(b"abc\x00def"))
        self.assertTrue(BUNDLE.is_binary_bytes(b"\x01" * 3 + b"a" * 97))
        self.assertFalse(BUNDLE.is_binary_bytes(b"\x01" * 2 + b"a" * 98))
        self.assertFalse(BUNDLE.is_binary_bytes(b"\x1b[31mred\x1b[0m\n"))
        self.assertTrue(BUNDLE.is_binary_bytes(b"hello\xff\xfe"))
        # 8,192 B boundary splitting 3-byte CJK and 4-byte emoji UTF-8 sequences
        cjk_split = (b"a" * 8190) + "中".encode("utf-8")
        emoji_split = (b"a" * 8191) + "😀".encode("utf-8")
        self.assertFalse(BUNDLE.is_binary_bytes(cjk_split))
        self.assertFalse(BUNDLE.is_binary_bytes(emoji_split))
        self.assertTrue(BUNDLE.is_binary_bytes(b"a" * 8191 + b"\xff"))

        for fname in (
            "cert.pem", "ca.crt", "id_rsa.key", "id_ed25519.pub",
            "playlist.m3u", "main.nim", "authorized_keys", "Caddyfile",
        ):
            self.assertEqual(BUNDLE.preview_kind_for(Path(fname), BUNDLE.guess_mime(Path(fname))), "text", fname)
        self.assertEqual(BUNDLE.preview_kind_for(Path("logo.svg"), "image/svg+xml"), "image")
        for fname in ("weights.bin", "cert.der", "blob.unknown"):
            self.assertIsNone(BUNDLE.preview_kind_for(Path(fname), BUNDLE.guess_mime(Path(fname))), fname)

    def test_breadcrumbs_preview_kind_and_inspect_entry_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
            root = Path(tmp).resolve()
            nested = root / "a" / "b" / "c"
            nested.mkdir(parents=True)
            crumbs = BUNDLE.breadcrumbs_for(root, nested)
            self.assertEqual([c["path"] for c in crumbs], ["/", "/a", "/a/b", "/a/b/c"])
            self.assertEqual(BUNDLE.breadcrumbs_for(root, root), [{"name": "/", "path": "/", "href": "/"}])

            self.assertEqual(BUNDLE.preview_kind_for(Path("doc.pdf"), "application/pdf"), "pdf")
            self.assertEqual(BUNDLE.preview_kind_for(Path("pic.png"), "image/png"), "image")
            self.assertEqual(BUNDLE.preview_kind_for(Path("vid.mp4"), "video/mp4"), "video")
            self.assertEqual(BUNDLE.preview_kind_for(Path("snd.mp3"), "audio/mpeg"), "audio")
            self.assertEqual(BUNDLE.preview_kind_for(Path("Makefile"), "application/octet-stream"), "text")
            self.assertIsNone(BUNDLE.preview_kind_for(Path("weights.bin"), "application/octet-stream"))

            # Valid inside-root file symlink & dir symlink
            target_file = root / "real.txt"
            target_file.write_text("hello", encoding="utf-8")
            file_link = root / "link.txt"
            file_link.symlink_to(target_file)
            info_f = BUNDLE.inspect_entry(root, file_link)
            self.assertEqual(info_f["kind"], "symlink")
            self.assertFalse(info_f["is_dir"])
            self.assertFalse(info_f["broken"])
            self.assertFalse(info_f["escaped"])
            self.assertEqual(info_f["size"], 5)
            self.assertTrue(info_f["mime"])
            self.assertEqual(info_f["preview"], "text")

            dir_link = root / "link_a"
            dir_link.symlink_to(root / "a")
            info_d = BUNDLE.inspect_entry(root, dir_link)
            self.assertTrue(info_d["is_dir"])
            self.assertIsNone(info_d["size"])

            # Direct POSIX FIFO and symlink to FIFO must omit size, mime, and preview
            pipe = root / "pipe.fifo"
            os.mkfifo(pipe)
            info_pipe = BUNDLE.inspect_entry(root, pipe)
            self.assertEqual(info_pipe["kind"], "other")
            self.assertIsNone(info_pipe["size"])
            self.assertEqual(info_pipe["mime"], "")
            self.assertIsNone(info_pipe["preview"])
            pipe_link = root / "link_pipe.txt"
            pipe_link.symlink_to(pipe)
            info_pl = BUNDLE.inspect_entry(root, pipe_link)
            self.assertEqual(info_pl["kind"], "symlink")
            self.assertIsNone(info_pl["size"])
            self.assertEqual(info_pl["mime"], "")
            self.assertIsNone(info_pl["preview"])

            # Outside symlink with follow_symlinks=True vs False
            outside = Path(outside_tmp).resolve() / "ext.txt"
            outside.write_text("outside-content", encoding="utf-8")
            ext_link = root / "ext_link"
            ext_link.symlink_to(outside)
            self.assertTrue(BUNDLE.inspect_entry(root, ext_link, follow_symlinks=False)["escaped"])
            allowed = BUNDLE.inspect_entry(root, ext_link, follow_symlinks=True)
            self.assertFalse(allowed["escaped"])
            self.assertEqual(allowed["size"], len("outside-content"))

            # Non-existent entry returns None
            self.assertIsNone(BUNDLE.inspect_entry(root, root / "does-not-exist"))

    def test_safe_upload_target_blocks_symlink_and_nul_escapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
            root = Path(tmp).resolve()
            outside_dir = Path(outside_tmp).resolve()
            (root / "escape_dir").symlink_to(outside_dir)
            (root / "escape_file").symlink_to(outside_dir / "x.txt")

            self.assertIsNone(BUNDLE.safe_upload_target(root, root, "bad\x00.txt"))
            self.assertIsNone(BUNDLE.safe_upload_target(root, root, "escape_dir/pwn.txt"))
            self.assertIsNone(BUNDLE.safe_upload_target(root, root, "escape_file"))
            self.assertIsNone(BUNDLE.safe_upload_target(root, outside_dir, "x.txt"))

    def test_search_entries_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
            root = Path(tmp).resolve()
            for idx in range(5):
                (root / f"match_{idx}.txt").write_text("x", encoding="utf-8")
            outside = Path(outside_tmp).resolve()
            (outside / "match_outside.txt").write_text("y", encoding="utf-8")
            (root / "ext_dir").symlink_to(outside)

            # Empty query
            self.assertEqual(BUNDLE.search_entries(root, root, "   "), ([], False))

            # Truncation by limit
            res, trunc = BUNDLE.search_entries(root, root, "match_", limit=2)
            self.assertEqual(len(res), 2)
            self.assertTrue(trunc)

            # Default skips symlinked outside directory; follow_symlinks=True finds it
            res_safe, _ = BUNDLE.search_entries(root, root, "match_outside", follow_symlinks=False)
            self.assertEqual(res_safe, [])
            res_follow, _ = BUNDLE.search_entries(root, root, "match_outside", follow_symlinks=True)
            self.assertEqual(len(res_follow), 1)

    def test_multipart_header_edge_cases(self) -> None:
        # Escaped quote inside quoted header parameter
        params = BUNDLE.parse_content_disposition(r'form-data; name="files"; filename="a\"b;c.txt"')
        self.assertEqual(params["filename"], 'a"b;c.txt')
        # Unknown charset falls back to utf-8
        params2 = BUNDLE.parse_content_disposition("form-data; filename*=NO_SUCH_ENC''hello%20world.txt")
        self.assertEqual(params2["filename"], "hello world.txt")
        self.assertIsNone(BUNDLE.parse_content_type_boundary(""))
        self.assertIsNone(BUNDLE.parse_content_type_boundary("multipart/form-data; charset=utf-8"))

    def test_v224_wave1_dev_bundle_symbol_parity(self) -> None:
        from tfb import config as tfb_config
        from tfb import fs as tfb_fs

        expected_save_body = 12 * 1024 * 1024 + 65536
        self.assertEqual(tfb_config.ServerConfig(root=Path(".")).max_save_body_bytes, expected_save_body)
        self.assertEqual(BUNDLE.ServerConfig(root=Path(".")).max_save_body_bytes, expected_save_body)

        symbols = (
            "register_staging_path",
            "unregister_staging_path",
            "is_active_staging_path",
            "make_staging_path",
            "get_dir_lock",
            "fsync_file_and_parent",
            "entry_kind_from_mode",
            "make_entry_rev",
            "make_content_rev",
            "rev_matches_entry",
            "inspect_text_bytes",
            "reconstruct_text_bytes",
            "compute_open_file_sha256",
            "publish_file_no_clobber",
            "move_entry_no_clobber",
        )
        for name in symbols:
            self.assertTrue(callable(getattr(tfb_fs, name, None)), f"tfb.fs missing {name}")
            self.assertTrue(callable(getattr(BUNDLE, name, None)), f"BUNDLE missing {name}")

        sample = b"\xef\xbb\xbfalpha\r\nbeta\r\n"
        self.assertEqual(tfb_fs.inspect_text_bytes(sample), BUNDLE.inspect_text_bytes(sample))
        self.assertEqual(
            tfb_fs.reconstruct_text_bytes("alpha\nbeta\n", eol="CRLF", bom=True),
            BUNDLE.reconstruct_text_bytes("alpha\nbeta\n", eol="CRLF", bom=True),
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f = root / "p.txt"
            f.write_bytes(b"parity")
            st = f.lstat()
            self.assertEqual(tfb_fs.entry_kind_from_mode(st.st_mode), BUNDLE.entry_kind_from_mode(st.st_mode))
            self.assertEqual(tfb_fs.make_entry_rev(f, st), BUNDLE.make_entry_rev(f, st))
            self.assertEqual(
                tfb_fs.make_etag(st, content_sha256="f" * 64),
                BUNDLE.make_etag(st, content_sha256="f" * 64),
            )
            self.assertEqual(
                tfb_fs.resolve_browse_path(root, "/p.txt", encoded=False),
                BUNDLE.resolve_browse_path(root, "/p.txt", encoded=False),
            )

    def test_v225_wave2_dev_vs_bundle_parity(self) -> None:
        from tfb import fs as tfb_fs

        exc_names = (
            "NoClobberUnsupportedError",
            "SecondaryDataUnsupportedError",
            "CopyCoherenceError",
            "CrossDevicePartialMoveError",
        )
        fn_names = (
            "register_staging_inode",
            "open_dir_fd",
            "unlink_staging_by_dir_fd",
            "track_active_upload_ancestors",
            "release_active_upload_ancestors",
            "has_active_upload_in_dir",
            "close_fd_quiet",
            "rename_dir_no_clobber",
            "read_secondary_data",
            "write_and_verify_secondary_data",
            "copy_file_verified",
            "move_entry_exdev_verified",
        )
        for name in exc_names:
            self.assertTrue(issubclass(getattr(tfb_fs, name), OSError), f"tfb.fs missing {name}")
            self.assertTrue(issubclass(getattr(BUNDLE, name), OSError), f"BUNDLE missing {name}")
        for name in fn_names:
            self.assertTrue(callable(getattr(tfb_fs, name, None)), f"tfb.fs missing {name}")
            self.assertTrue(callable(getattr(BUNDLE, name, None)), f"BUNDLE missing {name}")

        # Verify behavioral parity on CrossDevicePartialMoveError.retained_sources and SecondaryDataUnsupportedError.failed_attrs
        e_dev = tfb_fs.CrossDevicePartialMoveError(Path("/a"), Path("/b"), "drift", retained_sources=["/a/late"])
        e_bun = BUNDLE.CrossDevicePartialMoveError(Path("/a"), Path("/b"), "drift", retained_sources=["/a/late"])
        self.assertEqual(e_dev.retained_sources, e_bun.retained_sources)

        s_dev = tfb_fs.SecondaryDataUnsupportedError(Path("/a"), ["user.k"])
        s_bun = BUNDLE.SecondaryDataUnsupportedError(Path("/a"), ["user.k"])
        self.assertEqual(s_dev.failed_attrs, s_bun.failed_attrs)
        self.assertEqual(s_dev.errno, s_bun.errno)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f = root / "parity_w2.txt"
            f.write_bytes(b"wave2-parity")
            sym = root / "parity_sym"
            sym.symlink_to(f)
            self.assertEqual(tfb_fs.read_secondary_data(f), BUNDLE.read_secondary_data(f))
            self.assertIsNone(tfb_fs._fs_read_rsrc_fork(sym))
            self.assertIsNone(BUNDLE._fs_read_rsrc_fork(sym))

    def test_v225_wave2d_dev_vs_bundle_strict_lock_parity(self) -> None:
        import ctypes
        import errno
        import inspect
        import shutil
        import sys
        import types
        from tfb import fs as tfb_fs

        for mod, label in ((tfb_fs, "dev"), (BUNDLE, "bundle")):
            for fn_name in ("copy_tree_staged", "_fs_copy_tree_staged_with_manifest"):
                param = inspect.signature(getattr(mod, fn_name)).parameters["strict_no_clobber"]
                self.assertEqual(param.kind, inspect.Parameter.KEYWORD_ONLY, f"{label}.{fn_name}")
                self.assertIs(param.default, True, f"{label}.{fn_name}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src_f = root / "p_ex_src.txt"
            src_f.write_bytes(b"exdev")
            dst_f = root / "p_ex_dst.txt"

            class _ExdevFn:
                argtypes = None
                restype = None

                def __call__(self, *_args):
                    ctypes.set_errno(errno.EXDEV)
                    return -1

            fn_attr = "renameat2" if sys.platform.startswith("linux") else "renameatx_np"
            fake_libc = types.SimpleNamespace(**{fn_attr: _ExdevFn()})
            for mod, label in ((tfb_fs, "dev"), (BUNDLE, "bundle")):
                with mock.patch.object(ctypes, "CDLL", return_value=fake_libc):
                    with self.assertRaises(OSError) as ctx:
                        mod._fs_try_rename_noreplace(src_f, dst_f)
                self.assertEqual(ctx.exception.errno, errno.EXDEV, label)

            d_src = root / "p_tree"
            d_src.mkdir()
            (d_src / "file.txt").write_bytes(b"tree-parity")
            for mod, label in ((tfb_fs, "dev"), (BUNDLE, "bundle")):
                with mock.patch.object(mod, "_fs_try_rename_noreplace", return_value=False):
                    pub1 = mod.copy_tree_staged(d_src, root, f"out_def_{label}", allow_rename=False)
                    self.assertEqual(pub1, root / f"out_def_{label}", label)
                    with self.assertRaises(FileExistsError, msg=f"{label} existing"):
                        mod.copy_tree_staged(d_src, root, f"out_def_{label}", allow_rename=False)
                    pub2 = mod.copy_tree_staged(d_src, root, f"out_f_{label}", allow_rename=False, strict_no_clobber=False)
                    self.assertEqual(pub2, root / f"out_f_{label}", label)
                self.assertFalse(any(p.name.startswith(".tfb-tmp-dir-") for p in root.iterdir()), label)

            real_rmtree = shutil.rmtree
            for mod, label in ((tfb_fs, "dev"), (BUNDLE, "bundle")):
                mv_src = root / f"p_mv_{label}"
                mv_src.mkdir()
                (mv_src / "child.txt").write_bytes(b"rmdir-only")
                mv_abs = os.path.abspath(str(mv_src))

                def _forbid(p, *args, _ma=mv_abs, **kwargs):
                    pa = os.path.abspath(str(p))
                    if pa == _ma or pa.startswith(_ma + os.sep):
                        raise AssertionError(f"shutil.rmtree called on src for {label}: {p}")
                    return real_rmtree(p, *args, **kwargs)

                with mock.patch.object(shutil, "rmtree", side_effect=_forbid):
                    mod._fs_move_exdev_no_clobber(mv_src, root / f"p_mv_dst_{label}")
                self.assertFalse(mv_src.exists(), label)
                self.assertEqual((root / f"p_mv_dst_{label}" / "child.txt").read_bytes(), b"rmdir-only")

    def test_v224_wave1d_dev_vs_bundle_strict_428_and_backslash_parity(self) -> None:
        import http.client
        from tfb import config as tfb_config
        from tfb import http_handler as tfb_http_handler
        from tfb import server as tfb_server

        def _spawn(mod_cfg, mod_srv, mod_handler, root: Path) -> tuple[str, int]:
            cfg = mod_cfg.ServerConfig(root=root, bind="127.0.0.1", port=0, ws_ping_interval=0.0)
            srv = mod_srv.ReusableTCPServer(("127.0.0.1", 0), mod_handler.FileBrowserHandler, config=cfg)
            host, port = srv.server_address[:2]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()

            def _stop() -> None:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

            self.addCleanup(_stop)
            return host, port

        def _post(host: str, port: int, path: str, body: bytes | str, headers: dict[str, str]) -> tuple[int, dict[str, object]]:
            raw = body.encode("utf-8") if isinstance(body, str) else body
            conn = http.client.HTTPConnection(host, port, timeout=5)
            try:
                conn.request("POST", path, body=raw, headers=headers)
                resp = conn.getresponse()
                payload = json.loads(resp.read().decode("utf-8"))
                return resp.status, payload
            finally:
                conn.close()

        boundary = "PARITYBS"
        mp_file = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="files"; filename="a\\b.txt"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
            "data\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        mp_dir = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="empty_dirs"\r\n\r\n'
            '["bad\\\\dir"]\r\n'
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        mp_hdrs = {"Content-Type": f"multipart/form-data; boundary={boundary}"}

        requests_matrix: list[tuple[str, str, bytes | str, dict[str, str]]] = [
            ("save", "/_tfb/api/save", json.dumps({"path": "/a.txt", "content": "x"}), {"Content-Type": "application/json"}),
            ("rename", "/_tfb/api/rename", json.dumps({"path": "/a.txt", "new_name": "b.txt"}), {"Content-Type": "application/json"}),
            ("move", "/_tfb/api/move", json.dumps({"sources": ["/a.txt"], "destination": "/dst"}), {"Content-Type": "application/json"}),
            ("delete", "/_tfb/api/delete", json.dumps({"paths": ["/a.txt"]}), {"Content-Type": "application/json"}),
            ("legacy_rename", "/a.txt?action=rename", "name=b.txt", {"Content-Type": "application/x-www-form-urlencoded"}),
            ("legacy_delete", "/a.txt?action=delete", b"", {}),
            ("upload_raw_bs", "/_tfb/api/upload?path=/", b"bad", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a\\b.txt"}),
            ("upload_mp_file_bs", "/_tfb/api/upload?path=/", mp_file, mp_hdrs),
            ("upload_mp_dir_bs", "/_tfb/api/upload?path=/", mp_dir, mp_hdrs),
        ]

        with tempfile.TemporaryDirectory() as d_dev, tempfile.TemporaryDirectory() as d_bun:
            root_dev = Path(d_dev).resolve()
            root_bun = Path(d_bun).resolve()
            for r in (root_dev, root_bun):
                (r / "a.txt").write_text("orig", encoding="utf-8")
                (r / "dst").mkdir()

            dev_hp = _spawn(tfb_config, tfb_server, tfb_http_handler, root_dev)
            bun_hp = _spawn(BUNDLE, BUNDLE, BUNDLE, root_bun)

            for label, path, body, hdrs in requests_matrix:
                s_dev, p_dev = _post(dev_hp[0], dev_hp[1], path, body, hdrs)
                s_bun, p_bun = _post(bun_hp[0], bun_hp[1], path, body, hdrs)
                self.assertEqual(s_dev, s_bun, f"status drift on {label}: dev={p_dev} bundle={p_bun}")
                self.assertEqual(p_dev, p_bun, f"payload drift on {label}: dev={p_dev} bundle={p_bun}")
                expected_status = 400 if label.startswith("upload_") else 428
                self.assertEqual(s_dev, expected_status, label)

            for r in (root_dev, root_bun):
                self.assertEqual((r / "a.txt").read_text(encoding="utf-8"), "orig")
                self.assertEqual(sorted(p.name for p in r.iterdir()), ["a.txt", "dst"])
                self.assertEqual(list((r / "dst").iterdir()), [])

    def test_v224_wave2_dev_vs_bundle_parity(self) -> None:
        import http.client
        from tfb import archive as tfb_archive
        from tfb import config as tfb_config
        from tfb import fs as tfb_fs
        from tfb import http_handler as tfb_http_handler
        from tfb import http_upload as tfb_http_upload
        from tfb import server as tfb_server

        for mod, name in (
            (tfb_fs, "CrossDevicePartialMoveError"),
            (tfb_fs, "_fs_check_batch_overlaps"),
            (tfb_fs, "copy_tree_staged"),
            (tfb_archive, "preflight_archive_items"),
            (tfb_http_upload, "_HttpPathConflictError"),
            (tfb_http_upload, "_http_ensure_upload_parent"),
        ):
            self.assertTrue(hasattr(mod, name), f"dev module missing {name}")
            self.assertTrue(hasattr(BUNDLE, name), f"BUNDLE missing {name}")
        self.assertTrue(callable(getattr(tfb_archive.ChunkedStreamWriter, "abort", None)))
        self.assertTrue(callable(getattr(BUNDLE.ChunkedStreamWriter, "abort", None)))

        def _spawn(mod_cfg, mod_srv, mod_handler, root: Path) -> tuple[str, int]:
            cfg = mod_cfg.ServerConfig(root=root, bind="127.0.0.1", port=0, ws_ping_interval=0.0)
            srv = mod_srv.ReusableTCPServer(("127.0.0.1", 0), mod_handler.FileBrowserHandler, config=cfg)
            host, port = srv.server_address[:2]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()

            def _stop() -> None:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

            self.addCleanup(_stop)
            return host, port

        def _post(host: str, port: int, path: str, body: bytes | str, headers: dict[str, str]) -> tuple[int, dict[str, object]]:
            raw = body.encode("utf-8") if isinstance(body, str) else body
            conn = http.client.HTTPConnection(host, port, timeout=5)
            try:
                conn.request("POST", path, body=raw, headers=headers)
                resp = conn.getresponse()
                return resp.status, json.loads(resp.read().decode("utf-8"))
            finally:
                conn.close()

        with tempfile.TemporaryDirectory() as d_dev, tempfile.TemporaryDirectory() as d_bun:
            root_dev = Path(d_dev).resolve()
            root_bun = Path(d_bun).resolve()
            for r in (root_dev, root_bun):
                (r / "sub").mkdir()
                (r / "sub" / "child.txt").write_text("c", encoding="utf-8")
                (r / "blocker").write_text("b", encoding="utf-8")
                (r / "dest").mkdir()
                unr = r / "unreadable.txt"
                unr.write_text("nope", encoding="utf-8")
                os.chmod(unr, 0o000)
                self.addCleanup(lambda p=unr: os.chmod(p, 0o644) if p.exists() else None)

            dev_hp = _spawn(tfb_config, tfb_server, tfb_http_handler, root_dev)
            bun_hp = _spawn(BUNDLE, BUNDLE, BUNDLE, root_bun)

            cases: list[tuple[str, str, bytes | str, dict[str, str], int, str]] = [
                ("copy_overlap", "/_tfb/api/copy", json.dumps({"sources": ["/sub", "/sub/child.txt"], "destination": "/dest"}), {"Content-Type": "application/json"}, 400, ""),
                ("upload_path_conflict", "/_tfb/api/upload?path=/&conflict=rename", b"x", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "blocker/file.txt"}, 409, "path_conflict"),
                ("archive_preflight_403", "/_tfb/api/archive", json.dumps({"paths": ["/unreadable.txt"], "format": "zip"}), {"Content-Type": "application/json"}, 403, ""),
            ]
            for label, path, body, hdrs, exp_status, exp_code in cases:
                s_dev, p_dev = _post(dev_hp[0], dev_hp[1], path, body, hdrs)
                s_bun, p_bun = _post(bun_hp[0], bun_hp[1], path, body, hdrs)
                self.assertEqual(s_dev, exp_status, f"{label} dev: {p_dev}")
                self.assertEqual(s_bun, exp_status, f"{label} bundle: {p_bun}")
                self.assertEqual(p_dev.get("ok"), p_bun.get("ok"), label)
                if exp_code:
                    self.assertEqual(p_dev.get("code"), exp_code, label)
                    self.assertEqual(p_bun.get("code"), exp_code, label)

    def test_v224_wave3_dev_vs_bundle_parity(self) -> None:
        import http.client
        from tfb import config as tfb_config
        from tfb import diff as tfb_diff
        from tfb import fs as tfb_fs
        from tfb import http_handler as tfb_http_handler
        from tfb import server as tfb_server
        from tfb import watcher as tfb_watcher

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hd = root / ".hidden"
            hd.mkdir()
            (hd / "q_hid.txt").write_text("h", encoding="utf-8")
            (root / "q_vis.txt").write_text("v", encoding="utf-8")
            cr_a = root / "cr_a.txt"
            cr_b = root / "cr_b.txt"
            cr_a.write_bytes(b"a\rb\r")
            cr_b.write_bytes(b"a\rc\r")
            tnl_a = root / "tnl_a.txt"
            tnl_b = root / "tnl_b.txt"
            tnl_a.write_bytes(b"one\ntwo\n")
            tnl_b.write_bytes(b"one\ntwo")
            lossy_a = root / "lossy_a.txt"
            lossy_b = root / "lossy_b.txt"
            lossy_a.write_bytes(b"x\n" * 4200 + b"\xff\xfe\n")
            lossy_b.write_bytes(b"x\n" * 4200 + b"\xff\xfd\n")

            for inc in (False, True):
                d_res, d_tr = tfb_fs.search_entries(root, root, "q_", include_hidden=inc)
                b_res, b_tr = BUNDLE.search_entries(root, root, "q_", include_hidden=inc)
                self.assertEqual(d_tr, b_tr)
                self.assertEqual([r["path"] for r in d_res], [r["path"] for r in b_res])

            for pa, pb in ((cr_a, cr_b), (tnl_a, tnl_b), (lossy_a, lossy_b)):
                dd = tfb_diff.compute_file_diff(root, pa, pb)
                bd = BUNDLE.compute_file_diff(root, pa, pb)
                for key in ("verdict", "patch_exportable", "patch_block_reason", "lossy_decode", "trailing_nl_hunk"):
                    self.assertEqual(dd[key], bd[key], (pa.name, key))
                self.assertEqual(dd["a"]["eol"], bd["a"]["eol"])
                self.assertEqual(dd["a"]["rev"], bd["a"]["rev"])
                self.assertEqual(dd["b"]["rev"], bd["b"]["rev"])

            with self.assertRaises(tfb_diff.DiffFileChangedError):
                tfb_diff.slice_diff_gap(tnl_a, tnl_b, (0, 1), (0, 1), expected_rev_a="bad")
            with self.assertRaises(BUNDLE.DiffFileChangedError):
                BUNDLE.slice_diff_gap(tnl_a, tnl_b, (0, 1), (0, 1), expected_rev_a="bad")

            dw = tfb_watcher.DirectoryWatcher(root, lambda _a, _p: None, force_polling=True)
            bw = BUNDLE.DirectoryWatcher(root, lambda _a, _p: None, force_polling=True)
            dw.start()
            bw.start()
            try:
                self.assertEqual(dw.set_client_watch("x", "/"), bw.set_client_watch("x", "/"))
            finally:
                dw.stop()
                bw.stop()

        def _spawn(mod_cfg, mod_srv, mod_handler, root_dir: Path) -> tuple[str, int]:
            cfg = mod_cfg.ServerConfig(root=root_dir, bind="127.0.0.1", port=0, ws_ping_interval=0.0)
            srv = mod_srv.ReusableTCPServer(("127.0.0.1", 0), mod_handler.FileBrowserHandler, config=cfg)
            host, port = srv.server_address[:2]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()

            def _stop() -> None:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

            self.addCleanup(_stop)
            return host, port

        def _get(hp: tuple[str, int], path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
            conn = http.client.HTTPConnection(hp[0], hp[1], timeout=5)
            try:
                conn.request("GET", path, headers=headers or {})
                resp = conn.getresponse()
                return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
            finally:
                conn.close()

        with tempfile.TemporaryDirectory() as d_dev, tempfile.TemporaryDirectory() as d_bun:
            rd = Path(d_dev).resolve()
            rb = Path(d_bun).resolve()
            for r in (rd, rb):
                (r / ".hid").mkdir()
                (r / ".hid" / "s_h.txt").write_text("h", encoding="utf-8")
                (r / "s_v.txt").write_text("hello\nworld\n", encoding="utf-8")
                (r / "s_w.txt").write_text("hello\nworld\n", encoding="utf-8")
            dhp = _spawn(tfb_config, tfb_server, tfb_http_handler, rd)
            bhp = _spawn(BUNDLE, BUNDLE, BUNDLE, rb)

            sd, _, bd = _get(dhp, "/_tfb/api/list?path=/")
            sb, _, bb = _get(bhp, "/_tfb/api/list?path=/")
            self.assertEqual((sd, sb), (200, 200))
            jd, jb = json.loads(bd), json.loads(bb)
            self.assertEqual(jd["watch_backend"], jb["watch_backend"])
            self.assertEqual(jd["watch_freshness"], jb["watch_freshness"])

            sd, _, bd = _get(dhp, "/_tfb/api/search?path=/&q=s_&include_hidden=0")
            sb, _, bb = _get(bhp, "/_tfb/api/search?path=/&q=s_&include_hidden=0")
            self.assertEqual((sd, sb), (200, 200))
            self.assertEqual([e["path"] for e in json.loads(bd)["entries"]], [e["path"] for e in json.loads(bb)["entries"]])

            sd, _, bd = _get(dhp, "/_tfb/api/diff?a=/s_v.txt&b=/s_w.txt")
            sb, _, bb = _get(bhp, "/_tfb/api/diff?a=/s_v.txt&b=/s_w.txt")
            self.assertEqual((sd, sb), (200, 200))
            jdd, jdb = json.loads(bd), json.loads(bb)
            self.assertEqual(jdd["verdict"], jdb["verdict"])
            self.assertEqual(jdd["patch_exportable"], jdb["patch_exportable"])
            self.assertEqual(bool(jdd["a"]["rev"]), bool(jdb["a"]["rev"]))

            sd, _, bd = _get(dhp, "/_tfb/api/diff?a=/s_v.txt&b=/s_w.txt&slice_a=0:1&slice_b=0:1&rev_a=stale")
            sb, _, bb = _get(bhp, "/_tfb/api/diff?a=/s_v.txt&b=/s_w.txt&slice_a=0:1&slice_b=0:1&rev_a=stale")
            self.assertEqual((sd, sb), (409, 409))
            self.assertEqual(json.loads(bd)["code"], json.loads(bb)["code"])

            sd, _, _ = _get(dhp, "/_tfb/raw/s_v.txt", headers={"If-Match": '"wrong"'})
            sb, _, _ = _get(bhp, "/_tfb/raw/s_v.txt", headers={"If-Match": '"wrong"'})
            self.assertEqual((sd, sb), (412, 412))

    def test_v225_wave1d_dev_vs_bundle_strict_lock_parity(self) -> None:
        import http.client
        from urllib.parse import quote
        from tfb import config as tfb_config
        from tfb import http_handler as tfb_http_handler
        from tfb import server as tfb_server

        def _spawn(mod_cfg, mod_srv, mod_handler, root: Path) -> tuple[str, int]:
            cfg = mod_cfg.ServerConfig(root=root, bind="127.0.0.1", port=0, ws_ping_interval=0.0)
            srv = mod_srv.ReusableTCPServer(("127.0.0.1", 0), mod_handler.FileBrowserHandler, config=cfg)
            host, port = srv.server_address[:2]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()

            def _stop() -> None:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

            self.addCleanup(_stop)
            return host, port

        def _req(hp: tuple[str, int], method: str, path: str, body: bytes | str | None = None, headers: dict[str, str] | None = None):
            raw = body.encode("utf-8") if isinstance(body, str) else body
            conn = http.client.HTTPConnection(hp[0], hp[1], timeout=5)
            try:
                conn.request(method, path, body=raw, headers=headers or {})
                resp = conn.getresponse()
                hdrs = {k.lower(): v for k, v in resp.getheaders()}
                payload = json.loads(resp.read().decode("utf-8"))
                return resp.status, hdrs, payload
            finally:
                conn.close()

        boundary = "W1DPARITY"
        mp_file = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="files"; filename="u.txt"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
            "data\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        mp_dir = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="empty_dirs"\r\n\r\n'
            '["never_dir"]\r\n'
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        mp_hdrs = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        form_hdr = {"Content-Type": "application/x-www-form-urlencoded"}
        json_hdr = {"Content-Type": "application/json"}

        with tempfile.TemporaryDirectory() as d_dev, tempfile.TemporaryDirectory() as d_bun:
            rd = Path(d_dev).resolve()
            rb = Path(d_bun).resolve()
            for r in (rd, rb):
                (r / "a.txt").write_text("orig-a", encoding="utf-8")
                (r / "b.txt").write_text("orig-b", encoding="utf-8")
                (r / "blocker").write_text("not-dir", encoding="utf-8")
                (r / "dst").mkdir()

            dhp = _spawn(tfb_config, tfb_server, tfb_http_handler, rd)
            bhp = _spawn(BUNDLE, BUNDLE, BUNDLE, rb)

            def _build_matrix(hp: tuple[str, int]) -> list[tuple[str, str, bytes | str, dict[str, str], int, bool]]:
                _, _, ls_root = _req(hp, "GET", "/_tfb/api/list?path=/")
                entries = {e["name"]: e for e in ls_root["entries"]}
                a_rev = str(entries["a.txt"]["rev"])
                b_rev = str(entries["b.txt"]["rev"])
                a_spec = {"kind": "file", "rev": a_rev}
                dst_id = str(entries["dst"]["dir_id"])
                return [
                    ("save_list_rev", "/_tfb/api/save", json.dumps({"path": "/a.txt", "content": "x", "expected_rev": a_rev}), json_hdr, 409, False),
                    ("rename_no_kind", "/_tfb/api/rename", json.dumps({"path": "/a.txt", "new_name": "n.txt", "expected_rev": a_rev}), json_hdr, 428, False),
                    ("legacy_rename_no_kind", "/a.txt?action=rename", f"name=n.txt&expected_rev={quote(a_rev, safe='')}", form_hdr, 428, False),
                    ("move_no_dest_id", "/_tfb/api/move", json.dumps({"sources": ["/a.txt"], "destination": "/dst", "expected": {"/a.txt": a_spec}}), json_hdr, 428, False),
                    ("move_noop_no_dest_id", "/_tfb/api/move", json.dumps({"sources": ["/a.txt"], "destination": "/", "expected": {"/a.txt": a_spec}}), json_hdr, 428, False),
                    ("copy_no_expected", "/_tfb/api/copy", json.dumps({"sources": ["/a.txt"], "destination": "/dst", "expected_dest_id": dst_id}), json_hdr, 428, False),
                    ("copy_bare_str", "/_tfb/api/copy", json.dumps({"sources": ["/a.txt"], "destination": "/dst", "expected": {"/a.txt": a_rev}, "expected_dest_id": dst_id}), json_hdr, 428, False),
                    ("copy_no_dest_id", "/_tfb/api/copy", json.dumps({"sources": ["/a.txt"], "destination": "/dst", "expected": {"/a.txt": a_spec}}), json_hdr, 428, False),
                    ("delete_dict_no_kind", "/_tfb/api/delete", json.dumps({"paths": ["/a.txt"], "expected": {"/a.txt": {"rev": a_rev}}}), json_hdr, 428, False),
                    ("legacy_delete_no_kind", f"/a.txt?action=delete&expected_rev={quote(a_rev, safe='')}", b"", {}, 428, False),
                    ("upload_raw_no_dest", "/_tfb/api/upload?path=/", b"x", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "u.txt"}, 428, True),
                    ("upload_raw_nested_no_dest", "/_tfb/api/upload?path=/", b"x", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "never/x.txt"}, 428, True),
                    ("upload_raw_skip_no_dest", "/_tfb/api/upload?path=/&conflict=skip", b"x", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a.txt"}, 428, True),
                    ("upload_raw_blocker", "/_tfb/api/upload?path=/", b"x", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "blocker/x.txt"}, 409, True),
                    ("upload_mp_file_no_dest", "/_tfb/api/upload?path=/", mp_file, mp_hdrs, 428, True),
                    ("upload_mp_dir_no_dest", "/_tfb/api/upload?path=/", mp_dir, mp_hdrs, 428, True),
                    ("legacy_upload_raw_no_dest", "/?action=upload", b"x", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "u.txt"}, 428, True),
                    ("legacy_upload_mp_no_dest", "/?action=upload", mp_file, mp_hdrs, 428, True),
                    ("delete_bare_typed_ok", "/_tfb/api/delete", json.dumps({"paths": ["/b.txt"], "expected": {"/b.txt": b_rev}}), json_hdr, 200, False),
                ]

            dev_matrix = _build_matrix(dhp)
            bun_matrix = _build_matrix(bhp)
            for dev_item, bun_item in zip(dev_matrix, bun_matrix):
                label, d_url, d_body, d_hdrs, exp_st, expect_close = dev_item
                _, b_url, b_body, b_hdrs, _, _ = bun_item
                sd, hd, pd = _req(dhp, "POST", d_url, d_body, d_hdrs)
                sb, hb, pb = _req(bhp, "POST", b_url, b_body, b_hdrs)
                self.assertEqual((sd, sb), (exp_st, exp_st), f"{label}: dev={pd} bun={pb}")
                self.assertEqual(pd.get("ok"), pb.get("ok"), label)
                self.assertEqual(pd.get("code"), pb.get("code"), label)
                self.assertEqual(pd.get("reason"), pb.get("reason"), label)
                if expect_close:
                    self.assertEqual(hd.get("connection", "").lower(), "close", label)
                    self.assertEqual(hb.get("connection", "").lower(), "close", label)

            for r in (rd, rb):
                self.assertEqual((r / "a.txt").read_text(encoding="utf-8"), "orig-a")
                self.assertFalse((r / "b.txt").exists())
                self.assertFalse((r / "never").exists())
                self.assertEqual(sorted(p.name for p in r.iterdir()), ["a.txt", "blocker", "dst"])
                self.assertEqual(list((r / "dst").iterdir()), [])

    def test_v230_dev_vs_bundle_integrity_kernel_parity(self) -> None:
        import errno
        import http.client
        import inspect
        from urllib.parse import quote
        from tfb import config as tfb_config
        from tfb import fs as tfb_fs
        from tfb import http_handler as tfb_http_handler
        from tfb import integrity as tfb_integrity
        from tfb import server as tfb_server

        # 1. Symbol & signature parity between src/tfb/integrity.py and bundled file_browser.py.
        for name in (
            "NoClobberUnsupportedError",
            "SecondaryDataUnsupportedError",
            "HardLinkCrossVolumeUnsupportedError",
            "CopyCoherenceError",
            "CrossDevicePartialMoveError",
            "VolumeCapabilities",
            "StagingScope",
            "BatchInodeTracker",
            "get_volume_capabilities",
            "get_volume_capabilities_record",
            "uses_appledouble_xattrs",
            "should_double_pass_verify",
            "compute_open_file_sha256",
            "verify_open_file_sha256",
            "verify_open_range_sha256",
            "rmtree_staging_by_dir_fd",
            "is_active_staging_path",
            "has_active_staging_in_dir",
            "read_secondary_data",
            "write_and_verify_secondary_data",
            "is_darwin_appledouble_sidecar",
            "plan_tree_hard_links",
            "verify_published_dest_intact",
        ):
            self.assertTrue(hasattr(tfb_integrity, name), f"integrity.py missing {name}")
            self.assertTrue(hasattr(BUNDLE, name), f"BUNDLE missing {name}")
            if callable(getattr(tfb_integrity, name)) and not isinstance(getattr(tfb_integrity, name), type):
                self.assertEqual(
                    inspect.signature(getattr(tfb_integrity, name)),
                    inspect.signature(getattr(BUNDLE, name)),
                    f"signature mismatch for {name}",
                )

        def _spawn(mod_cfg, mod_srv, mod_handler, root: Path) -> tuple[str, int]:
            cfg = mod_cfg.ServerConfig(root=root, bind="127.0.0.1", port=0, ws_ping_interval=0.0)
            srv = mod_srv.ReusableTCPServer(("127.0.0.1", 0), mod_handler.FileBrowserHandler, config=cfg)
            host, port = srv.server_address[:2]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()

            def _stop() -> None:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

            self.addCleanup(_stop)
            return host, port

        def _req(hp: tuple[str, int], method: str, path: str, body: dict | None = None):
            conn = http.client.HTTPConnection(hp[0], hp[1], timeout=10)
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

        with tempfile.TemporaryDirectory() as d_dev, tempfile.TemporaryDirectory() as d_bun:
            rd = Path(d_dev).resolve()
            rb = Path(d_bun).resolve()
            for r in (rd, rb):
                (r / "note.txt").write_text("hello-v230\n", encoding="utf-8")
                (r / "hl_a.txt").write_bytes(b"SHARED-HL")
                os.link(r / "hl_a.txt", r / "hl_b.txt")
                (r / "solo.txt").write_bytes(b"SOLO-HL")
                (r / "dst").mkdir()
                hdir = r / "hl_dir"
                hdir.mkdir()
                (hdir / "l1").write_bytes(b"PAIR")
                os.link(hdir / "l1", hdir / "l2")

            dhp = _spawn(tfb_config, tfb_server, tfb_http_handler, rd)
            bhp = _spawn(BUNDLE, BUNDLE, BUNDLE, rb)

            def _exercise(hp: tuple[str, int], root_p: Path, mod_fs, mod_int, mod_w) -> list[tuple]:
                _s, ls = _req(hp, "GET", "/_tfb/api/list?path=/")
                by_n = {e["name"]: e for e in ls["entries"]}
                note_rev = str(by_n["note.txt"]["rev"])
                dst_id = str(by_n["dst"]["dir_id"])
                out = []

                # /checksum?expected_rev=... stationary & stale
                st_c1, b_c1 = _req(hp, "GET", f"/_tfb/api/checksum?path=/note.txt&expected_rev={quote(note_rev, safe='')}&expected_kind=file")
                st_c2, b_c2 = _req(hp, "GET", "/_tfb/api/checksum?path=/note.txt&expected_rev=v1:file:0:0:0:0:0&expected_kind=file")
                out.append(("chk_ok", st_c1, b_c1.get("ok"), b_c1.get("digest")))
                out.append(("chk_stale", st_c2, b_c2.get("code")))

                # A16 Save with 6-colon listing rev
                st_sv, b_sv = _req(hp, "POST", "/_tfb/api/save", {"path": "/note.txt", "content": "x", "expected_rev": note_rev})
                out.append(("save_a16", st_sv, b_sv.get("code"), b_sv.get("reason")))

                # D10 batch Move of hard links + solo
                srcs = ["/hl_a.txt", "/hl_b.txt", "/solo.txt"]
                exp = {s: {"kind": by_n[s.lstrip("/")]["kind"], "rev": by_n[s.lstrip("/")]["rev"]} for s in srcs}
                st_d10, b_d10 = _req(hp, "POST", "/_tfb/api/move", {"sources": srcs, "destination": "/dst", "expected": exp, "expected_dest_id": dst_id})
                out.append(("d10_move", st_d10, b_d10.get("ok")))

                # D08 EXDEV Move onto linkless volume refusal
                real_rn = mod_fs._fs_try_rename_noreplace
                no_hl = dict(mod_int.get_volume_capabilities(root_p / "dst"))
                no_hl["supports_hardlink"] = False

                def _exdev(s: Path, d: Path) -> bool:
                    if Path(s).resolve() == (root_p / "hl_dir").resolve():
                        raise OSError(errno.EXDEV, "cross-device")
                    return real_rn(s, d)

                with (
                    mock.patch.object(mod_fs, "_fs_try_rename_noreplace", side_effect=_exdev),
                    mock.patch.object(mod_fs, "get_volume_capabilities", return_value=no_hl),
                ):
                    st_d08, b_d08 = _req(
                        hp, "POST", "/_tfb/api/move",
                        {"sources": ["/hl_dir"], "destination": "/dst", "expected": {"/hl_dir": {"kind": "dir", "rev": by_n["hl_dir"]["rev"]}}, "expected_dest_id": dst_id},
                    )
                out.append(("d08_refuse", st_d08, b_d08.get("code"), bool(b_d08.get("hard_link_groups"))))
                return out

            from tfb import http_api_write as tfb_write
            res_dev = _exercise(dhp, rd, tfb_fs, tfb_integrity, tfb_write)
            res_bun = _exercise(bhp, rb, BUNDLE, BUNDLE, BUNDLE)
            self.assertEqual(res_dev, res_bun)

    def test_v240_wave1_search_entries_and_shell_contract_dev_bundle_parity(self) -> None:
        import re
        from tfb import assets as dev_assets
        from tfb import fs as tfb_fs

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for idx in range(7):
                (root / f"par_{idx}.txt").write_text("p", encoding="utf-8")

            cases = [
                ("   ", {"limit": 5, "max_seconds": 2.0, "return_reason": False}),
                ("   ", {"limit": 5, "max_seconds": 2.0, "return_reason": True}),
                ("par_0", {"limit": 5, "max_seconds": 2.0, "return_reason": False}),
                ("par_0", {"limit": 5, "max_seconds": 2.0, "return_reason": True}),
                ("par_", {"limit": 5, "max_seconds": 2.0, "return_reason": False}),
                ("par_", {"limit": 5, "max_seconds": 2.0, "return_reason": True}),
                ("par_", {"limit": 5, "max_seconds": 0.0, "return_reason": True}),
            ]
            for query, kwargs in cases:
                d_res = tfb_fs.search_entries(root, root, query, **kwargs)
                b_res = BUNDLE.search_entries(root, root, query, **kwargs)
                self.assertEqual(d_res, b_res, (query, kwargs))

        version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
        dev_shell = dev_assets.render_shell_html(BUNDLE.APP_NAME, version)
        bun_shell = BUNDLE.render_shell_html(BUNDLE.APP_NAME, version)
        for label, html_src in (("dev", dev_shell), ("bundle", bun_shell)):
            for needle in (
                'id="search-truncated-banner"',
                'id="search-truncated-text"',
                'id="search-retry-btn"',
                "Search time limit reached. Some directories were not scanned.",
            ):
                self.assertIn(needle, html_src, f"{label} shell missing {needle!r}")
            has_unconfirmed = (
                "Unconfirmed \u2014 check server" in html_src
                or "Unconfirmed \\u2014 check server" in html_src
            )
            self.assertTrue(has_unconfirmed, f"{label} shell missing Unconfirmed — check server copy")
            self.assertIsNone(re.search(r"<select[\s>]", html_src, re.IGNORECASE), f"{label} shell contains <select>")
            code_only = "\n".join(
                ln for ln in html_src.splitlines() if not ln.lstrip().startswith("//")
            )
            for native_dlg in ("window.alert(", "window.confirm(", "window.prompt("):
                self.assertNotIn(native_dlg, code_only, f"{label} shell calls {native_dlg}")

    def test_v240_wave2_dev_bundle_parity_and_static_ui_contracts(self) -> None:
        import http.client
        import json
        import re
        import subprocess
        import sys
        import time
        from tfb import assets as dev_assets
        from tfb import fs as tfb_fs
        from tfb import integrity as tfb_integrity

        self.assertEqual(tuple(tfb_integrity._INT_CHECKSUM_ALGORITHMS), tuple(BUNDLE._INT_CHECKSUM_ALGORITHMS))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hello = root / "hello.txt"
            hello.write_bytes(b"wave2-parity-content\n")
            other = root / "other.txt"
            other.write_bytes(b"wave2-other-content\n")
            sub = root / "sub"
            sub.mkdir()
            (sub / "child.bin").write_bytes(b"123456")
            sym = root / "sym_hello.txt"
            sym.symlink_to(hello)

            # Direct helper parity: stat_entry_details, compute_dir_stats, compute/verify_open_file_digest
            for target in (hello, sub, sym):
                dev_st = tfb_fs.stat_entry_details(root, target)
                bun_st = BUNDLE.stat_entry_details(root, target)
                self.assertIsNotNone(dev_st, target.name)
                self.assertIsNotNone(bun_st, target.name)
                assert dev_st is not None and bun_st is not None
                self.assertIsInstance(dev_st["atime"], (int, float))
                self.assertIsInstance(bun_st["atime"], (int, float))
                dev_cmp = {k: v for k, v in dev_st.items() if k != "atime"}
                bun_cmp = {k: v for k, v in bun_st.items() if k != "atime"}
                self.assertEqual(dev_cmp, bun_cmp, target.name)
            self.assertEqual(
                tfb_fs.compute_dir_stats(root, root, max_seconds=5.0, max_entries=100),
                BUNDLE.compute_dir_stats(root, root, max_seconds=5.0, max_entries=100),
            )
            with hello.open("rb") as fh:
                for algo in ("md5", "sha1", "sha256", "blake2b"):
                    d_c = tfb_integrity.compute_open_file_digest(fh, algorithm=algo, also_sha256=True)
                    b_c = BUNDLE.compute_open_file_digest(fh, algorithm=algo, also_sha256=True)
                    self.assertEqual(d_c[:2] + (d_c[2].st_size, d_c[3]), b_c[:2] + (b_c[2].st_size, b_c[3]), algo)
                    d_v = tfb_integrity.verify_open_file_digest(fh, algorithm=algo, also_sha256=True)
                    b_v = BUNDLE.verify_open_file_digest(fh, algorithm=algo, also_sha256=True)
                    self.assertEqual(d_v[:2] + (d_v[2].st_size, d_v[3]), b_v[:2] + (b_v[2].st_size, b_v[3]), algo)

            # Live bundle subprocess HTTP parity
            bundle_path = REPO_ROOT / "file_browser.py"
            proc = subprocess.Popen(
                [sys.executable, "-B", str(bundle_path), "--root", str(root), "--bind", "127.0.0.1", "--port", "0"],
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
                self.assertGreater(port, 0, "file_browser.py subprocess failed to start")

                def _get_json(path: str) -> tuple[int, dict[str, object]]:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        conn.request("GET", path)
                        r = conn.getresponse()
                        body = r.read()
                        return r.status, json.loads(body.decode("utf-8"))
                    finally:
                        conn.close()

                def _get_status(path: str) -> int:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        conn.request("GET", path)
                        r = conn.getresponse()
                        r.read()
                        return r.status
                    finally:
                        conn.close()

                st_s, d_s = _get_json("/_tfb/api/entry-info?path=/hello.txt")
                self.assertEqual(st_s, 200)
                self.assertEqual((d_s["ok"], d_s["kind"], d_s["size"]), (True, "file", len(b"wave2-parity-content\n")))

                st_ds, d_ds = _get_json("/_tfb/api/directory-summary?path=/sub")
                self.assertEqual(st_ds, 200)
                self.assertEqual((d_ds["total_bytes"], d_ds["file_count"], d_ds["partial"]), (6, 1, False))

                for legacy_url in ("/_tfb/api/stat?path=/hello.txt", "/_tfb/api/dir-stats?path=/sub"):
                    self.assertEqual(_get_status(legacy_url), 404, legacy_url)

                st_ck, d_ck = _get_json("/_tfb/api/checksum?path=/hello.txt&algo=blake2b")
                self.assertEqual(st_ck, 200)
                self.assertEqual(d_ck["algorithm"], "blake2b")
                self.assertEqual(str(d_ck["rev"]).count(":"), 6)

                st_df, d_df = _get_json("/_tfb/api/diff?a=/hello.txt&b=/other.txt")
                self.assertEqual(st_df, 200)
                self.assertIsInstance(d_df["a"]["mtime"], (int, float))
                self.assertIsInstance(d_df["b"]["mtime"], (int, float))
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()

        # Static UI invariants in src/tfb/static and bundled shell HTML
        index_html = (REPO_ROOT / "src" / "tfb" / "static" / "index.html").read_text(encoding="utf-8")
        tokens_css = (REPO_ROOT / "src" / "tfb" / "static" / "css" / "tokens-base.css").read_text(encoding="utf-8")
        view_table_css = (REPO_ROOT / "src" / "tfb" / "static" / "css" / "view-table.css").read_text(encoding="utf-8")
        diff_modal_css = (REPO_ROOT / "src" / "tfb" / "static" / "css" / "diff-modal.css").read_text(encoding="utf-8")
        core_js = (REPO_ROOT / "src" / "tfb" / "static" / "js" / "core.js").read_text(encoding="utf-8")
        state_js = (REPO_ROOT / "src" / "tfb" / "static" / "js" / "state-selection.js").read_text(encoding="utf-8")

        version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
        dev_shell = dev_assets.render_shell_html(BUNDLE.APP_NAME, version)
        bun_shell = BUNDLE.render_shell_html(BUNDLE.APP_NAME, version)

        for label, src_txt in (("dev", dev_shell), ("bundle", bun_shell)):
            self.assertIsNone(re.search(r"<select[\s>]", src_txt, re.IGNORECASE), f"{label} has <select>")
            code_only = "\n".join(ln for ln in src_txt.splitlines() if not ln.lstrip().startswith("//"))
            for native_dlg in ("window.alert(", "window.confirm(", "window.prompt("):
                self.assertNotIn(native_dlg, code_only, f"{label} calls {native_dlg}")
            for dead_tok in ("--folder-icon-tab", "--file-icon-fold"):
                self.assertNotIn(dead_tok, src_txt, f"{label} retains dead token {dead_tok}")
            for needed in (
                "--icon-font:",
                ".is-font",
                'id="prefs-dialog"',
                'id="prefs-checksum-dropdown"',
                'id="prefs-checksum-trigger"',
                'id="prefs-checksum-panel"',
                'id="preview-tabs"',
                'id="preview-tab-preview"',
                'id="preview-tab-info"',
                'id="preview-info-body"',
                'id="preview-sha-btn"',
                'id="preview-sha-bar"',
                'id="preview-sha-algo-dropdown"',
                'id="preview-sha-copy-btn"',
                'id="preview-delete-btn"',
                'id="download-dir-dropdown"',
                'id="download-dir-more-btn"',
                'id="download-dir-panel"',
                'id="preview-download-dropdown"',
                'id="preview-download-more-btn"',
                'id="preview-download-panel"',
                'id="row-submenu"',
                "download-split-group",
                "is-action-tip",
                "is-submenu-hovered",
                "tab-enter-right",
                "tab-enter-left",
                "@keyframes dropdownInUp",
                ".dropdown-panel.is-dropup",
                ".is-align-right",
                ".is-align-left",
                ".dropdown-panel[hidden] .menu-item",
                "api/entry-info",
                "api/directory-summary",
            ):
                self.assertIn(needed, src_txt, f"{label} missing {needed!r}")
            for removed_id in (
                'id="preview-sha-dropdown"',
                'id="preview-sha-more-btn"',
                'id="preview-sha-menu"',
                "info-checksum-calc-btn",
            ):
                self.assertNotIn(removed_id, src_txt, f"{label} retains removed {removed_id!r}")
            for old_route in ("/_tfb/api/stat", "/_tfb/api/dir-stats"):
                self.assertNotIn(old_route, src_txt, f"{label} retains removed route {old_route!r}")

        reduced_block = diff_modal_css.split("@media (prefers-reduced-motion: reduce)", 1)[1]
        for rm_sel in (
            ".dropdown-panel.is-dropup",
            ".dropdown-panel",
            ".preview-body.tab-enter-left",
            ".preview-body.tab-enter-right",
            ".preview-info-body.tab-enter-left",
            ".preview-info-body.tab-enter-right",
            ".icon-button.is-spinning .ui-icon",
            ".icon-button.is-pulsing .ui-icon",
        ):
            self.assertIn(rm_sel, reduced_block, f"missing reduced-motion selector {rm_sel}")
        self.assertIn("--icon-font: #6d28d9", tokens_css)
        self.assertIn("--icon-font: #c4b5fd", tokens_css)
        self.assertIn(".is-font", view_table_css)
        self.assertIn("el.prefsDialog", core_js.split("MODAL_DIALOGS = [", 1)[1].split("];", 1)[0])

        # All 7 modal close buttons carry title="Close"
        for close_id in (
            "preview-close-btn",
            "diff-close-btn",
            "prefs-close-btn",
            "help-close-btn",
            "prompt-cancel-x",
            "confirm-cancel-x",
            "picker-cancel-x",
        ):
            m = re.search(rf'<button[^>]*id="{re.escape(close_id)}"[^>]*>', index_html)
            self.assertIsNotNone(m, f"missing modal close button {close_id}")
            assert m is not None
            self.assertIn('title="Close"', m.group(0), f"{close_id} missing title='Close': {m.group(0)}")

        # #preview-download-link is neutral (non-primary)
        dl_link_m = re.search(r'<a[^>]*id="preview-download-link"[^>]*>', index_html)
        self.assertIsNotNone(dl_link_m, "missing #preview-download-link")
        assert dl_link_m is not None
        dl_cls_m = re.search(r'class="([^"]*)"', dl_link_m.group(0))
        self.assertIsNotNone(dl_cls_m)
        assert dl_cls_m is not None
        self.assertNotIn("primary", dl_cls_m.group(1).split())

        # Header layout placement in index.html
        title_actions = re.search(r'<div class="header-actions">(.*?)</div>\s*</div>\s*<div class="header-row">', index_html, re.S)
        self.assertIsNotNone(title_actions, "missing .title-row .header-actions")
        assert title_actions is not None
        self.assertIn('id="theme-btn"', title_actions.group(1))
        self.assertIn('id="sync-status"', title_actions.group(1))
        self.assertNotIn('id="refresh-btn"', title_actions.group(1))
        self.assertNotIn('id="help-btn"', title_actions.group(1))

        header_row = re.search(r'<div class="header-row">(.*?)</header>', index_html, re.S)
        self.assertIsNotNone(header_row, "missing .header-row")
        assert header_row is not None
        for hid in ("address-bar", "refresh-btn", "view-toggle", "download-dir-dropdown", "download-dir-btn", "download-dir-more-btn", "prefs-btn", "help-btn"):
            self.assertIn(f'id="{hid}"', header_row.group(1))

        # Distinct SVG invariants for #prefs-btn (closed gear), config (sliders), font, pdf
        prefs_btn = re.search(r'id="prefs-btn"[^>]*>(.*?)</button>', index_html, re.S)
        self.assertIsNotNone(prefs_btn)
        assert prefs_btn is not None
        self.assertIn("<circle", prefs_btn.group(1))
        self.assertRegex(prefs_btn.group(1), r'Z"\s*/>')

        icons_block = state_js.split("const FILE_TYPE_ICONS = {", 1)[1].split("};", 1)[0]
        config_line = next(ln for ln in icons_block.splitlines() if ln.strip().startswith("config:"))
        self.assertIn("M2.25 4h3.5", config_line)
        self.assertIn("font:", icons_block)
        pdf_line = next(ln for ln in icons_block.splitlines() if ln.strip().startswith("pdf:"))
        self.assertIn("M3.5 8.25h9.5", pdf_line)




class ApiErrorAndEdgeCaseTests(ServerCase):
    def test_get_head_direct_file_empty_file_and_errors(self) -> None:
        (self.root / "empty.txt").write_bytes(b"")
        (self.root / "hello.txt").write_text("hello world", encoding="utf-8")
        (self.root / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.root / "sub").mkdir()

        # HEAD on SPA shell & WS error
        s_hroot, _h, b_hroot = self.request("HEAD", "/")
        self.assertEqual(s_hroot, 200)
        self.assertEqual(b_hroot, b"")
        s_hws, _h, _b = self.request("HEAD", "/_tfb/ws")
        self.assertEqual(s_hws, 400)

        # Direct GET file, ?action=download, ?action=raw, ?action=bogus, missing, dir download
        s_f, h_f, b_f = self.request("GET", "/hello.txt")
        self.assertEqual(s_f, 200)
        self.assertIn("attachment", h_f["content-disposition"])
        self.assertEqual(b_f, b"hello world")

        s_dl, _h, b_dl = self.request("GET", "/hello.txt?action=download")
        self.assertEqual((s_dl, b_dl), (200, b"hello world"))

        s_raw, h_raw, b_raw = self.request("GET", "/hello.txt?action=raw")
        self.assertEqual((s_raw, b_raw), (200, b"hello world"))
        self.assertIn("inline", h_raw["content-disposition"])

        # Non-sandboxed image CSP
        s_img, h_img, _b_img = self.request("GET", "/_tfb/raw/pic.png")
        self.assertEqual(s_img, 200)
        self.assertIn("default-src 'none'", h_img["content-security-policy"])

        # Empty file download (200) and Range on empty file (416)
        s_e, h_e, b_e = self.request("GET", "/_tfb/download/empty.txt")
        self.assertEqual((s_e, h_e["content-length"], b_e), (200, "0", b""))
        s_e416, _h, _b = self.request("GET", "/_tfb/download/empty.txt", headers={"Range": "bytes=0-0"})
        self.assertEqual(s_e416, 416)

        # Fallback read/write streaming when os.sendfile raises OSError
        with mock.patch.object(os, "sendfile", side_effect=OSError("sendfile unsupported")):
            s_fb, _h_fb, b_fb = self.request("GET", "/_tfb/download/hello.txt")
            self.assertEqual((s_fb, b_fb), (200, b"hello world"))

        # Error pages
        self.assertEqual(self.request("GET", "/?action=bogus")[0], 400)
        self.assertEqual(self.request("GET", "/nope.txt")[0], 404)
        self.assertEqual(self.request("GET", "/sub?action=download")[0], 400)
        self.assertEqual(self.request("GET", "/_tfb/download/nope.txt")[0], 404)

    def test_api_validation_and_error_status_codes(self) -> None:
        (self.root / "file.txt").write_text("abc", encoding="utf-8")
        (self.root / "dir1").mkdir()

        # Unknown API & legacy actions
        self.assertEqual(self.json_request("POST", "/_tfb/api/does_not_exist", {})[0], 404)
        self.assertEqual(self.json_request("POST", "/?action=bogus", b"")[0], 400)

        # Invalid JSON body / non-object JSON / oversized JSON
        self.assertEqual(self.json_request("POST", "/_tfb/api/mkdir", b"{bad json", {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/mkdir", b"[1,2,3]", {"Content-Type": "application/json"})[0], 400)

        orig_limit = self.config.max_json_body_bytes
        self.config.max_json_body_bytes = 10
        try:
            self.assertEqual(self.json_request("POST", "/_tfb/api/mkdir", {"path": "/", "name": "too_long_payload"})[0], 413)
        finally:
            self.config.max_json_body_bytes = orig_limit

        # api/list, api/search, api/checksum, api/text errors
        self.assertEqual(self.json_request("GET", "/_tfb/api/list?path=/missing")[0], 404)
        self.assertEqual(self.json_request("GET", "/_tfb/api/list?path=/file.txt")[0], 400)
        self.assertEqual(self.json_request("GET", "/_tfb/api/search?path=/file.txt&q=a")[0], 400)
        self.assertEqual(self.json_request("GET", "/_tfb/api/checksum?path=/dir1")[0], 400)
        self.assertEqual(self.json_request("GET", "/_tfb/api/text?path=/missing")[0], 404)

        # api/save errors
        _, _, lst_err = self.json_request("GET", "/_tfb/api/list?path=/")
        file_entry = next(e for e in lst_err["entries"] if e["name"] == "file.txt")
        _, _, txt_err = self.json_request("GET", "/_tfb/api/text?path=/file.txt")
        self.assertEqual(self.json_request("POST", "/_tfb/api/save", {"path": "/file.txt", "content": 123})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/save", {"path": "/missing.txt", "content": "x"})[0], 404)
        orig_edit = self.config.max_edit_bytes
        self.config.max_edit_bytes = 5
        try:
            self.assertEqual(
                self.json_request(
                    "POST",
                    "/_tfb/api/save",
                    {"path": "/file.txt", "content": "0123456789", "expected_rev": txt_err["rev"]},
                )[0],
                413,
            )
        finally:
            self.config.max_edit_bytes = orig_edit

        # api/mkdir, api/rename, api/delete errors
        self.assertEqual(self.json_request("POST", "/_tfb/api/mkdir", {"path": "/", "name": "a/b"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/mkdir", {"path": "/missing", "name": "x"})[0], 404)
        self.assertEqual(self.json_request("POST", "/_tfb/api/rename", {"path": "/", "new_name": "x"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/rename", {"path": "/file.txt", "new_name": "a/b"})[0], 400)
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/rename",
                {
                    "path": "/file.txt",
                    "new_name": "dir1",
                    "expected_rev": file_entry["rev"],
                    "expected_kind": file_entry["kind"],
                },
            )[0],
            409,
        )
        self.assertEqual(self.json_request("POST", "/_tfb/api/rename", {"path": "/missing", "new_name": "x"})[0], 404)
        self.assertEqual(self.json_request("POST", "/_tfb/api/delete", {"paths": []})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/delete", {"paths": ["/"]})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/delete", {"paths": ["/missing"]})[0], 404)

    def test_move_and_copy_directory_trees_symlinks_and_errors(self) -> None:
        src_dir = self.root / "src_tree"
        (src_dir / "nested").mkdir(parents=True)
        (src_dir / "nested" / "f.txt").write_text("tree", encoding="utf-8")
        sym = self.root / "my_link"
        sym.symlink_to(src_dir / "nested" / "f.txt")
        dest_dir = self.root / "dest"
        dest_dir.mkdir()
        (self.root / "plain.txt").write_text("p", encoding="utf-8")

        # Copy directory tree + symlink into dest
        src_tree_spec = self._entry_spec("/src_tree")
        my_link_spec = self._entry_spec("/my_link")
        plain_spec = self._entry_spec("/plain.txt")
        dest_dir_id = self._dir_id("/dest")
        root_dir_id = self._dir_id("/")
        s_cp, _h, p_cp = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {
                "sources": ["/src_tree", "/my_link"],
                "destination": "/dest",
                "expected": {"/src_tree": src_tree_spec, "/my_link": my_link_spec},
                "expected_dest_id": dest_dir_id,
            },
        )
        self.assertEqual(s_cp, 200)
        self.assertEqual(p_cp["count"], 2)
        self.assertEqual((dest_dir / "src_tree" / "nested" / "f.txt").read_text(encoding="utf-8"), "tree")
        self.assertTrue((dest_dir / "my_link").is_symlink())

        # Copying again deduplicates automatically
        s_cp2, _h, p_cp2 = self.json_request(
            "POST",
            "/_tfb/api/copy",
            {
                "sources": ["/plain.txt"],
                "destination": "/",
                "expected": {"/plain.txt": plain_spec},
                "expected_dest_id": root_dir_id,
            },
        )
        self.assertEqual(s_cp2, 200)
        self.assertIn("/plain (1).txt", p_cp2["copied"])

        # Copy error paths
        self.assertEqual(self.json_request("POST", "/_tfb/api/copy", {"sources": [], "destination": "/dest"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/copy", {"sources": ["/"], "destination": "/dest"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/copy", {"sources": ["/src_tree"], "destination": "/src_tree/nested"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/copy", {"sources": ["/missing"], "destination": "/dest"})[0], 404)
        self.assertEqual(self.json_request("POST", "/_tfb/api/copy", {"sources": ["/plain.txt"], "destination": "/plain.txt"})[0], 400)

        # Move error paths & no-op same dir
        self.assertEqual(self.json_request("POST", "/_tfb/api/move", {"sources": [], "destination": "/dest"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/move", {"sources": ["/"], "destination": "/dest"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/move", {"sources": ["/missing"], "destination": "/dest"})[0], 404)
        self.assertEqual(self.json_request("POST", "/_tfb/api/move", {"sources": ["/plain.txt"], "destination": "/plain.txt"})[0], 400)
        _, _, mv_lst = self.json_request("GET", "/_tfb/api/list?path=/")
        mv_by_name = {e["name"]: {"kind": e["kind"], "rev": e["rev"]} for e in mv_lst["entries"]}
        # Moving to same folder is clean no-op
        s_noop, _h, p_noop = self.json_request(
            "POST",
            "/_tfb/api/move",
            {
                "sources": ["/plain.txt"],
                "destination": "/",
                "expected": {"/plain.txt": mv_by_name["plain.txt"]},
                "expected_dest_id": root_dir_id,
            },
        )
        self.assertEqual((s_noop, p_noop["count"]), (200, 0))
        # Conflict move
        self.assertEqual(
            self.json_request(
                "POST",
                "/_tfb/api/move",
                {
                    "sources": ["/src_tree"],
                    "destination": "/dest",
                    "expected": {"/src_tree": mv_by_name["src_tree"]},
                    "expected_dest_id": dest_dir_id,
                },
            )[0],
            409,
        )

    def test_upload_edge_cases_and_legacy_upload(self) -> None:
        (self.root / "not_a_dir.txt").write_text("x", encoding="utf-8")
        (self.root / "existing_dir").mkdir()

        # Bad upload requests
        self.assertEqual(self.json_request("POST", "/_tfb/api/upload?path=/not_a_dir.txt", b"x", {"Content-Type": "multipart/form-data; boundary=B"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/upload?path=/", b"x", {"Content-Type": "text/plain"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/upload?path=/", b"", {"Content-Type": "multipart/form-data; boundary=B"})[0], 400)
        self.assertEqual(self.json_request("POST", "/_tfb/api/upload?path=/", b"garbage\r\n", {"Content-Type": "multipart/form-data; boundary=B"})[0], 400)

        # Raw upload with invalid filename & overwrite-a-directory error (no temp residue!)
        root_id = self._dir_id("/")
        self.assertEqual(
            self.json_request("POST", "/_tfb/api/upload?path=/", b"abc", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "..", "X-TFB-Dest-Id": root_id})[0],
            400,
        )
        self.assertEqual(
            self.json_request("POST", "/_tfb/api/upload?path=/&conflict=overwrite", b"abc", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "existing_dir", "X-TFB-Dest-Id": root_id})[0],
            403,
        )
        self.assertFalse(any(p.name.startswith(".tfb-tmp-") for p in self.root.iterdir()))

        # Multipart with plain field (no filename) + semicolon filename + legacy v1 upload route
        body, hdrs = self.multipart([
            ("note", None, b"ignored field"),
            ("files", "report;v2.txt", b"semi-ok"),
        ])
        s_leg, _h, p_leg = self.json_request("POST", "/?action=upload", body, {**hdrs, "X-TFB-Dest-Id": root_id})
        self.assertEqual(s_leg, 200)
        self.assertEqual(p_leg["saved"], ["/report;v2.txt"])
        self.assertEqual((self.root / "report;v2.txt").read_bytes(), b"semi-ok")

    def test_archive_edge_cases_and_symlink_safety(self) -> None:
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside = Path(outside_tmp).resolve() / "secret.txt"
            outside.write_text("top-secret", encoding="utf-8")

            (self.root / "a").mkdir()
            (self.root / "b").mkdir()
            (self.root / "a" / "dup.txt").write_text("from-a", encoding="utf-8")
            (self.root / "b" / "dup.txt").write_text("from-b", encoding="utf-8")
            (self.root / "a" / "escape").symlink_to(outside)

            # Compressed ZIP + plain TAR + root ZIP + HEAD archive
            s_z, _hz, z_bytes = self.request("GET", "/_tfb/archive/a?format=zip&compress=1")
            self.assertEqual(s_z, 200)
            with zipfile.ZipFile(io.BytesIO(z_bytes), "r") as zf:
                names = set(zf.namelist())
                self.assertIn("a/dup.txt", names)
                self.assertNotIn("a/escape", names)

            s_t, h_t, t_bytes = self.request("GET", "/_tfb/archive/a?format=tar&compress=0")
            self.assertEqual(s_t, 200)
            self.assertEqual(h_t["content-type"], "application/x-tar")
            with tarfile.open(fileobj=io.BytesIO(t_bytes), mode="r:") as tf:
                self.assertIn("a/dup.txt", tf.getnames())

            s_root, _hr, root_bytes = self.request("GET", "/_tfb/archive/?format=zip")
            self.assertEqual(s_root, 200)
            with zipfile.ZipFile(io.BytesIO(root_bytes), "r") as zf:
                self.assertTrue(len(zf.namelist()) >= 2)

            s_head, _hh, b_head = self.request("HEAD", "/_tfb/archive/a?format=zip")
            self.assertEqual((s_head, b_head), (200, b""))

            # Duplicate top-level basenames in multi-select archive are deduplicated
            s_dup, _hd, dup_bytes = self.request(
                "POST",
                "/_tfb/api/archive",
                json.dumps({"paths": ["/a/dup.txt", "/b/dup.txt"], "format": "zip"}),
                {"Content-Type": "application/json"},
            )
            self.assertEqual(s_dup, 200)
            with zipfile.ZipFile(io.BytesIO(dup_bytes), "r") as zf:
                self.assertEqual(set(zf.namelist()), {"dup.txt", "dup.txt_1"})

            # Archive errors
            self.assertEqual(self.json_request("GET", "/_tfb/archive/a?format=rar")[0], 400)
            self.assertEqual(self.request("GET", "/_tfb/archive/missing?format=zip")[0], 404)
            self.assertEqual(self.json_request("POST", "/_tfb/api/archive", {"paths": []})[0], 400)
            self.assertEqual(self.json_request("POST", "/_tfb/api/archive", {"paths": ["/missing"]})[0], 404)

    def test_websocket_close_oversized_legacy_path_and_heartbeat(self) -> None:
        # Missing Sec-WebSocket-Key -> 400
        self.assertEqual(self.request("GET", "/_tfb/ws")[0], 400)

        # Legacy /__ws works + 16-bit extended ping payload + clean Close handshake
        sock, buf = self.connect_websocket("/__ws")
        self.addCleanup(sock.close)
        op, _ = self.recv_ws_frame(sock, buf)
        self.assertEqual(op, 1)  # hello

        ping_data = b"P" * 200  # forces 16-bit length field (126)
        self.send_masked_ws_frame(sock, ping_data, opcode=9)
        pong_op, pong_payload = self.recv_ws_frame(sock, buf)
        self.assertEqual((pong_op, pong_payload), (10, ping_data))

        self.send_masked_ws_frame(sock, b"", opcode=8)
        close_op, _ = self.recv_ws_frame(sock, buf)
        self.assertEqual(close_op, 8)
        sock.close()

        # Oversized client frame (> max_ws_frame_bytes) cleanly closes socket without killing server
        self.config.max_ws_frame_bytes = 64
        sock2, buf2 = self.connect_websocket("/_tfb/ws")
        self.addCleanup(sock2.close)
        self.recv_ws_frame(sock2, buf2)  # hello
        self.send_masked_ws_frame(sock2, b"X" * 200, opcode=1)
        # Server should close sock2 and remain healthy
        time.sleep(0.05)
        self.assertEqual(self.json_request("GET", "/_tfb/api/info")[0], 200)

        # Origin: null CSRF blocked
        self.assertEqual(
            self.json_request("POST", "/_tfb/api/mkdir", {"path": "/", "name": "x"}, headers={"Origin": "null"})[0],
            403,
        )


class WebSocketPingHeartbeatTests(unittest.TestCase):
    def test_server_ping_heartbeat_and_dead_client_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = BUNDLE.ServerConfig(root=Path(tmp).resolve(), bind="127.0.0.1", port=0, ws_ping_interval=0.05)
            srv = BUNDLE.ReusableTCPServer(("127.0.0.1", 0), BUNDLE.FileBrowserHandler, config=cfg)
            host, port = srv.server_address[:2]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()
            try:
                sock = socket.create_connection((host, port), timeout=3)
                req = (
                    f"GET /_tfb/ws HTTP/1.1\r\nHost: {host}:{port}\r\n"
                    "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                    "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n"
                )
                sock.sendall(req.encode("ascii"))
                buf = bytearray()
                while b"\r\n\r\n" not in buf:
                    buf.extend(sock.recv(4096))
                del buf[: buf.index(b"\r\n\r\n") + 4]

                # Read frames until we observe a server Ping (opcode 9)
                saw_ping = False
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    while len(buf) < 2:
                        buf.extend(sock.recv(4096))
                    op = buf[0] & 0x0F
                    ln = buf[1] & 0x7F
                    while len(buf) < 2 + ln:
                        buf.extend(sock.recv(4096))
                    del buf[: 2 + ln]
                    if op == 9:
                        saw_ping = True
                        break
                sock.close()
                self.assertTrue(saw_ping, "expected periodic server Ping frame")
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)


class TokenAuthEdgeTests(ServerCase):
    token = "tok-99"

    def test_token_header_and_html_401_page(self) -> None:
        # Browser HTML 401 when missing token
        s_html, h_html, b_html = self.request("GET", "/")
        self.assertEqual(s_html, 401)
        self.assertIn("text/html", h_html["content-type"])
        self.assertIn(b"Unauthorized", b_html)

        # X-TFB-Token works
        s_hdr, _h, p_hdr = self.json_request("GET", "/_tfb/api/info", headers={"X-TFB-Token": "tok-99"})
        self.assertEqual((s_hdr, p_hdr["ok"]), (200, True))

        # Wrong cookie rejected
        s_bad, _h, _p = self.json_request("GET", "/_tfb/api/info", headers={"Cookie": "tfb_token=wrong"})
        self.assertEqual(s_bad, 401)


class CliAndServerTests(unittest.TestCase):
    def test_parse_args_all_flags(self) -> None:
        args = BUNDLE.parse_args([
            "--root", "/tmp",
            "--host", "wg0",
            "--port", "9090",
            "-r",
            "--token", "auto",
            "--idle-timeout", "15",
            "--follow-symlinks",
        ])
        self.assertEqual(args.root, "/tmp")
        self.assertEqual(args.bind, "wg0")
        self.assertEqual(args.port, 9090)
        self.assertTrue(args.read_only)
        self.assertEqual(args.token, "auto")
        self.assertEqual(args.idle_timeout, 15.0)
        self.assertTrue(args.follow_symlinks)

    def test_cli_main_validation_errors_and_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope"
            plain_file = Path(tmp) / "f.txt"
            plain_file.write_text("x", encoding="utf-8")

            self.assertEqual(BUNDLE.main(["--root", str(missing)]), 2)
            self.assertEqual(BUNDLE.main(["--root", str(plain_file)]), 2)
            self.assertEqual(BUNDLE.main(["--root", tmp, "--idle-timeout", "-1"]), 2)
            self.assertEqual(BUNDLE.main(["--root", tmp, "--bind", "no_such_nic_xyz"]), 2)

            # Full startup + banner + auto-token + idle-timeout clean exit!
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = BUNDLE.main([
                    "--root", tmp,
                    "--bind", "127.0.0.1",
                    "--port", "0",
                    "--read-only",
                    "--token", "auto",
                    "--idle-timeout", "0.005",
                ])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn(f"Tiny File Browser v{BUNDLE.__version__}", out)
            self.assertIn("read-only", out)
            self.assertIn("token-protected", out)
            self.assertIn("?token=", out)

            # 0.0.0.0 startup banner
            buf2 = io.StringIO()
            with mock.patch("sys.stdout", buf2):
                rc2 = BUNDLE.main(["--root", tmp, "--bind", "0.0.0.0", "--port", "0", "--idle-timeout", "0.005"])
            self.assertEqual(rc2, 0)
            self.assertIn("Bound to all interfaces", buf2.getvalue())

    def test_bind_server_auto_fallback_and_ifconfig_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = BUNDLE.ServerConfig(root=Path(tmp).resolve(), bind="127.0.0.1", port=8000, ws_ping_interval=0.0)
            # Occupy port 8000 first so _bind_server falls back cleanly to 8001+
            blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                blocker.bind(("127.0.0.1", 8000))
                blocker.listen(1)
                srv = BUNDLE._bind_server("127.0.0.1", socket.AF_INET, None, cfg)
                try:
                    self.assertNotEqual(srv.server_address[1], 8000)
                finally:
                    srv.server_close()
            except OSError:
                # Port 8000 already busy externally -> fallback still works!
                srv = BUNDLE._bind_server("127.0.0.1", socket.AF_INET, None, cfg)
                try:
                    self.assertNotEqual(srv.server_address[1], 8000)
                finally:
                    srv.server_close()
            finally:
                blocker.close()

        # Mocked ifconfig fallback (macOS/BSD style output)
        with mock.patch.object(BUNDLE.subprocess, "check_output", return_value="utun3: flags=8051\n\tinet 10.7.0.2 --> 10.7.0.2 netmask 0xffffffff\n"):
            self.assertEqual(BUNDLE._fallback_iface_ip("utun3"), ("10.7.0.2", socket.AF_INET))
        with mock.patch.object(BUNDLE.subprocess, "check_output", return_value="utun3: flags=8051\n\tinet6 fd00::2 prefixlen 64\n"):
            self.assertEqual(BUNDLE._fallback_iface_ip("utun3"), ("fd00::2", socket.AF_INET6))
        if sys.platform.startswith("linux"):
            self.assertIsInstance(BUNDLE.list_interface_names(), list)
            self.assertIn("lo", BUNDLE.list_interface_names())
