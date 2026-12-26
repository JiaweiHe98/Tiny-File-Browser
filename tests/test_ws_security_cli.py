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

        # Reading, EXIF, and archiving allowed
        s_dl, _h, b_dl = self.request("GET", "/_tfb/download/readme.txt")
        self.assertEqual(s_dl, 200)
        self.assertEqual(b_dl, b"readonly")
        (self.root / "ro.gif").write_bytes(b"GIF89a\x02\x00\x02\x00" + b"\x00" * 8)
        s_exif, _h, p_exif = self.json_request("GET", "/_tfb/api/exif?path=/ro.gif")
        self.assertEqual(s_exif, 200)
        self.assertEqual((p_exif["format"], p_exif["width"], p_exif["height"]), ("GIF", 2, 2))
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
        (self.root / "priv.gif").write_bytes(b"GIF89a\x04\x00\x03\x00" + b"\x00" * 8)
        # Unauthenticated rejected
        s_unauth, _h, _p = self.json_request("GET", "/_tfb/api/info")
        self.assertEqual(s_unauth, 401)
        s_exif_unauth, _h, _p = self.json_request("GET", "/_tfb/api/exif?path=/priv.gif")
        self.assertEqual(s_exif_unauth, 401)

        # Browser ?token=... redirects and sets HttpOnly cookie
        s_redir, h_redir, _b = self.request("GET", "/?token=wireguard-secret-42")
        self.assertEqual(s_redir, 302)
        self.assertEqual(h_redir["location"], "/")
        self.assertIn("tfb_token=wireguard-secret-42", h_redir["set-cookie"])
        self.assertIn("HttpOnly", h_redir["set-cookie"])

        # Cookie works (incl. EXIF)
        s_ck, _h, p_ck = self.json_request(
            "GET", "/_tfb/api/info", headers={"Cookie": "tfb_token=wireguard-secret-42"}
        )
        self.assertEqual(s_ck, 200)
        self.assertTrue(p_ck["ok"])
        s_exif_ck, _h, p_exif_ck = self.json_request(
            "GET", "/_tfb/api/exif?path=/priv.gif", headers={"Cookie": "tfb_token=wireguard-secret-42"}
        )
        self.assertEqual(s_exif_ck, 200)
        self.assertEqual(p_exif_ck["width"], 4)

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


class DirectoryWatcherAndExifGuardsTests(unittest.TestCase):
    def _wait_for_event(self, events: list[tuple[str, str]], predicate, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if any(predicate(ev) for ev in list(events)):
                return True
            time.sleep(0.05)
        return False

    def test_inotify_watcher_detects_changes_ignores_tmp_suppresses_internal_and_closes_cleanly(self) -> None:
        if not sys.platform.startswith("linux"):
            self.skipTest("inotify test is Linux-specific")
        import os

        proc_fd = Path("/proc/self/fd")
        fds_before = len(list(proc_fd.iterdir())) if proc_fd.exists() else -1
        events: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            sub = root / "watched"
            sub.mkdir()
            watcher = BUNDLE.DirectoryWatcher(
                root,
                lambda action, path: events.append((action, path)),
                debounce_s=0.05,
                modify_throttle_s=0.1,
            )
            watcher.start()
            try:
                self.assertEqual(watcher.backend, "inotify")
                # 0 watches while no client is connected
                self.assertEqual(watcher.active_watch_count, 0)

                watcher.set_client_watch("c1", "/watched")
                self.assertEqual(watcher.active_watch_count, 2)  # root + /watched

                # .tfb-tmp-* temp files must be ignored
                tmp_file = sub / ".tfb-tmp-abc123"
                tmp_file.write_text("partial", encoding="utf-8")
                time.sleep(0.25)
                self.assertEqual(events, [])
                tmp_file.unlink()

                # Internal mutation suppressed by mark_internal_change()
                internal_f = sub / "internal.txt"
                internal_f.write_text("mine", encoding="utf-8")
                watcher.mark_internal_change(sub)
                time.sleep(0.25)
                self.assertEqual(events, [])

                # External create detected
                ext_f = sub / "external.txt"
                ext_f.write_text("hello", encoding="utf-8")
                self.assertTrue(self._wait_for_event(events, lambda e: e == ("external", "/watched")))

                # External modify detected
                events.clear()
                ext_f.write_text("hello modified!", encoding="utf-8")
                self.assertTrue(self._wait_for_event(events, lambda e: e == ("external", "/watched")))

                # External rename detected
                events.clear()
                renamed = sub / "external-renamed.txt"
                ext_f.rename(renamed)
                self.assertTrue(self._wait_for_event(events, lambda e: e == ("external", "/watched")))

                # External delete of watched directory emits external_removed
                events.clear()
                import shutil
                shutil.rmtree(sub)
                self.assertTrue(
                    self._wait_for_event(events, lambda e: e == ("external_removed", "/watched")),
                    f"events={events}",
                )

                # Removing client drops all watches back to 0
                watcher.remove_client("c1")
                self.assertEqual(watcher.active_watch_count, 0)
            finally:
                watcher.stop()
                watcher.stop()  # idempotent

        if fds_before >= 0:
            fds_after = len(list(proc_fd.iterdir()))
            self.assertLessEqual(fds_after, fds_before, f"fd leak: before={fds_before} after={fds_after}")

    def test_polling_fallback_detects_external_changes(self) -> None:
        events: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            watcher = BUNDLE.DirectoryWatcher(
                root,
                lambda action, path: events.append((action, path)),
                poll_interval=0.08,
                force_polling=True,
            )
            watcher.start()
            try:
                self.assertEqual(watcher.backend, "polling")
                watcher.set_client_watch("p1", "/")
                (root / "polled.txt").write_text("hi", encoding="utf-8")
                self.assertTrue(self._wait_for_event(events, lambda e: e == ("external", "/")))
                watcher.remove_client("p1")
                self.assertEqual(watcher.active_watch_count, 0)
            finally:
                watcher.stop()


class WsWatchAndExifReadOnlyTokenTests(ServerCase):
    def test_ws_watch_receives_external_file_creation(self) -> None:
        sock, buf = self.connect_websocket("/_tfb/ws")
        self.addCleanup(sock.close)
        _op, _hello = self.recv_ws_frame(sock, buf)
        self.send_masked_ws_frame(sock, json.dumps({"type": "watch", "path": "/"}).encode("utf-8"), opcode=1)
        time.sleep(0.1)
        (self.root / "sftp_drop.txt").write_text("from sftp", encoding="utf-8")
        ev_op, ev_payload = self.recv_ws_frame(sock, buf)
        self.assertEqual(ev_op, 1)
        ev = json.loads(ev_payload.decode("utf-8"))
        self.assertEqual(ev["type"], "changed")
        self.assertEqual(ev["action"], "external")
        self.assertEqual(ev["path"], "/")

