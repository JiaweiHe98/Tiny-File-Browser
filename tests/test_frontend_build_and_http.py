"""Tests for frontend compilation, build determinism/sizes, shell gzip/ETag/304, JSON gzip, include_info, TCP_NODELAY, and dev asset cache."""

from __future__ import annotations

import gzip
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from .helpers import BUNDLE, REPO_ROOT, ServerCase


def _load_build_module():
    spec = importlib.util.spec_from_file_location("tfb_build_script", REPO_ROOT / "scripts" / "build.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BUILD = _load_build_module()


class FrontendCompilerAndBuildTests(unittest.TestCase):
    def test_minify_html_preserves_raw_blocks_svg_and_data_uris(self) -> None:
        sample = (
            "<!doctype html>\n"
            "<!-- drop this comment -->\n"
            "<html lang='en'>\n"
            "  <head>\n"
            "    <link rel='icon' href='data:image/svg+xml,<svg xmlns=\"http://www.w3.org/2000/svg\"><path d=\"M0 0h10\"/></svg>'>\n"
            "    <style>\n/*__APP_CSS__*/\n    </style>\n"
            "  </head>\n"
            "  <body>\n"
            "    <p>Hello <strong>world</strong></p>\n"
            "    <pre>  keep\n    indentation  </pre>\n"
            "    <textarea>line 1\n  line 2</textarea>\n"
            "    <svg viewBox='0 0 12 12'><path d='M1 2L3 4'/></svg>\n"
            "    <a href='data:text/plain,a  b'>link</a>\n"
            "    <script>\n/*__APP_JS__*/\n    </script>\n"
            "  </body>\n"
            "</html>\n"
        )
        out = BUILD.minify_html(sample)
        self.assertNotIn("drop this comment", out)
        self.assertIn("<style>/*__APP_CSS__*/</style>", out)
        self.assertIn("<script>/*__APP_JS__*/</script>", out)
        self.assertIn("<pre>  keep\n    indentation  </pre>", out)
        self.assertIn("<textarea>line 1\n  line 2</textarea>", out)
        self.assertIn("data:text/plain,a  b", out)
        self.assertIn("<svg viewBox='0 0 12 12'><path d='M1 2L3 4'/></svg>", out)
        self.assertIn("<p>Hello <strong>world</strong></p>", out)
        self.assertNotIn("\n  <head>", out)

    def test_esbuild_compiles_assets_and_passes_node_syntax_check(self) -> None:
        _index_raw, css_raw, js_raw = BUILD.load_static_assets()

        js_min = BUILD.compile_with_esbuild(js_raw, "js")
        css_min = BUILD.compile_with_esbuild(css_raw, "css")

        self.assertLess(len(js_min), len(js_raw) * 0.65)
        self.assertLess(len(css_min), len(css_raw) * 0.85)
        self.assertIn("[hidden]{display:none!important}", css_min)

        node_bin = shutil.which("node")
        if not node_bin:
            if os.environ.get("TFB_REQUIRE_NODE") == "1":
                self.fail("node is required when TFB_REQUIRE_NODE=1")
        else:
            js_dir = REPO_ROOT / "src" / "tfb" / "static" / "js"
            for js_file in sorted(js_dir.glob("*.js")):
                mod_chk = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, check=False)
                self.assertEqual(mod_chk.returncode, 0, f"{js_file.name}: {mod_chk.stderr.decode('utf-8', 'replace')}")
            chk = subprocess.run([node_bin, "--check"], input=js_min.encode("utf-8"), capture_output=True, check=False)
            self.assertEqual(chk.returncode, 0, chk.stderr.decode("utf-8", "replace"))

    def test_resolve_esbuild_error_messages_mention_npm_ci(self) -> None:
        with mock.patch.object(Path, "is_file", return_value=False), mock.patch.object(shutil, "which", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                BUILD.resolve_esbuild_binary()
            self.assertIn("npm ci", str(ctx.exception))

        fake_proc = subprocess.CompletedProcess(args=["esbuild", "--version"], returncode=0, stdout="0.0.1\n", stderr="")
        with mock.patch.object(subprocess, "run", return_value=fake_proc):
            with self.assertRaises(RuntimeError) as ctx2:
                BUILD.resolve_esbuild_binary()
            self.assertIn("npm ci", str(ctx2.exception))
            self.assertIn("0.0.1", str(ctx2.exception))

    def test_build_determinism_stats_and_size_ceilings(self) -> None:
        first = BUILD.build_bundle()
        second = BUILD.build_bundle()
        self.assertEqual(first, second)

        bundle_bytes = (REPO_ROOT / "file_browser.py").read_bytes()
        bundle_gz = gzip.compress(bundle_bytes, compresslevel=9, mtime=0)
        asset = BUNDLE.get_shell_asset(BUNDLE.APP_NAME, BUNDLE.__version__)

        # Regression ceilings sourced from docs/architecture/budgets.json (SSOT)
        budgets = json.loads((REPO_ROOT / "docs" / "architecture" / "budgets.json").read_text(encoding="utf-8"))
        artifacts = budgets["artifacts"]
        disk_ceil = int(artifacts["file_browser_disk_bytes"])
        gz_ceil = int(artifacts["file_browser_gzip_bytes"])
        shell_gz_ceil = int(artifacts["shell_gzip_bytes"])

        self.assertLess(len(bundle_bytes), disk_ceil, f"bundle exceeded {disk_ceil} B: {len(bundle_bytes)} B")
        self.assertLess(len(bundle_gz), gz_ceil, f"gzip wire exceeded {gz_ceil} B: {len(bundle_gz)} B")
        self.assertLess(len(asset.gzip), shell_gz_ceil, f"shell gzip exceeded {shell_gz_ceil} B: {len(asset.gzip)} B")

        stats_proc = subprocess.run(
            [sys.executable, "-BP", str(REPO_ROOT / "scripts" / "build.py"), "--stats"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(stats_proc.returncode, 0, stats_proc.stderr)
        self.assertIn("Python modules", stats_proc.stdout)
        self.assertIn("Frontend assets", stats_proc.stdout)
        self.assertIn("gzip -9 wire", stats_proc.stdout)

    def test_dev_assets_cache_and_live_reload(self) -> None:
        from tfb import assets as dev_assets

        src_static = REPO_ROOT / "src" / "tfb" / "static"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp).resolve()
            shutil.copy2(src_static / "index.html", tmp_dir / "index.html")
            shutil.copy2(src_static / "manifest.json", tmp_dir / "manifest.json")
            shutil.copytree(src_static / "css", tmp_dir / "css")
            shutil.copytree(src_static / "js", tmp_dir / "js")
            manifest = json.loads((tmp_dir / "manifest.json").read_text(encoding="utf-8"))

            saved_cache = dict(dev_assets._DEV_CACHE)
            dev_assets._DEV_CACHE.clear()
            try:
                with mock.patch.object(dev_assets, "_STATIC_DIR", tmp_dir):
                    a1 = dev_assets.get_shell_asset("Tiny File Browser", BUNDLE.__version__)
                    a2 = dev_assets.get_shell_asset("Tiny File Browser", BUNDLE.__version__)
                    self.assertIs(a1, a2)

                    js_mod = tmp_dir / manifest["js"][-1]
                    original_js = js_mod.read_text(encoding="utf-8")
                    time.sleep(0.01)
                    js_mod.write_text(original_js + "\n/* live-reload-js-marker */\n", encoding="utf-8")

                    a3 = dev_assets.get_shell_asset("Tiny File Browser", BUNDLE.__version__)
                    self.assertIsNot(a1, a3)
                    self.assertNotEqual(a1.etag_plain, a3.etag_plain)
                    self.assertNotEqual(a1.etag_gzip, a3.etag_gzip)
                    self.assertIn(b"live-reload-js-marker", a3.plain)
                    self.assertIn(b"live-reload-js-marker", gzip.decompress(a3.gzip))

                    css_mod = tmp_dir / manifest["css"][-1]
                    original_css = css_mod.read_text(encoding="utf-8")
                    time.sleep(0.01)
                    css_mod.write_text(original_css + "\n/* live-reload-css-marker */\n", encoding="utf-8")

                    a4 = dev_assets.get_shell_asset("Tiny File Browser", BUNDLE.__version__)
                    self.assertIsNot(a3, a4)
                    self.assertNotEqual(a3.etag_plain, a4.etag_plain)
                    self.assertNotEqual(a3.etag_gzip, a4.etag_gzip)
                    self.assertIn(b"live-reload-css-marker", a4.plain)
                    self.assertIn(b"live-reload-css-marker", gzip.decompress(a4.gzip))

                    extra_css = tmp_dir / "css" / "zz-live-manifest.css"
                    extra_css.write_text("/* live-reload-manifest-marker */\n", encoding="utf-8")
                    manifest["css"].append("css/zz-live-manifest.css")
                    time.sleep(0.01)
                    (tmp_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

                    a5 = dev_assets.get_shell_asset("Tiny File Browser", BUNDLE.__version__)
                    self.assertIsNot(a4, a5)
                    self.assertNotEqual(a4.etag_plain, a5.etag_plain)
                    self.assertNotEqual(a4.etag_gzip, a5.etag_gzip)
                    self.assertIn(b"live-reload-manifest-marker", a5.plain)
                    self.assertIn(b"live-reload-manifest-marker", gzip.decompress(a5.gzip))
            finally:
                dev_assets._DEV_CACHE.clear()
                dev_assets._DEV_CACHE.update(saved_cache)

    def test_static_manifest_parity_ordering_and_validation(self) -> None:
        from tfb import assets as dev_assets

        src_static = REPO_ROOT / "src" / "tfb" / "static"
        manifest = json.loads((src_static / "manifest.json").read_text(encoding="utf-8"))

        build_css, build_js = BUILD.load_static_manifest()
        dev_css, dev_js = dev_assets._load_static_manifest()
        self.assertEqual(build_css, dev_css)
        self.assertEqual(build_js, dev_js)
        self.assertEqual([p.relative_to(src_static).as_posix() for p in build_css], manifest["css"])
        self.assertEqual([p.relative_to(src_static).as_posix() for p in build_js], manifest["js"])
        self.assertEqual(
            {p.relative_to(src_static).as_posix() for p in (src_static / "css").glob("*.css")},
            set(manifest["css"]),
        )
        self.assertEqual(
            {p.relative_to(src_static).as_posix() for p in (src_static / "js").glob("*.js")},
            set(manifest["js"]),
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp).resolve()
            (tmp_dir / "css").mkdir()
            (tmp_dir / "js").mkdir()
            (tmp_dir / "index.html").write_text("<html><style>/*__APP_CSS__*/</style><script>/*__APP_JS__*/</script></html>", encoding="utf-8")
            (tmp_dir / "css" / "a.css").write_text("/*CSS_A*/", encoding="utf-8")
            (tmp_dir / "css" / "b.css").write_text("/*CSS_B*/", encoding="utf-8")
            (tmp_dir / "js" / "a.js").write_text("const A = 1;", encoding="utf-8")
            (tmp_dir / "js" / "b.js").write_text("const B = 2;", encoding="utf-8")
            (tmp_dir / "manifest.json").write_text(
                json.dumps({"schema_version": 1, "css": ["css/b.css", "css/a.css"], "js": ["js/b.js", "js/a.js"]}),
                encoding="utf-8",
            )

            with mock.patch.object(dev_assets, "_STATIC_DIR", tmp_dir):
                b_bundle = BUILD.load_static_assets(tmp_dir)
                d_bundle = dev_assets._load_static_assets()
                self.assertEqual(b_bundle, d_bundle)
                _idx, css_raw, js_raw = b_bundle
                self.assertLess(css_raw.index("/*CSS_B*/"), css_raw.index("/*CSS_A*/"))
                self.assertLess(js_raw.index("const B = 2;"), js_raw.index("const A = 1;"))

                bad_manifests = [
                    {"schema_version": 2, "css": ["css/a.css"], "js": ["js/a.js"]},
                    {"schema_version": 1, "css": [], "js": ["js/a.js"]},
                    {"schema_version": 1, "css": ["css/a.css", "css/a.css"], "js": ["js/a.js"]},
                    {"schema_version": 1, "css": ["css/../index.html"], "js": ["js/a.js"]},
                    {"schema_version": 1, "css": ["js/a.js"], "js": ["js/a.js"]},
                    {"schema_version": 1, "css": ["css/missing.css"], "js": ["js/a.js"]},
                ]
                for bad in bad_manifests:
                    (tmp_dir / "manifest.json").write_text(json.dumps(bad), encoding="utf-8")
                    with self.assertRaises((RuntimeError, json.JSONDecodeError)):
                        BUILD.load_static_manifest(tmp_dir)
                    with self.assertRaises((RuntimeError, json.JSONDecodeError)):
                        dev_assets._load_static_manifest()

                (tmp_dir / "manifest.json").unlink()
                with self.assertRaises(RuntimeError) as b_ctx:
                    BUILD.load_static_manifest(tmp_dir)
                self.assertIn("missing static manifest", str(b_ctx.exception))
                with self.assertRaises(RuntimeError) as d_ctx:
                    dev_assets._load_static_manifest()
                self.assertIn("missing static manifest", str(d_ctx.exception))

    def test_v225_a17_gzip_deterministic_unix_os_byte_and_html_parity(self) -> None:
        import base64
        import re

        # Verify helper sets mtime=0 and canonical Unix OS byte 0x03 regardless of host platform.
        sample_gz = BUILD._gzip_deterministic(b"tiny-file-browser-a17", compresslevel=9)
        self.assertGreaterEqual(len(sample_gz), 10)
        self.assertEqual(sample_gz[4:8], b"\x00\x00\x00\x00")
        self.assertEqual(sample_gz[9], 0x03)
        self.assertEqual(gzip.decompress(sample_gz), b"tiny-file-browser-a17")

        # Decode embedded Base85 gzip shell from the shipped file_browser.py artifact.
        import ast

        bundle_src = (REPO_ROOT / "file_browser.py").read_text(encoding="utf-8")
        tree = ast.parse(bundle_src)
        b85_bytes = None
        for node in tree.body:
            if (
                isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "_EMBEDDED_SHELL_GZIP_B85" for t in node.targets)
            ):
                b85_bytes = ast.literal_eval(node.value)
                break
        self.assertIsInstance(b85_bytes, bytes, "could not locate _EMBEDDED_SHELL_GZIP_B85 bytes literal in file_browser.py")
        self.assertEqual(b85_bytes, BUNDLE._EMBEDDED_SHELL_GZIP_B85)
        gz_payload = base64.b85decode(b85_bytes)
        self.assertEqual(gz_payload[:2], b"\x1f\x8b")
        self.assertEqual(gz_payload[4:8], b"\x00\x00\x00\x00", "embedded gzip mtime must be zero")
        self.assertEqual(gz_payload[9], 0x03, "embedded gzip OS byte (offset 9) must be 0x03 (Unix)")

        # Decompressed HTML matches freshly built HTML byte-for-byte.
        decompressed_html = gzip.decompress(gz_payload).decode("utf-8")
        expected_html = BUNDLE.render_shell_html(BUNDLE.APP_NAME, BUNDLE.__version__)
        self.assertEqual(decompressed_html, expected_html)

        rebuilt_src, stats = BUILD.build_bundle_with_stats()
        self.assertEqual(rebuilt_src, bundle_src)
        self.assertEqual(stats["shell_gzip"], len(gz_payload))

    def test_v234_icon_classification_unit_and_css_bundle_parity(self) -> None:
        import re

        node_bin = shutil.which("node")
        if not node_bin:
            if os.environ.get("TFB_REQUIRE_NODE") == "1":
                self.fail("node is required when TFB_REQUIRE_NODE=1")
            self.fail("node is required to execute JS icon classification unit assertions")

        core_js = (REPO_ROOT / "src" / "tfb" / "static" / "js" / "core.js").read_text(encoding="utf-8")
        ss_js = (REPO_ROOT / "src" / "tfb" / "static" / "js" / "state-selection.js").read_text(encoding="utf-8")
        ext_match = re.search(r"function entryExt\(name\) \{[\s\S]*?\n\}", core_js)
        self.assertIsNotNone(ext_match, "entryExt helper not found in core.js")
        block_start = ss_js.index("const FILE_SPECIAL_NAMES = {")
        block_end = ss_js.index("let justFinishedMarquee")
        icon_js = ext_match.group(0) + "\n" + ss_js[block_start:block_end]

        cases = [
            # Empty / missing entry fallback
            (None, "file", "FILE"),
            ({}, "file", "FILE"),
            ({"name": ""}, "file", "FILE"),
            # Directory -> Symlink precedence
            ({"name": "docs", "kind": "dir", "is_dir": True}, "dir", "DIR"),
            ({"name": "report.pdf", "kind": "dir", "is_dir": True}, "dir", "DIR"),
            ({"name": "dir_link", "kind": "symlink", "is_dir": True}, "dir", "DIR"),
            ({"name": "secret.pdf", "kind": "symlink", "is_dir": False}, "symlink", "LINK"),
            ({"name": "Dockerfile", "kind": "symlink", "is_dir": False}, "symlink", "LINK"),
            ({"name": "broken", "kind": "symlink", "is_dir": False, "broken": True}, "symlink", "LINK"),
            # 11 spec code special filenames + variants
            ({"name": "Dockerfile", "kind": "file", "is_dir": False}, "code", "DOCKER"),
            ({"name": "dockerfile.prod", "kind": "file", "is_dir": False}, "code", "DOCKER"),
            ({"name": "Containerfile", "kind": "file", "is_dir": False}, "code", "DOCKER"),
            ({"name": "Containerfile.dev", "kind": "file", "is_dir": False}, "code", "DOCKER"),
            ({"name": "Makefile", "kind": "file", "is_dir": False}, "code", "MAKE"),
            ({"name": "GNUmakefile", "kind": "file", "is_dir": False}, "code", "MAKE"),
            ({"name": "Justfile", "kind": "file", "is_dir": False}, "code", "JUST"),
            ({"name": "CMakeLists.txt", "kind": "file", "is_dir": False}, "code", "CMAKE"),
            ({"name": "Jenkinsfile", "kind": "file", "is_dir": False}, "code", "JENKINS"),
            ({"name": "Vagrantfile", "kind": "file", "is_dir": False}, "code", "VAGRANT"),
            ({"name": "Procfile", "kind": "file", "is_dir": False}, "code", "PROC"),
            ({"name": "Rakefile", "kind": "file", "is_dir": False}, "code", "RAKE"),
            ({"name": "Gemfile", "kind": "file", "is_dir": False}, "code", "GEM"),
            # 6 spec doc special filenames
            ({"name": "README", "kind": "file", "is_dir": False}, "doc", "README"),
            ({"name": "readme", "kind": "file", "is_dir": False}, "doc", "README"),
            ({"name": "LICENSE", "kind": "file", "is_dir": False}, "doc", "LICENSE"),
            ({"name": "CHANGELOG", "kind": "file", "is_dir": False}, "doc", "LOG"),
            ({"name": "AUTHORS", "kind": "file", "is_dir": False}, "doc", "AUTHORS"),
            ({"name": "NOTICE", "kind": "file", "is_dir": False}, "doc", "NOTICE"),
            ({"name": "COPYING", "kind": "file", "is_dir": False}, "doc", "COPY"),
            # 17 spec config dotfiles
            ({"name": ".gitignore", "kind": "file", "is_dir": False}, "config", "GIT"),
            ({"name": ".gitattributes", "kind": "file", "is_dir": False}, "config", "GIT"),
            ({"name": ".gitmodules", "kind": "file", "is_dir": False}, "config", "GIT"),
            ({"name": ".dockerignore", "kind": "file", "is_dir": False}, "config", "DOCKER"),
            ({"name": ".editorconfig", "kind": "file", "is_dir": False}, "config", "CONFIG"),
            ({"name": ".npmrc", "kind": "file", "is_dir": False}, "config", "NPMRC"),
            ({"name": ".yarnrc", "kind": "file", "is_dir": False}, "config", "YARNRC"),
            ({"name": ".nvmrc", "kind": "file", "is_dir": False}, "config", "NVMRC"),
            ({"name": ".eslintrc", "kind": "file", "is_dir": False}, "config", "ESLINTRC"),
            ({"name": ".prettierrc", "kind": "file", "is_dir": False}, "config", "PRETTIER"),
            ({"name": ".babelrc", "kind": "file", "is_dir": False}, "config", "BABELRC"),
            ({"name": ".bashrc", "kind": "file", "is_dir": False}, "config", "BASHRC"),
            ({"name": ".zshrc", "kind": "file", "is_dir": False}, "config", "ZSHRC"),
            ({"name": ".profile", "kind": "file", "is_dir": False}, "config", "PROFILE"),
            ({"name": ".htaccess", "kind": "file", "is_dir": False}, "config", "HTACCESS"),
            ({"name": ".env", "kind": "file", "is_dir": False}, "config", "ENV"),
            ({"name": ".env.local", "kind": "file", "is_dir": False}, "config", "ENV"),
            ({"name": ".env.production", "kind": "file", "is_dir": False}, "config", "ENV"),
            # 6 archive compound extensions + uppercase
            ({"name": "pkg.tar.gz", "kind": "file", "is_dir": False}, "archive", "TAR.GZ"),
            ({"name": "ARCHIVE.TAR.GZ", "kind": "file", "is_dir": False}, "archive", "TAR.GZ"),
            ({"name": "pkg.tar.bz2", "kind": "file", "is_dir": False}, "archive", "TAR.BZ2"),
            ({"name": "pkg.tar.xz", "kind": "file", "is_dir": False}, "archive", "TAR.XZ"),
            ({"name": "pkg.tar.zst", "kind": "file", "is_dir": False}, "archive", "TAR.ZST"),
            ({"name": "pkg.tar.lz", "kind": "file", "is_dir": False}, "archive", "TAR.LZ"),
            ({"name": "pkg.tar.lz4", "kind": "file", "is_dir": False}, "archive", "TAR.LZ4"),
            # 7 spec code compound extensions
            ({"name": "types.d.ts", "kind": "file", "is_dir": False}, "code", "D.TS"),
            ({"name": "app.min.js", "kind": "file", "is_dir": False}, "code", "MIN.JS"),
            ({"name": "app.min.css", "kind": "file", "is_dir": False}, "code", "MIN.CSS"),
            ({"name": "app.spec.ts", "kind": "file", "is_dir": False}, "code", "SPEC.TS"),
            ({"name": "app.test.js", "kind": "file", "is_dir": False}, "code", "TEST.JS"),
            ({"name": "app.spec.js", "kind": "file", "is_dir": False}, "code", "SPEC.JS"),
            ({"name": "app.test.ts", "kind": "file", "is_dir": False}, "code", "TEST.TS"),
            # Representative single extensions for all 12 semantic types
            ({"name": "report.pdf", "kind": "file", "is_dir": False}, "pdf", "PDF"),
            ({"name": "notes.docx", "kind": "file", "is_dir": False}, "doc", "DOCX"),
            ({"name": "notes.md", "kind": "file", "is_dir": False}, "doc", "MD"),
            ({"name": "notes.txt", "kind": "file", "is_dir": False}, "doc", "TXT"),
            ({"name": "sheet.xlsx", "kind": "file", "is_dir": False}, "sheet", "XLSX"),
            ({"name": "sheet.csv", "kind": "file", "is_dir": False}, "sheet", "CSV"),
            ({"name": "deck.pptx", "kind": "file", "is_dir": False}, "slide", "PPTX"),
            ({"name": "deck.odp", "kind": "file", "is_dir": False}, "slide", "ODP"),
            ({"name": "pic.png", "kind": "file", "is_dir": False}, "image", "PNG"),
            ({"name": "vec.svg", "kind": "file", "is_dir": False}, "image", "SVG"),
            ({"name": "pic.webp", "kind": "file", "is_dir": False}, "image", "WEBP"),
            ({"name": "vid.mp4", "kind": "file", "is_dir": False}, "video", "MP4"),
            ({"name": "vid.mkv", "kind": "file", "is_dir": False}, "video", "MKV"),
            ({"name": "snd.mp3", "kind": "file", "is_dir": False}, "audio", "MP3"),
            ({"name": "snd.flac", "kind": "file", "is_dir": False}, "audio", "FLAC"),
            ({"name": "arc.zip", "kind": "file", "is_dir": False}, "archive", "ZIP"),
            ({"name": "arc.7z", "kind": "file", "is_dir": False}, "archive", "7Z"),
            ({"name": "main.py", "kind": "file", "is_dir": False}, "code", "PY"),
            ({"name": "lib.rs", "kind": "file", "is_dir": False}, "code", "RS"),
            ({"name": "srv.go", "kind": "file", "is_dir": False}, "code", "GO"),
            ({"name": "cfg.json", "kind": "file", "is_dir": False}, "config", "JSON"),
            ({"name": "cfg.yaml", "kind": "file", "is_dir": False}, "config", "YAML"),
            ({"name": "cfg.toml", "kind": "file", "is_dir": False}, "config", "TOML"),
            ({"name": "cert.pem", "kind": "file", "is_dir": False}, "config", "PEM"),
            ({"name": "schema.sql", "kind": "file", "is_dir": False}, "db", "SQL"),
            ({"name": "data.sqlite3", "kind": "file", "is_dir": False}, "db", "SQLITE3"),
            ({"name": "tbl.parquet", "kind": "file", "is_dir": False}, "db", "PARQUET"),
            ({"name": "fw.bin", "kind": "file", "is_dir": False}, "binary", "BIN"),
            ({"name": "mod.wasm", "kind": "file", "is_dir": False}, "binary", "WASM"),
            ({"name": "tool.exe", "kind": "file", "is_dir": False}, "binary", "EXE"),
            # .ts / .mts disambiguation
            ({"name": "app.ts", "kind": "file", "is_dir": False, "preview": "text"}, "code", "TS"),
            ({"name": "app.ts", "kind": "file", "is_dir": False, "preview": None, "mime": "video/mp2t"}, "code", "TS"),
            ({"name": "clip.ts", "kind": "file", "is_dir": False, "preview": "video"}, "video", "TS"),
            ({"name": "clip.mts", "kind": "file", "is_dir": False, "preview": "video"}, "video", "MTS"),
            ({"name": "mod.mts", "kind": "file", "is_dir": False, "preview": None}, "code", "MTS"),
            # entry.preview and entry.mime fallbacks on extensionless files
            ({"name": "blob", "kind": "file", "is_dir": False, "preview": "pdf"}, "pdf", "FILE"),
            ({"name": "blob", "kind": "file", "is_dir": False, "preview": "image"}, "image", "FILE"),
            ({"name": "blob", "kind": "file", "is_dir": False, "preview": "video"}, "video", "FILE"),
            ({"name": "blob", "kind": "file", "is_dir": False, "preview": "audio"}, "audio", "FILE"),
            ({"name": "blob", "kind": "file", "is_dir": False, "mime": "application/pdf"}, "pdf", "FILE"),
            ({"name": "blob", "kind": "file", "is_dir": False, "mime": "image/png"}, "image", "FILE"),
            ({"name": "blob", "kind": "file", "is_dir": False, "mime": "video/mp4"}, "video", "FILE"),
            ({"name": "blob", "kind": "file", "is_dir": False, "mime": "audio/mpeg"}, "audio", "FILE"),
            # Generic fallback
            ({"name": "mystery.unknownext", "kind": "file", "is_dir": False}, "file", "UNKNOWNE"),
            ({"name": "noext", "kind": "file", "is_dir": False}, "file", "FILE"),
        ]

        runner = (
            icon_js
            + "\nconst cases = "
            + json.dumps([c[0] for c in cases])
            + ";\nconst out = cases.map((e) => { const t = resolveFileType(e); const b = getFileTypeBadge(e, t); return [typeof t, t, typeof b, b]; });\n"
            + "process.stdout.write(JSON.stringify(out));\n"
        )
        proc = subprocess.run([node_bin, "-e", runner], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        results = json.loads(proc.stdout)
        self.assertEqual(len(results), len(cases))
        for (entry, exp_type, exp_badge), (t_typeof, actual_type, b_typeof, actual_badge) in zip(cases, results):
            with self.subTest(entry=entry):
                self.assertEqual(t_typeof, "string")
                self.assertEqual(actual_type, exp_type)
                self.assertEqual(b_typeof, "string")
                self.assertEqual(actual_badge, exp_badge)

        # Manifest must remain unchanged (9 CSS, 20 JS)
        manifest = json.loads((REPO_ROOT / "src" / "tfb" / "static" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["css"]), 9)
        self.assertEqual(len(manifest["js"]), 20)

        # All 12 semantic --icon-* tokens defined in both Light (:root) and Dark (:root[data-theme="dark"])
        tokens_css = (REPO_ROOT / "src" / "tfb" / "static" / "css" / "tokens-base.css").read_text(encoding="utf-8")
        light_match = re.search(r":root\s*\{([^}]*)\}", tokens_css)
        dark_match = re.search(r':root\[data-theme="dark"\]\s*\{([^}]*)\}', tokens_css)
        self.assertIsNotNone(light_match)
        self.assertIsNotNone(dark_match)
        icon_types = ("pdf", "doc", "sheet", "slide", "image", "video", "audio", "archive", "code", "config", "db", "binary")
        for kind in icon_types:
            tok = f"--icon-{kind}:"
            self.assertIn(tok, light_match.group(1), f"missing light token {tok}")
            self.assertIn(tok, dark_match.group(1), f"missing dark token {tok}")

        # Dev and bundled SPA shells both carry v2.3.4 CSS contracts
        if str(REPO_ROOT / "src") not in sys.path:
            sys.path.insert(0, str(REPO_ROOT / "src"))
        from tfb import assets as dev_assets

        dev_html = dev_assets.get_shell_asset(BUNDLE.APP_NAME, BUNDLE.__version__).plain.decode("utf-8")
        bundle_html = BUNDLE.get_shell_asset(BUNDLE.APP_NAME, BUNDLE.__version__).plain.decode("utf-8")
        for label, html_src in (("dev", dev_html), ("bundle", bundle_html)):
            with self.subTest(shell=label):
                for kind in icon_types:
                    self.assertIn(f"--icon-{kind}:", html_src)
                self.assertRegex(html_src, r"#diff-context-btn\s*\{\s*min-width:\s*76px")
                self.assertRegex(html_src, r"#diff-wrap-btn\s*\{\s*min-width:\s*96px")
                self.assertIn("tabular-nums", html_src)
                self.assertIn("modalShake", html_src)
                self.assertIn("is-shaking", html_src)

    def test_v234_defect_issue49_resolve_file_type_prototype_keys(self) -> None:
        import re

        node_bin = shutil.which("node")
        if not node_bin:
            if os.environ.get("TFB_REQUIRE_NODE") == "1":
                self.fail("node is required when TFB_REQUIRE_NODE=1")
            self.fail("node is required to execute DEF-v2.3.4-01 repro assertions")

        core_js = (REPO_ROOT / "src" / "tfb" / "static" / "js" / "core.js").read_text(encoding="utf-8")
        ss_js = (REPO_ROOT / "src" / "tfb" / "static" / "js" / "state-selection.js").read_text(encoding="utf-8")
        ext_match = re.search(r"function entryExt\(name\) \{[\s\S]*?\n\}", core_js)
        self.assertIsNotNone(ext_match)
        block_start = ss_js.index("const FILE_SPECIAL_NAMES = {")
        block_end = ss_js.index("let justFinishedMarquee")
        icon_js = ext_match.group(0) + "\n" + ss_js[block_start:block_end]

        proto_names = ("constructor", "Constructor", "__proto__", "toString", "valueOf", "hasOwnProperty")
        runner = (
            icon_js
            + "\nconst names = "
            + json.dumps(list(proto_names))
            + ";\nconst out = names.map((name) => {"
            + " const e = { name, kind: 'file', is_dir: false };"
            + " const t = resolveFileType(e);"
            + " const b = getFileTypeBadge(e, t);"
            + " return { name, tType: typeof t, tStr: String(t), bType: typeof b, bStr: String(b) };"
            + " });\nprocess.stdout.write(JSON.stringify(out));\n"
        )
        proc = subprocess.run([node_bin, "-e", runner], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = json.loads(proc.stdout)
        for row in rows:
            with self.subTest(name=row["name"]):
                self.assertEqual(row["tType"], "string", f"{row['name']} resolved type to {row['tType']}: {row['tStr']}")
                self.assertEqual(row["tStr"], "file", f"{row['name']} resolved type to {row['tStr']!r}")
                self.assertEqual(row["bType"], "string", f"{row['name']} resolved badge to {row['bType']}: {row['bStr']}")
                self.assertEqual(row["bStr"], "FILE", f"{row['name']} resolved badge to {row['bStr']!r}")



class HttpNegotiationCachingAndBootTests(ServerCase):
    def test_shell_gzip_identity_q0_head_and_etag_304(self) -> None:
        # Gzip negotiation
        s_gz, h_gz, b_gz = self.request("GET", "/", headers={"Accept-Encoding": "gzip, deflate"})
        self.assertEqual(s_gz, 200)
        self.assertEqual(h_gz.get("content-encoding"), "gzip")
        self.assertEqual(h_gz.get("vary"), "Accept-Encoding")
        self.assertEqual(h_gz.get("cache-control"), "no-cache, private")
        self.assertEqual(int(h_gz["content-length"]), len(b_gz))
        etag_gz = h_gz["etag"]
        self.assertTrue(etag_gz.endswith('-gz"'))
        self.assertEqual(
            gzip.decompress(b_gz).decode("utf-8"),
            BUNDLE.render_shell_html(BUNDLE.APP_NAME, BUNDLE.__version__),
        )

        # Plain fallback: no header, identity, gzip;q=0, explicit gzip;q=0 overriding *
        for ae in (None, "identity", "gzip;q=0", "gzip;q=0.0, *;q=0.8"):
            hdrs = {} if ae is None else {"Accept-Encoding": ae}
            s_p, h_p, b_p = self.request("GET", "/", headers=hdrs)
            self.assertEqual(s_p, 200, f"failed for AE={ae!r}")
            self.assertNotIn("content-encoding", h_p, f"unexpected gzip for AE={ae!r}")
            etag_plain = h_p["etag"]
            self.assertFalse(etag_plain.endswith('-gz"'))
            self.assertEqual(b_p.decode("utf-8"), BUNDLE.render_shell_html(BUNDLE.APP_NAME, BUNDLE.__version__))

        # HEAD Content-Length parity
        s_h_gz, h_h_gz, b_h_gz = self.request("HEAD", "/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(s_h_gz, 200)
        self.assertEqual(b_h_gz, b"")
        self.assertEqual(int(h_h_gz["content-length"]), len(b_gz))

        s_h_p, h_h_p, b_h_p = self.request("HEAD", "/", headers={"Accept-Encoding": "identity"})
        self.assertEqual(s_h_p, 200)
        self.assertEqual(b_h_p, b"")
        self.assertEqual(int(h_h_p["content-length"]), len(b_p))

        # If-None-Match -> 304 (exact, weak W/, comma list, *)
        for inm in (etag_gz, f"W/{etag_gz}", f'"stale", W/{etag_gz}', "*"):
            s_304, h_304, b_304 = self.request(
                "GET", "/", headers={"Accept-Encoding": "gzip", "If-None-Match": inm}
            )
            self.assertEqual(s_304, 304, f"expected 304 for INM={inm!r}")
            self.assertEqual(b_304, b"")
            self.assertEqual(h_304.get("content-length"), "0")

        # Cross-encoding ETag mismatch must return 200, not 304
        s_mismatch, h_mismatch, _b_mismatch = self.request(
            "GET", "/", headers={"Accept-Encoding": "gzip", "If-None-Match": etag_plain}
        )
        self.assertEqual(s_mismatch, 200)
        self.assertEqual(h_mismatch.get("content-encoding"), "gzip")

    def test_dynamic_json_gzip_threshold_and_include_info(self) -> None:
        # Small JSON (< 1,024 B) stays uncompressed
        s_info, h_info, b_info = self.request("GET", "/_tfb/api/info", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(s_info, 200)
        self.assertNotIn("content-encoding", h_info)
        info_payload = json.loads(b_info.decode("utf-8"))

        # Populate enough files so api/list JSON exceeds 1,024 B
        for idx in range(60):
            (self.root / f"sample_file_{idx:03d}.txt").write_text("data", encoding="utf-8")

        # Freeze a real disk usage snapshot across the plain vs. gzip pair so
        # background host disk I/O cannot drift disk.used/disk.free between requests.
        disk_snapshot = BUNDLE.disk_usage_info(self.root)
        with mock.patch.object(BUNDLE, "disk_usage_info", return_value=disk_snapshot):
            s_plain, h_plain, b_plain = self.request("GET", "/_tfb/api/list?path=/", headers={"Accept-Encoding": "gzip;q=0"})
            self.assertEqual(s_plain, 200)
            self.assertNotIn("content-encoding", h_plain)
            self.assertGreaterEqual(len(b_plain), 1024)
            plain_obj = json.loads(b_plain.decode("utf-8"))
            self.assertNotIn("info", plain_obj)

            s_gz, h_gz, b_gz = self.request("GET", "/_tfb/api/list?path=/", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(s_gz, 200)
            self.assertEqual(h_gz.get("content-encoding"), "gzip")
            self.assertEqual(h_gz.get("vary"), "Accept-Encoding")
            self.assertLess(len(b_gz), len(b_plain))
            self.assertEqual(json.loads(gzip.decompress(b_gz).decode("utf-8")), plain_obj)

        # ?include_info=1 embeds info and calls disk_usage_info exactly once
        with mock.patch.object(BUNDLE, "disk_usage_info", wraps=BUNDLE.disk_usage_info) as disk_spy:
            s_inc, h_inc, b_inc = self.request(
                "GET", "/_tfb/api/list?path=/&include_info=1", headers={"Accept-Encoding": "gzip"}
            )
            self.assertEqual(s_inc, 200)
            self.assertEqual(disk_spy.call_count, 1)
        inc_obj = json.loads(gzip.decompress(b_inc).decode("utf-8"))
        self.assertIn("info", inc_obj)
        self.assertEqual(inc_obj["info"]["version"], info_payload["version"])
        self.assertEqual(inc_obj["info"]["hostname"], info_payload["hostname"])
        self.assertEqual(inc_obj["info"]["read_only"], info_payload["read_only"])
        self.assertEqual(inc_obj["info"]["follow_symlinks"], info_payload["follow_symlinks"])
        self.assertEqual(inc_obj["info"]["max_preview_bytes"], info_payload["max_preview_bytes"])
        self.assertEqual(inc_obj["info"]["max_edit_bytes"], info_payload["max_edit_bytes"])
        self.assertEqual(set(inc_obj["info"]["disk"].keys()), set(info_payload["disk"].keys()))

    def test_tcp_nodelay_enabled_on_handler_and_socket(self) -> None:
        self.assertTrue(BUNDLE.FileBrowserHandler.disable_nagle_algorithm)
        observed: list[int] = []
        orig_setup = BUNDLE.FileBrowserHandler.setup

        def spy_setup(handler_self) -> None:
            orig_setup(handler_self)
            observed.append(handler_self.connection.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY))

        with mock.patch.object(BUNDLE.FileBrowserHandler, "setup", spy_setup):
            status, _h, _b = self.request("GET", "/_tfb/api/info")
        self.assertEqual(status, 200)
        self.assertTrue(observed)
        self.assertNotEqual(observed[0], 0)


class TokenAuthPrecedenceAndReadOnlyInfoTests(ServerCase):
    token = "secret-v210-token"
    read_only = True

    def test_token_auth_runs_before_304_and_include_info_reflects_readonly(self) -> None:
        # Obtain valid ETag when authorized
        s_ok, h_ok, _b_ok = self.request(
            "GET", "/", headers={"Accept-Encoding": "gzip", "X-TFB-Token": self.token}
        )
        self.assertEqual(s_ok, 200)
        valid_etag = h_ok["etag"]

        # Unauthenticated request with matching If-None-Match MUST get 401, never 304
        s_unauth, _h_unauth, _b_unauth = self.request(
            "GET", "/", headers={"Accept-Encoding": "gzip", "If-None-Match": valid_etag}
        )
        self.assertEqual(s_unauth, 401)

        s_wrong, _h_wrong, _b_wrong = self.request(
            "GET", "/", headers={"Accept-Encoding": "gzip", "If-None-Match": valid_etag, "X-TFB-Token": "wrong"}
        )
        self.assertEqual(s_wrong, 401)

        # Authorized matching ETag gets 304
        s_304, _h_304, _b_304 = self.request(
            "GET", "/", headers={"Accept-Encoding": "gzip", "If-None-Match": valid_etag, "X-TFB-Token": self.token}
        )
        self.assertEqual(s_304, 304)

        # Coalesced info reflects read_only=True
        s_list, _h_list, list_obj = self.json_request(
            "GET", "/_tfb/api/list?path=/&include_info=1", headers={"X-TFB-Token": self.token}
        )
        self.assertEqual(s_list, 200)
        self.assertTrue(list_obj["info"]["read_only"])
