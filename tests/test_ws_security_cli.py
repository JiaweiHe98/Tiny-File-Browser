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
        _, _, lst = self.json_request("GET", "/_tfb/api/list?path=/")
        safe_entry = next(e for e in lst["entries"] if e["name"] == "safe.txt")
        s3, _h3, p3 = self.json_request(
            "POST",
            "/_tfb/api/delete",
            {
                "paths": ["/safe.txt"],
                "expected": {"/safe.txt": {"kind": safe_entry["kind"], "rev": safe_entry["rev"]}},
            },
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

    def test_v224_wave2_idle_watchdog_respects_active_transfers_for_mutations_skip_and_archive(self) -> None:
        import http.client
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "existing.txt").write_bytes(b"keep-me")
            (root / "copy_src.txt").write_bytes(b"copy-me")
            (root / "arc_src.txt").write_bytes(b"archive-me")
            (root / "dest").mkdir()

            cfg = BUNDLE.ServerConfig(root=root, bind="127.0.0.1", port=0, ws_ping_interval=0.0)
            srv = BUNDLE.ReusableTCPServer(("127.0.0.1", 0), BUNDLE.FileBrowserHandler, config=cfg)
            host, port = srv.server_address[:2]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()
            try:
                BUNDLE.start_idle_watchdog(srv, timeout_seconds=0.45)

                # 1. Raw conflict=skip body drain held > idle timeout
                sock = socket.create_connection((host, port), timeout=5)
                try:
                    root_dir_id = BUNDLE.make_dir_id(root)
                    hdr = (
                        "POST /_tfb/api/upload?path=/&conflict=skip HTTP/1.1\r\n"
                        f"Host: {host}:{port}\r\n"
                        "Content-Type: application/octet-stream\r\n"
                        "X-TFB-Filename: existing.txt\r\n"
                        f"X-TFB-Dest-Id: {root_dir_id}\r\n"
                        "Content-Length: 2048\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode("ascii")
                    sock.sendall(hdr + (b"X" * 512))
                    deadline = time.monotonic() + 2.0
                    while srv.active_transfers < 1 and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertGreaterEqual(srv.active_transfers, 1)
                    time.sleep(0.8)
                    self.assertTrue(t.is_alive(), "idle watchdog stopped server during conflict=skip drain")
                    sock.sendall(b"X" * 1536)
                    resp = bytearray()
                    while True:
                        chunk = sock.recv(4096)
                        if not chunk:
                            break
                        resp.extend(chunk)
                    self.assertIn(b"200 OK", bytes(resp).splitlines()[0])
                finally:
                    sock.close()

                # 2. POST /_tfb/api/archive preflight held > idle timeout
                arc_entered = threading.Event()
                arc_release = threading.Event()
                real_preflight = BUNDLE.preflight_archive_items
                arc_result: list[int] = []

                def _hold_preflight(*args, **kwargs):
                    arc_entered.set()
                    arc_release.wait(2.0)
                    return real_preflight(*args, **kwargs)

                def _run_arc() -> None:
                    conn = http.client.HTTPConnection(host, port, timeout=5)
                    try:
                        conn.request(
                            "POST",
                            "/_tfb/api/archive",
                            body=json.dumps({"paths": ["/arc_src.txt"], "format": "zip"}).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                        )
                        r = conn.getresponse()
                        r.read()
                        arc_result.append(r.status)
                    finally:
                        conn.close()

                with mock.patch.object(BUNDLE, "preflight_archive_items", side_effect=_hold_preflight):
                    req_t = threading.Thread(target=_run_arc, daemon=True)
                    req_t.start()
                    self.assertTrue(arc_entered.wait(2.0))
                    self.assertGreaterEqual(srv.active_transfers, 1)
                    time.sleep(0.8)
                    self.assertTrue(t.is_alive(), "idle watchdog stopped server during archive preflight")
                    arc_release.set()
                    req_t.join(timeout=3.0)
                self.assertEqual(arc_result, [200])

                # 3. POST /_tfb/api/copy held > idle timeout
                cp_entered = threading.Event()
                cp_release = threading.Event()
                real_pub = BUNDLE.publish_file_no_clobber
                cp_result: list[int] = []

                def _hold_pub(tmp_p: Path, dst_p: Path, conflict: str = "rename"):
                    cp_entered.set()
                    cp_release.wait(2.0)
                    return real_pub(tmp_p, dst_p, conflict=conflict)

                def _run_copy() -> None:
                    conn = http.client.HTTPConnection(host, port, timeout=5)
                    try:
                        src_p = root / "copy_src.txt"
                        src_st = src_p.lstat()
                        cp_body = {
                            "sources": ["/copy_src.txt"],
                            "destination": "/dest",
                            "expected": {
                                "/copy_src.txt": {
                                    "kind": "file",
                                    "rev": BUNDLE.make_entry_rev(src_p, src_st),
                                }
                            },
                            "expected_dest_id": BUNDLE.make_dir_id(root / "dest"),
                        }
                        conn.request(
                            "POST",
                            "/_tfb/api/copy",
                            body=json.dumps(cp_body).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                        )
                        r = conn.getresponse()
                        r.read()
                        cp_result.append(r.status)
                    finally:
                        conn.close()

                with mock.patch.object(BUNDLE, "publish_file_no_clobber", side_effect=_hold_pub):
                    req_t = threading.Thread(target=_run_copy, daemon=True)
                    req_t.start()
                    self.assertTrue(cp_entered.wait(2.0))
                    self.assertGreaterEqual(srv.active_transfers, 1)
                    time.sleep(0.8)
                    self.assertTrue(t.is_alive(), "idle watchdog stopped server during copy mutation")
                    cp_release.set()
                    req_t.join(timeout=3.0)
                self.assertEqual(cp_result, [200])

                # Once idle, watchdog shuts down the server cleanly
                idle_deadline = time.monotonic() + 2.0
                while srv.active_transfers != 0 and time.monotonic() < idle_deadline:
                    time.sleep(0.01)
                self.assertEqual(srv.active_transfers, 0)
                t.join(timeout=3.0)
                self.assertFalse(t.is_alive(), "server did not shut down once idle after transfers completed")
            finally:
                if t.is_alive():
                    srv.shutdown()
                    t.join(timeout=2.0)
                srv.server_close()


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

                # Active registered staging files must be ignored
                tmp_file = sub / ".tfb-tmp-abc123"
                BUNDLE.register_staging_path(tmp_file)
                try:
                    tmp_file.write_text("partial", encoding="utf-8")
                    time.sleep(0.25)
                    self.assertEqual(events, [])
                    tmp_file.unlink()
                finally:
                    BUNDLE.unregister_staging_path(tmp_file)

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

    def test_v224_defect_watcher_detects_unregistered_tfb_tmp_user_file(self) -> None:
        # DEF-v2.2.4-03: unregistered user files named .tfb-tmp-user.txt must emit change events
        # on both polling and native (inotify on Linux) watcher backends.
        modes = [True]
        if sys.platform.startswith("linux"):
            modes.append(False)
        for force_polling in modes:
            events: list[tuple[str, str]] = []
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                sub = root / "watched"
                sub.mkdir()
                watcher = BUNDLE.DirectoryWatcher(
                    root,
                    lambda action, path: events.append((action, path)),
                    poll_interval=0.08,
                    debounce_s=0.05,
                    force_polling=force_polling,
                )
                watcher.start()
                try:
                    watcher.set_client_watch("u1", "/watched")
                    active = BUNDLE.make_staging_path(sub)
                    try:
                        active.write_text("active-staging", encoding="utf-8")
                        time.sleep(0.2)
                        watched_events = [e for e in events if e[1] == "/watched"]
                        self.assertEqual(watched_events, [], f"active staging should be ignored (polling={force_polling})")
                        active.unlink()
                    finally:
                        BUNDLE.unregister_staging_path(active)

                    sym_watched = root / "sym_watched"
                    sym_watched.symlink_to(sub)
                    sym_active = BUNDLE.make_staging_path(sym_watched)
                    try:
                        sym_active.write_text("sym-active-staging", encoding="utf-8")
                        time.sleep(0.2)
                        watched_events = [e for e in events if e[1] == "/watched"]
                        self.assertEqual(
                            watched_events,
                            [],
                            f"symlink-registered active staging should be ignored (polling={force_polling})",
                        )
                        sym_active.unlink()
                    finally:
                        BUNDLE.unregister_staging_path(sym_active)

                    events.clear()
                    (sub / ".tfb-tmp-user.txt").write_text("user-owned file", encoding="utf-8")
                    self.assertTrue(
                        self._wait_for_event(events, lambda e: e == ("external", "/watched"), timeout=2.0),
                        f"expected external event for unregistered .tfb-tmp-user.txt (backend={watcher.backend}, events={events})",
                    )
                finally:
                    watcher.stop()

    def test_v224_wave3_witness47_large_dir_inotify_and_polling_freshness(self) -> None:
        # Baseline Witness 47: 2,000 vs 2,001 entries across polling fallback and Linux inotify.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            d2000 = root / "d2000"
            d2001 = root / "d2001"
            d2000.mkdir()
            d2001.mkdir()
            for idx in range(2000):
                (d2000 / f"f_{idx:04d}.txt").write_text("x", encoding="utf-8")
                (d2001 / f"f_{idx:04d}.txt").write_text("x", encoding="utf-8")
            (d2001 / "f_2000.txt").write_text("x", encoding="utf-8")

            # Polling fallback: 2,000 -> live, 2,001 -> uncertain
            p_events: list[tuple[str, str]] = []
            pw = BUNDLE.DirectoryWatcher(
                root,
                lambda action, path: p_events.append((action, path)),
                poll_interval=0.08,
                debounce_s=0.05,
                force_polling=True,
            )
            pw.start()
            try:
                st2000 = pw.set_client_watch("p1", "/d2000")
                self.assertEqual(st2000["backend"], "polling")
                self.assertEqual(st2000["freshness"], "live")
                self.assertIs(st2000["large_dir"], False)
                self.assertEqual(st2000["entry_limit"], 2000)

                (d2000 / "f_0000.txt").write_text("modified-2000", encoding="utf-8")
                self.assertTrue(
                    self._wait_for_event(p_events, lambda e: e == ("external", "/d2000"), timeout=2.0),
                    f"polling failed to detect edit at 2,000 entries: {p_events}",
                )

                st2001 = pw.set_client_watch("p1", "/d2001")
                self.assertEqual(st2001["backend"], "polling")
                self.assertEqual(st2001["freshness"], "uncertain")
                self.assertIs(st2001["large_dir"], True)
                self.assertEqual(st2001["entry_limit"], 2000)
            finally:
                pw.stop()

            # Linux inotify: forward in-place edits past coarse ("large", ...) snapshots
            if sys.platform.startswith("linux"):
                i_events: list[tuple[str, str]] = []
                iw = BUNDLE.DirectoryWatcher(
                    root,
                    lambda action, path: i_events.append((action, path)),
                    debounce_s=0.25,
                    modify_throttle_s=0.08,
                )
                iw.start()
                try:
                    self.assertEqual(iw.backend, "inotify")
                    st_i2000 = iw.set_client_watch("i1", "/d2000")
                    self.assertEqual(st_i2000["backend"], "inotify")
                    self.assertEqual(st_i2000["freshness"], "live")
                    self.assertIs(st_i2000["large_dir"], False)

                    (d2000 / "f_0000.txt").write_text("inotify-2000-edit", encoding="utf-8")
                    self.assertTrue(
                        self._wait_for_event(i_events, lambda e: e == ("external", "/d2000"), timeout=2.0),
                        f"inotify failed to detect edit at 2,000 entries: {i_events}",
                    )
                    # Verify non-large unchanged snapshot suppression still holds
                    iw._pending_structural[d2000] = 0.0
                    self.assertEqual(iw._collect_due_events(time.monotonic()), [])

                    i_events.clear()
                    st_i2001 = iw.set_client_watch("i1", "/d2001")
                    self.assertEqual(st_i2001["backend"], "inotify")
                    self.assertEqual(st_i2001["freshness"], "live")
                    self.assertIs(st_i2001["large_dir"], True)

                    snap_before = BUNDLE._watch_snapshot_dir(d2001)
                    (d2001 / "f_0000.txt").write_text("inotify-2001-edit-A", encoding="utf-8")
                    snap_after = BUNDLE._watch_snapshot_dir(d2001)
                    self.assertEqual(snap_before, snap_after)
                    self.assertTrue(
                        self._wait_for_event(i_events, lambda e: e == ("external", "/d2001"), timeout=2.0),
                        f"inotify suppressed in-place edit at 2,001 entries: {i_events}",
                    )

                    # Internal suppression window works (debounce_s=0.25 -> suppress_until=+0.40), then clears cleanly
                    i_events.clear()
                    (d2001 / "f_0000.txt").write_text("inotify-2001-internal", encoding="utf-8")
                    iw.mark_internal_change(d2001)
                    time.sleep(0.30)
                    self.assertEqual([e for e in i_events if e[1] == "/d2001"], [])
                    time.sleep(0.20)

                    (d2001 / "f_0000.txt").write_text("inotify-2001-external-after", encoding="utf-8")
                    self.assertTrue(
                        self._wait_for_event(i_events, lambda e: e == ("external", "/d2001"), timeout=2.0),
                        f"inotify remained suppressed after internal window expired: {i_events}",
                    )
                finally:
                    iw.stop()

    def test_v224_defect_watcher_set_client_watch_refreshes_freshness_on_same_path(self) -> None:
        # DEF-v2.2.4-17: Calling set_client_watch() again on the same directory after it crosses
        # the 2,000-entry threshold (or shrinks back to <= 2,000) under polling must refresh the
        # cached snapshot and return up-to-date freshness/large_dir status.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            grow = root / "grow"
            grow.mkdir()
            for idx in range(2000):
                (grow / f"f_{idx:04d}.txt").write_text("x", encoding="utf-8")

            watcher = BUNDLE.DirectoryWatcher(
                root,
                lambda _action, _path: None,
                poll_interval=30.0,
                force_polling=True,
            )
            watcher.start()
            try:
                st1 = watcher.set_client_watch("c1", "/grow")
                self.assertEqual(st1["freshness"], "live")
                self.assertIs(st1["large_dir"], False)

                (grow / "f_2000.txt").write_text("x", encoding="utf-8")
                (grow / "f_2001.txt").write_text("x", encoding="utf-8")
                st2 = watcher.set_client_watch("c1", "/grow")
                self.assertEqual(st2["freshness"], "uncertain", f"stale status after crossing >2,000: {st2}")
                self.assertIs(st2["large_dir"], True, f"stale large_dir after crossing >2,000: {st2}")

                st2_c2 = watcher.set_client_watch("c2", "/grow")
                self.assertEqual(st2_c2["freshness"], "uncertain", f"second client saw stale status: {st2_c2}")
                self.assertIs(st2_c2["large_dir"], True, f"second client saw stale large_dir: {st2_c2}")
                watcher.remove_client("c2")

                (grow / "f_2000.txt").unlink()
                (grow / "f_2001.txt").unlink()
                st3 = watcher.set_client_watch("c1", "/grow")
                self.assertEqual(st3["freshness"], "live", f"stale status after shrinking <=2,000: {st3}")
                self.assertIs(st3["large_dir"], False, f"stale large_dir after shrinking <=2,000: {st3}")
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

    def test_v224_ws_watch_percent_named_directory_no_double_decode(self) -> None:
        pct_dir = self.root / "dir%20one"
        spc_dir = self.root / "dir one"
        pct_dir.mkdir()
        spc_dir.mkdir()
        sock, buf = self.connect_websocket("/_tfb/ws")
        self.addCleanup(sock.close)
        _op, _hello = self.recv_ws_frame(sock, buf)
        self.send_masked_ws_frame(
            sock,
            json.dumps({"type": "watch", "path": "/dir%20one", "report_status": True}).encode("utf-8"),
            opcode=1,
        )
        ws_op, ws_payload = self.recv_ws_frame(sock, buf)
        self.assertEqual(ws_op, 1)
        watch_status = json.loads(ws_payload.decode("utf-8"))
        self.assertEqual(watch_status.get("type"), "watch_status")
        self.assertEqual(watch_status.get("path"), "/dir%20one")
        (pct_dir / "arrive.txt").write_text("inside literal percent dir", encoding="utf-8")
        seen: list[dict[str, object]] = []
        matched = False
        for _ in range(4):
            ev_op, ev_payload = self.recv_ws_frame(sock, buf)
            if ev_op != 1:
                continue
            ev = json.loads(ev_payload.decode("utf-8"))
            seen.append(ev)
            if ev.get("type") == "changed":
                self.assertNotEqual(ev.get("path"), "/dir one", f"double-decoded watch path: {ev}")
                if ev.get("action") == "external" and ev.get("path") == "/dir%20one":
                    matched = True
                    break
        self.assertTrue(matched, f"never received /dir%20one external event; saw={seen}")

    def test_v224_wave3_ws_hello_and_watch_status_frames(self) -> None:
        sock, buf = self.connect_websocket("/_tfb/ws")
        self.addCleanup(sock.close)
        h_op, h_payload = self.recv_ws_frame(sock, buf)
        self.assertEqual(h_op, 1)
        hello = json.loads(h_payload.decode("utf-8"))
        self.assertIn(hello.get("watch_backend"), ("inotify", "polling", "none"))
        self.assertEqual(hello.get("watch_entry_limit"), 2000)

        self.send_masked_ws_frame(
            sock,
            json.dumps({"type": "watch", "path": "/", "report_status": True}).encode("utf-8"),
            opcode=1,
        )
        s_op, s_payload = self.recv_ws_frame(sock, buf)
        self.assertEqual(s_op, 1)
        status_msg = json.loads(s_payload.decode("utf-8"))
        self.assertEqual(status_msg["type"], "watch_status")
        self.assertEqual(status_msg["path"], "/")
        self.assertEqual(status_msg["freshness"], "live")
        self.assertIs(status_msg["large_dir"], False)
        self.assertEqual(status_msg["entry_limit"], 2000)

        # Polling server with >2,000 entries proactively emits watch_status(uncertain) even without report_status
        import base64
        import hashlib
        import http.client

        with tempfile.TemporaryDirectory() as tmp:
            big_root = Path(tmp).resolve()
            big = big_root / "big"
            big.mkdir()
            for idx in range(2001):
                (big / f"f_{idx:04d}.txt").write_text("x", encoding="utf-8")
            cfg = BUNDLE.ServerConfig(root=big_root, bind="127.0.0.1", port=0, ws_ping_interval=0.0)
            srv = BUNDLE.ReusableTCPServer(("127.0.0.1", 0), BUNDLE.FileBrowserHandler, config=cfg)
            srv.fs_watcher.stop()
            srv.fs_watcher = BUNDLE.DirectoryWatcher(
                big_root,
                srv._on_external_fs_change,
                poll_interval=10.0,
                force_polling=True,
            )
            srv.fs_watcher.start()
            host, port = srv.server_address[:2]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            t.start()
            try:
                conn = http.client.HTTPConnection(host, port, timeout=5)
                try:
                    conn.request("GET", "/_tfb/api/list?path=/big")
                    resp = conn.getresponse()
                    list_data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(resp.status, 200)
                finally:
                    conn.close()
                self.assertEqual(list_data["watch_backend"], "polling")
                self.assertEqual(list_data["watch_freshness"], "uncertain")

                psock = socket.create_connection((host, port), timeout=5)
                try:
                    key = base64.b64encode(b"wave3-polling-ws").decode("ascii")
                    psock.sendall(
                        (
                            "GET /_tfb/ws HTTP/1.1\r\n"
                            f"Host: {host}:{port}\r\n"
                            "Upgrade: websocket\r\n"
                            "Connection: Upgrade\r\n"
                            f"Sec-WebSocket-Key: {key}\r\n"
                            "Sec-WebSocket-Version: 13\r\n\r\n"
                        ).encode("ascii")
                    )
                    pbuf = bytearray()
                    while b"\r\n\r\n" not in pbuf:
                        chunk = psock.recv(4096)
                        self.assertTrue(chunk)
                        pbuf.extend(chunk)
                    sep = pbuf.index(b"\r\n\r\n")
                    expected_accept = base64.b64encode(
                        hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                    ).decode("ascii")
                    self.assertIn(expected_accept, bytes(pbuf[:sep]).decode("ascii", "replace"))
                    del pbuf[: sep + 4]

                    _, hp = self.recv_ws_frame(psock, pbuf)
                    p_hello = json.loads(hp.decode("utf-8"))
                    self.assertEqual(p_hello["watch_backend"], "polling")
                    self.assertEqual(p_hello["watch_entry_limit"], 2000)

                    self.send_masked_ws_frame(
                        psock,
                        json.dumps({"type": "watch", "path": "/big"}).encode("utf-8"),
                        opcode=1,
                    )
                    _, sp = self.recv_ws_frame(psock, pbuf)
                    p_status = json.loads(sp.decode("utf-8"))
                    self.assertEqual(p_status["type"], "watch_status")
                    self.assertEqual(p_status["path"], "/big")
                    self.assertEqual(p_status["backend"], "polling")
                    self.assertEqual(p_status["freshness"], "uncertain")
                    self.assertIs(p_status["large_dir"], True)
                    self.assertEqual(p_status["entry_limit"], 2000)
                finally:
                    psock.close()
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)



class EndpointSecurityMatrixTests(unittest.TestCase):
    """Canonical /_tfb/* Endpoint Security Matrix covering auth, CSRF, read-only, and confinement."""

    def _start_matrix_server(self, root: Path, *, token: str | None = None, read_only: bool = False) -> tuple[str, int]:
        cfg = BUNDLE.ServerConfig(
            root=root,
            bind="127.0.0.1",
            port=0,
            read_only=read_only,
            token=token,
            follow_symlinks=False,
            ws_ping_interval=0.0,
        )
        srv = BUNDLE.ReusableTCPServer(("127.0.0.1", 0), BUNDLE.FileBrowserHandler, config=cfg)
        host, port = srv.server_address[:2]
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()

        def _stop() -> None:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

        self.addCleanup(_stop)
        return host, port

    def _req(
        self,
        host: str,
        port: int,
        method: str,
        path: str,
        body: bytes | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        import http.client

        if isinstance(body, str):
            body = body.encode("utf-8")
        conn = http.client.HTTPConnection(host, port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, data
        finally:
            conn.close()

    def test_canonical_internal_endpoint_security_matrix(self) -> None:
        import ast
        import re

        # 1. Verify route completeness directly against src/tfb/http_handler.py
        handler_src = (REPO_ROOT / "src" / "tfb" / "http_handler.py").read_text(encoding="utf-8")
        tree = ast.parse(handler_src)
        discovered_get: set[str] = set()
        discovered_post: set[str] = set()
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef) or cls.name != "FileBrowserHandler":
                continue
            for fn in cls.body:
                if not isinstance(fn, ast.FunctionDef) or fn.name not in ("_route_get", "_route_post"):
                    continue
                seg = ast.get_source_segment(handler_src, fn) or ""
                for match in re.findall(r'\{INTERNAL_PREFIX\}/([a-z0-9-]+(?:/[a-z0-9-]+)?)(?=")', seg):
                    if fn.name == "_route_get":
                        discovered_get.add(match)
                    else:
                        discovered_post.add(match)

        get_matrix = {
            "ws": "/_tfb/ws",
            "api/info": "/_tfb/api/info",
            "api/list": "/_tfb/api/list?path=/",
            "api/search": "/_tfb/api/search?path=/&q=hello",
            "api/checksum": "/_tfb/api/checksum?path=/hello.txt",
            "api/text": "/_tfb/api/text?path=/hello.txt",
            "api/exif": "/_tfb/api/exif?path=/tiny.gif",
            "api/thumb": "/_tfb/api/thumb?path=/tiny.gif",
            "api/diff": "/_tfb/api/diff?a=/hello.txt&b=/other.txt",
            "api/entry-info": "/_tfb/api/entry-info?path=/hello.txt",
            "api/directory-summary": "/_tfb/api/directory-summary?path=/",
            "download": "/_tfb/download/hello.txt",
            "raw": "/_tfb/raw/hello.txt",
            "archive": "/_tfb/archive/hello.txt?format=zip",
        }
        post_matrix: dict[str, tuple[str, bytes | str, dict[str, str]]] = {
            "api/archive": ("/_tfb/api/archive", json.dumps({"paths": ["/hello.txt"]}), {"Content-Type": "application/json"}),
            "api/upload": ("/_tfb/api/upload?path=/&conflict=rename", b"uploaded", {"X-TFB-Filename": "up.txt"}),
            "api/mkdir": ("/_tfb/api/mkdir", json.dumps({"path": "/", "name": "newdir"}), {"Content-Type": "application/json"}),
            "api/rename": ("/_tfb/api/rename", json.dumps({"path": "/hello.txt", "new_name": "renamed.txt"}), {"Content-Type": "application/json"}),
            "api/move": ("/_tfb/api/move", json.dumps({"sources": ["/hello.txt"], "destination": "/sub"}), {"Content-Type": "application/json"}),
            "api/copy": ("/_tfb/api/copy", json.dumps({"sources": ["/hello.txt"], "destination": "/sub"}), {"Content-Type": "application/json"}),
            "api/delete": ("/_tfb/api/delete", json.dumps({"paths": ["/hello.txt"]}), {"Content-Type": "application/json"}),
            "api/save": ("/_tfb/api/save", json.dumps({"path": "/hello.txt", "content": "updated"}), {"Content-Type": "application/json"}),
        }
        self.assertEqual(discovered_get, set(get_matrix.keys()), f"GET route drift: {discovered_get ^ set(get_matrix)}")
        self.assertEqual(discovered_post, set(post_matrix.keys()), f"POST route drift: {discovered_post ^ set(post_matrix)}")

        tok = "matrix-secret-99"
        auth_hdr = {"Authorization": f"Bearer {tok}"}
        wrong_auth_hdr = {"Authorization": "Bearer wrong-token"}

        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out_tmp:
            root = Path(tmp).resolve()
            outside = Path(out_tmp).resolve()
            outside_file = outside / "outside_file.txt"
            outside_file.write_text("top-secret", encoding="utf-8")

            (root / "hello.txt").write_text("hello world\n", encoding="utf-8")
            (root / "other.txt").write_text("other world\n", encoding="utf-8")
            (root / "tiny.gif").write_bytes(b"GIF89a\x02\x00\x02\x00" + b"\x00" * 8)
            (root / "sub").mkdir()
            (root / "escape_file").symlink_to(outside_file)
            (root / "escape_dir").symlink_to(outside)

            # 2 & 3. Auth (all 20 routes) and CSRF (all 8 POST routes incl. archive) on read-only + token server
            host, port = self._start_matrix_server(root, token=tok, read_only=True)
            same_origin_hdr = {
                **auth_hdr,
                "Origin": f"http://{host}:{port}",
                "Sec-Fetch-Site": "same-origin",
            }

            for name, url in get_matrix.items():
                st_no, _, _ = self._req(host, port, "GET", url)
                self.assertEqual(st_no, 401, f"GET {name} without token must be 401")
                st_bad, _, _ = self._req(host, port, "GET", url, headers=wrong_auth_hdr)
                self.assertEqual(st_bad, 401, f"GET {name} with wrong token must be 401")

            for legacy_url in ("/_tfb/api/stat?path=/hello.txt", "/_tfb/api/dir-stats?path=/"):
                st_l_no, _, _ = self._req(host, port, "GET", legacy_url)
                self.assertEqual(st_l_no, 401, f"legacy GET {legacy_url} without token must be 401")
                st_l_bad, _, _ = self._req(host, port, "GET", legacy_url, headers=wrong_auth_hdr)
                self.assertEqual(st_l_bad, 401, f"legacy GET {legacy_url} with wrong token must be 401")
                st_l_auth, _, _ = self._req(host, port, "GET", legacy_url, headers=auth_hdr)
                self.assertEqual(st_l_auth, 404, f"legacy GET {legacy_url} with valid token must be 404")

            for name, (url, body, base_hdrs) in post_matrix.items():
                st_no, _, _ = self._req(host, port, "POST", url, body=body, headers=base_hdrs)
                self.assertEqual(st_no, 401, f"POST {name} without token must be 401")
                st_bad, _, _ = self._req(host, port, "POST", url, body=body, headers={**base_hdrs, **wrong_auth_hdr})
                self.assertEqual(st_bad, 401, f"POST {name} with wrong token must be 401")
                st_orig, _, _ = self._req(
                    host,
                    port,
                    "POST",
                    url,
                    body=body,
                    headers={**base_hdrs, **auth_hdr, "Origin": "http://evil.attacker.example"},
                )
                self.assertEqual(st_orig, 403, f"POST {name} cross-origin must be 403")
                st_sfs, _, _ = self._req(
                    host,
                    port,
                    "POST",
                    url,
                    body=body,
                    headers={**base_hdrs, **auth_hdr, "Sec-Fetch-Site": "cross-site"},
                )
                self.assertEqual(st_sfs, 403, f"POST {name} cross-site Sec-Fetch-Site must be 403")

            # 4. Read-only enforcement: 7 mutating POST routes return 403; POST /_tfb/api/archive returns 200
            for name, (url, body, base_hdrs) in post_matrix.items():
                st_ro, _, data_ro = self._req(host, port, "POST", url, body=body, headers={**base_hdrs, **same_origin_hdr})
                if name == "api/archive":
                    self.assertEqual(st_ro, 200, "POST /_tfb/api/archive must remain read-only safe")
                    self.assertTrue(data_ro.startswith(b"PK\x03\x04"), "POST /_tfb/api/archive must stream ZIP bytes")
                else:
                    self.assertEqual(st_ro, 403, f"POST {name} must return 403 in --read-only mode")
                    payload_ro = json.loads(data_ro.decode("utf-8"))
                    self.assertIn("read-only", str(payload_ro.get("error", "")))

            # Authorized read GET routes succeed in --read-only mode
            for name, url in get_matrix.items():
                if name == "ws":
                    continue
                st_ok, _, _ = self._req(host, port, "GET", url, headers=auth_hdr)
                self.assertIn(st_ok, (200, 204), f"authorized GET {name} failed with {st_ok}")

            # 5. Two-tier path confinement on writable authenticated server
            whost, wport = self._start_matrix_server(root, token=tok, read_only=False)
            w_same = {
                **auth_hdr,
                "Origin": f"http://{whost}:{wport}",
                "Sec-Fetch-Site": "same-origin",
            }
            confined_gets = [
                "/_tfb/api/list?path=/escape_dir",
                "/_tfb/api/search?path=/escape_dir&q=secret",
                "/_tfb/api/checksum?path=/escape_file",
                "/_tfb/api/text?path=/escape_file",
                "/_tfb/api/exif?path=/escape_file",
                "/_tfb/api/thumb?path=/escape_file",
                "/_tfb/api/diff?a=/escape_file&b=/hello.txt",
                "/_tfb/api/diff?a=/hello.txt&b=/escape_file",
                "/_tfb/api/entry-info?path=/escape_dir/outside_file.txt",
                "/_tfb/api/directory-summary?path=/escape_dir",
                "/_tfb/download/escape_file",
                "/_tfb/raw/escape_file",
                "/_tfb/archive/escape_file?format=zip",
            ]
            for url in confined_gets:
                st_esc, _, _ = self._req(whost, wport, "GET", url, headers=auth_hdr)
                self.assertEqual(st_esc, 403, f"confined GET {url} must return 403")

            st_esc_stat, _, raw_esc_stat = self._req(
                whost, wport, "GET", "/_tfb/api/entry-info?path=/escape_file", headers=auth_hdr
            )
            self.assertEqual(st_esc_stat, 200, raw_esc_stat)
            esc_stat_text = raw_esc_stat.decode("utf-8")
            esc_stat = json.loads(esc_stat_text)
            self.assertIs(esc_stat["escaped"], True)
            self.assertIsNone(esc_stat["symlink_target"])
            self.assertIsNone(esc_stat["size"])
            self.assertIsNone(esc_stat["image_dimensions"])
            self.assertNotIn(str(outside), esc_stat_text)
            self.assertNotIn("outside_file.txt", esc_stat_text)

            confined_posts = [
                ("/_tfb/api/archive", json.dumps({"paths": ["/escape_file"]}), {"Content-Type": "application/json"}),
                ("/_tfb/api/upload?path=/escape_dir&conflict=rename", b"evil", {"X-TFB-Filename": "evil.txt"}),
                ("/_tfb/api/mkdir", json.dumps({"path": "/escape_dir", "name": "evil"}), {"Content-Type": "application/json"}),
                ("/_tfb/api/save", json.dumps({"path": "/escape_file", "content": "hacked"}), {"Content-Type": "application/json"}),
                ("/_tfb/api/move", json.dumps({"sources": ["/hello.txt"], "destination": "/escape_dir"}), {"Content-Type": "application/json"}),
                ("/_tfb/api/copy", json.dumps({"sources": ["/hello.txt"], "destination": "/escape_dir"}), {"Content-Type": "application/json"}),
                ("/_tfb/api/rename", json.dumps({"path": "/escape_dir/outside_file.txt", "new_name": "pwn.txt"}), {"Content-Type": "application/json"}),
                ("/_tfb/api/delete", json.dumps({"paths": ["/escape_dir/outside_file.txt"]}), {"Content-Type": "application/json"}),
            ]
            for url, body, base_hdrs in confined_posts:
                st_esc, _, _ = self._req(whost, wport, "POST", url, body=body, headers={**base_hdrs, **w_same})
                self.assertEqual(st_esc, 403, f"confined POST {url} must return 403")
            self.assertEqual(outside_file.read_text(encoding="utf-8"), "top-secret")

            # Entry-path delete removes symlink itself without touching outside target
            _, _, esc_lst = self._req_json(whost, wport, "GET", "/_tfb/api/list?path=/", headers=auth_hdr)
            esc_entry = next(e for e in esc_lst["entries"] if e["name"] == "escape_file")
            st_del, _, _ = self._req(
                whost,
                wport,
                "POST",
                "/_tfb/api/delete",
                body=json.dumps({
                    "paths": ["/escape_file"],
                    "expected": {"/escape_file": {"kind": esc_entry["kind"], "rev": esc_entry["rev"]}},
                }),
                headers={"Content-Type": "application/json", **w_same},
            )
            self.assertEqual(st_del, 200)
            self.assertFalse((root / "escape_file").is_symlink())
            self.assertTrue(outside_file.is_file())
            self.assertEqual(outside_file.read_text(encoding="utf-8"), "top-secret")

    def _req_json(
        self,
        host: str,
        port: int,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], dict[str, object]]:
        status, hdrs, data = self._req(host, port, method, path, headers=headers)
        return status, hdrs, json.loads(data.decode("utf-8"))

    def test_v224_wave1d_auth_csrf_readonly_precedence_over_428_and_400(self) -> None:
        tok = "precedence-secret-428"
        auth_hdr = {"Authorization": f"Bearer {tok}"}
        wrong_auth_hdr = {"Authorization": "Bearer wrong-token"}
        cases: list[tuple[str, str, bytes | str, dict[str, str], int, str]] = [
            ("/_tfb/api/save", "api/save", json.dumps({"path": "/hello.txt", "content": "x"}), {"Content-Type": "application/json"}, 428, "precondition_required"),
            ("/_tfb/api/rename", "api/rename", json.dumps({"path": "/hello.txt", "new_name": "renamed.txt"}), {"Content-Type": "application/json"}, 428, "precondition_required"),
            ("/_tfb/api/move", "api/move", json.dumps({"sources": ["/hello.txt"], "destination": "/sub"}), {"Content-Type": "application/json"}, 428, "precondition_required"),
            ("/_tfb/api/delete", "api/delete", json.dumps({"paths": ["/hello.txt"]}), {"Content-Type": "application/json"}, 428, "precondition_required"),
            ("/hello.txt?action=rename", "legacy rename", "name=renamed.txt", {"Content-Type": "application/x-www-form-urlencoded"}, 428, "precondition_required"),
            ("/hello.txt?action=delete", "legacy delete", b"", {}, 428, "precondition_required"),
            ("/_tfb/api/upload?path=/", "api/upload backslash", b"bad", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a\\b.txt"}, 400, "backslashes"),
            ("/?action=upload", "legacy upload backslash", b"bad", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a\\b.txt"}, 400, "backslashes"),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "hello.txt").write_text("keep-intact", encoding="utf-8")
            (root / "sub").mkdir()

            ro_host, ro_port = self._start_matrix_server(root, token=tok, read_only=True)
            ro_same = {**auth_hdr, "Origin": f"http://{ro_host}:{ro_port}", "Sec-Fetch-Site": "same-origin"}
            for url, label, body, base_hdrs, _exp_st, _marker in cases:
                st_no, _, _ = self._req(ro_host, ro_port, "POST", url, body=body, headers=base_hdrs)
                self.assertEqual(st_no, 401, f"{label} without token must return 401")
                st_bad, _, _ = self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **wrong_auth_hdr})
                self.assertEqual(st_bad, 401, f"{label} with wrong token must return 401")
                st_orig, _, _ = self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **auth_hdr, "Origin": "http://evil.example"})
                self.assertEqual(st_orig, 403, f"{label} cross-origin must return 403")
                st_sfs, _, _ = self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **auth_hdr, "Sec-Fetch-Site": "cross-site"})
                self.assertEqual(st_sfs, 403, f"{label} cross-site must return 403")
                st_ro, _, data_ro = self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **ro_same})
                self.assertEqual(st_ro, 403, f"{label} in --read-only must return 403 before 428/400")
                self.assertIn("read-only", str(json.loads(data_ro.decode("utf-8")).get("error", "")))

            w_host, w_port = self._start_matrix_server(root, token=tok, read_only=False)
            w_same = {**auth_hdr, "Origin": f"http://{w_host}:{w_port}", "Sec-Fetch-Site": "same-origin"}
            for url, label, body, base_hdrs, exp_st, marker in cases:
                st, _, raw = self._req(w_host, w_port, "POST", url, body=body, headers={**base_hdrs, **w_same})
                payload = json.loads(raw.decode("utf-8"))
                self.assertEqual(st, exp_st, f"{label} on writable server expected {exp_st}: {payload}")
                self.assertFalse(payload.get("ok"))
                if exp_st == 428:
                    self.assertEqual(payload.get("code"), marker)
                else:
                    self.assertIn(marker, str(payload.get("error", "")).lower())

            self.assertEqual((root / "hello.txt").read_text(encoding="utf-8"), "keep-intact")
            self.assertEqual(list((root / "sub").iterdir()), [])

    def test_v224_wave2_security_precedence_for_archive_preflight_and_batch_errors(self) -> None:
        import os

        tok = "wave2-sec-matrix-tok"
        auth_hdr = {"Authorization": f"Bearer {tok}"}
        wrong_auth_hdr = {"Authorization": "Bearer wrong-token"}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "ok.txt").write_text("readable", encoding="utf-8")
            (root / "blocker").write_text("file-not-dir", encoding="utf-8")
            sub = root / "sub"
            sub.mkdir()
            (sub / "child.txt").write_text("nested", encoding="utf-8")
            (root / "dest").mkdir()
            unr = root / "locked.txt"
            unr.write_text("secret", encoding="utf-8")
            os.chmod(unr, 0o000)
            self.addCleanup(lambda: os.chmod(unr, 0o644) if unr.exists() else None)

            mutating_cases: list[tuple[str, str, bytes | str, dict[str, str], int]] = [
                ("/_tfb/api/copy", "copy overlap", json.dumps({"sources": ["/sub", "/sub/child.txt"], "destination": "/dest"}), {"Content-Type": "application/json"}, 400),
                ("/_tfb/api/delete", "delete overlap", json.dumps({"paths": ["/sub", "/sub/child.txt"]}), {"Content-Type": "application/json"}, 400),
                ("/_tfb/api/move", "move overlap", json.dumps({"sources": ["/sub", "/sub/child.txt"], "destination": "/dest"}), {"Content-Type": "application/json"}, 400),
                ("/_tfb/api/upload?path=/&conflict=rename", "upload path_conflict", b"x", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "blocker/a.txt"}, 409),
            ]
            archive_cases: list[tuple[str, str, bytes | str, dict[str, str], int]] = [
                ("/_tfb/api/archive", "archive ok", json.dumps({"paths": ["/ok.txt"], "format": "zip"}), {"Content-Type": "application/json"}, 200),
                ("/_tfb/api/archive", "archive missing", json.dumps({"paths": ["/nope.txt"], "format": "zip"}), {"Content-Type": "application/json"}, 404),
                ("/_tfb/api/archive", "archive unreadable", json.dumps({"paths": ["/locked.txt"], "format": "zip"}), {"Content-Type": "application/json"}, 403),
            ]

            # Read-only + token server
            ro_host, ro_port = self._start_matrix_server(root, token=tok, read_only=True)
            ro_same = {**auth_hdr, "Origin": f"http://{ro_host}:{ro_port}", "Sec-Fetch-Site": "same-origin"}

            for url, label, body, base_hdrs, _exp in mutating_cases + archive_cases:
                self.assertEqual(self._req(ro_host, ro_port, "POST", url, body=body, headers=base_hdrs)[0], 401, f"{label} no-auth")
                self.assertEqual(self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **wrong_auth_hdr})[0], 401, f"{label} bad-auth")
                self.assertEqual(self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **auth_hdr, "Origin": "http://evil.example"})[0], 403, f"{label} bad-origin")
                self.assertEqual(self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **auth_hdr, "Sec-Fetch-Site": "cross-site"})[0], 403, f"{label} cross-site")

            for url, label, body, base_hdrs, _exp in mutating_cases:
                st_ro, _, data_ro = self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **ro_same})
                self.assertEqual(st_ro, 403, f"{label} must enforce read-only before 400/409")
                self.assertIn("read-only", str(json.loads(data_ro.decode("utf-8")).get("error", "")))

            for url, label, body, base_hdrs, exp_st in archive_cases:
                st_ro, _, data_ro = self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **ro_same})
                self.assertEqual(st_ro, exp_st, f"{label} read-only archive expected {exp_st}")
                if exp_st == 200:
                    self.assertTrue(data_ro.startswith(b"PK\x03\x04"))
                else:
                    self.assertFalse(json.loads(data_ro.decode("utf-8")).get("ok"))

            # Writable + token server verifies 400/409 status codes after auth/CSRF
            w_host, w_port = self._start_matrix_server(root, token=tok, read_only=False)
            w_same = {**auth_hdr, "Origin": f"http://{w_host}:{w_port}", "Sec-Fetch-Site": "same-origin"}
            for url, label, body, base_hdrs, exp_st in mutating_cases:
                st_w, _, data_w = self._req(w_host, w_port, "POST", url, body=body, headers={**base_hdrs, **w_same})
                self.assertEqual(st_w, exp_st, f"{label} writable expected {exp_st}: {data_w!r}")
                payload_w = json.loads(data_w.decode("utf-8"))
                self.assertFalse(payload_w.get("ok"))
                if exp_st == 409:
                    self.assertEqual(payload_w.get("code"), "path_conflict")

    def test_v224_wave3_security_precedence_for_if_match_search_and_diff_slice(self) -> None:
        tok = "wave3-sec-matrix-tok"
        auth_hdr = {"Authorization": f"Bearer {tok}"}
        wrong_auth_hdr = {"Authorization": "Bearer wrong-token"}

        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out_tmp:
            root = Path(tmp).resolve()
            out_dir = Path(out_tmp).resolve()
            ext_file = out_dir / "outside.txt"
            ext_file.write_text("secret", encoding="utf-8")
            (root / "ok.txt").write_text("alpha\n", encoding="utf-8")
            (root / "other.txt").write_text("beta\n", encoding="utf-8")
            (root / "esc.txt").symlink_to(ext_file)
            (root / "esc_dir").symlink_to(out_dir)

            ro_host, ro_port = self._start_matrix_server(root, token=tok, read_only=True)

            # GET/HEAD If-Match precedence: auth (401) -> confinement (403) -> If-Match (412)
            for route in ("/_tfb/download/ok.txt", "/_tfb/raw/ok.txt", "/ok.txt"):
                for method in ("GET", "HEAD"):
                    im_hdr = {"If-Match": '"bad"'}
                    self.assertEqual(self._req(ro_host, ro_port, method, route, headers=im_hdr)[0], 401, (method, route))
                    self.assertEqual(
                        self._req(ro_host, ro_port, method, route, headers={**im_hdr, **wrong_auth_hdr})[0],
                        401,
                        (method, route),
                    )
                    self.assertEqual(
                        self._req(ro_host, ro_port, method, route, headers={**im_hdr, **auth_hdr})[0],
                        412,
                        (method, route),
                    )

            for esc_route in ("/_tfb/download/esc.txt", "/_tfb/raw/esc.txt"):
                for method in ("GET", "HEAD"):
                    self.assertEqual(
                        self._req(ro_host, ro_port, method, esc_route, headers={"If-Match": '"bad"', **auth_hdr})[0],
                        403,
                        (method, esc_route),
                    )

            # Search include_hidden=0: auth (401) -> confinement (403) -> 200 in --read-only
            search_ok = "/_tfb/api/search?path=/&q=ok&include_hidden=0"
            self.assertEqual(self._req(ro_host, ro_port, "GET", search_ok)[0], 401)
            self.assertEqual(self._req(ro_host, ro_port, "GET", search_ok, headers=wrong_auth_hdr)[0], 401)
            self.assertEqual(
                self._req(ro_host, ro_port, "GET", "/_tfb/api/search?path=/esc_dir&q=out&include_hidden=0", headers=auth_hdr)[0],
                403,
            )
            st_s, _, d_s = self._req_json(ro_host, ro_port, "GET", search_ok, headers=auth_hdr)
            self.assertEqual(st_s, 200)
            self.assertEqual([str(e["path"]) for e in d_s["entries"]], ["/ok.txt"])

            # Diff gap-slice with stale rev_a: auth (401) -> confinement (403) -> 409 file_changed in --read-only
            slice_ok = "/_tfb/api/diff?a=/ok.txt&b=/other.txt&slice_a=0:1&slice_b=0:1&rev_a=stale"
            self.assertEqual(self._req(ro_host, ro_port, "GET", slice_ok)[0], 401)
            self.assertEqual(self._req(ro_host, ro_port, "GET", slice_ok, headers=wrong_auth_hdr)[0], 401)
            for esc_ep in (
                "/_tfb/api/diff?a=/esc.txt&b=/other.txt&slice_a=0:1&slice_b=0:1&rev_a=stale",
                "/_tfb/api/diff?a=/ok.txt&b=/esc.txt&slice_a=0:1&slice_b=0:1&rev_a=stale",
            ):
                self.assertEqual(self._req(ro_host, ro_port, "GET", esc_ep, headers=auth_hdr)[0], 403, esc_ep)
            st_d, _, d_d = self._req_json(ro_host, ro_port, "GET", slice_ok, headers=auth_hdr)
            self.assertEqual(st_d, 409)
            self.assertEqual(d_d.get("code"), "file_changed")

    def test_v225_wave1d_auth_csrf_readonly_precedence_over_strict_lock_routes(self) -> None:
        tok = "wave1d-sec-precedence-tok"
        auth_hdr = {"Authorization": f"Bearer {tok}"}
        wrong_auth_hdr = {"Authorization": "Bearer wrong-token"}
        boundary = "W1DSECMP"
        mp_file = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="files"; filename="up.txt"\r\n'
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

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "hello.txt").write_text("keep-intact", encoding="utf-8")
            (root / "sub").mkdir()

            ro_host, ro_port = self._start_matrix_server(root, token=tok, read_only=True)
            w_host, w_port = self._start_matrix_server(root, token=tok, read_only=False)
            ro_same = {**auth_hdr, "Origin": f"http://{ro_host}:{ro_port}", "Sec-Fetch-Site": "same-origin"}
            w_same = {**auth_hdr, "Origin": f"http://{w_host}:{w_port}", "Sec-Fetch-Site": "same-origin"}

            _ls_st, _ls_h, ls_data = self._req_json(w_host, w_port, "GET", "/_tfb/api/list?path=/", headers=auth_hdr)
            self.assertEqual(_ls_st, 200)
            hello_ent = next(e for e in ls_data["entries"] if e["name"] == "hello.txt")
            hello_list_rev = str(hello_ent["rev"])
            hello_spec = {"kind": str(hello_ent["kind"]), "rev": hello_list_rev}

            from urllib.parse import quote as _quote
            cases: list[tuple[str, str, bytes | str, dict[str, str], int, str, str]] = [
                ("/_tfb/api/save", "save list_rev", json.dumps({"path": "/hello.txt", "content": "x", "expected_rev": hello_list_rev}), {"Content-Type": "application/json"}, 409, "reason", "edit_baseline_required"),
                ("/_tfb/api/rename", "rename rev-only", json.dumps({"path": "/hello.txt", "new_name": "r.txt", "expected_rev": hello_list_rev}), {"Content-Type": "application/json"}, 428, "code", "precondition_required"),
                ("/hello.txt?action=rename", "legacy rename rev-only", f"name=r.txt&expected_rev={_quote(hello_list_rev, safe='')}", form_hdr, 428, "code", "precondition_required"),
                ("/_tfb/api/move", "move no dest_id", json.dumps({"sources": ["/hello.txt"], "destination": "/sub", "expected": {"/hello.txt": hello_spec}}), {"Content-Type": "application/json"}, 428, "code", "precondition_required"),
                ("/_tfb/api/copy", "copy no expected/dest_id", json.dumps({"sources": ["/hello.txt"], "destination": "/sub"}), {"Content-Type": "application/json"}, 428, "code", "precondition_required"),
                ("/_tfb/api/copy", "copy no dest_id", json.dumps({"sources": ["/hello.txt"], "destination": "/sub", "expected": {"/hello.txt": hello_spec}}), {"Content-Type": "application/json"}, 428, "code", "precondition_required"),
                ("/_tfb/api/delete", "delete dict no kind", json.dumps({"paths": ["/hello.txt"], "expected": {"/hello.txt": {"rev": hello_list_rev}}}), {"Content-Type": "application/json"}, 428, "code", "precondition_required"),
                (f"/hello.txt?action=delete&expected_rev={_quote(hello_list_rev, safe='')}", "legacy delete rev-only", b"", {}, 428, "code", "precondition_required"),
                ("/_tfb/api/upload?path=/", "api upload raw no dest_id", b"x", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a.txt"}, 428, "code", "precondition_required"),
                ("/_tfb/api/upload?path=/", "api upload mp file no dest_id", mp_file, mp_hdrs, 428, "code", "precondition_required"),
                ("/_tfb/api/upload?path=/", "api upload mp empty_dirs no dest_id", mp_dir, mp_hdrs, 428, "code", "precondition_required"),
                ("/?action=upload", "legacy upload raw no dest_id", b"x", {"Content-Type": "application/octet-stream", "X-TFB-Filename": "a.txt"}, 428, "code", "precondition_required"),
                ("/?action=upload", "legacy upload mp no dest_id", mp_file, mp_hdrs, 428, "code", "precondition_required"),
            ]

            for url, label, body, base_hdrs, exp_st, field_key, field_val in cases:
                self.assertEqual(self._req(ro_host, ro_port, "POST", url, body=body, headers=base_hdrs)[0], 401, f"{label} no auth")
                self.assertEqual(self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **wrong_auth_hdr})[0], 401, f"{label} bad auth")
                self.assertEqual(self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **auth_hdr, "Origin": "http://evil.example"})[0], 403, f"{label} origin")
                self.assertEqual(self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **auth_hdr, "Sec-Fetch-Site": "cross-site"})[0], 403, f"{label} cross-site")
                st_ro, _, d_ro = self._req(ro_host, ro_port, "POST", url, body=body, headers={**base_hdrs, **ro_same})
                self.assertEqual(st_ro, 403, f"{label} read-only")
                self.assertIn("read-only", str(json.loads(d_ro.decode("utf-8")).get("error", "")))

                st_w, _, d_w = self._req(w_host, w_port, "POST", url, body=body, headers={**base_hdrs, **w_same})
                payload_w = json.loads(d_w.decode("utf-8"))
                self.assertEqual(st_w, exp_st, f"{label} writable expected {exp_st}: {payload_w}")
                self.assertEqual(payload_w.get(field_key), field_val, f"{label} writable: {payload_w}")

            # Canonical read-only-safe exception: POST /_tfb/api/archive succeeds with auth + CSRF on --read-only
            st_arc, _h_arc, arc_body = self._req(
                ro_host,
                ro_port,
                "POST",
                "/_tfb/api/archive",
                body=json.dumps({"paths": ["/hello.txt"], "format": "zip"}),
                headers={"Content-Type": "application/json", **ro_same},
            )
            self.assertEqual(st_arc, 200)
            self.assertTrue(arc_body.startswith(b"PK"))

            self.assertEqual((root / "hello.txt").read_text(encoding="utf-8"), "keep-intact")
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["hello.txt", "sub"])
            self.assertEqual(list((root / "sub").iterdir()), [])

    def test_v225_wave2_c04_guard_ordering_and_readonly_archive_staging_filter(self) -> None:
        import io
        import json
        import os
        import zipfile

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            updir = root / "updir"
            updir.mkdir()
            staged = updir / ".tfb-tmp-active-ro"
            fd = os.open(str(staged), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, b"partial-staging")
                st_f = os.fstat(fd)
            finally:
                os.close(fd)

            ro_host, ro_port = self._start_matrix_server(root, token="sec-tok", read_only=True)
            auth_hdr = {"X-TFB-Token": "sec-tok"}
            ro_same = {**auth_hdr, "Origin": f"http://{ro_host}:{ro_port}", "Sec-Fetch-Site": "same-origin"}
            up_ancestors = BUNDLE.track_active_upload_ancestors(root, updir)
            up_ino = BUNDLE.register_staging_inode(staged, st_f)
            try:
                st_ls, _h, d_ls = self._req_json(ro_host, ro_port, "GET", "/_tfb/api/list?path=/", headers=auth_hdr)
                self.assertEqual(st_ls, 200)
                up_ent = next(e for e in d_ls["entries"] if e["name"] == "updir")
                body = json.dumps({"path": "/updir", "new_name": "renamed", "expected_kind": "dir", "expected_rev": up_ent["rev"]})
                hdrs = {"Content-Type": "application/json"}

                # Auth (401) and CSRF (403) must fire BEFORE active_upload_in_parent (409)
                self.assertEqual(self._req(ro_host, ro_port, "POST", "/_tfb/api/rename", body=body, headers=hdrs)[0], 401)
                self.assertEqual(
                    self._req(ro_host, ro_port, "POST", "/_tfb/api/rename", body=body, headers={**hdrs, **auth_hdr, "Origin": "http://evil.example"})[0],
                    403,
                )

                # Read-only (403) must fire BEFORE active_upload_in_parent (409) on rename/move/delete
                st_rn, _h, b_rn = self._req(ro_host, ro_port, "POST", "/_tfb/api/rename", body=body, headers={**hdrs, **ro_same})
                self.assertEqual(st_rn, 403, b_rn)
                st_mv, _h, b_mv = self._req(
                    ro_host, ro_port, "POST", "/_tfb/api/move",
                    body=json.dumps({"sources": ["/updir"], "destination": "/", "expected": {"/updir": {"kind": "dir", "rev": up_ent["rev"]}}, "expected_dest_id": BUNDLE.make_dir_id(root)}),
                    headers={**hdrs, **ro_same},
                )
                self.assertEqual(st_mv, 403, b_mv)
                st_del, _h, b_del = self._req(
                    ro_host, ro_port, "POST", "/_tfb/api/delete",
                    body=json.dumps({"paths": ["/updir"], "expected": {"/updir": {"kind": "dir", "rev": up_ent["rev"]}}}),
                    headers={**hdrs, **ro_same},
                )
                self.assertEqual(st_del, 403, b_del)

                # Read-only-safe POST /_tfb/api/archive excludes active staging even after external parent rename
                moved_dir = root / "updir_moved"
                os.rename(updir, moved_dir)
                st_arc, _h, arc_bytes = self._req(
                    ro_host, ro_port, "POST", "/_tfb/api/archive",
                    body=json.dumps({"paths": ["/updir_moved"], "format": "zip"}),
                    headers={**hdrs, **ro_same},
                )
                self.assertEqual(st_arc, 200)
                with zipfile.ZipFile(io.BytesIO(arc_bytes)) as zf:
                    self.assertEqual(zf.namelist(), ["updir_moved/"])
            finally:
                BUNDLE.unregister_staging_path(staged, up_ino)
                BUNDLE.release_active_upload_ancestors(up_ancestors)

    def test_v225_wave3_security_precedence_a14_archive_a12_multipart_and_bundle_parity(self) -> None:
        import os
        import subprocess
        import sys
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            os.mkfifo(root / "sec.fifo")
            target_f = root / "tgt.txt"
            target_f.write_bytes(b"SECRET-LINK-TARGET")
            (root / "sec_link.txt").symlink_to(target_f)
            (root / "ua.txt").write_bytes("abc\u2028def\n".encode("utf-8"))
            (root / "ub.txt").write_bytes("abc\u2028xyz\n".encode("utf-8"))
            big_f = root / "big_parity.bin"
            big_f.write_bytes(b"Z" * (2 * 1024 * 1024 + 1))

            # 1. Token + Read-Only server: auth (401), CSRF (403), read-only (403) precedence
            ro_host, ro_port = self._start_matrix_server(root, token="w3-tok", read_only=True)
            root_id = BUNDLE.make_dir_id(root)
            same = {"Host": f"{ro_host}:{ro_port}", "Origin": f"http://{ro_host}:{ro_port}", "Sec-Fetch-Site": "same-origin"}
            auth_h = {"Authorization": "Bearer w3-tok"}
            bad_csrf = {"Host": f"{ro_host}:{ro_port}", "Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site"}

            # POST /_tfb/api/archive on FIFO: 401 before 403 unsupported; 403 CSRF before unsupported; 403 unsupported UNDER read-only
            arc_body = json.dumps({"paths": ["/sec.fifo"], "format": "zip"}).encode("utf-8")
            st_401, _h, b_401 = self._req(ro_host, ro_port, "POST", "/_tfb/api/archive", body=arc_body, headers={"Content-Type": "application/json", **same})
            self.assertEqual(st_401, 401, b_401)
            st_csrf, _h, b_csrf = self._req(ro_host, ro_port, "POST", "/_tfb/api/archive", body=arc_body, headers={"Content-Type": "application/json", **auth_h, **bad_csrf})
            self.assertEqual(st_csrf, 403, b_csrf)
            self.assertNotIn(b"unsupported_archive_member", b_csrf)
            st_ro_arc, _h, b_ro_arc = self._req(ro_host, ro_port, "POST", "/_tfb/api/archive", body=arc_body, headers={"Content-Type": "application/json", **auth_h, **same})
            self.assertEqual(st_ro_arc, 403, b_ro_arc)
            d_ro_arc = json.loads(b_ro_arc.decode("utf-8"))
            self.assertEqual(d_ro_arc.get("code"), "unsupported_archive_member", d_ro_arc)

            # GET /_tfb/archive/sec.fifo: 401 unauth; 403 HTML under read-only with auth
            st_ga, _h, _bg = self._req(ro_host, ro_port, "GET", "/_tfb/archive/sec.fifo?format=zip", headers=same)
            self.assertEqual(st_ga, 401)
            st_gr, _h, b_gr = self._req(ro_host, ro_port, "GET", "/_tfb/archive/sec.fifo?format=zip", headers={**auth_h, **same})
            self.assertEqual(st_gr, 403)
            self.assertIn(b"Unsupported archive member", b_gr)

            # Multipart symlink upload: 401 -> 403 CSRF -> 403 read-only BEFORE 400 invalid_upload_target
            boundary = "W3BOUNDARY123"
            mp_body = (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="files"; filename="sec_link.txt"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
                "evil\r\n"
                f"--{boundary}--\r\n"
            ).encode("utf-8")
            mp_ct = {"Content-Type": f"multipart/form-data; boundary={boundary}", "X-TFB-Dest-Id": root_id}
            st_m1, _h, _b = self._req(ro_host, ro_port, "POST", "/_tfb/api/upload?path=/", body=mp_body, headers={**mp_ct, **same})
            self.assertEqual(st_m1, 401)
            st_m2, _h, _b = self._req(ro_host, ro_port, "POST", "/_tfb/api/upload?path=/", body=mp_body, headers={**mp_ct, **auth_h, **bad_csrf})
            self.assertEqual(st_m2, 403)
            st_m3, _h, b_m3 = self._req(ro_host, ro_port, "POST", "/_tfb/api/upload?path=/", body=mp_body, headers={**mp_ct, **auth_h, **same})
            self.assertEqual(st_m3, 403, b_m3)
            self.assertNotIn(b"invalid_upload_target", b_m3)
            self.assertEqual(target_f.read_bytes(), b"SECRET-LINK-TARGET")

            # 2. Bundle CLI subprocess parity check (file_browser.py)
            bundle_path = Path(__file__).resolve().parent.parent / "file_browser.py"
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
                host = "127.0.0.1"
                same_b = {"Host": f"{host}:{port}", "Origin": f"http://{host}:{port}", "Sec-Fetch-Site": "same-origin"}

                # A14 FIFO 403 JSON
                st_pa, _h, b_pa = self._req(
                    host, port, "POST", "/_tfb/api/archive",
                    body=json.dumps({"paths": ["/sec.fifo"], "format": "zip"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", **same_b},
                )
                self.assertEqual(st_pa, 403, b_pa)
                self.assertEqual(json.loads(b_pa.decode("utf-8")).get("code"), "unsupported_archive_member")

                # A12 multipart results/submitted_count
                root_id = BUNDLE.make_dir_id(root)
                boundary = "W3PARITYB"
                mp_b = (
                    f"--{boundary}\r\n"
                    'Content-Disposition: form-data; name="files"; filename="parity_ok.txt"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                    "ok\r\n"
                    f"--{boundary}\r\n"
                    'Content-Disposition: form-data; name="files"; filename="sec_link.txt"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                    "bad\r\n"
                    f"--{boundary}--\r\n"
                ).encode("utf-8")
                st_pm, _h, b_pm = self._req(
                    host, port, "POST", "/_tfb/api/upload?path=/",
                    body=mp_b,
                    headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "X-TFB-Dest-Id": root_id, **same_b},
                )
                self.assertEqual(st_pm, 400, b_pm)
                d_pm = json.loads(b_pm.decode("utf-8"))
                self.assertEqual(d_pm.get("submitted_count"), 2, d_pm)
                self.assertEqual([r["status"] for r in d_pm.get("results", [])], ["saved", "failed"], d_pm)

                # A15 diff U+2028 lines == 1
                st_pd, _h, b_pd = self._req(host, port, "GET", "/_tfb/api/diff?a=/ua.txt&b=/ub.txt", headers=same_b)
                self.assertEqual(st_pd, 200, b_pd)
                d_pd = json.loads(b_pd.decode("utf-8"))
                self.assertEqual(d_pd["a"]["lines"], 1, d_pd)
                self.assertEqual(d_pd["b"]["lines"], 1, d_pd)

                # A08 weak W/ ETag > 2 MiB
                st_pw, h_pw, _b_pw = self._req(host, port, "HEAD", "/_tfb/download/big_parity.bin", headers=same_b)
                self.assertEqual(st_pw, 200)
                etag_pw = h_pw.get("etag", "") if isinstance(h_pw, dict) else ""
                if not etag_pw and hasattr(h_pw, "get"):
                    etag_pw = h_pw.get("ETag", "")
                self.assertTrue(str(etag_pw).startswith('W/"'), repr(h_pw))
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

    def test_v230_checksum_continuity_and_staging_security_guards(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            f = root / "sec_chk.txt"
            f.write_bytes(b"SECRET-CHECKSUM-OK")
            outside_f = Path(td).resolve().parent / f"tfb_out_{os.getpid()}.txt"
            outside_f.write_bytes(b"OUTSIDE-ROOT")
            self.addCleanup(lambda: outside_f.unlink(missing_ok=True))
            escape_sym = root / "escape.txt"
            os.symlink(str(outside_f), escape_sym)

            ro_host, ro_port = self._start_matrix_server(root, token="v230-sec-tok", read_only=True)
            auth_h = {"Authorization": "Bearer v230-sec-tok"}
            same = {"Host": f"{ro_host}:{ro_port}", "Origin": f"http://{ro_host}:{ro_port}", "Sec-Fetch-Site": "same-origin"}

            st_list, _h, raw_list = self._req(ro_host, ro_port, "GET", "/_tfb/api/list?path=/", headers={**auth_h, **same})
            self.assertEqual(st_list, 200)
            ent = next(e for e in json.loads(raw_list.decode("utf-8"))["entries"] if e["name"] == "sec_chk.txt")
            qs_ok = f"/_tfb/api/checksum?path=/sec_chk.txt&expected_rev={ent['rev']}&expected_kind=file"
            qs_esc = "/_tfb/api/checksum?path=/escape.txt&expected_rev=v1:file:0:0:0:0:0&expected_kind=file"

            # Auth enforced before continuity check.
            st_401, _h, _b = self._req(ro_host, ro_port, "GET", qs_ok, headers=same)
            self.assertEqual(st_401, 401)
            # Symlink escape blocked even with expected_rev/expected_kind.
            st_403, _h, _b = self._req(ro_host, ro_port, "GET", qs_esc, headers={**auth_h, **same})
            self.assertIn(st_403, (403, 409), st_403)
            # Read-only permits continuity checksum (200) and conflict rejection (409).
            st_200, _h, b_200 = self._req(ro_host, ro_port, "GET", qs_ok, headers={**auth_h, **same})
            self.assertEqual(st_200, 200, b_200)
            qs_stale = "/_tfb/api/checksum?path=/sec_chk.txt&expected_rev=v1:file:0:0:0:0:0&expected_kind=file"
            st_409, _h, b_409 = self._req(ro_host, ro_port, "GET", qs_stale, headers={**auth_h, **same})
            self.assertEqual(st_409, 409, b_409)
            self.assertEqual(json.loads(b_409.decode("utf-8")).get("code"), "conflict")
            # POST /_tfb/api/archive remains read-only-safe under --token + --read-only.
            arc_body = json.dumps({"paths": ["/sec_chk.txt"], "format": "zip"}).encode("utf-8")
            st_arc, _h, _b_arc = self._req(
                ro_host, ro_port, "POST", "/_tfb/api/archive",
                body=arc_body, headers={"Content-Type": "application/json", **auth_h, **same},
            )
            self.assertEqual(st_arc, 200)

    def test_v240_wave2_security_precedence_checksum_stat_and_dir_stats(self) -> None:
        tok = "v240-w2-sec-tok"
        auth_h = {"Authorization": f"Bearer {tok}"}
        bad_auth_h = {"Authorization": "Bearer wrong-tok"}

        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out_tmp:
            root = Path(tmp).resolve()
            outside = Path(out_tmp).resolve()
            outside_file = outside / "outside_secret.txt"
            outside_file.write_text("secret", encoding="utf-8")

            (root / "hello.txt").write_text("hello wave2", encoding="utf-8")
            (root / "escape_file").symlink_to(outside_file)
            (root / "escape_dir").symlink_to(outside)

            ro_host, ro_port = self._start_matrix_server(root, token=tok, read_only=True)

            # Auth (401) -> confinement (403) BEFORE 400 unsupported_algorithm
            esc_chk = "/_tfb/api/checksum?path=/escape_file&algo=invalid_algo"
            self.assertEqual(self._req(ro_host, ro_port, "GET", esc_chk)[0], 401)
            self.assertEqual(self._req(ro_host, ro_port, "GET", esc_chk, headers=bad_auth_h)[0], 401)
            self.assertEqual(self._req(ro_host, ro_port, "GET", esc_chk, headers=auth_h)[0], 403)

            # Auth (401) -> 400 unsupported_algorithm in --read-only
            bad_chk = "/_tfb/api/checksum?path=/hello.txt&algo=invalid_algo"
            self.assertEqual(self._req(ro_host, ro_port, "GET", bad_chk)[0], 401)
            self.assertEqual(self._req(ro_host, ro_port, "GET", bad_chk, headers=bad_auth_h)[0], 401)
            st_bad_chk, _, b_bad_chk = self._req(ro_host, ro_port, "GET", bad_chk, headers=auth_h)
            self.assertEqual(st_bad_chk, 400)
            self.assertEqual(json.loads(b_bad_chk.decode("utf-8")).get("code"), "unsupported_algorithm")

            # api/entry-info and api/directory-summary precedence: 401 -> 403/404/400/200 in --read-only
            precedence_cases = [
                ("/_tfb/api/entry-info?path=/missing.txt", 404),
                ("/_tfb/api/entry-info?path=/escape_dir/outside_secret.txt", 403),
                ("/_tfb/api/directory-summary?path=/hello.txt", 400),
                ("/_tfb/api/directory-summary?path=/missing", 404),
                ("/_tfb/api/directory-summary?path=/escape_dir", 403),
                ("/_tfb/api/entry-info?path=/hello.txt", 200),
                ("/_tfb/api/directory-summary?path=/", 200),
                ("/_tfb/api/stat?path=/hello.txt", 404),
                ("/_tfb/api/dir-stats?path=/", 404),
            ]
            for url, expected_status in precedence_cases:
                self.assertEqual(self._req(ro_host, ro_port, "GET", url)[0], 401, f"{url} without token")
                self.assertEqual(self._req(ro_host, ro_port, "GET", url, headers=bad_auth_h)[0], 401, f"{url} bad token")
                st_ok, _, raw_ok = self._req(ro_host, ro_port, "GET", url, headers=auth_h)
                self.assertEqual(st_ok, expected_status, f"{url} expected {expected_status}: {raw_ok!r}")

