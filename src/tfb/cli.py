"""Command-line interface and entrypoint for Tiny File Browser."""

from __future__ import annotations

import argparse
from pathlib import Path
import secrets
import socket
import sys

from .config import APP_NAME, ServerConfig, __version__
from .http_handler import FileBrowserHandler
from .server import ReusableTCPServer, resolve_bind_address, start_idle_watchdog


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse CLI options for Tiny File Browser."""
    parser = argparse.ArgumentParser(
        prog="file_browser.py",
        description="Zero-dependency Python web file manager designed for fast transfers over VPN/SSH tunnels.",
    )
    parser.add_argument(
        "--root",
        default=".",
        help="folder to browse; defaults to current directory",
    )
    parser.add_argument(
        "--bind",
        "--host",
        dest="bind",
        default="127.0.0.1",
        help="IP address or network interface name (e.g. 127.0.0.1, 0.0.0.0, ::1, wg0, tailscale0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="TCP port to listen on (default: 8000 with auto-fallback if busy; use 0 for any free port)",
    )
    parser.add_argument(
        "-r",
        "--read-only",
        action="store_true",
        help="disable upload, rename, move, copy, mkdir, edit, and delete operations",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="require an access token ('auto' generates a random token and prints a one-click URL)",
    )
    parser.add_argument(
        "--idle-timeout",
        type=float,
        default=0.0,
        help="auto-exit after N minutes of inactivity (0 disables; paused during active transfers)",
    )
    parser.add_argument(
        "--follow-symlinks",
        action="store_true",
        help="allow traversing symlinks that resolve outside --root (disabled by default)",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"{APP_NAME} {__version__}",
    )
    return parser.parse_args(argv)


def _format_url(ip: str, family: int, port: int, token: str | None) -> str:
    host_display = f"[{ip}]" if family == socket.AF_INET6 else ip
    base = f"http://{host_display}:{port}/"
    if token:
        return f"{base}?token={token}"
    return base


def _bind_server(
    ip: str,
    family: int,
    requested_port: int | None,
    config: ServerConfig,
) -> ReusableTCPServer:
    """Create ReusableTCPServer, auto-falling back to nearby ports when default 8000 is busy."""
    if requested_port is not None:
        return ReusableTCPServer((ip, requested_port), FileBrowserHandler, config=config, address_family=family)

    # Default behavior: try 8000..8020, then fall back to OS ephemeral port 0.
    last_err: OSError | None = None
    for candidate_port in list(range(8000, 8021)) + [0]:
        try:
            return ReusableTCPServer((ip, candidate_port), FileBrowserHandler, config=config, address_family=family)
        except OSError as exc:
            last_err = exc
            continue
    assert last_err is not None
    raise last_err


def main(argv: list[str] | None = None) -> int:
    """Validate arguments, bind server, print connection info, and serve until interrupted."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    root = Path(args.root).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        print(f"error: root must be an existing directory: {root}", file=sys.stderr)
        return 2

    if args.idle_timeout < 0:
        print("error: --idle-timeout must be >= 0", file=sys.stderr)
        return 2

    try:
        bind_ip, family, iface_name = resolve_bind_address(args.bind)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    token: str | None = None
    if args.token is not None:
        token = secrets.token_urlsafe(16) if args.token == "auto" else args.token

    config = ServerConfig(
        root=root,
        bind=bind_ip,
        port=args.port if args.port is not None else 8000,
        read_only=args.read_only,
        token=token,
        idle_timeout=args.idle_timeout * 60.0,
        follow_symlinks=args.follow_symlinks,
    )

    try:
        server = _bind_server(bind_ip, family, args.port, config)
    except OSError as exc:
        print(f"error: cannot start server on {bind_ip}:{args.port or 8000}: {exc}", file=sys.stderr)
        return 1

    actual_port = server.server_address[1]
    config.port = actual_port

    with server:
        mode_flags: list[str] = []
        if config.read_only:
            mode_flags.append("read-only")
        if config.token:
            mode_flags.append("token-protected")
        if config.follow_symlinks:
            mode_flags.append("follow-symlinks")
        mode_suffix = f" ({', '.join(mode_flags)})" if mode_flags else ""

        print(f"{APP_NAME} v{__version__}{mode_suffix}")
        print(f"Serving:   {root}")
        iface_note = f" (interface {iface_name})" if iface_name else ""
        print(f"Listening: {bind_ip}:{actual_port}{iface_note}")
        if bind_ip in ("0.0.0.0", "::"):
            local_ip = "127.0.0.1" if family == socket.AF_INET else "::1"
            print(f"Local URL: {_format_url(local_ip, family, actual_port, token)}")
            print("Note:      Bound to all interfaces; replace host with your VPN/LAN IP from another device.")
        else:
            print(f"Open URL:  {_format_url(bind_ip, family, actual_port, token)}")
        if config.idle_timeout > 0:
            print(f"Idle exit: {args.idle_timeout:g} min")
        sys.stdout.flush()

        start_idle_watchdog(server, config.idle_timeout)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
            return 0
    return 0
