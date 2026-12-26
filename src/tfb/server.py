"""Dual-stack IPv4/IPv6 Threaded TCP server, NIC-name binding, and idle-timeout watchdog."""

from __future__ import annotations

import ipaddress
import re
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time

from .config import ServerConfig
from .watcher import DirectoryWatcher
from .ws import WebSocketHub

try:
    import fcntl
except ImportError:  # Non-POSIX (Windows)
    fcntl = None  # type: ignore[assignment]


SIOCGIFADDR = 0x8915


def _linux_ipv4_for_interface(iface: str) -> str | None:
    """Resolve IPv4 address for a Linux network interface via ioctl (pure stdlib)."""
    if fcntl is None or not sys.platform.startswith("linux"):
        return None
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        ifreq = struct.pack("256s", iface.encode("utf-8")[:15])
        res = fcntl.ioctl(sock.fileno(), SIOCGIFADDR, ifreq)
        return socket.inet_ntoa(res[20:24])
    except OSError:
        return None
    finally:
        sock.close()


def _linux_ipv6_for_interface(iface: str) -> str | None:
    """Resolve IPv6 address for a Linux interface from /proc/net/if_inet6 (prefers global/ULA)."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        with open("/proc/net/if_inet6", "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return None
    candidates: list[ipaddress.IPv6Address] = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 6 and parts[5] == iface:
            raw_hex = parts[0]
            if len(raw_hex) == 32:
                try:
                    addr = ipaddress.IPv6Address(bytes.fromhex(raw_hex))
                    candidates.append(addr)
                except ValueError:
                    continue
    if not candidates:
        return None
    # Prefer global or ULA (e.g. WireGuard fd00::/8) over link-local fe80::/10.
    non_link_local = [a for a in candidates if not a.is_link_local]
    chosen = non_link_local[0] if non_link_local else candidates[0]
    return str(chosen)


def _fallback_iface_ip(iface: str) -> tuple[str, int] | None:
    """Fallback interface lookup using `ifconfig` (macOS/BSD) when Linux ioctl is unavailable."""
    try:
        out = subprocess.check_output(["ifconfig", iface], stderr=subprocess.DEVNULL, text=True, timeout=2)
    except Exception:
        return None
    m4 = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)\b", out)
    if m4:
        return m4.group(1), socket.AF_INET
    m6 = re.search(r"\binet6\s+([0-9a-fA-F:]+)(?:%\S+)?\b", out)
    if m6:
        return m6.group(1), socket.AF_INET6
    return None


def list_interface_names() -> list[str]:
    """Return available network interface names on this host."""
    if hasattr(socket, "if_nameindex"):
        try:
            return [name for _idx, name in socket.if_nameindex()]
        except OSError:
            return []
    return []


def resolve_bind_address(bind: str) -> tuple[str, int, str | None]:
    """Resolve a bind target (IPv4, IPv6, localhost, or NIC name like wg0) into (ip, family, iface)."""
    raw = bind.strip()
    if not raw or raw == "localhost":
        return "127.0.0.1", socket.AF_INET, None

    try:
        addr = ipaddress.ip_address(raw)
        family = socket.AF_INET6 if addr.version == 6 else socket.AF_INET
        return str(addr), family, None
    except ValueError:
        pass

    # Treat as a network interface name (e.g., wg0, tailscale0, eth0, lo).
    ip4 = _linux_ipv4_for_interface(raw)
    if ip4:
        return ip4, socket.AF_INET, raw
    ip6 = _linux_ipv6_for_interface(raw)
    if ip6:
        return ip6, socket.AF_INET6, raw
    fallback = _fallback_iface_ip(raw)
    if fallback:
        return fallback[0], fallback[1], raw

    known = list_interface_names()
    hint = f" (available interfaces: {', '.join(known)})" if known else ""
    raise ValueError(f"cannot resolve bind address or interface '{raw}'{hint}")


class ReusableTCPServer(socketserver.ThreadingTCPServer):
    """Dual-stack threaded TCP server with per-instance ServerConfig, WebSocketHub, and idle tracking."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[socketserver.BaseRequestHandler],
        config: ServerConfig,
        address_family: int = socket.AF_INET,
    ) -> None:
        self.address_family = address_family
        self.config = config
        self.ws_hub = WebSocketHub(ping_interval=config.ws_ping_interval)
        self.fs_watcher = DirectoryWatcher(
            config.root,
            self._on_external_fs_change,
            follow_symlinks=config.follow_symlinks,
        )
        self.fs_watcher.start()
        self._activity_lock = threading.Lock()
        self.last_activity = time.monotonic()
        self.active_transfers = 0
        super().__init__(server_address, handler_class)

    def _on_external_fs_change(self, action: str, rel_path: str) -> None:
        self.ws_hub.broadcast({
            "type": "changed",
            "action": action,
            "path": rel_path,
            "client_id": "",
        })

    def touch_activity(self) -> None:
        with self._activity_lock:
            self.last_activity = time.monotonic()

    def begin_transfer(self) -> None:
        with self._activity_lock:
            self.active_transfers += 1
            self.last_activity = time.monotonic()

    def end_transfer(self) -> None:
        with self._activity_lock:
            self.active_transfers = max(0, self.active_transfers - 1)
            self.last_activity = time.monotonic()

    def idle_seconds(self) -> float:
        with self._activity_lock:
            if self.active_transfers > 0:
                return 0.0
            return time.monotonic() - self.last_activity

    def shutdown(self) -> None:
        self.fs_watcher.stop()
        self.ws_hub.close_all()
        super().shutdown()

    def server_close(self) -> None:
        self.fs_watcher.stop()
        self.ws_hub.close_all()
        super().server_close()


def start_idle_watchdog(server: ReusableTCPServer, timeout_seconds: float) -> threading.Thread | None:
    """Spawn a daemon thread that shuts down server after timeout_seconds of inactivity."""
    if timeout_seconds <= 0:
        return None
    poll = min(5.0, max(0.2, timeout_seconds / 10.0))

    def _watch() -> None:
        while True:
            time.sleep(poll)
            if server.idle_seconds() >= timeout_seconds:
                print(f"\nIdle timeout ({timeout_seconds / 60:.1f} min) reached. Stopping.", file=sys.stderr)
                server.shutdown()
                return

    thread = threading.Thread(target=_watch, name="tfb-idle-watchdog", daemon=True)
    thread.start()
    return thread
