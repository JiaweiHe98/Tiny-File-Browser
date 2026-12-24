#!/usr/bin/env python3
"""Tests for file_browser.py using only Python's standard library."""

from __future__ import annotations

import base64
import hashlib
import http.client
import importlib.util
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time
import unittest


APP_PATH = Path(__file__).with_name("file_browser.py")
SPEC = importlib.util.spec_from_file_location("file_browser", APP_PATH)
file_browser = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(file_browser)


class ServerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        file_browser.FileBrowserHandler.root = self.root.resolve()
        self.server = file_browser.ReusableTCPServer(("127.0.0.1", 0), file_browser.FileBrowserHandler)
        self.host, self.port = self.server.server_address
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmpdir.cleanup()

    def request(self, method: str, path: str, body: bytes | str | None = None, headers: dict[str, str] | None = None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, dict(response.getheaders()), data

    def json_request(self, method: str, path: str, body: bytes | str | None = None, headers: dict[str, str] | None = None):
        status, response_headers, data = self.request(method, path, body, headers)
        return status, response_headers, json.loads(data.decode("utf-8"))

    def multipart(self, fields: list[tuple[str, str, bytes]], boundary: str = "TESTBOUNDARY") -> tuple[bytes, dict[str, str]]:
        chunks = []
        for field_name, filename, data in fields:
            chunks.extend([
                f"--{boundary}\r\n".encode("utf-8"),
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8"),
                b"Content-Type: application/octet-stream\r\n\r\n",
                data,
                b"\r\n",
            ])
        chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(chunks)
        return body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}


class HelperTests(unittest.TestCase):
    def test_human_size_formats_common_units(self) -> None:
        self.assertEqual(file_browser.human_size(0), "0 B")
        self.assertEqual(file_browser.human_size(1023), "1023 B")
        self.assertEqual(file_browser.human_size(1024), "1.0 KB")
        self.assertEqual(file_browser.human_size(5 * 1024 * 1024), "5.0 MB")

    def test_safe_join_confines_paths_to_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
            root = Path(tmp).resolve()
            inside = root / "inside.txt"
            inside.write_text("ok", encoding="utf-8")
            outside = Path(outside_tmp).resolve() / "outside.txt"
            outside.write_text("nope", encoding="utf-8")
            (root / "outside-link").symlink_to(outside)

            self.assertEqual(file_browser.safe_join(root, "/inside.txt"), inside)
            self.assertEqual(file_browser.safe_join(root, "/missing/../inside.txt"), inside)
            self.assertIsNone(file_browser.safe_join(root, "/outside-link"))

    def test_safe_child_rejects_nested_or_empty_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.assertEqual(file_browser.safe_child(root, "renamed.txt"), root / "renamed.txt")
            self.assertIsNone(file_browser.safe_child(root, ""))
            self.assertIsNone(file_browser.safe_child(root, "../bad.txt"))
            self.assertIsNone(file_browser.safe_child(root, "nested/bad.txt"))

    def test_safe_upload_target_allows_nested_paths_and_normalizes_backslashes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            uploads = root / "uploads"
            uploads.mkdir()

            self.assertEqual(
                file_browser.safe_upload_target(root, uploads, "folder\\sub file.txt"),
                uploads / "folder" / "sub file.txt",
            )
            self.assertEqual(
                file_browser.safe_upload_target(root, uploads, "/folder/./child.txt"),
                uploads / "folder" / "child.txt",
            )
            self.assertIsNone(file_browser.safe_upload_target(root, uploads, ""))

    def test_unique_path_appends_number_before_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "same.txt").write_text("one", encoding="utf-8")
            (root / "same (1).txt").write_text("two", encoding="utf-8")

            self.assertEqual(file_browser.unique_path(root / "same.txt"), root / "same (2).txt")

    def test_display_and_web_paths_are_separate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = root / "file browser (1).py"
            path.write_text("x", encoding="utf-8")

            self.assertEqual(file_browser.display_path_for(root, path), "/file browser (1).py")
            self.assertEqual(file_browser.web_path_for(root, path), "/file%20browser%20%281%29.py")

    def test_breadcrumb_links_each_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            nested = root / "__pycache__" / "deep"
            nested.mkdir(parents=True)

            html = file_browser.breadcrumb_html(root, nested)
            self.assertIn('<a href="/">/</a>', html)
            self.assertIn('<a href="/__pycache__">__pycache__</a>', html)
            self.assertIn('<a href="/__pycache__/deep">deep</a>', html)

    def test_parse_args_supports_bind_and_host_alias(self) -> None:
        args = file_browser.parse_args(["--root", ".", "--bind", "0.0.0.0", "--port", "9000"])
        self.assertEqual(args.bind, "0.0.0.0")
        self.assertEqual(args.port, 9000)

        alias_args = file_browser.parse_args(["--host", "127.0.0.2"])
        self.assertEqual(alias_args.bind, "127.0.0.2")

    def test_version_matches_version_file(self) -> None:
        version_file = Path(__file__).with_name("VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(file_browser.__version__, version_file)


class HttpFeatureTests(ServerCase):
    def test_directory_listing_contains_navigation_upload_sync_and_no_kind_column(self) -> None:
        (self.root / "__pycache__").mkdir()
        (self.root / "file.txt").write_text("hello", encoding="utf-8")

        status, _headers, data = self.request("GET", "/")
        html = data.decode("utf-8")

        self.assertEqual(status, 200)
        self.assertIn('id="sync-status"', html)
        self.assertIn('rel="icon"', html)
        self.assertIn('data:image/svg+xml', html)
        self.assertIn('id="drop-zone"', html)
        self.assertIn('id="folder-input"', html)
        self.assertIn('class="back-button"', html)
        self.assertIn('disabled aria-label="Already at root"', html)
        self.assertIn('<h1>Tiny File Browser</h1>', html)
        self.assertIn('overflow-y: auto;', html)
        self.assertNotIn('scrollbar-gutter: stable;\n            -webkit-overflow-scrolling: touch;\n            border: 1px solid var(--line);', html)
        self.assertIn('class="file-table"', html)
        self.assertIn('class="col-name"', html)
        self.assertIn('data-min-width="260"', html)
        self.assertIn('aria-label="Resize between Name and Size"', html)
        self.assertIn('aria-label="Resize between Size and Modified"', html)
        self.assertIn('class="col-actions" style="width: 112px"', html)
        self.assertIn('data-min-width="112"><span>Actions</span></th>', html)
        self.assertNotIn('Resize between Modified and Actions', html)
        self.assertNotIn('Resize Actions column', html)
        self.assertIn('class="name folder"', html)
        self.assertIn('class="name file"', html)
        self.assertIn('>__pycache__</a>', html)
        self.assertNotIn('>__pycache__/</a>', html)
        self.assertIn("min-width: 0;", html)
        self.assertIn("<span>Name</span>", html)
        self.assertIn("<span>Size</span>", html)
        self.assertIn("<span>Modified</span>", html)
        self.assertIn("<span>Actions</span>", html)
        self.assertNotIn("<th>Kind</th>", html)

    def test_entry_rows_scope_download_to_name_link_and_show_expected_actions(self) -> None:
        (self.root / "docs").mkdir()
        (self.root / "file browser (1).py").write_text("hello", encoding="utf-8")

        status, _headers, data = self.request("GET", "/")
        html = data.decode("utf-8")

        self.assertEqual(status, 200)
        self.assertIn(
            '<td><a class="name file" href="/file%20browser%20%281%29.py"><span class="item-icon" aria-hidden="true"></span>file browser (1).py</a></td>',
            html,
        )
        self.assertIn('href="/file%20browser%20%281%29.py?action=download">Download</a>', html)
        folder_row_start = html.index('href="/docs"')
        folder_row_end = html.index("</tr>", folder_row_start)
        folder_row = html[folder_row_start:folder_row_end]
        self.assertIn('data-rename="/docs"', folder_row)
        self.assertIn('data-delete="/docs"', folder_row)
        self.assertNotIn('?action=download', folder_row)

    def test_nested_directory_has_back_link_and_clickable_breadcrumbs(self) -> None:
        nested = self.root / "__pycache__" / "deep"
        nested.mkdir(parents=True)

        status, _headers, data = self.request("GET", "/__pycache__/deep")
        html = data.decode("utf-8")

        self.assertEqual(status, 200)
        self.assertIn('class="back-button" href="/__pycache__"', html)
        self.assertIn('<a href="/">/</a>', html)
        self.assertIn('<a href="/__pycache__">__pycache__</a>', html)
        self.assertIn('<a href="/__pycache__/deep">deep</a>', html)

    def test_download_file_sets_attachment_headers(self) -> None:
        (self.root / "sample.txt").write_text("download me", encoding="utf-8")

        status, headers, data = self.request("GET", "/sample.txt?action=download")

        self.assertEqual(status, 200)
        self.assertEqual(data, b"download me")
        self.assertEqual(headers["Content-Type"], "text/plain")
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertIn("sample.txt", headers["Content-Disposition"])

    def test_browse_file_without_download_action_still_downloads(self) -> None:
        (self.root / "sample.txt").write_text("direct", encoding="utf-8")

        status, headers, data = self.request("GET", "/sample.txt")

        self.assertEqual(status, 200)
        self.assertEqual(data, b"direct")
        self.assertIn("attachment", headers["Content-Disposition"])

    def test_download_directory_is_rejected(self) -> None:
        (self.root / "folder").mkdir()

        status, _headers, data = self.request("GET", "/folder?action=download")

        self.assertEqual(status, 400)
        self.assertIn(b"Only regular files can be downloaded", data)

    def test_missing_path_and_unknown_get_action_return_errors(self) -> None:
        missing_status, _headers, missing_body = self.request("GET", "/missing.txt")
        unknown_status, _headers, unknown_body = self.request("GET", "/?action=bogus")

        self.assertEqual(missing_status, 404)
        self.assertIn(b"That file or folder does not exist", missing_body)
        self.assertEqual(unknown_status, 400)
        self.assertIn(b"Unknown action: bogus", unknown_body)

    def test_rename_file(self) -> None:
        (self.root / "old.txt").write_text("rename me", encoding="utf-8")

        status, _headers, payload = self.json_request(
            "POST",
            "/old.txt?action=rename",
            "name=new.txt",
            {"Content-Type": "application/x-www-form-urlencoded"},
        )

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse((self.root / "old.txt").exists())
        self.assertEqual((self.root / "new.txt").read_text(encoding="utf-8"), "rename me")

    def test_rename_directory(self) -> None:
        (self.root / "old-dir").mkdir()

        status, _headers, payload = self.json_request(
            "POST",
            "/old-dir?action=rename",
            "name=new-dir",
            {"Content-Type": "application/x-www-form-urlencoded"},
        )

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse((self.root / "old-dir").exists())
        self.assertTrue((self.root / "new-dir").is_dir())

    def test_rename_rejects_nested_names(self) -> None:
        (self.root / "old.txt").write_text("x", encoding="utf-8")

        status, _headers, payload = self.json_request(
            "POST",
            "/old.txt?action=rename",
            "name=bad/name.txt",
            {"Content-Type": "application/x-www-form-urlencoded"},
        )

        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertTrue((self.root / "old.txt").exists())

    def test_rename_rejects_root_and_existing_destination(self) -> None:
        (self.root / "old.txt").write_text("old", encoding="utf-8")
        (self.root / "new.txt").write_text("new", encoding="utf-8")

        root_status, _headers, root_payload = self.json_request(
            "POST",
            "/?action=rename",
            "name=new-root",
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        conflict_status, _headers, conflict_payload = self.json_request(
            "POST",
            "/old.txt?action=rename",
            "name=new.txt",
            {"Content-Type": "application/x-www-form-urlencoded"},
        )

        self.assertEqual(root_status, 400)
        self.assertFalse(root_payload["ok"])
        self.assertIn("browse root", root_payload["error"])
        self.assertEqual(conflict_status, 409)
        self.assertFalse(conflict_payload["ok"])
        self.assertEqual((self.root / "old.txt").read_text(encoding="utf-8"), "old")
        self.assertEqual((self.root / "new.txt").read_text(encoding="utf-8"), "new")

    def test_delete_file(self) -> None:
        target = self.root / "delete-me.txt"
        target.write_text("bye", encoding="utf-8")

        status, _headers, payload = self.json_request("POST", "/delete-me.txt?action=delete")

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(target.exists())

    def test_delete_directory_tree(self) -> None:
        folder = self.root / "folder"
        nested = folder / "nested"
        nested.mkdir(parents=True)
        (nested / "child.txt").write_text("bye", encoding="utf-8")

        status, _headers, payload = self.json_request("POST", "/folder?action=delete")

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(folder.exists())

    def test_delete_root_and_unknown_post_action_are_rejected(self) -> None:
        root_status, _headers, root_payload = self.json_request("POST", "/?action=delete")
        unknown_status, _headers, unknown_payload = self.json_request("POST", "/?action=bogus")

        self.assertEqual(root_status, 400)
        self.assertFalse(root_payload["ok"])
        self.assertIn("browse root", root_payload["error"])
        self.assertEqual(unknown_status, 400)
        self.assertFalse(unknown_payload["ok"])
        self.assertIn("unknown action", unknown_payload["error"])

    def test_upload_multiple_files_and_nested_paths_with_readable_saved_names(self) -> None:
        body, headers = self.multipart([
            ("files", "file_browser (1).py", b"print('hi')\n"),
            ("files", "folder/sub file.txt", b"nested"),
        ])

        status, _headers, payload = self.json_request("POST", "/?action=upload", body, headers)

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 2)
        self.assertIn("/file_browser (1).py", payload["saved"])
        self.assertIn("/folder/sub file.txt", payload["saved"])
        self.assertEqual((self.root / "file_browser (1).py").read_text(encoding="utf-8"), "print('hi')\n")
        self.assertEqual((self.root / "folder" / "sub file.txt").read_text(encoding="utf-8"), "nested")

    def test_upload_chooses_unique_name_on_conflict(self) -> None:
        (self.root / "same.txt").write_text("old", encoding="utf-8")
        body, headers = self.multipart([("files", "same.txt", b"new")])

        status, _headers, payload = self.json_request("POST", "/?action=upload", body, headers)

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIn("/same (1).txt", payload["saved"])
        self.assertEqual((self.root / "same.txt").read_text(encoding="utf-8"), "old")
        self.assertEqual((self.root / "same (1).txt").read_text(encoding="utf-8"), "new")

    def test_upload_large_file(self) -> None:
        data = b"x" * (3 * 1024 * 1024)
        body, headers = self.multipart([("files", "large.bin", data)])

        status, _headers, payload = self.json_request("POST", "/?action=upload", body, headers)

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIn("/large.bin", payload["saved"])
        self.assertEqual((self.root / "large.bin").stat().st_size, len(data))

    def test_upload_to_nested_folder_and_backslash_path(self) -> None:
        (self.root / "target").mkdir()
        body, headers = self.multipart([("files", "folder\\child.txt", b"nested")])

        status, _headers, payload = self.json_request("POST", "/target?action=upload", body, headers)

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["saved"], ["/target/folder/child.txt"])
        self.assertEqual((self.root / "target" / "folder" / "child.txt").read_text(encoding="utf-8"), "nested")

    def test_upload_ignores_parts_without_filename(self) -> None:
        boundary = "NOFILENAME"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="note"\r\n\r\n'
            "plain field\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}

        status, _headers, payload = self.json_request("POST", "/?action=upload", body, headers)

        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["saved"], [])

    def test_upload_rejects_bad_requests(self) -> None:
        (self.root / "file.txt").write_text("not a folder", encoding="utf-8")

        file_status, _headers, file_payload = self.json_request(
            "POST",
            "/file.txt?action=upload",
            b"abc",
            {"Content-Type": "multipart/form-data; boundary=X"},
        )
        type_status, _headers, type_payload = self.json_request(
            "POST",
            "/?action=upload",
            "abc",
            {"Content-Type": "text/plain"},
        )
        empty_status, _headers, empty_payload = self.json_request(
            "POST",
            "/?action=upload",
            b"",
            {"Content-Type": "multipart/form-data; boundary=X"},
        )
        malformed_status, _headers, malformed_payload = self.json_request(
            "POST",
            "/?action=upload",
            b"not a multipart body",
            {"Content-Type": "multipart/form-data; boundary=X"},
        )

        self.assertEqual(file_status, 400)
        self.assertIn("folder", file_payload["error"])
        self.assertEqual(type_status, 400)
        self.assertIn("multipart/form-data", type_payload["error"])
        self.assertEqual(empty_status, 400)
        self.assertIn("empty upload", empty_payload["error"])
        self.assertEqual(malformed_status, 400)
        self.assertIn("malformed", malformed_payload["error"])

    def test_path_traversal_is_forbidden(self) -> None:
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside = Path(outside_tmp).resolve() / "outside.txt"
            outside.write_text("nope", encoding="utf-8")
            (self.root / "outside-link").symlink_to(outside)

            status, _headers, data = self.request("GET", "/outside-link")

        self.assertEqual(status, 403)
        self.assertIn(b"outside the browse root", data)


class WebSocketTests(ServerCase):
    def recv_ws_frame(self, sock: socket.socket) -> tuple[int, bytes]:
        header = sock.recv(2)
        self.assertEqual(len(header), 2)
        first, second = header
        opcode = first & 0x0F
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", sock.recv(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", sock.recv(8))[0]
        payload = b""
        while len(payload) < length:
            payload += sock.recv(length - len(payload))
        return opcode, payload

    def connect_websocket(self) -> socket.socket:
        sock = socket.create_connection((self.host, self.port), timeout=5)
        key = base64.b64encode(b"test-websocket-key").decode("ascii")
        request = (
            "GET /__ws HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(request.encode("ascii"))
        response = sock.recv(4096).decode("ascii", "replace")
        expected_accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        self.assertIn("101 Switching Protocols", response)
        self.assertIn(f"Sec-WebSocket-Accept: {expected_accept}", response)
        return sock

    def test_websocket_receives_hello_and_file_change_events(self) -> None:
        sock = self.connect_websocket()
        self.addCleanup(sock.close)

        opcode, payload = self.recv_ws_frame(sock)
        self.assertEqual(opcode, 1)
        self.assertEqual(json.loads(payload.decode("utf-8")), {"type": "hello"})

        body, headers = self.multipart([("files", "socket sync.txt", b"sync")])
        status, _headers, upload_payload = self.json_request("POST", "/?action=upload", body, headers)
        self.assertEqual(status, 200)
        self.assertTrue(upload_payload["ok"])

        deadline = time.time() + 5
        received = None
        while time.time() < deadline:
            opcode, payload = self.recv_ws_frame(sock)
            if opcode == 1:
                received = json.loads(payload.decode("utf-8"))
                break

        self.assertIsNotNone(received)
        self.assertEqual(received["type"], "changed")
        self.assertEqual(received["action"], "upload")
        self.assertEqual(received["path"], "/")


if __name__ == "__main__":
    unittest.main(verbosity=2)
