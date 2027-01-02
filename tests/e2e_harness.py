"""Shared Playwright Chromium harness and subprocess server for E2E test suites."""

from __future__ import annotations

import os
from pathlib import Path
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlsplit

from .helpers import REPO_ROOT

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - optional dev dependency
    sync_playwright = None  # type: ignore[assignment]


_LISTEN_RE = re.compile(r"Listening:\s+(?:\[([^\]]+)\]|([^:\s]+)):(\d+)")


def _drain_stream(stream) -> None:
    try:
        for _line in stream:
            pass
    except (OSError, ValueError):
        pass


def _is_allowed_browser_request_url(url: str) -> bool:
    """Allow only loopback origins and in-memory schemes inside Playwright E2E runs."""
    parsed = urlsplit(url)
    if parsed.scheme in ("data", "blob", "about"):
        return True
    if parsed.scheme in ("http", "https", "ws", "wss") and parsed.hostname in ("127.0.0.1", "::1", "localhost"):
        return True
    return False


class _SubprocessServer:
    """Launch Tiny File Browser as a real OS subprocess and stop it cleanly."""

    def __init__(self, args: list[str], env: dict[str, str] | None = None) -> None:
        self.args = args
        self.env = env
        self.proc: subprocess.Popen[str] | None = None
        self.port: int = 0
        self.base_url: str = ""

    def start(self) -> "_SubprocessServer":
        self.proc = subprocess.Popen(
            self.args,
            cwd=str(REPO_ROOT),
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert self.proc.stdout is not None and self.proc.stderr is not None
        deadline = time.monotonic() + 10.0
        banner_lines: list[str] = []
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                if self.proc.poll() is not None:
                    err = self.proc.stderr.read()
                    raise RuntimeError(
                        f"Server exited early ({self.proc.returncode}): {''.join(banner_lines)}{err}"
                    )
                time.sleep(0.02)
                continue
            banner_lines.append(line)
            match = _LISTEN_RE.search(line)
            if match:
                host = match.group(1) or match.group(2)
                self.port = int(match.group(3))
                self.base_url = f"http://{host}:{self.port}"
                threading.Thread(target=_drain_stream, args=(self.proc.stdout,), daemon=True).start()
                threading.Thread(target=_drain_stream, args=(self.proc.stderr,), daemon=True).start()
                return self
        self.stop()
        raise RuntimeError(f"Timed out waiting for server banner: {''.join(banner_lines)}")

    def stop(self) -> None:
        proc = self.proc
        if proc is None:
            return
        self.proc = None
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
        finally:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()


def _read_chunked_body(initial: bytes, sock: socket.socket) -> bytes:
    """Read an HTTP/1.1 Transfer-Encoding: chunked body from initial buffer + sock."""
    buf = bytearray(initial)
    out = bytearray()
    while True:
        while b"\r\n" not in buf:
            more = sock.recv(65536)
            if not more:
                return bytes(out)
            buf.extend(more)
        line_end = buf.index(b"\r\n")
        size_token = bytes(buf[:line_end]).split(b";", 1)[0].strip()
        del buf[: line_end + 2]
        chunk_len = int(size_token, 16)
        if chunk_len == 0:
            while b"\r\n" not in buf:
                more = sock.recv(4096)
                if not more:
                    break
                buf.extend(more)
            return bytes(out)
        while len(buf) < chunk_len + 2:
            more = sock.recv(65536)
            if not more:
                break
            buf.extend(more)
        out.extend(buf[:chunk_len])
        del buf[: chunk_len + 2]


class _DelayingHttpProxy:
    """Pure-stdlib loopback HTTP/1.1 + WS forwarding proxy with configurable ACK delays and hooks."""

    def __init__(self, upstream_port: int, upstream_host: str = "127.0.0.1") -> None:
        self.upstream_host = upstream_host
        self.upstream_port = upstream_port
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(64)
        self._sock.settimeout(0.1)
        self.port: int = self._sock.getsockname()[1]
        self.base_url: str = f"http://127.0.0.1:{self.port}"
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._rules: list[tuple[str, str, float, object, object]] = []
        self.log: list[dict[str, object]] = []
        self.hook_errors: list[BaseException] = []
        self._accept_thread: threading.Thread | None = None

    def start(self) -> "_DelayingHttpProxy":
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=2.0)

    def add_rule(self, method: str, path_prefix: str, delay: float = 0.0, hook=None, pre_hook=None) -> None:
        with self._lock:
            self._rules.append((method.upper(), path_prefix, float(delay), hook, pre_hook))

    def clear_rules(self) -> None:
        with self._lock:
            self._rules.clear()

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                client, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._handle_client, args=(client,), daemon=True)
            t.start()

    @staticmethod
    def _parse_headers(raw_head: bytes) -> tuple[str, list[tuple[str, str]], dict[str, str]]:
        lines = raw_head.decode("latin-1").split("\r\n")
        start_line = lines[0]
        hdr_list: list[tuple[str, str]] = []
        hdr_map: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                ks, vs = k.strip(), v.strip()
                hdr_list.append((ks, vs))
                hdr_map[ks.lower()] = vs
        return start_line, hdr_list, hdr_map

    def _relay_ws(self, client: socket.socket, upstream: socket.socket) -> None:
        socks = [client, upstream]
        try:
            while not self._stop.is_set():
                readable, _, _ = select.select(socks, [], [], 0.2)
                for src in readable:
                    data = src.recv(65536)
                    if not data:
                        return
                    dst = upstream if src is client else client
                    dst.sendall(data)
        except OSError:
            return

    def _handle_client(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            client.settimeout(15.0)
            buf = bytearray()
            while b"\r\n\r\n" not in buf:
                chunk = client.recv(65536)
                if not chunk:
                    return
                buf.extend(chunk)
            sep = buf.index(b"\r\n\r\n")
            raw_head = bytes(buf[:sep])
            leftover = bytes(buf[sep + 4 :])
            start_line, hdr_list, hdr_map = self._parse_headers(raw_head)
            parts = start_line.split(" ")
            if len(parts) < 2:
                return
            method = parts[0].upper()
            target = parts[1]

            if hdr_map.get("upgrade", "").lower() == "websocket":
                upstream = socket.create_connection((self.upstream_host, self.upstream_port), timeout=15.0)
                upstream.settimeout(30.0)
                upstream.sendall(raw_head + b"\r\n\r\n" + leftover)
                self._relay_ws(client, upstream)
                return

            te = hdr_map.get("transfer-encoding", "").lower()
            if "chunked" in te:
                req_body = _read_chunked_body(leftover, client)
            else:
                cl = int(hdr_map.get("content-length", "0") or "0")
                body_buf = bytearray(leftover)
                while len(body_buf) < cl:
                    chunk = client.recv(min(65536, cl - len(body_buf)))
                    if not chunk:
                        break
                    body_buf.extend(chunk)
                req_body = bytes(body_buf[:cl])

            with self._lock:
                matched_pre = [
                    pre_hook
                    for r_method, r_prefix, _delay, _hook, pre_hook in self._rules
                    if pre_hook is not None and (r_method in ("*", method)) and target.startswith(r_prefix)
                ]
            pre_action: dict[str, object] | None = None
            for pre_hook in matched_pre:
                try:
                    res = pre_hook(method, target, req_body)
                    if isinstance(res, dict) and pre_action is None:
                        pre_action = res
                except BaseException as exc:
                    with self._lock:
                        self.hook_errors.append(exc)
            if pre_action is not None:
                act = pre_action.get("action")
                if act == "drop":
                    return
                if act == "replace":
                    rep_status = int(pre_action.get("status", 500))  # type: ignore[arg-type]
                    rep_body = bytes(pre_action.get("body", b""))  # type: ignore[arg-type]
                    rep_ct = str(pre_action.get("content_type", "application/json"))
                    out_lines = [
                        f"HTTP/1.1 {rep_status} OK",
                        f"Content-Type: {rep_ct}",
                        f"Content-Length: {len(rep_body)}",
                        "Connection: close",
                    ]
                    client.sendall(("\r\n".join(out_lines) + "\r\n\r\n").encode("latin-1") + rep_body)
                    return

            upstream = socket.create_connection((self.upstream_host, self.upstream_port), timeout=15.0)
            upstream.settimeout(30.0)

            # Forward to upstream with Connection: close and explicit Content-Length (preserving Host/Origin for CSRF).
            fwd_lines = [start_line]
            for k, v in hdr_list:
                kl = k.lower()
                if kl in ("connection", "transfer-encoding", "content-length", "keep-alive"):
                    continue
                fwd_lines.append(f"{k}: {v}")
            fwd_lines.append(f"Content-Length: {len(req_body)}")
            fwd_lines.append("Connection: close")
            upstream.sendall(("\r\n".join(fwd_lines) + "\r\n\r\n").encode("latin-1") + req_body)

            resp_buf = bytearray()
            while b"\r\n\r\n" not in resp_buf:
                chunk = upstream.recv(65536)
                if not chunk:
                    break
                resp_buf.extend(chunk)
            if b"\r\n\r\n" not in resp_buf:
                return
            r_sep = resp_buf.index(b"\r\n\r\n")
            r_head_raw = bytes(resp_buf[:r_sep])
            r_rest = bytearray(resp_buf[r_sep + 4 :])
            r_status_line, r_hdr_list, r_hdr_map = self._parse_headers(r_head_raw)
            r_parts = r_status_line.split(" ")
            r_status = int(r_parts[1]) if len(r_parts) >= 2 and r_parts[1].isdigit() else 0

            if method != "HEAD" and r_status not in (204, 304):
                if "content-length" in r_hdr_map:
                    r_cl = int(r_hdr_map["content-length"] or "0")
                    while len(r_rest) < r_cl:
                        chunk = upstream.recv(min(65536, r_cl - len(r_rest)))
                        if not chunk:
                            break
                        r_rest.extend(chunk)
                else:
                    while True:
                        chunk = upstream.recv(65536)
                        if not chunk:
                            break
                        r_rest.extend(chunk)
            resp_body = bytes(r_rest)

            with self._lock:
                matched_rules = [
                    (delay, hook)
                    for r_method, r_prefix, delay, hook, _pre_hook in self._rules
                    if (r_method in ("*", method)) and target.startswith(r_prefix)
                ]
                self.log.append({
                    "method": method,
                    "path": target,
                    "req_body": req_body,
                    "status": r_status,
                    "resp_body": resp_body,
                })

            hook_action: dict[str, object] | None = None
            for delay, hook in matched_rules:
                if hook is not None:
                    try:
                        res = hook(method, target, req_body, r_status, resp_body)
                        if isinstance(res, dict) and hook_action is None:
                            hook_action = res
                    except BaseException as exc:
                        with self._lock:
                            self.hook_errors.append(exc)
                if delay > 0:
                    time.sleep(delay)

            if hook_action is not None:
                act = hook_action.get("action")
                if act == "drop":
                    return
                if act == "replace":
                    rep_status = int(hook_action.get("status", r_status))  # type: ignore[arg-type]
                    rep_body = bytes(hook_action.get("body", b""))  # type: ignore[arg-type]
                    rep_ct = str(hook_action.get("content_type", "application/json"))
                    out_lines = [
                        f"HTTP/1.1 {rep_status} OK",
                        f"Content-Type: {rep_ct}",
                        f"Content-Length: {len(rep_body)}",
                        "Connection: close",
                    ]
                    client.sendall(("\r\n".join(out_lines) + "\r\n\r\n").encode("latin-1") + rep_body)
                    return

            out_lines = [r_status_line]
            for k, v in r_hdr_list:
                if k.lower() in ("connection", "keep-alive"):
                    continue
                out_lines.append(f"{k}: {v}")
            out_lines.append("Connection: close")
            client.sendall(("\r\n".join(out_lines) + "\r\n\r\n").encode("latin-1") + resp_body)
        except OSError:
            return
        finally:
            if upstream is not None:
                try:
                    upstream.close()
                except OSError:
                    pass
            try:
                client.close()
            except OSError:
                pass


@unittest.skipUnless(
    sync_playwright is not None or os.environ.get("TFB_REQUIRE_E2E") == "1",
    "playwright is not installed",
)
class E2EBaseCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if sync_playwright is None:
            raise RuntimeError(
                "playwright is required when TFB_REQUIRE_E2E=1; run "
                "`python3 -BP -m pip install playwright && python3 -BP -m playwright install --with-deps chromium`"
            )
        cls._pw = sync_playwright().start()
        cls._browser = cls._pw.chromium.launch(ignore_default_args=["--hide-scrollbars"])
        cls._version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._browser.close()
        cls._pw.stop()

    def _start_bundle_server(self, root: Path, extra_args: list[str] | None = None) -> _SubprocessServer:
        cmd = [
            sys.executable,
            "-B",
            str(REPO_ROOT / "file_browser.py"),
            "--root",
            str(root),
            "--bind",
            "127.0.0.1",
            "--port",
            "0",
        ]
        if extra_args:
            cmd.extend(extra_args)
        srv = _SubprocessServer(cmd).start()
        self.addCleanup(srv.stop)
        return srv

    def _start_dev_server(self, root: Path) -> _SubprocessServer:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "tfb",
            "--root",
            str(root),
            "--bind",
            "127.0.0.1",
            "--port",
            "0",
        ]
        srv = _SubprocessServer(cmd, env=env).start()
        self.addCleanup(srv.stop)
        return srv

    def _start_delaying_proxy(self, upstream_port: int) -> _DelayingHttpProxy:
        proxy = _DelayingHttpProxy(upstream_port).start()
        self.addCleanup(proxy.stop)
        return proxy

    def _make_temp_dir(self) -> Path:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def _open_page(
        self,
        *,
        viewport: tuple[int, int] = (1280, 800),
        color_scheme: str = "light",
        allow_console_errors: bool = False,
        reduced_motion: str = "no-preference",
        has_touch: bool = False,
        device_scale_factor: float = 1,
        expected_http_error_statuses: tuple[int, ...] = (),
        expected_net_errors: tuple[str, ...] = (),
        beforeunload_handler=None,
    ):
        ctx = self._browser.new_context(
            viewport={"width": viewport[0], "height": viewport[1]},
            color_scheme=color_scheme,
            reduced_motion=reduced_motion,
            has_touch=has_touch,
            device_scale_factor=device_scale_factor,
        )
        page = ctx.new_page()
        page_errors: list[str] = []
        console_errors: list[str] = []
        native_dialogs: list[tuple[str, str]] = []
        outbound_requests: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        def _on_dialog(d) -> None:
            if d.type == "beforeunload" and beforeunload_handler is not None:
                beforeunload_handler(d)
                return
            native_dialogs.append((d.type, d.message))
            d.dismiss()

        page.on("dialog", _on_dialog)
        page.on(
            "request",
            lambda req: outbound_requests.append(req.url) if not _is_allowed_browser_request_url(req.url) else None,
        )

        def _cleanup() -> None:
            ctx.close()
            self.assertEqual(outbound_requests, [], f"Forbidden non-loopback browser requests: {outbound_requests}")
            self.assertEqual(native_dialogs, [], f"Unexpected native browser dialogs: {native_dialogs}")
            self.assertEqual(page_errors, [], f"Uncaught page errors: {page_errors}")
            if not allow_console_errors:
                if expected_http_error_statuses or expected_net_errors:
                    allowed_markers = tuple(
                        f"Failed to load resource: the server responded with a status of {code} "
                        for code in expected_http_error_statuses
                    ) + tuple(
                        f"Failed to load resource: {err}"
                        for err in expected_net_errors
                    )
                    unexpected_console_errors = [
                        msg for msg in console_errors if not any(marker in msg for marker in allowed_markers)
                    ]
                    self.assertEqual(
                        unexpected_console_errors,
                        [],
                        f"Unexpected console errors: {unexpected_console_errors}",
                    )
                else:
                    self.assertEqual(console_errors, [], f"Console errors: {console_errors}")

        self.addCleanup(_cleanup)
        return page

    def _wait_ready(self, page) -> None:
        page.wait_for_selector("#file-tbody tr")
        page.wait_for_selector("#sync-status.live", timeout=5000)

    def _wait_raf(self, page, frames: int = 3) -> None:
        page.evaluate(
            f"() => new Promise(r => {{ let n={frames}; const f=()=>--n?requestAnimationFrame(f):r(); requestAnimationFrame(f); }})"
        )

    def _wait_animations(self, page) -> None:
        page.evaluate("() => Promise.all(document.getAnimations().map(a => a.finished.catch(() => {})))")
