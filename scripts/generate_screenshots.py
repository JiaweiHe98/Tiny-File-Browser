#!/usr/bin/env python3
"""Deterministic 1280x800 README screenshot generator for Tiny File Browser.

Launches the standalone file_browser.py bundle against a clean seeded temporary
workspace containing synthetic EXIF JPEGs (with IFD1 thumbnails), a transparent
SVG architecture PNG, realistic dev/prod JSON configs, and a multi-page binary
telemetry file. Asserts .version-badge == v<VERSION> before writing any PNG,
waits for all CSS animations/transitions to settle (preventing translucent
menus/dropdowns), and captures all 8 1280x800 PNGs:

    main-view.png, card-view.png, bulk-and-actions.png, diff-modal.png,
    preview-exif.png, hex-view.png, dark-mode.png, shortcuts-modal.png

Invoke with safe path mode:
    python3 -BP scripts/generate_screenshots.py [--out-dir docs/screenshots] [--bundle file_browser.py]
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright


REPO_ROOT = Path(__file__).resolve().parent.parent
_LISTEN_RE = re.compile(r"Listening:\s+(?:\[([^\]]+)\]|([^:\s]+)):(\d+)")

_ALPINE_SVG = """<!doctype html>
<html><head><meta charset="utf-8"><style>
html,body{margin:0;padding:0;overflow:hidden;width:100vw;height:100vh;}
svg{display:block;width:100%;height:100%;}
</style></head><body>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 1000" preserveAspectRatio="xMidYMid slice">
  <defs>
    <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#1e2948"/>
      <stop offset="32%" stop-color="#4e4b7a"/>
      <stop offset="60%" stop-color="#c97274"/>
      <stop offset="82%" stop-color="#f2b279"/>
      <stop offset="100%" stop-color="#fce1a8"/>
    </linearGradient>
    <radialGradient id="sunGlow" cx="56%" cy="54%" r="36%">
      <stop offset="0%" stop-color="#fff9db" stop-opacity="0.98"/>
      <stop offset="28%" stop-color="#ffd180" stop-opacity="0.58"/>
      <stop offset="70%" stop-color="#e58c73" stop-opacity="0.16"/>
      <stop offset="100%" stop-color="#e58c73" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="mFar" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#7c6d8e"/>
      <stop offset="100%" stop-color="#4b4768"/>
    </linearGradient>
    <linearGradient id="mMid" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#474667"/>
      <stop offset="100%" stop-color="#292d47"/>
    </linearGradient>
    <linearGradient id="mNear" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#252c44"/>
      <stop offset="100%" stop-color="#161b2d"/>
    </linearGradient>
    <linearGradient id="snow" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#fff3dc" stop-opacity="0.9"/>
      <stop offset="100%" stop-color="#d5a6a6" stop-opacity="0.35"/>
    </linearGradient>
    <linearGradient id="lake" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#d99a7b"/>
      <stop offset="26%" stop-color="#73617e"/>
      <stop offset="68%" stop-color="#2f3955"/>
      <stop offset="100%" stop-color="#192136"/>
    </linearGradient>
    <linearGradient id="mist" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#f9c89d" stop-opacity="0"/>
      <stop offset="55%" stop-color="#f9c89d" stop-opacity="0.28"/>
      <stop offset="100%" stop-color="#f9c89d" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <rect width="1600" height="720" fill="url(#sky)"/>
  <circle cx="896" cy="510" r="460" fill="url(#sunGlow)"/>
  <circle cx="896" cy="510" r="64" fill="#fff8df" opacity="0.95"/>
  <g fill="#ffffff" opacity="0.16">
    <ellipse cx="420" cy="240" rx="190" ry="18"/>
    <ellipse cx="510" cy="252" rx="120" ry="11"/>
    <ellipse cx="1180" cy="210" rx="220" ry="16"/>
    <ellipse cx="1090" cy="222" rx="140" ry="10"/>
    <ellipse cx="760" cy="175" rx="160" ry="10"/>
  </g>
  <g fill="#fff8e7" opacity="0.55">
    <circle cx="190" cy="90" r="2.2"/><circle cx="310" cy="135" r="1.5"/>
    <circle cx="540" cy="82" r="1.8"/><circle cx="710" cy="112" r="1.4"/>
    <circle cx="1050" cy="76" r="2.0"/><circle cx="1290" cy="128" r="1.6"/>
    <circle cx="1430" cy="72" r="2.1"/>
  </g>
  <path d="M0,560 L140,470 L290,520 L460,360 L610,475 L730,430 L850,510 L990,395 L1140,468 L1310,335 L1470,455 L1600,410 L1600,720 L0,720 Z" fill="url(#mFar)"/>
  <path d="M460,360 L515,405 L482,422 L455,398 L430,430 L405,418 Z" fill="url(#snow)"/>
  <path d="M1310,335 L1372,386 L1334,412 L1302,380 L1264,418 L1238,402 Z" fill="url(#snow)"/>
  <path d="M990,395 L1038,432 L1006,448 L982,424 L956,446 Z" fill="url(#snow)" opacity="0.8"/>
  <rect x="0" y="470" width="1600" height="190" fill="url(#mist)"/>
  <path d="M0,610 L190,485 L355,580 L555,445 L745,595 L930,528 L1135,605 L1285,468 L1460,575 L1600,505 L1600,720 L0,720 Z" fill="url(#mMid)"/>
  <path d="M0,665 L120,612 L250,655 L380,628 L520,672 L670,662 L860,678 L1080,655 L1240,622 L1410,645 L1530,598 L1600,625 L1600,720 L0,720 Z" fill="url(#mNear)"/>
  <rect y="700" width="1600" height="300" fill="url(#lake)"/>
  <g fill="#fff0c2" opacity="0.48">
    <rect x="850" y="714" width="94" height="5" rx="2.5"/>
    <rect x="822" y="730" width="148" height="6" rx="3" opacity="0.72"/>
    <rect x="840" y="748" width="112" height="5" rx="2.5" opacity="0.58"/>
    <rect x="798" y="772" width="194" height="6" rx="3" opacity="0.42"/>
    <rect x="832" y="802" width="128" height="5" rx="2.5" opacity="0.32"/>
    <rect x="776" y="838" width="236" height="5" rx="2.5" opacity="0.22"/>
    <rect x="815" y="878" width="164" height="4" rx="2" opacity="0.16"/>
  </g>
  <path d="M0,700 L1600,700 L1600,703 L0,703 Z" fill="#fce1a8" opacity="0.45"/>
  <path d="M0,700 L120,762 L260,725 L410,775 L560,718 L720,740 L900,728 L1080,745 L1260,775 L1440,730 L1600,768 L1600,1000 L0,1000 Z" fill="#182136" opacity="0.22"/>
  <g fill="#121827">
    <path d="M0,706 L18,672 L30,700 L44,655 L58,696 L72,664 L88,702 L106,678 L122,704 L144,686 L160,706 Z"/>
    <path d="M1440,706 L1462,676 L1480,702 L1496,650 L1514,698 L1532,662 L1548,696 L1568,642 L1586,692 L1600,670 L1600,706 Z"/>
  </g>
  <path d="M0,910 Q320,860 640,930 T1600,900 L1600,1000 L0,1000 Z" fill="#101624" opacity="0.55"/>
</svg>
</body></html>"""

_CITY_DUSK_SVG = """<!doctype html>
<html><head><meta charset="utf-8"><style>
html,body{margin:0;padding:0;overflow:hidden;width:100vw;height:100vh;}
svg{display:block;width:100%;height:100%;}
</style></head><body>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 1000" preserveAspectRatio="xMidYMid slice">
  <defs>
    <linearGradient id="duskSky" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#0f172a"/>
      <stop offset="40%" stop-color="#2c2a5a"/>
      <stop offset="72%" stop-color="#6b4475"/>
      <stop offset="100%" stop-color="#d47d6a"/>
    </linearGradient>
    <linearGradient id="harbor" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#5d4269"/>
      <stop offset="28%" stop-color="#262849"/>
      <stop offset="100%" stop-color="#0d1323"/>
    </linearGradient>
    <radialGradient id="moonGlow" cx="76%" cy="22%" r="20%">
      <stop offset="0%" stop-color="#f8fafc" stop-opacity="0.4"/>
      <stop offset="100%" stop-color="#f8fafc" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="1600" height="710" fill="url(#duskSky)"/>
  <circle cx="1216" cy="220" r="240" fill="url(#moonGlow)"/>
  <circle cx="1216" cy="220" r="46" fill="#fef3c7"/>
  <circle cx="1234" cy="208" r="40" fill="#1d2244"/>
  <g fill="#e2e8f0" opacity="0.65">
    <circle cx="140" cy="110" r="2"/><circle cx="290" cy="180" r="1.5"/>
    <circle cx="460" cy="86" r="2.2"/><circle cx="680" cy="145" r="1.6"/>
    <circle cx="880" cy="95" r="2"/><circle cx="1010" cy="175" r="1.4"/>
    <circle cx="1410" cy="130" r="2.1"/><circle cx="1510" cy="235" r="1.5"/>
  </g>
  <g fill="#1b1f3b">
    <rect x="60" y="510" width="90" height="200"/>
    <rect x="165" y="420" width="115" height="290"/>
    <rect x="295" y="470" width="84" height="240"/>
    <rect x="395" y="340" width="128" height="370"/>
    <polygon points="459,255 466,340 452,340"/>
    <rect x="545" y="455" width="96" height="255"/>
    <rect x="660" y="390" width="122" height="320"/>
    <rect x="800" y="300" width="110" height="410"/>
    <rect x="928" y="440" width="132" height="270"/>
    <rect x="1080" y="370" width="95" height="340"/>
    <rect x="1192" y="485" width="112" height="225"/>
    <rect x="1324" y="410" width="108" height="300"/>
    <rect x="1450" y="495" width="110" height="215"/>
  </g>
  <g fill="#fbbf24" opacity="0.8">
    <rect x="184" y="450" width="10" height="14"/><rect x="206" y="450" width="10" height="14"/>
    <rect x="242" y="484" width="10" height="14"/><rect x="184" y="520" width="10" height="14"/>
    <rect x="418" y="372" width="12" height="16"/><rect x="444" y="372" width="12" height="16"/>
    <rect x="470" y="372" width="12" height="16"/><rect x="494" y="410" width="12" height="16"/>
    <rect x="418" y="448" width="12" height="16"/><rect x="470" y="486" width="12" height="16"/>
    <rect x="444" y="524" width="12" height="16"/><rect x="494" y="562" width="12" height="16"/>
    <rect x="684" y="424" width="12" height="16"/><rect x="716" y="462" width="12" height="16"/>
    <rect x="748" y="424" width="12" height="16"/><rect x="684" y="500" width="12" height="16"/>
    <rect x="822" y="336" width="12" height="16"/><rect x="852" y="336" width="12" height="16"/>
    <rect x="880" y="374" width="12" height="16"/><rect x="822" y="412" width="12" height="16"/>
    <rect x="852" y="450" width="12" height="16"/><rect x="880" y="488" width="12" height="16"/>
    <rect x="822" y="526" width="12" height="16"/><rect x="852" y="564" width="12" height="16"/>
    <rect x="956" y="472" width="12" height="14"/><rect x="992" y="508" width="12" height="14"/>
    <rect x="1102" y="406" width="12" height="16"/><rect x="1136" y="444" width="12" height="16"/>
    <rect x="1102" y="482" width="12" height="16"/><rect x="1352" y="448" width="12" height="16"/>
    <rect x="1388" y="486" width="12" height="16"/><rect x="1352" y="524" width="12" height="16"/>
  </g>
  <rect y="706" width="1600" height="294" fill="url(#harbor)"/>
  <g fill="#f59e0b" opacity="0.32">
    <rect x="424" y="728" width="76" height="5" rx="2.5"/>
    <rect x="436" y="756" width="52" height="4" rx="2"/>
    <rect x="818" y="724" width="78" height="6" rx="3"/>
    <rect x="802" y="752" width="108" height="5" rx="2.5"/>
    <rect x="826" y="786" width="66" height="4" rx="2"/>
    <rect x="1106" y="734" width="48" height="4" rx="2"/>
    <rect x="1348" y="730" width="62" height="4" rx="2"/>
  </g>
  <rect y="705" width="1600" height="3" fill="#e69a83" opacity="0.45"/>
</svg>
</body></html>"""

_ARCH_DIAGRAM_SVG = """<!doctype html>
<html><head><meta charset="utf-8"><style>
html,body{margin:0;padding:0;overflow:hidden;width:960px;height:600px;background:transparent;}
svg{display:block;width:960px;height:600px;}
</style></head><body>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 600" font-family="ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif">
  <defs>
    <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 1 1 L 9 5 L 1 9 z" fill="#3b82f6"/>
    </marker>
    <linearGradient id="accentGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#2563eb"/>
      <stop offset="100%" stop-color="#4f46e5"/>
    </linearGradient>
    <filter id="cardShadow" x="-10%" y="-10%" width="120%" height="130%">
      <feDropShadow dx="0" dy="6" stdDeviation="10" flood-color="#1e293b" flood-opacity="0.14"/>
    </filter>
  </defs>

  <!-- Title pill -->
  <rect x="240" y="42" width="480" height="46" rx="23" fill="url(#accentGrad)"/>
  <text x="480" y="72" text-anchor="middle" fill="#ffffff" font-size="19" font-weight="700" letter-spacing="0.2">Tiny File Browser Runtime Architecture</text>

  <!-- Card 1: Browser SPA -->
  <g filter="url(#cardShadow)">
    <rect x="52" y="168" width="236" height="238" rx="18" fill="#ffffff" stroke="#bfdbfe" stroke-width="2.5"/>
    <rect x="52" y="168" width="236" height="52" rx="18" fill="#eff6ff"/>
    <rect x="52" y="202" width="236" height="18" fill="#eff6ff"/>
    <text x="170" y="201" text-anchor="middle" fill="#1d4ed8" font-size="18" font-weight="700">Browser SPA</text>
    <text x="170" y="256" text-anchor="middle" fill="#334155" font-size="14" font-weight="600">Pre-gzipped 64.6 KiB Shell</text>
    <text x="170" y="286" text-anchor="middle" fill="#64748b" font-size="13">List &amp; Card Views</text>
    <text x="170" y="310" text-anchor="middle" fill="#64748b" font-size="13">Image Pro · EXIF · Hex</text>
    <text x="170" y="334" text-anchor="middle" fill="#64748b" font-size="13">Split Diff · Text Editor</text>
    <text x="170" y="366" text-anchor="middle" fill="#2563eb" font-size="12" font-weight="600">2-RTT Cold Start · 0 CDNs</text>
  </g>

  <!-- Card 2: Single-file Python Server -->
  <g filter="url(#cardShadow)">
    <rect x="362" y="148" width="236" height="278" rx="18" fill="#ffffff" stroke="#818cf8" stroke-width="2.5"/>
    <rect x="362" y="148" width="236" height="52" rx="18" fill="#eef2ff"/>
    <rect x="362" y="182" width="236" height="18" fill="#eef2ff"/>
    <text x="480" y="181" text-anchor="middle" fill="#4338ca" font-size="18" font-weight="700">file_browser.py</text>
    <text x="480" y="236" text-anchor="middle" fill="#334155" font-size="14" font-weight="600">100% Python 3 Stdlib</text>
    <text x="480" y="268" text-anchor="middle" fill="#64748b" font-size="13">Range / ETag / sendfile()</text>
    <text x="480" y="292" text-anchor="middle" fill="#64748b" font-size="13">Streaming ZIP &amp; TAR</text>
    <text x="480" y="316" text-anchor="middle" fill="#64748b" font-size="13">difflib · EXIF/IFD1 Parser</text>
    <text x="480" y="340" text-anchor="middle" fill="#64748b" font-size="13">RFC 6455 WS · inotify</text>
    <text x="480" y="372" text-anchor="middle" fill="#4f46e5" font-size="12" font-weight="600">~512 KiB · Zero Runtime Deps</text>
    <text x="480" y="396" text-anchor="middle" fill="#64748b" font-size="11.5">CSRF · Token · Read-Only</text>
  </g>

  <!-- Card 3: Local Filesystem -->
  <g filter="url(#cardShadow)">
    <rect x="672" y="168" width="236" height="238" rx="18" fill="#ffffff" stroke="#a7f3d0" stroke-width="2.5"/>
    <rect x="672" y="168" width="236" height="52" rx="18" fill="#ecfdf5"/>
    <rect x="672" y="202" width="236" height="18" fill="#ecfdf5"/>
    <text x="790" y="201" text-anchor="middle" fill="#047857" font-size="18" font-weight="700">Local Filesystem</text>
    <text x="790" y="256" text-anchor="middle" fill="#334155" font-size="14" font-weight="600">Symlink-Safe Confinement</text>
    <text x="790" y="286" text-anchor="middle" fill="#64748b" font-size="13">O_NOFOLLOW &amp; dir_fd</text>
    <text x="790" y="310" text-anchor="middle" fill="#64748b" font-size="13">Atomic No-Clobber Writes</text>
    <text x="790" y="334" text-anchor="middle" fill="#64748b" font-size="13">2-Pass Coherence Checks</text>
    <text x="790" y="366" text-anchor="middle" fill="#059669" font-size="12" font-weight="600">POSIX · Linux · macOS</text>
  </g>

  <!-- Arrows -->
  <line x1="292" y1="286" x2="356" y2="286" stroke="#3b82f6" stroke-width="3" marker-start="url(#arr)" marker-end="url(#arr)"/>
  <rect x="291" y="246" width="68" height="24" rx="6" fill="#1e293b"/>
  <text x="325" y="262" text-anchor="middle" fill="#f8fafc" font-size="10.5" font-weight="600">HTTP / WS</text>

  <line x1="602" y1="286" x2="666" y2="286" stroke="#3b82f6" stroke-width="3" marker-start="url(#arr)" marker-end="url(#arr)"/>
  <rect x="603" y="246" width="62" height="24" rx="6" fill="#1e293b"/>
  <text x="634" y="262" text-anchor="middle" fill="#f8fafc" font-size="10.5" font-weight="600">POSIX fd</text>

  <!-- Bottom trust boundary note -->
  <rect x="176" y="472" width="608" height="58" rx="14" fill="#f8fafc" stroke="#cbd5e1" stroke-width="2" stroke-dasharray="6 4"/>
  <text x="480" y="497" text-anchor="middle" fill="#1e293b" font-size="13.5" font-weight="700">Trusted Transport Layer: WireGuard · Tailscale · SSH Tunnel · Loopback</text>
  <text x="480" y="517" text-anchor="middle" fill="#64748b" font-size="12">Plain HTTP/1.1 inside your tunnel — zero external outbound calls</text>
</svg>
</body></html>"""

_CONFIG_DEV_JSON = """{
  "service": "tiny-file-browser",
  "environment": "development",
  "bind": "127.0.0.1",
  "port": 8000,
  "read_only": false,
  "token_auth": "disabled",
  "idle_timeout_min": 0,
  "follow_symlinks": false,
  "hot_reload": true,
  "debug_headers": true,
  "log_level": "debug",
  "workers": 4,
  "upload": {
    "conflict_policy": "rename",
    "max_batch_files": 200,
    "fsync_staging": false
  },
  "watcher": {
    "backend": "inotify",
    "poll_interval_sec": 1.5
  }
}
"""

_CONFIG_PROD_JSON = """{
  "service": "tiny-file-browser",
  "environment": "production",
  "bind": "wg0",
  "port": 8443,
  "read_only": true,
  "token_auth": "auto",
  "idle_timeout_min": 30,
  "follow_symlinks": false,
  "symlink_policy": "confined",
  "log_level": "info",
  "workers": 8,
  "upload": {
    "conflict_policy": "skip",
    "max_batch_files": 100,
    "fsync_staging": true
  },
  "archive": {
    "default_format": "zip",
    "compression": "stored"
  },
  "watcher": {
    "backend": "inotify",
    "poll_interval_sec": 1.5
  }
}
"""


def _drain(stream) -> None:
    try:
        for _line in stream:
            pass
    except (OSError, ValueError):
        pass


def _tiff_entry(tag: int, typ: int, count: int, val_bytes: bytes) -> bytes:
    return struct.pack("<HHI", tag, typ, count) + val_bytes


def _build_exif_app1(
    *,
    make: str,
    model: str,
    lens_model: str,
    date_taken: str,
    shutter: tuple[int, int],
    fnumber: tuple[int, int],
    iso: int,
    focal: tuple[int, int],
    focal35: int,
    gps: tuple[tuple[int, int, int, int, int, int], bytes, tuple[int, int, int, int, int, int], bytes, tuple[int, int]] | None = None,
    thumb_jpeg: bytes | None = None,
    software: str | None = None,
    artist: str | None = None,
    ev: tuple[int, int] | None = None,
) -> bytes:
    """Build a little-endian EXIF APP1 payload compatible with src/tfb/exif.py."""
    header = b"II" + struct.pack("<HI", 42, 8)

    n_ifd0 = 4 + (1 if software else 0) + (1 if artist else 0) + (1 if gps is not None else 0)
    n_exif = 8 + (1 if ev is not None else 0)
    n_gps = 6 if gps is not None else 0
    n_ifd1 = 3 if thumb_jpeg is not None else 0

    ifd0_size = 2 + n_ifd0 * 12 + 4
    exif_off = 8 + ifd0_size
    exif_size = 2 + n_exif * 12 + 4
    gps_off = exif_off + exif_size if gps is not None else 0
    gps_size = (2 + n_gps * 12 + 4) if gps is not None else 0
    ifd1_off = exif_off + exif_size + gps_size if thumb_jpeg is not None else 0
    ifd1_size = (2 + n_ifd1 * 12 + 4) if thumb_jpeg is not None else 0
    data_base = 8 + ifd0_size + exif_size + gps_size + ifd1_size

    data_blob = bytearray()

    def put(raw: bytes) -> int:
        off = data_base + len(data_blob)
        data_blob.extend(raw)
        return off

    def ascii_field(tag: int, text: str) -> bytes:
        raw = text.encode("ascii") + b"\x00"
        if len(raw) <= 4:
            return _tiff_entry(tag, 2, len(raw), raw.ljust(4, b"\x00"))
        return _tiff_entry(tag, 2, len(raw), struct.pack("<I", put(raw)))

    ifd0_entries = [
        ascii_field(0x010F, make),
        ascii_field(0x0110, model),
        _tiff_entry(0x0112, 3, 1, struct.pack("<HH", 1, 0)),
    ]
    if software:
        ifd0_entries.append(ascii_field(0x0131, software))
    if artist:
        ifd0_entries.append(ascii_field(0x013B, artist))
    ifd0_entries.append(_tiff_entry(0x8769, 4, 1, struct.pack("<I", exif_off)))
    if gps is not None:
        ifd0_entries.append(_tiff_entry(0x8825, 4, 1, struct.pack("<I", gps_off)))
    ifd0_buf = struct.pack("<H", len(ifd0_entries)) + b"".join(ifd0_entries) + struct.pack("<I", ifd1_off)

    shutter_off = put(struct.pack("<II", *shutter))
    fnum_off = put(struct.pack("<II", *fnumber))
    dt_entry = ascii_field(0x9003, date_taken)
    ev_off = put(struct.pack("<ii", *ev)) if ev is not None else 0
    focal_off = put(struct.pack("<II", *focal))
    lens_entry = ascii_field(0xA434, lens_model)

    exif_entries = [
        _tiff_entry(0x829A, 5, 1, struct.pack("<I", shutter_off)),
        _tiff_entry(0x829D, 5, 1, struct.pack("<I", fnum_off)),
        _tiff_entry(0x8827, 3, 1, struct.pack("<HH", iso, 0)),
        dt_entry,
    ]
    if ev is not None:
        exif_entries.append(_tiff_entry(0x9204, 10, 1, struct.pack("<I", ev_off)))
    exif_entries.extend(
        [
            _tiff_entry(0x920A, 5, 1, struct.pack("<I", focal_off)),
            _tiff_entry(0xA001, 3, 1, struct.pack("<HH", 1, 0)),
            _tiff_entry(0xA405, 3, 1, struct.pack("<HH", focal35, 0)),
            lens_entry,
        ]
    )
    exif_buf = struct.pack("<H", len(exif_entries)) + b"".join(exif_entries) + struct.pack("<I", 0)

    gps_buf = b""
    if gps is not None:
        lat_dms, lat_ref, lon_dms, lon_ref, alt = gps
        lat_off = put(struct.pack("<IIIIII", *lat_dms))
        lon_off = put(struct.pack("<IIIIII", *lon_dms))
        alt_off = put(struct.pack("<II", *alt))
        gps_entries = [
            _tiff_entry(0x0001, 2, 2, lat_ref + b"\x00\x00\x00"),
            _tiff_entry(0x0002, 5, 3, struct.pack("<I", lat_off)),
            _tiff_entry(0x0003, 2, 2, lon_ref + b"\x00\x00\x00"),
            _tiff_entry(0x0004, 5, 3, struct.pack("<I", lon_off)),
            _tiff_entry(0x0005, 1, 1, b"\x00\x00\x00\x00"),
            _tiff_entry(0x0006, 5, 1, struct.pack("<I", alt_off)),
        ]
        gps_buf = struct.pack("<H", len(gps_entries)) + b"".join(gps_entries) + struct.pack("<I", 0)

    ifd1_buf = b""
    if thumb_jpeg is not None:
        thumb_off = put(thumb_jpeg)
        ifd1_entries = [
            _tiff_entry(0x0103, 3, 1, struct.pack("<HH", 6, 0)),
            _tiff_entry(0x0201, 4, 1, struct.pack("<I", thumb_off)),
            _tiff_entry(0x0202, 4, 1, struct.pack("<I", len(thumb_jpeg))),
        ]
        ifd1_buf = struct.pack("<H", len(ifd1_entries)) + b"".join(ifd1_entries) + struct.pack("<I", 0)

    app1 = b"Exif\x00\x00" + header + ifd0_buf + exif_buf + gps_buf + ifd1_buf + bytes(data_blob)
    if len(app1) + 2 > 65535:
        raise RuntimeError(f"EXIF APP1 payload exceeds 65535-byte JPEG segment limit ({len(app1) + 2})")
    return app1


def _inject_exif_app1(jpeg_bytes: bytes, app1: bytes) -> bytes:
    if not jpeg_bytes.startswith(b"\xff\xd8"):
        raise RuntimeError("expected JPEG SOI marker")
    seg = b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
    return jpeg_bytes[:2] + seg + jpeg_bytes[2:]


def _render_sample_images(browser, root: Path) -> None:
    """Render two EXIF JPEGs (with IFD1 thumbnails) and one transparent PNG."""
    scratch_ctx = browser.new_context(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
    try:
        sp = scratch_ctx.new_page()

        # Alpine sunrise JPEG + IFD1 thumbnail
        sp.set_viewport_size({"width": 1600, "height": 1000})
        sp.set_content(_ALPINE_SVG, wait_until="load")
        alpine_full = sp.screenshot(type="jpeg", quality=92, animations="disabled")
        sp.set_viewport_size({"width": 320, "height": 200})
        alpine_thumb = sp.screenshot(type="jpeg", quality=75, animations="disabled")
        alpine_app1 = _build_exif_app1(
            make="Fujifilm",
            model="X-T5",
            lens_model="XF 23mm f/1.4 R LM WR",
            date_taken="2026:12:31 07:15:00",
            shutter=(1, 500),
            fnumber=(28, 10),
            iso=160,
            focal=(230, 10),
            focal35=35,
            gps=((46, 1, 32, 1, 509, 10), b"N", (7, 1, 58, 1, 556, 10), b"E", (21840, 10)),
            thumb_jpeg=alpine_thumb,
        )
        (root / "alpine-sunrise.jpg").write_bytes(_inject_exif_app1(alpine_full, alpine_app1))

        # City dusk JPEG + IFD1 thumbnail
        sp.set_viewport_size({"width": 1600, "height": 1000})
        sp.set_content(_CITY_DUSK_SVG, wait_until="load")
        city_full = sp.screenshot(type="jpeg", quality=92, animations="disabled")
        sp.set_viewport_size({"width": 320, "height": 200})
        city_thumb = sp.screenshot(type="jpeg", quality=75, animations="disabled")
        city_app1 = _build_exif_app1(
            make="Sony",
            model="A7C II",
            lens_model="FE 35mm f/1.8",
            date_taken="2026:12:30 19:42:00",
            shutter=(1, 60),
            fnumber=(20, 10),
            iso=800,
            focal=(350, 10),
            focal35=35,
            thumb_jpeg=city_thumb,
        )
        (root / "city-dusk.jpg").write_bytes(_inject_exif_app1(city_full, city_app1))

        # Transparent architecture diagram PNG
        sp.set_viewport_size({"width": 960, "height": 600})
        sp.set_content(_ARCH_DIAGRAM_SVG, wait_until="load")
        arch_png = sp.screenshot(type="png", omit_background=True, animations="disabled")
        (root / "architecture.png").write_bytes(arch_png)
    finally:
        scratch_ctx.close()


def _build_telemetry_bin() -> bytes:
    """Build a deterministic 24 KiB binary fixture (> 16 KiB Hex page size)."""
    total = 24576
    header = bytearray()
    header.extend(b"TFB_TELEMETRY_V2")  # offsets 0..15
    header.extend(struct.pack(">IIIHH", 0x00020303, 1735689600, total, 0x01F4, 0x0000))
    header.extend(b"bind=wg0;port=8000;proto=HTTP/1.1+WS;cipher=WireGuard\n")
    header.extend(b"archive=zip_stored;sha256=verified;zero_deps=true\n")
    header.extend(b"\x00" * (128 - len(header)))
    meta_lines = (
        b"[hdr] magic=TFB2 ver=2.3.3 flags=RANGE|ETAG|SENDFILE|WATCH\n"
        b"[net] iface=wg0 mtu=1420 ipv6=preferred nodelay=on\n"
        b"[sec] csrf=strict symlink=confined readonly=optional\n"
        b"[fs ] staging=dir_fd noclobber=renameat2 verify=2pass\n"
    )
    header.extend(meta_lines)
    # Pad deterministically to 24 KiB with structured records and zero bands
    buf = bytearray(header)
    record_idx = 0
    while len(buf) < total:
        seq = struct.pack(">IHHd", record_idx, (record_idx * 73) & 0xFFFF, (record_idx % 8), 12.5 + (record_idx % 16) * 0.25)
        buf.extend(seq)
        if record_idx % 6 == 0:
            buf.extend(f"pkt#{record_idx:04d}:ok ".encode("ascii"))
        if record_idx % 11 == 0:
            buf.extend(b"\x00" * 16)
        record_idx += 1
    return bytes(buf[:total])


def _seed_workspace(root: Path, version: str) -> None:
    for dname in ("deploy", "docs", "logs", "photos"):
        (root / dname).mkdir(parents=True, exist_ok=True)
    os.symlink(root / "docs", root / "docs-link")
    os.symlink(root / "missing-target", root / "broken-symlink")

    readme_src = REPO_ROOT / "README.md"
    if readme_src.is_file():
        shutil.copy2(readme_src, root / "README.md")
    else:
        (root / "README.md").write_text(
            f"# Tiny File Browser\n\nZero-runtime-dependency single-file Python 3 web file manager (v{version}).\n",
            encoding="utf-8",
        )

    (root / "config.dev.json").write_text(_CONFIG_DEV_JSON, encoding="utf-8")
    (root / "config.prod.json").write_text(_CONFIG_PROD_JSON, encoding="utf-8")
    (root / "telemetry.bin").write_bytes(_build_telemetry_bin())


def _expand_for_dark_mode_scroll(root: Path) -> None:
    for dname in ("releases", "scripts", "templates"):
        (root / dname).mkdir(exist_ok=True)
    extra_files = {
        "archive-index.txt": "Release archive manifest for screenshot overflow cues.\n" * 3,
        "CHANGELOG.md": "# Changelog\n\n## v2.3.3\n- UI polish and integrity updates.\n",
        "deploy.sh": "#!/usr/bin/env bash\necho deploy\n",
        "docker-compose.yml": "services:\n  app:\n    image: python\n",
        "Makefile": "check:\n\tpython3 -BP scripts/build.py\n",
    }
    for name, body in extra_files.items():
        (root / name).write_text(body, encoding="utf-8")
    for idx in range(1, 13):
        (root / f"report-{idx:02d}.log").write_text(f"log entry {idx}\n", encoding="utf-8")


def _start_server(bundle: Path, workspace: Path) -> tuple[subprocess.Popen[str], str]:
    proc = subprocess.Popen(
        [sys.executable, "-BP", str(bundle), "--root", str(workspace), "--bind", "127.0.0.1", "--port", "0"],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None and proc.stderr is not None
    deadline = time.monotonic() + 10.0
    collected: list[str] = []
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                err = proc.stderr.read()
                raise RuntimeError(f"bundle exited early ({proc.returncode}): {''.join(collected)}{err}")
            time.sleep(0.02)
            continue
        collected.append(line)
        m = _LISTEN_RE.search(line)
        if m:
            host = m.group(1) or m.group(2)
            port = int(m.group(3))
            threading.Thread(target=_drain, args=(proc.stdout,), daemon=True).start()
            threading.Thread(target=_drain, args=(proc.stderr,), daemon=True).start()
            return proc, f"http://{host}:{port}/"
    proc.terminate()
    raise RuntimeError(f"timed out waiting for server banner: {''.join(collected)}")


def _wait_raf(page, frames: int = 2) -> None:
    page.evaluate(
        f"() => new Promise(r => {{ let n={frames}; const f=()=>--n<=0?r():requestAnimationFrame(f); requestAnimationFrame(f); }})"
    )


def _wait_settled(page, opaque_selectors: tuple[str, ...] = (), extra_ms: int = 120) -> None:
    """Wait until fonts, CSS animations, and transitions settle, then verify opacity == 1."""
    page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
    for _ in range(25):
        running = page.evaluate(
            """async () => {
                const anims = document.getAnimations({ subtree: true });
                await Promise.all(anims.map((a) => a.finished.catch(() => {})));
                await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
                return document.getAnimations({ subtree: true }).filter((a) => a.playState === "running").length;
            }"""
        )
        if running == 0:
            break
        page.wait_for_timeout(40)
    if extra_ms > 0:
        page.wait_for_timeout(extra_ms)
    _wait_raf(page, 2)

    for sel in opaque_selectors:
        issue = page.evaluate(
            """(selector) => {
                const el = document.querySelector(selector);
                if (!el) return "element not found";
                if (el.hidden) return "element is hidden";
                const cs = getComputedStyle(el);
                const opacity = parseFloat(cs.opacity);
                if (!(opacity >= 0.999)) return `opacity=${cs.opacity} (< 0.999)`;
                if (el.matches(".dropdown-panel, .bulk-bar")) {
                    const tr = cs.transform;
                    if (tr && tr !== "none" && tr !== "matrix(1, 0, 0, 1, 0, 0)") {
                        return `transform=${tr} (not settled)`;
                    }
                }
                return null;
            }""",
            sel,
        )
        if issue is not None:
            raise RuntimeError(f"screenshot settlement check failed for {sel!r}: {issue}")


def generate_screenshots(out_dir: Path, bundle: Path) -> list[Path]:
    version = (REPO_ROOT / "VERSION").read_text("utf-8").strip()
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    with tempfile.TemporaryDirectory(prefix="tfb-screenshots-") as tmp:
        workspace = Path(tmp) / "workspace"
        workspace.mkdir()
        _seed_workspace(workspace, version)

        with sync_playwright() as pw:
            browser = pw.chromium.launch(ignore_default_args=["--hide-scrollbars"])
            try:
                _render_sample_images(browser, workspace)
                proc, url = _start_server(bundle, workspace)
                try:
                    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, color_scheme="light")
                    page = ctx.new_page()
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_selector("#file-tbody tr[data-path]")
                    page.wait_for_selector("#sync-status.live", timeout=5000)
                    badge_text = page.locator(".version-badge").inner_text().strip()
                    expected_badge = f"v{version}"
                    if badge_text != expected_badge:
                        raise RuntimeError(
                            f"version badge mismatch: rendered {badge_text!r}, expected {expected_badge!r}"
                        )

                    # 1. main-view.png (light mode, clean hero list view)
                    page.mouse.move(0, 0)
                    _wait_settled(page, extra_ms=120)
                    p1 = out_dir / "main-view.png"
                    page.screenshot(path=str(p1), animations="disabled")
                    written.append(p1)

                    # 2. card-view.png (light mode, thumbnails + transparent PNG + snippets)
                    page.click("#view-card-btn")
                    page.wait_for_selector("#card-grid-view:not([hidden]) .folder-card")
                    page.wait_for_function(
                        """() => {
                            const imgs = ["alpine-sunrise.jpg", "architecture.png", "city-dusk.jpg"];
                            for (const name of imgs) {
                                const card = document.querySelector(`#card-grid-view .file-card[data-path="/${name}"]`);
                                const img = card && card.querySelector("img.card-thumb-img");
                                if (!img || !img.complete || img.naturalWidth === 0) return false;
                            }
                            const texts = ["config.dev.json", "config.prod.json", "README.md"];
                            for (const name of texts) {
                                const card = document.querySelector(`#card-grid-view .file-card[data-path="/${name}"]`);
                                const pre = card && card.querySelector("pre.card-snippet-pre");
                                if (!pre || !pre.textContent.trim()) return false;
                            }
                            return true;
                        }""",
                        timeout=10000,
                    )
                    page.mouse.move(0, 0)
                    _wait_settled(page, opaque_selectors=("#card-grid-view",), extra_ms=180)
                    p2 = out_dir / "card-view.png"
                    page.screenshot(path=str(p2), animations="disabled")
                    written.append(p2)

                    page.click("#view-list-btn")
                    page.wait_for_selector("#file-tbody tr[data-path]")
                    _wait_settled(page, extra_ms=80)

                    # 3. bulk-and-actions.png (2 files selected + opaque bulk right-click context menu)
                    for target_name in ("config.dev.json", "config.prod.json"):
                        page.locator(f'#file-tbody tr[data-path="/{target_name}"] input[type="checkbox"]').click()
                    page.wait_for_selector("#bulk-bar:not([hidden])")
                    page.wait_for_selector("#bulk-diff-btn:not([hidden])")
                    page.locator('#file-tbody tr[data-path="/config.dev.json"]').click(
                        button="right", position={"x": 420, "y": 18}
                    )
                    page.wait_for_selector("#row-menu:not([hidden])")
                    page.mouse.move(0, 0)
                    _wait_settled(page, opaque_selectors=("#bulk-bar", "#row-menu"), extra_ms=150)
                    p3 = out_dir / "bulk-and-actions.png"
                    page.screenshot(path=str(p3), animations="disabled")
                    written.append(p3)
                    page.keyboard.press("Escape")
                    page.wait_for_selector("#row-menu", state="hidden")

                    # 4. diff-modal.png (light mode, online Split diff)
                    page.click("#bulk-diff-btn")
                    page.wait_for_selector("#diff-dialog[open]")
                    page.wait_for_selector("#diff-toolbar:not([hidden])")
                    page.wait_for_selector("#diff-summary-bar:not([hidden])")
                    page.wait_for_function(
                        "() => document.querySelectorAll('#diff-body table tr').length >= 10",
                        timeout=10000,
                    )
                    page.mouse.move(0, 0)
                    _wait_settled(page, opaque_selectors=("#diff-dialog",), extra_ms=150)
                    p4 = out_dir / "diff-modal.png"
                    page.screenshot(path=str(p4), animations="disabled")
                    written.append(p4)
                    page.keyboard.press("Escape")
                    page.wait_for_selector("#diff-dialog", state="hidden")
                    page.click("#bulk-clear-btn")
                    page.wait_for_selector("#bulk-bar", state="hidden")

                    # 5. preview-exif.png (dark mode, Image Viewer Pro + EXIF drawer)
                    page.click("#theme-btn")
                    page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
                    page.locator('#file-tbody tr[data-path="/alpine-sunrise.jpg"]').dblclick(
                        position={"x": 160, "y": 18}
                    )
                    page.wait_for_selector("#preview-dialog[open]")
                    page.wait_for_function(
                        """() => {
                            const img = document.getElementById("preview-image");
                            return Boolean(img && img.complete && img.naturalWidth > 0);
                        }""",
                        timeout=10000,
                    )
                    page.click("#preview-exif-btn")
                    page.wait_for_selector("#preview-exif-drawer:not([hidden])")
                    page.wait_for_function(
                        "() => document.querySelectorAll('#preview-exif-drawer .exif-group-title').length >= 4",
                        timeout=10000,
                    )
                    page.mouse.move(0, 0)
                    # Allow 0.2s modal width transition + ResizeObserver image fit to settle
                    _wait_settled(page, opaque_selectors=("#preview-dialog", "#preview-exif-drawer"), extra_ms=380)
                    p5 = out_dir / "preview-exif.png"
                    page.screenshot(path=str(p5), animations="disabled")
                    written.append(p5)
                    page.keyboard.press("Escape")
                    page.wait_for_selector("#preview-dialog", state="hidden")

                    # 6. hex-view.png (dark mode, 16 KiB Range-paginated Hex viewer with header selected)
                    page.locator('#file-tbody tr[data-path="/telemetry.bin"]').dblclick(
                        position={"x": 160, "y": 18}
                    )
                    page.wait_for_selector("#preview-dialog[open]")
                    page.wait_for_selector("#preview-open-hex-btn")
                    page.click("#preview-open-hex-btn")
                    page.wait_for_selector('.hex-view-wrap .hx[data-off="15"]')
                    page.wait_for_function(
                        """() => {
                            const info = document.querySelector(".hex-range-info");
                            return Boolean(info && info.textContent.includes("0x00000000"));
                        }""",
                        timeout=10000,
                    )
                    page.locator('.hex-view-wrap .hx[data-off="0"]').click()
                    page.locator('.hex-view-wrap .hx[data-off="15"]').click(modifiers=["Shift"])
                    page.mouse.move(0, 0)
                    _wait_settled(page, opaque_selectors=("#preview-dialog",), extra_ms=140)
                    p6 = out_dir / "hex-view.png"
                    page.screenshot(path=str(p6), animations="disabled")
                    written.append(p6)
                    page.keyboard.press("Escape")
                    page.wait_for_selector("#preview-dialog", state="hidden")

                    # 7. dark-mode.png (dark mode, vertical scroll-overflow cues)
                    _expand_for_dark_mode_scroll(workspace)
                    page.click("#refresh-btn")
                    page.wait_for_function("document.querySelectorAll('#file-tbody tr[data-path]').length >= 25")
                    page.evaluate("() => { const w = document.getElementById('table-wrap'); w.scrollTop = 180; }")
                    page.wait_for_selector("#table-shell.can-scroll-up.can-scroll-down")
                    page.mouse.move(0, 0)
                    _wait_settled(page, extra_ms=220)
                    p7 = out_dir / "dark-mode.png"
                    page.screenshot(path=str(p7), animations="disabled")
                    written.append(p7)

                    # 8. shortcuts-modal.png (light mode, keyboard shortcuts dialog)
                    page.click("#theme-btn")
                    page.wait_for_function("document.documentElement.dataset.theme === 'light'")
                    page.evaluate("() => { const w = document.getElementById('table-wrap'); if (w) w.scrollTop = 0; }")
                    page.click("#help-btn")
                    page.wait_for_selector("#help-dialog[open]")
                    page.mouse.move(0, 0)
                    _wait_settled(page, opaque_selectors=("#help-dialog",), extra_ms=160)
                    p8 = out_dir / "shortcuts-modal.png"
                    page.screenshot(path=str(p8), animations="disabled")
                    written.append(p8)
                    ctx.close()
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=3.0)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=3.0)
                    if proc.stdout:
                        proc.stdout.close()
                    if proc.stderr:
                        proc.stderr.close()
            finally:
                browser.close()

    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate all 8 deterministic 1280x800 README screenshots.")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "docs" / "screenshots"), help="Output directory")
    parser.add_argument("--bundle", default=str(REPO_ROOT / "file_browser.py"), help="Path to standalone bundle")
    args = parser.parse_args(argv)

    bundle = Path(args.bundle).resolve()
    if not bundle.is_file():
        print(f"error: bundle not found: {bundle}", file=sys.stderr)
        return 1
    out_dir = Path(args.out_dir).resolve()
    files = generate_screenshots(out_dir, bundle)
    for fp in files:
        print(f"Generated {fp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
