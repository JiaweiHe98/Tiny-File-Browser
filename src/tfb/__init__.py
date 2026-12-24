"""Tiny File Browser package (zero-dependency standard library implementation)."""

from .config import APP_NAME, ServerConfig, __version__
from .cli import main, parse_args

__all__ = ["APP_NAME", "ServerConfig", "__version__", "main", "parse_args"]
