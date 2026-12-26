"""Pure-stdlib bounded EXIF and image dimension parser for JPEG, PNG, WebP, TIFF, GIF, BMP, SVG."""

from __future__ import annotations

from pathlib import Path
import re
import struct


_EXIF_MAX_PAYLOAD = 256 * 1024
_EXIF_MAX_SCAN = 1024 * 1024
_EXIF_MAX_IFD_ENTRIES = 256
_EXIF_SVG_SCAN = 16 * 1024

_EXIF_TYPE_SIZES = {
    1: 1,   # BYTE
    2: 1,   # ASCII
    3: 2,   # SHORT
    4: 4,   # LONG
    5: 8,   # RATIONAL
    6: 1,   # SBYTE
    7: 1,   # UNDEFINED
    8: 2,   # SSHORT
    9: 4,   # SLONG
    10: 8,  # SRATIONAL
    11: 4,  # FLOAT
    12: 8,  # DOUBLE
}

_EXIF_ORIENTATION_LABELS = {
    1: "Normal",
    2: "Flipped horizontal",
    3: "Rotated 180\u00b0",
    4: "Flipped vertical",
    5: "Transposed",
    6: "Rotated 90\u00b0 CW",
    7: "Transverse",
    8: "Rotated 270\u00b0 CW",
}

_EXIF_METERING_LABELS = {
    0: "Unknown",
    1: "Average",
    2: "Center-weighted",
    3: "Spot",
    4: "Multi-spot",
    5: "Pattern",
    6: "Partial",
    255: "Other",
}

_EXIF_WHITE_BALANCE_LABELS = {
    0: "Auto",
    1: "Manual",
}

_EXIF_COLOR_SPACE_LABELS = {
    1: "sRGB",
    65535: "Uncalibrated",
}

_EXIF_SVG_VIEWBOX_RE = re.compile(
    r'viewBox\s*=\s*["\']\s*[-+\d.]+\s+[-+\d.]+\s+([\d.]+)\s+([\d.]+)\s*["\']',
    re.IGNORECASE,
)
_EXIF_SVG_WIDTH_RE = re.compile(r'<svg\b[^>]*\bwidth\s*=\s*["\']\s*([\d.]+)(?:px)?\s*["\']', re.IGNORECASE)
_EXIF_SVG_HEIGHT_RE = re.compile(r'<svg\b[^>]*\bheight\s*=\s*["\']\s*([\d.]+)(?:px)?\s*["\']', re.IGNORECASE)


def _exif_read_ifd_value(
    data: bytes,
    endian: str,
    field_type: int,
    count: int,
    raw_value_bytes: bytes,
) -> object:
    """Decode one TIFF IFD entry value with strict bounds and zero-denominator guards."""
    unit_size = _EXIF_TYPE_SIZES.get(field_type)
    if unit_size is None or count <= 0 or count > 65536:
        return None
    total_size = unit_size * count
    if total_size <= 4:
        buf = raw_value_bytes[:total_size]
        offset = 0
    else:
        offset = struct.unpack_from(f"{endian}I", raw_value_bytes, 0)[0]
        if offset < 0 or offset + total_size > len(data):
            return None
        buf = data

    if field_type == 2:  # ASCII
        slice_bytes = buf[offset : offset + total_size]
        text = slice_bytes.split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()
        return text or None
    if field_type in (1, 7):  # BYTE / UNDEFINED
        return bytes(buf[offset : offset + total_size])
    if field_type == 3:  # SHORT
        vals = struct.unpack_from(f"{endian}{count}H", buf, offset)
        return vals[0] if count == 1 else vals
    if field_type == 4:  # LONG
        vals = struct.unpack_from(f"{endian}{count}I", buf, offset)
        return vals[0] if count == 1 else vals
    if field_type == 5:  # RATIONAL
        pairs: list[tuple[int, int]] = []
        for idx in range(count):
            num, den = struct.unpack_from(f"{endian}II", buf, offset + idx * 8)
            pairs.append((num, den))
        return pairs[0] if count == 1 else tuple(pairs)
    if field_type == 8:  # SSHORT
        vals = struct.unpack_from(f"{endian}{count}h", buf, offset)
        return vals[0] if count == 1 else vals
    if field_type == 9:  # SLONG
        vals = struct.unpack_from(f"{endian}{count}i", buf, offset)
        return vals[0] if count == 1 else vals
    if field_type == 10:  # SRATIONAL
        pairs_s: list[tuple[int, int]] = []
        for idx in range(count):
            num, den = struct.unpack_from(f"{endian}ii", buf, offset + idx * 8)
            pairs_s.append((num, den))
        return pairs_s[0] if count == 1 else tuple(pairs_s)
    return None


def _exif_parse_ifd_with_next(
    data: bytes,
    endian: str,
    offset: int,
    visited: set[int],
) -> tuple[dict[int, object], int]:
    """Parse one TIFF IFD table safely with entry-count cap, cycle guard, and next-IFD pointer."""
    tags: dict[int, object] = {}
    if offset <= 0 or offset in visited or offset + 2 > len(data):
        return tags, 0
    visited.add(offset)
    try:
        entry_count = struct.unpack_from(f"{endian}H", data, offset)[0]
    except struct.error:
        return tags, 0
    capped = min(entry_count, _EXIF_MAX_IFD_ENTRIES)
    pos = offset + 2
    for _ in range(capped):
        if pos + 12 > len(data):
            return tags, 0
        try:
            tag_id, field_type, count = struct.unpack_from(f"{endian}HHI", data, pos)
        except struct.error:
            return tags, 0
        raw_val = data[pos + 8 : pos + 12]
        val = _exif_read_ifd_value(data, endian, field_type, count, raw_val)
        if val is not None:
            tags[tag_id] = val
        pos += 12
    next_ifd = 0
    if entry_count <= _EXIF_MAX_IFD_ENTRIES and pos + 4 <= len(data):
        try:
            next_ifd = struct.unpack_from(f"{endian}I", data, pos)[0]
        except struct.error:
            next_ifd = 0
    return tags, next_ifd


def _exif_parse_ifd(
    data: bytes,
    endian: str,
    offset: int,
    visited: set[int],
) -> dict[int, object]:
    """Parse one TIFF IFD table safely with entry-count cap and cycle guard."""
    tags, _next = _exif_parse_ifd_with_next(data, endian, offset, visited)
    return tags


def _exif_parse_tiff(data: bytes) -> tuple[dict[int, object], dict[int, object], dict[int, object]]:
    """Parse TIFF header + IFD0 + ExifIFD + GPSInfoIFD from raw bytes."""
    if len(data) < 8:
        return {}, {}, {}
    byte_order = data[:2]
    if byte_order == b"II":
        endian = "<"
    elif byte_order == b"MM":
        endian = ">"
    else:
        return {}, {}, {}
    try:
        magic, ifd0_offset = struct.unpack_from(f"{endian}HI", data, 2)
    except struct.error:
        return {}, {}, {}
    if magic != 42:
        return {}, {}, {}

    visited: set[int] = set()
    ifd0 = _exif_parse_ifd(data, endian, ifd0_offset, visited)
    exif_ifd: dict[int, object] = {}
    gps_ifd: dict[int, object] = {}

    exif_ptr = ifd0.get(0x8769)
    if isinstance(exif_ptr, int):
        exif_ifd = _exif_parse_ifd(data, endian, exif_ptr, visited)
    gps_ptr = ifd0.get(0x8825)
    if isinstance(gps_ptr, int):
        gps_ifd = _exif_parse_ifd(data, endian, gps_ptr, visited)
    return ifd0, exif_ifd, gps_ifd


def _exif_rat_float(val: object) -> float | None:
    """Convert a TIFF rational pair (num, den) to float, guarding against zero denominator."""
    if isinstance(val, tuple) and len(val) == 2 and all(isinstance(v, int) for v in val):
        num, den = val
        if den == 0:
            return None
        return num / den
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    return None


def _exif_dms_to_decimal(dms: object, ref: object) -> float | None:
    """Convert GPS (deg, min, sec) rational triples and N/S/E/W ref to signed decimal degrees."""
    if not isinstance(dms, tuple) or len(dms) != 3:
        return None
    deg = _exif_rat_float(dms[0])
    mins = _exif_rat_float(dms[1])
    secs = _exif_rat_float(dms[2])
    if deg is None or mins is None or secs is None:
        return None
    decimal = deg + (mins / 60.0) + (secs / 3600.0)
    if isinstance(ref, str):
        r = ref.strip().upper()
        if r in ("S", "W"):
            decimal = -decimal
    return decimal


def _exif_parse_jpeg(f: object) -> tuple[int | None, int | None, bytes | None]:
    """Scan bounded JPEG markers for SOF dimensions and APP1 Exif payload."""
    width: int | None = None
    height: int | None = None
    exif_bytes: bytes | None = None
    scanned = 0

    while scanned < _EXIF_MAX_SCAN:
        b = f.read(1)  # type: ignore[attr-defined]
        scanned += 1
        if not b:
            break
        if b != b"\xff":
            continue
        while True:
            marker_b = f.read(1)  # type: ignore[attr-defined]
            scanned += 1
            if not marker_b:
                return width, height, exif_bytes
            if marker_b != b"\xff":
                break
        marker = marker_b[0]
        if marker in (0xD9, 0xDA):  # EOI / SOS
            break
        if marker == 0x00 or (0xD0 <= marker <= 0xD8):
            continue
        seg_len_b = f.read(2)  # type: ignore[attr-defined]
        scanned += 2
        if len(seg_len_b) < 2:
            break
        seg_len = struct.unpack(">H", seg_len_b)[0]
        if seg_len < 2:
            break
        payload_len = seg_len - 2

        if marker == 0xE1 and exif_bytes is None and payload_len >= 6:
            read_len = min(payload_len, _EXIF_MAX_PAYLOAD + 6)
            seg = f.read(read_len)  # type: ignore[attr-defined]
            scanned += len(seg)
            if seg.startswith(b"Exif\x00\x00"):
                exif_bytes = seg[6 : 6 + _EXIF_MAX_PAYLOAD]
            remaining = payload_len - len(seg)
            if remaining > 0:
                f.seek(remaining, 1)  # type: ignore[attr-defined]
                scanned += remaining
        elif marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            seg = f.read(min(payload_len, 16))  # type: ignore[attr-defined]
            scanned += len(seg)
            if len(seg) >= 5:
                h, w = struct.unpack_from(">HH", seg, 1)
                width, height = w, h
            remaining = payload_len - len(seg)
            if remaining > 0:
                f.seek(remaining, 1)  # type: ignore[attr-defined]
                scanned += remaining
        else:
            f.seek(payload_len, 1)  # type: ignore[attr-defined]
            scanned += payload_len

        if width is not None and height is not None and exif_bytes is not None:
            break

    return width, height, exif_bytes


def _exif_parse_png(f: object) -> tuple[int | None, int | None, bytes | None, dict[str, str]]:
    """Scan bounded PNG chunks for IHDR dimensions, eXIf payload, and tEXt metadata."""
    width: int | None = None
    height: int | None = None
    exif_bytes: bytes | None = None
    text_meta: dict[str, str] = {}
    scanned = 0

    while scanned < _EXIF_MAX_SCAN:
        hdr = f.read(8)  # type: ignore[attr-defined]
        scanned += len(hdr)
        if len(hdr) < 8:
            break
        chunk_len, chunk_type = struct.unpack(">I4s", hdr)
        if chunk_type == b"IHDR" and chunk_len >= 8:
            data = f.read(min(chunk_len, 32))  # type: ignore[attr-defined]
            scanned += len(data)
            if len(data) >= 8:
                width, height = struct.unpack_from(">II", data, 0)
            skip = chunk_len - len(data) + 4
            f.seek(skip, 1)  # type: ignore[attr-defined]
            scanned += skip
        elif chunk_type == b"eXIf" and exif_bytes is None:
            read_len = min(chunk_len, _EXIF_MAX_PAYLOAD)
            raw_exif = f.read(read_len)  # type: ignore[attr-defined]
            scanned += len(raw_exif)
            if raw_exif.startswith(b"Exif\x00\x00"):
                raw_exif = raw_exif[6:]
            exif_bytes = raw_exif
            if chunk_len > read_len:
                f.seek(chunk_len - read_len + 4, 1)  # type: ignore[attr-defined]
                scanned += chunk_len - read_len + 4
            else:
                f.seek(4, 1)  # type: ignore[attr-defined]
                scanned += 4
        elif chunk_type == b"tEXt" and chunk_len <= 8192:
            raw = f.read(chunk_len)  # type: ignore[attr-defined]
            scanned += len(raw) + 4
            f.seek(4, 1)  # type: ignore[attr-defined]
            if b"\x00" in raw:
                k_raw, v_raw = raw.split(b"\x00", 1)
                key = k_raw.decode("latin-1", errors="ignore").strip()
                val = v_raw.decode("utf-8", errors="replace").strip()
                if key in ("Software", "Description", "Comment", "Author", "Copyright") and val:
                    text_meta[key] = val[:240]
        elif chunk_type in (b"IDAT", b"IEND"):
            break
        else:
            skip = chunk_len + 4
            f.seek(skip, 1)  # type: ignore[attr-defined]
            scanned += skip

    return width, height, exif_bytes, text_meta


def _exif_parse_webp(f: object) -> tuple[int | None, int | None, bytes | None]:
    """Scan bounded WebP RIFF chunks for VP8*/VP8L/VP8X dimensions and EXIF payload."""
    width: int | None = None
    height: int | None = None
    exif_bytes: bytes | None = None
    scanned = 0

    while scanned < _EXIF_MAX_SCAN:
        hdr = f.read(8)  # type: ignore[attr-defined]
        scanned += len(hdr)
        if len(hdr) < 8:
            break
        chunk_id, chunk_size = struct.unpack("<4sI", hdr)
        padded_size = chunk_size + (chunk_size & 1)

        if chunk_id == b"VP8X" and chunk_size >= 10:
            data = f.read(min(chunk_size, 16))  # type: ignore[attr-defined]
            if len(data) >= 10:
                w = int.from_bytes(data[4:7], "little") + 1
                h = int.from_bytes(data[7:10], "little") + 1
                width, height = w, h
            rem = padded_size - len(data)
            if rem > 0:
                f.seek(rem, 1)  # type: ignore[attr-defined]
            scanned += padded_size
        elif chunk_id == b"VP8L" and chunk_size >= 5 and width is None:
            data = f.read(min(chunk_size, 8))  # type: ignore[attr-defined]
            if len(data) >= 5 and data[0] == 0x2F:
                bits = struct.unpack_from("<I", data, 1)[0]
                width = (bits & 0x3FFF) + 1
                height = ((bits >> 14) & 0x3FFF) + 1
            rem = padded_size - len(data)
            if rem > 0:
                f.seek(rem, 1)  # type: ignore[attr-defined]
            scanned += padded_size
        elif chunk_id == b"VP8 " and chunk_size >= 10 and width is None:
            data = f.read(min(chunk_size, 16))  # type: ignore[attr-defined]
            if len(data) >= 10 and data[3:6] == b"\x9d\x01\x2a":
                w, h = struct.unpack_from("<HH", data, 6)
                width = w & 0x3FFF
                height = h & 0x3FFF
            rem = padded_size - len(data)
            if rem > 0:
                f.seek(rem, 1)  # type: ignore[attr-defined]
            scanned += padded_size
        elif chunk_id == b"EXIF" and exif_bytes is None:
            read_len = min(chunk_size, _EXIF_MAX_PAYLOAD)
            raw_exif = f.read(read_len)  # type: ignore[attr-defined]
            exif_bytes = raw_exif[6:] if raw_exif.startswith(b"Exif\x00\x00") else raw_exif
            rem = padded_size - len(raw_exif)
            if rem > 0:
                f.seek(rem, 1)  # type: ignore[attr-defined]
            scanned += padded_size
        else:
            f.seek(padded_size, 1)  # type: ignore[attr-defined]
            scanned += padded_size

    return width, height, exif_bytes


def _exif_parse_svg_dims(raw: bytes) -> tuple[int | None, int | None]:
    """Extract numeric dimensions from an SVG header slice."""
    text = raw.decode("utf-8", errors="ignore")
    if "<svg" not in text.lower():
        return None, None
    mw = _EXIF_SVG_WIDTH_RE.search(text)
    mh = _EXIF_SVG_HEIGHT_RE.search(text)
    if mw and mh:
        try:
            return round(float(mw.group(1))), round(float(mh.group(1)))
        except ValueError:
            pass
    mvb = _EXIF_SVG_VIEWBOX_RE.search(text)
    if mvb:
        try:
            return round(float(mvb.group(1))), round(float(mvb.group(2)))
        except ValueError:
            pass
    return None, None


def _exif_format_shutter(val: float) -> str:
    if val <= 0:
        return ""
    if val < 1.0:
        denom = round(1.0 / val)
        if denom >= 1:
            return f"1/{denom} s"
    if val == int(val):
        return f"{int(val)} s"
    return f"{val:.2f}".rstrip("0").rstrip(".") + " s"


def _exif_format_ev(val: float) -> str:
    if abs(val) < 1e-6:
        return "0 EV"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}".rstrip("0").rstrip(".") + " EV"


def _exif_format_groups(
    fmt: str,
    width: int | None,
    height: int | None,
    ifd0: dict[int, object],
    exif_ifd: dict[int, object],
    gps_ifd: dict[int, object],
    extra_text: dict[str, str],
) -> tuple[list[dict[str, object]], dict[str, object] | None, bool]:
    """Build grouped display metadata items and normalized GPS payload."""
    groups: list[dict[str, object]] = []
    has_exif = False

    image_items: list[list[str]] = []
    if width and height:
        mp = (width * height) / 1_000_000.0
        if mp >= 0.1:
            image_items.append(["Dimensions", f"{width} \u00d7 {height} ({mp:.1f} MP)"])
        else:
            image_items.append(["Dimensions", f"{width} \u00d7 {height}"])
    if fmt:
        image_items.append(["Format", fmt])
    cs = exif_ifd.get(0xA001)
    if isinstance(cs, int) and cs in _EXIF_COLOR_SPACE_LABELS:
        image_items.append(["Color space", _EXIF_COLOR_SPACE_LABELS[cs]])
        has_exif = True
    orient = ifd0.get(0x0112)
    if isinstance(orient, int) and orient in _EXIF_ORIENTATION_LABELS:
        image_items.append(["Orientation", _EXIF_ORIENTATION_LABELS[orient]])
        has_exif = True
    if image_items:
        groups.append({"title": "Image", "items": image_items})

    camera_items: list[list[str]] = []
    make = ifd0.get(0x010F)
    model = ifd0.get(0x0110)
    make_s = make.strip() if isinstance(make, str) else ""
    model_s = model.strip() if isinstance(model, str) else ""
    if make_s or model_s:
        if make_s and model_s and model_s.lower().startswith(make_s.lower()):
            camera_items.append(["Camera", model_s])
        else:
            camera_items.append(["Camera", " ".join(p for p in (make_s, model_s) if p)])
        has_exif = True
    lens_make = exif_ifd.get(0xA433)
    lens_model = exif_ifd.get(0xA434)
    lens_parts = [p.strip() for p in (lens_make, lens_model) if isinstance(p, str) and p.strip()]
    if lens_parts:
        if len(lens_parts) == 2 and lens_parts[1].lower().startswith(lens_parts[0].lower()):
            lens_str = lens_parts[1]
        else:
            lens_str = " ".join(lens_parts)
        camera_items.append(["Lens", lens_str])
        has_exif = True
    software = ifd0.get(0x0131) or extra_text.get("Software")
    if isinstance(software, str) and software.strip():
        camera_items.append(["Software", software.strip()])
        has_exif = True
    if camera_items:
        groups.append({"title": "Camera", "items": camera_items})

    exposure_items: list[list[str]] = []
    fnum = _exif_rat_float(exif_ifd.get(0x829D))
    if fnum is not None and fnum > 0:
        exposure_items.append(["Aperture", f"f/{fnum:.1f}".replace(".0", "")])
        has_exif = True
    shutter = _exif_rat_float(exif_ifd.get(0x829A))
    if shutter is not None and shutter > 0:
        formatted = _exif_format_shutter(shutter)
        if formatted:
            exposure_items.append(["Shutter", formatted])
            has_exif = True
    iso_val = exif_ifd.get(0x8827)
    if isinstance(iso_val, tuple) and iso_val:
        iso_val = iso_val[0]
    if isinstance(iso_val, int) and iso_val > 0:
        exposure_items.append(["ISO", str(iso_val)])
        has_exif = True
    focal = _exif_rat_float(exif_ifd.get(0x920A))
    focal35 = exif_ifd.get(0xA405)
    if focal is not None and focal > 0:
        f_text = f"{focal:.1f}".rstrip("0").rstrip(".") + " mm"
        if isinstance(focal35, int) and focal35 > 0:
            f_text += f" ({focal35} mm eq.)"
        exposure_items.append(["Focal length", f_text])
        has_exif = True
    ev = _exif_rat_float(exif_ifd.get(0x9204))
    if ev is not None:
        exposure_items.append(["Exposure bias", _exif_format_ev(ev)])
        has_exif = True
    metering = exif_ifd.get(0x9207)
    if isinstance(metering, int) and metering in _EXIF_METERING_LABELS:
        exposure_items.append(["Metering", _EXIF_METERING_LABELS[metering]])
        has_exif = True
    flash = exif_ifd.get(0x9209)
    if isinstance(flash, int):
        exposure_items.append(["Flash", "Fired" if (flash & 1) else "Did not fire"])
        has_exif = True
    wb = exif_ifd.get(0xA403)
    if isinstance(wb, int) and wb in _EXIF_WHITE_BALANCE_LABELS:
        exposure_items.append(["White balance", _EXIF_WHITE_BALANCE_LABELS[wb]])
        has_exif = True
    if exposure_items:
        groups.append({"title": "Exposure", "items": exposure_items})

    capture_items: list[list[str]] = []
    dt_orig = exif_ifd.get(0x9003) or ifd0.get(0x0132)
    tz_orig = exif_ifd.get(0x9011)
    if isinstance(dt_orig, str) and dt_orig.strip():
        dt_str = dt_orig.strip()
        if isinstance(tz_orig, str) and tz_orig.strip():
            dt_str = f"{dt_str} {tz_orig.strip()}"
        capture_items.append(["Date taken", dt_str])
        has_exif = True
    artist = ifd0.get(0x013B) or extra_text.get("Author")
    if isinstance(artist, str) and artist.strip():
        capture_items.append(["Artist", artist.strip()])
        has_exif = True
    copy_str = ifd0.get(0x8298) or extra_text.get("Copyright")
    if isinstance(copy_str, str) and copy_str.strip():
        capture_items.append(["Copyright", copy_str.strip()])
        has_exif = True
    desc = ifd0.get(0x010E) or extra_text.get("Description") or extra_text.get("Comment")
    if isinstance(desc, str) and desc.strip():
        capture_items.append(["Description", desc.strip()])
        has_exif = True
    if capture_items:
        groups.append({"title": "Capture", "items": capture_items})

    gps_payload: dict[str, object] | None = None
    lat = _exif_dms_to_decimal(gps_ifd.get(0x0002), gps_ifd.get(0x0001))
    lon = _exif_dms_to_decimal(gps_ifd.get(0x0004), gps_ifd.get(0x0003))
    if lat is not None and lon is not None and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
        lat_r = round(lat, 6)
        lon_r = round(lon, 6)
        coord_text = f"{lat_r:.6f}, {lon_r:.6f}"
        loc_items: list[list[str]] = [["Coordinates", coord_text]]
        alt_val = _exif_rat_float(gps_ifd.get(0x0006))
        alt_m: float | None = None
        if alt_val is not None:
            alt_ref = gps_ifd.get(0x0005)
            if alt_ref in (1, b"\x01"):
                alt_val = -alt_val
            alt_m = round(alt_val, 1)
            loc_items.append(["Altitude", f"{alt_m:.1f} m"])
        gps_payload = {"lat": lat_r, "lon": lon_r, "text": coord_text, "alt_m": alt_m}
        groups.append({"title": "Location", "items": loc_items})
        has_exif = True

    return groups, gps_payload, has_exif


def extract_image_exif(path: Path) -> dict[str, object]:
    """Read bounded image headers and return dimensions, EXIF groups, and optional GPS."""
    fmt = ""
    width: int | None = None
    height: int | None = None
    tiff_bytes: bytes | None = None
    extra_text: dict[str, str] = {}

    try:
        with path.open("rb") as f:
            head = f.read(16)
            if head.startswith(b"\xff\xd8"):
                fmt = "JPEG"
                f.seek(2)
                width, height, tiff_bytes = _exif_parse_jpeg(f)
            elif head.startswith(b"\x89PNG\r\n\x1a\n"):
                fmt = "PNG"
                f.seek(8)
                width, height, tiff_bytes, extra_text = _exif_parse_png(f)
            elif len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                fmt = "WebP"
                f.seek(12)
                width, height, tiff_bytes = _exif_parse_webp(f)
            elif head.startswith((b"II*\x00", b"MM\x00*")):
                fmt = "TIFF"
                f.seek(0)
                tiff_bytes = f.read(_EXIF_MAX_PAYLOAD)
            elif head.startswith((b"GIF87a", b"GIF89a")) and len(head) >= 10:
                fmt = "GIF"
                width, height = struct.unpack_from("<HH", head, 6)
            elif head.startswith(b"BM"):
                fmt = "BMP"
                f.seek(0)
                bmp_hdr = f.read(26)
                if len(bmp_hdr) >= 26:
                    w, h = struct.unpack_from("<ii", bmp_hdr, 18)
                    if w > 0 and h != 0:
                        width, height = w, abs(h)
            else:
                suffix = path.suffix.lower()
                if suffix == ".svg" or b"<svg" in head.lower():
                    fmt = "SVG"
                    f.seek(0)
                    width, height = _exif_parse_svg_dims(f.read(_EXIF_SVG_SCAN))
                else:
                    fmt = suffix.lstrip(".").upper() or "Image"
    except (OSError, struct.error, ValueError):
        pass

    ifd0: dict[int, object] = {}
    exif_ifd: dict[int, object] = {}
    gps_ifd: dict[int, object] = {}
    if tiff_bytes:
        try:
            ifd0, exif_ifd, gps_ifd = _exif_parse_tiff(tiff_bytes)
        except (struct.error, ValueError):
            ifd0, exif_ifd, gps_ifd = {}, {}, {}

    if width is None and isinstance(ifd0.get(0x0100), int):
        width = int(ifd0[0x0100])  # type: ignore[arg-type]
    if height is None and isinstance(ifd0.get(0x0101), int):
        height = int(ifd0[0x0101])  # type: ignore[arg-type]

    groups, gps_payload, has_exif = _exif_format_groups(
        fmt, width, height, ifd0, exif_ifd, gps_ifd, extra_text
    )
    return {
        "format": fmt,
        "width": width,
        "height": height,
        "has_exif": has_exif,
        "gps": gps_payload,
        "groups": groups,
    }


def extract_jpeg_thumbnail(path: Path) -> bytes | None:
    """Extract an embedded EXIF IFD1 JPEG thumbnail safely, or return None."""
    try:
        with path.open("rb") as f:
            head = f.read(2)
            if head != b"\xff\xd8":
                return None
            _w, _h, tiff_bytes = _exif_parse_jpeg(f)
    except (OSError, struct.error, ValueError):
        return None

    if not tiff_bytes or len(tiff_bytes) < 8:
        return None
    byte_order = tiff_bytes[:2]
    if byte_order == b"II":
        endian = "<"
    elif byte_order == b"MM":
        endian = ">"
    else:
        return None
    try:
        magic, ifd0_offset = struct.unpack_from(f"{endian}HI", tiff_bytes, 2)
    except struct.error:
        return None
    if magic != 42:
        return None

    visited: set[int] = set()
    _ifd0, ifd1_offset = _exif_parse_ifd_with_next(tiff_bytes, endian, ifd0_offset, visited)
    if ifd1_offset <= 0:
        return None
    ifd1, _next = _exif_parse_ifd_with_next(tiff_bytes, endian, ifd1_offset, visited)
    thumb_off = ifd1.get(0x0201)
    thumb_len = ifd1.get(0x0202)
    if not isinstance(thumb_off, int) or not isinstance(thumb_len, int):
        return None
    if thumb_off <= 0 or thumb_len < 4 or thumb_len > _EXIF_MAX_PAYLOAD:
        return None
    if thumb_off + thumb_len > len(tiff_bytes):
        return None

    thumb = tiff_bytes[thumb_off : thumb_off + thumb_len]
    if not thumb.startswith(b"\xff\xd8"):
        return None
    eoi_idx = thumb.rfind(b"\xff\xd9", max(2, len(thumb) - 4))
    if eoi_idx < 2:
        return None
    return thumb[: eoi_idx + 2]

