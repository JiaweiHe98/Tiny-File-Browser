"""Tests for WebSocket hub, CSRF guard, --read-only, --token, IPv6, NIC resolution, idle timeout, and stdin bundle."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from .helpers import BUNDLE, REPO_ROOT, ServerCase


class WebSocketAndCsrfTests(ServerCase):
    def test_websocket_hello_ping_pong_and_scoped_change_event(self) -> None:
        sock, buf = self.connect_websocket("/_tfb/ws")
        self.addCleanup(sock.close)

        op, payload = self.recv_ws_frame(sock, buf)
        self.assertEqual(op, 1)
        hello = json.loads(payload.decode("utf-8"))
        self.assertEqual(hello["type"], "hello")
        self.assertEqual(hello["version"], BUNDLE.__version__)

        # Client Ping -> Server Pong
        self.send_masked_ws_frame(sock, b"heartbeat", opcode=9)
        pong_op, pong_payload = self.recv_ws_frame(sock, buf)
        self.assertEqual(pong_op, 10)
        self.assertEqual(pong_payload, b"heartbeat")

        # Trigger mutation with X-TFB-Client -> broadcast carries path + client_id
        s, _h, _p = self.json_request(
            "POST",
            "/_tfb/api/mkdir",
            {"path": "/", "name": "live_dir"},
            headers={"X-TFB-Client": "tab-abc"},
        )
        self.assertEqual(s, 200)

        ev_op, ev_payload = self.recv_ws_frame(sock, buf)
        self.assertEqual(ev_op, 1)
        event = json.loads(ev_payload.decode("utf-8"))
        self.assertEqual(event["type"], "changed")
        self.assertEqual(event["action"], "mkdir")
        self.assertEqual(event["path"], "/")
        self.assertEqual(event["client_id"], "tab-abc")

    def test_csrf_blocks_cross_origin_and_cross_site_posts(self) -> None:
        (self.root / "safe.txt").write_text("do not delete", encoding="utf-8")

        s1, _h1, p1 = self.json_request(
            "POST",
            "/_tfb/api/delete",
            {"paths": ["/safe.txt"]},
            headers={"Origin": "http://evil.attacker.example"},
        )
        self.assertEqual(s1, 403)
        self.assertFalse(p1["ok"])
        self.assertTrue((self.root / "safe.txt").exists())

        s2, _h2, p2 = self.json_request(
            "POST",
            "/_tfb/api/delete",
            {"paths": ["/safe.txt"]},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(s2, 403)
        self.assertFalse(p2["ok"])
        self.assertTrue((self.root / "safe.txt").exists())

        # Same-origin succeeds
        s3, _h3, p3 = self.json_request(
            "POST",
            "/_tfb/api/delete",
            {"paths": ["/safe.txt"]},
            headers={"Origin": f"http://{self.host}:{self.port}", "Sec-Fetch-Site": "same-origin"},
        )
        self.assertEqual(s3, 200)
        self.assertTrue(p3["ok"])


class ReadOnlyModeTests(ServerCase):
    read_only = True

    def test_read_only_blocks_mutations_but_allows_read_and_archive(self) -> None:
        (self.root / "readme.txt").write_text("readonly", encoding="utf-8")

        s_info, _h, info = self.json_request("GET", "/_tfb/api/info")
        self.assertEqual(s_info, 200)
        self.assertTrue(info["read_only"])

        # Reading and archiving allowed
        s_dl, _h, b_dl = self.request("GET", "/_tfb/download/readme.txt")
        self.assertEqual(s_dl, 200)
        self.assertEqual(b_dl, b"readonly")
        s_arc, _h, _b = self.request(
            "POST",
            "/_tfb/api/archive",
            json.dumps({"paths": ["/readme.txt"]}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(s_arc, 200)

        # All mutations rejected with 403
        for path, body in (
            ("/_tfb/api/mkdir", {"path": "/", "name": "nope"}),
            ("/_tfb/api/rename", {"path": "/readme.txt", "new_name": "x.txt"}),
            ("/_tfb/api/delete", {"paths": ["/readme.txt"]}),
            ("/_tfb/api/save", {"path": "/readme.txt", "content": "hacked"}),
        ):
            s_mut, _hm, p_mut = self.json_request("POST", path, body)
            self.assertEqual(s_mut, 403, f"expected 403 for {path}")
            self.assertIn("read-only", str(p_mut["error"]))


class TokenAuthTests(ServerCase):
    token = "wireguard-secret-42"

    def test_token_auth_query_cookie_redirect_and_bearer(self) -> None:
        # Unauthenticated rejected
        s_unauth, _h, _p = self.json_request("GET", "/_tfb/api/info")
        self.assertEqual(s_unauth, 401)

        # Browser ?token=... redirects and sets HttpOnly cookie
        s_redir, h_redir, _b = self.request("GET", "/?token=wireguard-secret-42")
        self.assertEqual(s_redir, 302)
        self.assertEqual(h_redir["location"], "/")
        self.assertIn("tfb_token=wireguard-secret-42", h_redir["set-cookie"])
        self.assertIn("HttpOnly", h_redir["set-cookie"])

        # Cookie works
        s_ck, _h, p_ck = self.json_request(
            "GET", "/_tfb/api/info", headers={"Cookie": "tfb_token=wireguard-secret-42"}
        )
        self.assertEqual(s_ck, 200)
        self.assertTrue(p_ck["ok"])

        # Bearer works
        s_br, _h, p_br = self.json_request(
            "GET", "/_tfb/api/info", headers={"Authorization": "Bearer wireguard-secret-42"}
        )
        self.assertEqual(s_br, 200)
        self.assertTrue(p_br["ok"])


class NetworkCliAndBundleTests(unittest.TestCase):
    def test_resolve_bind_address_ipv4_ipv6_and_interface(self) -> None:
        self.assertEqual(BUNDLE.resolve_bind_address("127.0.0.1"), ("127.0.0.1", socket.AF_INET, None))
        self.assertEqual(BUNDLE.resolve_bind_address("::1"), ("::1", socket.AF_INET6, None))
        if sys.platform.startswith("linux"):
            ip, fam, iface = BUNDLE.resolve_bind_address("lo")
            self.assertEqual((ip, fam, iface), ("127.0.0.1", socket.AF_INET, "lo"))
        with self.assertRaises(ValueError):
            BUNDLE.resolve_bind_address("definitely_not_a_nic_99")

    def test_ipv6_loopback_server_serves_requests(self) -> None:
        if not socket.has_ipv6:
            self.skipTest("IPv6 not supported")
        with tempfile.TemporaryDirectory() as tmp:
            cfg = BUNDLE.ServerConfig(root=Path(tmp).resolve(), bind="::1", port=0, ws_ping_interval=0.0)
            try:
                srv = BUNDLE.ReusableTCPServer(("::1", 0), BUNDLE.FileBrowserHandler, config=cfg, address_family=socket.AF_INET6)
            except OSError:
                self.skipTest("IPv6 loopback unavailable in environment")
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()
            try:
                import http.client
                conn = http.client.HTTPConnection("::1", port, timeout=3)
                conn.request("GET", "/_tfb/api/info")
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertEqual(data["version"], BUNDLE.__version__)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_idle_watchdog_stops_server(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = BUNDLE.ServerConfig(root=Path(tmp).resolve(), bind="127.0.0.1", port=0, ws_ping_interval=0.0)
            srv = BUNDLE.ReusableTCPServer(("127.0.0.1", 0), BUNDLE.FileBrowserHandler, config=cfg)
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()
            BUNDLE.start_idle_watchdog(srv, timeout_seconds=0.25)
            t.join(timeout=3.0)
            srv.server_close()
            self.assertFalse(t.is_alive(), "server did not shut down after idle timeout")

    def test_build_script_check_and_stdin_execution(self) -> None:
        check = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "scripts" / "build.py"), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(check.returncode, 0, check.stderr or check.stdout)

        # Verify curl-pipe style execution via stdin (`python3 - --version`)
        bundle_code = (REPO_ROOT / "file_browser.py").read_bytes()
        stdin_run = subprocess.run(
            [sys.executable, "-B", "-", "--version"],
            input=bundle_code,
            capture_output=True,
            check=False,
        )
        self.assertEqual(stdin_run.returncode, 0)
        self.assertIn(f"Tiny File Browser {BUNDLE.__version__}".encode("utf-8"), stdin_run.stdout)
