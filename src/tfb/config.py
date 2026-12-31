"""Configuration and constants for Tiny File Browser."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

APP_NAME = "Tiny File Browser"
__version__ = "2.3.3"
INTERNAL_PREFIX = "/_tfb"


@dataclass
class ServerConfig:
    """Immutable-by-convention runtime settings attached to a server instance."""

    root: Path
    bind: str = "127.0.0.1"
    port: int = 8000
    read_only: bool = False
    token: str | None = None
    idle_timeout: float = 0.0
    follow_symlinks: bool = False
    chunk_size: int = 512 * 1024
    max_preview_bytes: int = 512 * 1024
    max_edit_bytes: int = 2 * 1024 * 1024
    max_ws_frame_bytes: int = 64 * 1024
    ws_ping_interval: float = 25.0
    max_json_body_bytes: int = 2 * 1024 * 1024
    max_save_body_bytes: int = 12 * 1024 * 1024 + 65536
