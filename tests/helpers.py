"""Shared HTTP/WebSocket test harness loading either bundled file_browser.py or src/tfb."""

from __future__ import annotations

import base64
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import unicodedata
import unittest
from urllib.parse import quote


REPO_ROOT = Path(os.environ.get("TFB_REPO_ROOT") or Path(__file__).resolve().parent.parent).resolve()
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def load_bundled_module():
    """Load the generated single-file file_browser.py as a standalone module."""
    app_path = REPO_ROOT / "file_browser.py"
    spec = importlib.util.spec_from_file_location("file_browser_bundle", app_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


BUNDLE = load_bundled_module()


class ServerCase(unittest.TestCase):
    """Spins up a fast local bundled ReusableTCPServer backed by a TemporaryDirectory."""

    read_only: bool = False
    token: str | None = None
    follow_symlinks: bool = False
    bind_host: str = "127.0.0.1"
    address_family: int = socket.AF_INET

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name).resolve()
        self.config = BUNDLE.ServerConfig(
            root=self.root,
            bind=self.bind_host,
            port=0,
            read_only=self.read_only,
            token=self.token,
            follow_symlinks=self.follow_symlinks,
            ws_ping_interval=0.0,
        )
        self.server = BUNDLE.ReusableTCPServer(
            (self.bind_host, 0),
            BUNDLE.FileBrowserHandler,
            config=self.config,
            address_family=self.address_family,
        )
        self.host, self.port = self.server.server_address[:2]
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmpdir.cleanup()

    def request(
        self,
        method: str,
        path: str,
        body: bytes | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        if isinstance(body, str):
            body = body.encode("utf-8")
        conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            resp_headers = {k.lower(): v for k, v in response.getheaders()}
            return response.status, resp_headers, data
        finally:
            conn.close()

    def json_request(
        self,
        method: str,
        path: str,
        body: dict[str, object] | bytes | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], dict[str, object]]:
        hdrs = dict(headers or {})
        raw_body: bytes | str | None
        if isinstance(body, dict):
            raw_body = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        else:
            raw_body = body
        status, resp_headers, data = self.request(method, path, raw_body, hdrs)
        return status, resp_headers, json.loads(data.decode("utf-8"))

    def _dir_id(self, rel_path: str = "/") -> str:
        """Look up dir_id for rel_path via GET /_tfb/api/list."""
        clean = rel_path if rel_path.startswith("/") else "/" + rel_path
        status, _h, payload = self.json_request("GET", f"/_tfb/api/list?path={quote(clean, safe='')}")
        self.assertEqual(status, 200, f"failed to list {clean}: {payload}")
        return str(payload["dir_id"])

    def _entry_spec(self, rel_path: str) -> dict[str, str]:
        """Look up {kind, rev} for a path via /_tfb/api/list using its parent folder."""
        clean = rel_path if rel_path.startswith("/") else "/" + rel_path
        idx = clean.rfind("/")
        parent = "/" if idx <= 0 else clean[:idx]
        name = clean[idx + 1 :]
        status, _h, payload = self.json_request("GET", f"/_tfb/api/list?path={quote(parent, safe='')}")
        self.assertEqual(status, 200, f"failed to list {parent}: {payload}")
        entries = payload["entries"]
        entry = next((e for e in entries if e["name"] == name), None)
        if entry is None:
            norm_name = unicodedata.normalize("NFD", name)
            entry = next((e for e in entries if unicodedata.normalize("NFD", str(e["name"])) == norm_name), None)
        if entry is None:
            raise AssertionError(f"entry {name!r} not found in {parent!r}: {[e['name'] for e in entries]}")
        return {"kind": str(entry["kind"]), "rev": str(entry["rev"])}

    def _edit_rev(self, rel_path: str) -> str:
        """Fetch full-edit 7-colon content rev via GET /_tfb/api/text?mode=edit."""
        clean = rel_path if rel_path.startswith("/") else "/" + rel_path
        status, _h, payload = self.json_request("GET", f"/_tfb/api/text?path={quote(clean, safe='')}&mode=edit")
        self.assertEqual(status, 200, f"failed to load edit baseline for {clean}: {payload}")
        self.assertTrue(payload.get("editable"), f"expected editable=True for {clean}: {payload}")
        return str(payload["rev"])

    def _upload_headers(self, rel_dir: str = "/", extra: dict[str, str] | None = None) -> dict[str, str]:
        """Return headers carrying X-TFB-Dest-Id for rel_dir merged with extra."""
        hdrs = {"X-TFB-Dest-Id": self._dir_id(rel_dir)}
        if extra:
            hdrs.update(extra)
        return hdrs

    def multipart(
        self,
        fields: list[tuple[str, str | None, bytes]],
        boundary: str = "TESTBOUNDARY",
    ) -> tuple[bytes, dict[str, str]]:
        chunks: list[bytes] = []
        for field_name, filename, data in fields:
            chunks.append(f"--{boundary}\r\n".encode("utf-8"))
            if filename is None:
                chunks.append(f'Content-Disposition: form-data; name="{field_name}"\r\n\r\n'.encode("utf-8"))
            else:
                chunks.append(
                    f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8")
                )
                chunks.append(b"Content-Type: application/octet-stream\r\n\r\n")
            chunks.append(data)
            chunks.append(b"\r\n")
        chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
        return b"".join(chunks), {"Content-Type": f"multipart/form-data; boundary={boundary}"}

    def connect_websocket(self, path: str = "/_tfb/ws", extra_headers: dict[str, str] | None = None) -> tuple[socket.socket, bytearray]:
        """Perform RFC 6455 handshake preserving any immediately-coalesced WS frame bytes."""
        sock = socket.create_connection((self.host, self.port), timeout=5)
        key = base64.b64encode(b"test-websocket-key").decode("ascii")
        lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {self.host}:{self.port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        for k, v in (extra_headers or {}).items():
            lines.append(f"{k}: {v}")
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))

        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise AssertionError("socket closed before handshake completed")
            buf.extend(chunk)
        sep = buf.index(b"\r\n\r\n")
        header_text = bytes(buf[:sep]).decode("ascii", "replace")
        leftover = bytearray(buf[sep + 4 :])

        expected_accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        self.assertIn("101 Switching Protocols", header_text)
        self.assertIn(f"Sec-WebSocket-Accept: {expected_accept}", header_text)
        return sock, leftover

    def recv_ws_frame(self, sock: socket.socket, buf: bytearray) -> tuple[int, bytes]:
        def read_exact(n: int) -> bytes:
            while len(buf) < n:
                chunk = sock.recv(4096)
                if not chunk:
                    raise AssertionError("unexpected EOF reading WS frame")
                buf.extend(chunk)
            out = bytes(buf[:n])
            del buf[:n]
            return out

        first, second = read_exact(2)
        opcode = first & 0x0F
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", read_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", read_exact(8))[0]
        payload = read_exact(length) if length else b""
        return opcode, payload

    def send_masked_ws_frame(self, sock: socket.socket, payload: bytes, opcode: int = 9) -> None:
        mask = b"\x12\x34\x56\x78"
        first = 0x80 | (opcode & 0x0F)
        length = len(payload)
        if length < 126:
            hdr = struct.pack("!BB", first, 0x80 | length)
        elif length < 65536:
            hdr = struct.pack("!BBH", first, 0x80 | 126, length)
        else:
            hdr = struct.pack("!BBQ", first, 0x80 | 127, length)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        sock.sendall(hdr + mask + masked)
