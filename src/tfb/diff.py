"""Pure-stdlib text, binary, and image diff engine for Tiny File Browser."""

from __future__ import annotations

import difflib
import os
from pathlib import Path
import re

from .exif import extract_image_exif
from .fs import (
    compute_sha256,
    display_path_for,
    format_time,
    guess_mime,
    human_size,
    is_binary_bytes,
    preview_kind_for,
    web_path_for,
)


_DIFF_MAX_BYTES = 1024 * 1024
_DIFF_MAX_LINES = 15_000
_DIFF_MAX_SLICE_LINES = 200
_DIFF_AUTO_SHA_BYTES = 100 * 1024 * 1024
_DIFF_MAX_INTRALINE_CHARS = 500
_DIFF_MIN_SIMILARITY = 0.25
_DIFF_TAIL_ALIGN_SCAN = 4096
_DIFF_TOKEN_RE = re.compile(r"\w+|\s+|[^\w\s]")


def _diff_read_window(path: Path, tail: bool, max_bytes: int = _DIFF_MAX_BYTES) -> tuple[bytes, int, bool]:
    """Read a bounded byte window (head or newline-aligned tail) from path."""
    with path.open("rb") as f:
        total_size = os.fstat(f.fileno()).st_size
        if total_size <= max_bytes:
            return f.read(max_bytes), total_size, False
        if tail:
            seek_pos = max(0, total_size - max_bytes)
            f.seek(seek_pos)
            raw = f.read(max_bytes)
            # Align to next newline boundary inside the opening scan window.
            nl_idx = raw.find(b"\n", 0, min(len(raw), _DIFF_TAIL_ALIGN_SCAN))
            if nl_idx != -1 and nl_idx + 1 < len(raw):
                raw = raw[nl_idx + 1 :]
            return raw, total_size, True
        return f.read(max_bytes), total_size, True


def _diff_detect_eol(text: str) -> str:
    """Return 'CRLF', 'LF', 'Mixed', or 'None' for a decoded text buffer."""
    crlf = text.count("\r\n")
    bare_lf = text.count("\n") - crlf
    if crlf > 0 and bare_lf > 0:
        return "Mixed"
    if crlf > 0:
        return "CRLF"
    if bare_lf > 0:
        return "LF"
    return "None"


def _diff_inspect_text(raw: bytes, total_size: int, bytes_truncated: bool, tail: bool, max_lines: int = _DIFF_MAX_LINES) -> dict[str, object]:
    """Decode bounded raw bytes into normalized line metadata for diffing."""
    bom = raw.startswith(b"\xef\xbb\xbf")
    payload = raw[3:] if bom else raw
    text = payload.decode("utf-8", errors="replace")
    eol = _diff_detect_eol(text)
    trailing_nl = text.endswith("\n") or text.endswith("\r")
    lines = text.splitlines()
    lines_truncated = len(lines) > max_lines
    if lines_truncated:
        lines = lines[-max_lines:] if tail else lines[:max_lines]
    return {
        "lines": lines,
        "bom": bom,
        "eol": eol,
        "trailing_nl": trailing_nl,
        "size": total_size,
        "truncated": bool(bytes_truncated or lines_truncated),
    }


def _diff_word_marks(line_a: str, line_b: str) -> tuple[list[list[int]], list[list[int]]]:
    """Return token-level [start, end] char highlight spans for paired replace lines."""
    if not line_a and not line_b:
        return [], []
    if len(line_a) > _DIFF_MAX_INTRALINE_CHARS or len(line_b) > _DIFF_MAX_INTRALINE_CHARS:
        return [], []

    tok_a = _DIFF_TOKEN_RE.findall(line_a)
    tok_b = _DIFF_TOKEN_RE.findall(line_b)
    if not tok_a or not tok_b:
        return [], []

    non_ws_a = [t for t in tok_a if not t.isspace()]
    non_ws_b = [t for t in tok_b if not t.isspace()]
    if non_ws_a and non_ws_b:
        if difflib.SequenceMatcher(None, non_ws_a, non_ws_b, autojunk=False).ratio() < _DIFF_MIN_SIMILARITY:
            return [], []

    sm = difflib.SequenceMatcher(None, tok_a, tok_b, autojunk=False)
    if sm.ratio() < _DIFF_MIN_SIMILARITY:
        return [], []

    pos_a: list[int] = [0]
    acc = 0
    for tok in tok_a:
        acc += len(tok)
        pos_a.append(acc)

    pos_b: list[int] = [0]
    acc = 0
    for tok in tok_b:
        acc += len(tok)
        pos_b.append(acc)

    marks_a: list[list[int]] = []
    marks_b: list[list[int]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if i2 > i1:
            sa, ea = pos_a[i1], pos_a[i2]
            if marks_a and marks_a[-1][1] == sa:
                marks_a[-1][1] = ea
            else:
                marks_a.append([sa, ea])
        if j2 > j1:
            sb, eb = pos_b[j1], pos_b[j2]
            if marks_b and marks_b[-1][1] == sb:
                marks_b[-1][1] = eb
            else:
                marks_b.append([sb, eb])
    return marks_a, marks_b


def _diff_maybe_sha256(path: Path, size: int) -> str | None:
    """Compute SHA-256 automatically when file size is within the safe auto-hash cap."""
    if size > _DIFF_AUTO_SHA_BYTES:
        return None
    try:
        return compute_sha256(path)
    except OSError:
        return None


def _diff_file_meta(
    root: Path,
    path: Path,
    mime: str,
    size: int,
    mtime: float | None = None,
    preview: str | None = None,
) -> dict[str, object]:
    return {
        "name": path.name,
        "path": display_path_for(root, path),
        "href": web_path_for(root, path),
        "mime": mime,
        "size": size,
        "size_human": human_size(size),
        "mtime_str": format_time(mtime) if mtime is not None else "",
        "preview": preview,
    }


def _diff_is_binary(raw: bytes, sliced_tail: bool) -> bool:
    check_raw = raw
    if sliced_tail:
        lead = 0
        while lead < 3 and lead < len(check_raw) and 0x80 <= check_raw[lead] < 0xC0:
            lead += 1
        if lead:
            check_raw = check_raw[lead:]
    return is_binary_bytes(check_raw)


def _diff_build_hunk_rows(
    lines_a: list[str],
    lines_b: list[str],
    group: list[tuple[str, int, int, int, int]],
) -> tuple[list[dict[str, object]], int, int]:
    """Convert one opcode group into structured UI rows plus added/removed counts."""
    rows: list[dict[str, object]] = []
    added = 0
    removed = 0
    for tag, i1, i2, j1, j2 in group:
        if tag == "equal":
            for offset in range(i2 - i1):
                txt = lines_a[i1 + offset]
                rows.append({
                    "type": "eq",
                    "ln_a": i1 + offset + 1,
                    "ln_b": j1 + offset + 1,
                    "text_a": txt,
                    "text_b": lines_b[j1 + offset],
                })
        elif tag == "delete":
            for idx in range(i1, i2):
                rows.append({
                    "type": "del",
                    "ln_a": idx + 1,
                    "ln_b": None,
                    "text_a": lines_a[idx],
                    "text_b": "",
                })
                removed += 1
        elif tag == "insert":
            for idx in range(j1, j2):
                rows.append({
                    "type": "ins",
                    "ln_a": None,
                    "ln_b": idx + 1,
                    "text_a": "",
                    "text_b": lines_b[idx],
                })
                added += 1
        elif tag == "replace":
            len_a = i2 - i1
            len_b = j2 - j1
            paired = min(len_a, len_b)
            for offset in range(paired):
                ta = lines_a[i1 + offset]
                tb = lines_b[j1 + offset]
                ma, mb = _diff_word_marks(ta, tb)
                rows.append({
                    "type": "rep",
                    "ln_a": i1 + offset + 1,
                    "ln_b": j1 + offset + 1,
                    "text_a": ta,
                    "text_b": tb,
                    "marks_a": ma,
                    "marks_b": mb,
                })
                removed += 1
                added += 1
            for idx in range(i1 + paired, i2):
                rows.append({
                    "type": "del",
                    "ln_a": idx + 1,
                    "ln_b": None,
                    "text_a": lines_a[idx],
                    "text_b": "",
                })
                removed += 1
            for idx in range(j1 + paired, j2):
                rows.append({
                    "type": "ins",
                    "ln_a": None,
                    "ln_b": idx + 1,
                    "text_a": "",
                    "text_b": lines_b[idx],
                })
                added += 1
    return rows, added, removed


def _diff_opcodes(norm_a: list[str], norm_b: list[str]) -> list[tuple[str, int, int, int, int]]:
    """Compute line opcodes with O(N) common prefix/suffix trimming."""
    len_a = len(norm_a)
    len_b = len(norm_b)
    if norm_a == norm_b:
        return [("equal", 0, len_a, 0, len_b)] if (len_a or len_b) else []

    pref = 0
    limit = min(len_a, len_b)
    while pref < limit and norm_a[pref] == norm_b[pref]:
        pref += 1

    suf = 0
    max_suf = limit - pref
    while suf < max_suf and norm_a[len_a - 1 - suf] == norm_b[len_b - 1 - suf]:
        suf += 1

    mid_a = norm_a[pref : len_a - suf]
    mid_b = norm_b[pref : len_b - suf]
    opcodes: list[tuple[str, int, int, int, int]] = []
    if pref:
        opcodes.append(("equal", 0, pref, 0, pref))
    if mid_a or mid_b:
        autojunk = len(mid_a) > 200 or len(mid_b) > 200
        sm = difflib.SequenceMatcher(None, mid_a, mid_b, autojunk=autojunk)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            opcodes.append((tag, i1 + pref, i2 + pref, j1 + pref, j2 + pref))
    if suf:
        opcodes.append(("equal", len_a - suf, len_a, len_b - suf, len_b))
    return opcodes


def _diff_group_opcodes(
    opcodes: list[tuple[str, int, int, int, int]],
    n: int,
) -> list[list[tuple[str, int, int, int, int]]]:
    """Group opcodes into context-bounded hunks matching difflib.get_grouped_opcodes."""
    if not opcodes:
        return []
    if len(opcodes) == 1 and opcodes[0][0] == "equal":
        return []
    codes = list(opcodes)
    if codes[0][0] == "equal":
        tag, i1, i2, j1, j2 = codes[0]
        ni1, nj1 = max(i1, i2 - n), max(j1, j2 - n)
        if ni1 < i2 or nj1 < j2:
            codes[0] = (tag, ni1, i2, nj1, j2)
        else:
            codes.pop(0)
    if codes and codes[-1][0] == "equal":
        tag, i1, i2, j1, j2 = codes[-1]
        ni2, nj2 = min(i2, i1 + n), min(j2, j1 + n)
        if i1 < ni2 or j1 < nj2:
            codes[-1] = (tag, i1, ni2, j1, nj2)
        else:
            codes.pop()

    nn = n + n
    groups: list[list[tuple[str, int, int, int, int]]] = []
    group: list[tuple[str, int, int, int, int]] = []
    for tag, i1, i2, j1, j2 in codes:
        if tag == "equal" and i2 - i1 > nn:
            if n > 0:
                group.append((tag, i1, min(i2, i1 + n), j1, min(j2, j1 + n)))
            if group:
                groups.append(group)
                group = []
            i1 = max(i1, i2 - n)
            j1 = max(j1, j2 - n)
            if i1 < i2 or j1 < j2:
                group.append((tag, i1, i2, j1, j2))
            continue
        group.append((tag, i1, i2, j1, j2))
    if group and not (len(group) == 1 and group[0][0] == "equal"):
        groups.append(group)
    return groups


def compute_file_diff(
    root: Path,
    path_a: Path,
    path_b: Path,
    context: int = 3,
    ignore_ws: bool = False,
    tail: bool = False,
) -> dict[str, object]:
    """Compare two regular files in image, binary, or text mode using pure Python stdlib."""
    mime_a = guess_mime(path_a)
    mime_b = guess_mime(path_b)
    st_a = path_a.stat()
    st_b = path_b.stat()
    size_a = st_a.st_size
    size_b = st_b.st_size
    kind_a = preview_kind_for(path_a, mime_a)
    kind_b = preview_kind_for(path_b, mime_b)
    meta_a = _diff_file_meta(root, path_a, mime_a, size_a, mtime=st_a.st_mtime, preview=kind_a)
    meta_b = _diff_file_meta(root, path_b, mime_b, size_b, mtime=st_b.st_mtime, preview=kind_b)
    if kind_a == "image" and kind_b == "image":
        exif_a = extract_image_exif(path_a)
        exif_b = extract_image_exif(path_b)
        sha_a = _diff_maybe_sha256(path_a, size_a)
        sha_b = _diff_maybe_sha256(path_b, size_b)
        meta_a.update({"width": exif_a.get("width"), "height": exif_a.get("height"), "format": exif_a.get("format"), "sha256": sha_a})
        meta_b.update({"width": exif_b.get("width"), "height": exif_b.get("height"), "format": exif_b.get("format"), "sha256": sha_b})
        identical: bool | None = (sha_a == sha_b) if (sha_a is not None and sha_b is not None) else (False if size_a != size_b else None)
        return {
            "ok": True,
            "mode": "image",
            "a": meta_a,
            "b": meta_b,
            "identical": identical,
            "size_delta": size_b - size_a,
        }

    raw_a, total_a, trunc_a = _diff_read_window(path_a, tail=tail)
    raw_b, total_b, trunc_b = _diff_read_window(path_b, tail=tail)
    if _diff_is_binary(raw_a, trunc_a and tail) or _diff_is_binary(raw_b, trunc_b and tail):
        sha_a = _diff_maybe_sha256(path_a, total_a)
        sha_b = _diff_maybe_sha256(path_b, total_b)
        meta_a["sha256"] = sha_a
        meta_b["sha256"] = sha_b
        identical_bin: bool | None = (sha_a == sha_b) if (sha_a is not None and sha_b is not None) else (False if total_a != total_b else None)
        return {
            "ok": True,
            "mode": "binary",
            "a": meta_a,
            "b": meta_b,
            "identical": identical_bin,
            "size_delta": total_b - total_a,
        }

    info_a = _diff_inspect_text(raw_a, total_a, trunc_a, tail=tail)
    info_b = _diff_inspect_text(raw_b, total_b, trunc_b, tail=tail)
    lines_a: list[str] = info_a["lines"]  # type: ignore[assignment]
    lines_b: list[str] = info_b["lines"]  # type: ignore[assignment]
    truncated = bool(info_a["truncated"] or info_b["truncated"])

    norm_a = [" ".join(ln.split()) for ln in lines_a] if ignore_ws else lines_a
    norm_b = [" ".join(ln.split()) for ln in lines_b] if ignore_ws else lines_b

    opcodes = _diff_opcodes(norm_a, norm_b)
    if context < 0:
        groups = [opcodes] if (lines_a or lines_b) else []
    else:
        groups = _diff_group_opcodes(opcodes, max(0, context))

    hunks: list[dict[str, object]] = []
    total_added = 0
    total_removed = 0
    total_rows = 0
    prev_a_end = 0
    prev_b_end = 0

    for group in groups:
        if not group:
            continue
        a_start, a_end = group[0][1], group[-1][2]
        b_start, b_end = group[0][3], group[-1][4]
        rows, added, removed = _diff_build_hunk_rows(lines_a, lines_b, group)
        total_added += added
        total_removed += removed
        total_rows += len(rows)

        gap_before: dict[str, int] | None = None
        if context >= 0 and (a_start > prev_a_end or b_start > prev_b_end):
            gap_count = max(a_start - prev_a_end, b_start - prev_b_end)
            gap_before = {
                "a_start": prev_a_end,
                "a_end": a_start,
                "b_start": prev_b_end,
                "b_end": b_start,
                "count": gap_count,
            }
        prev_a_end = a_end
        prev_b_end = b_end

        a_hdr_start = a_start + 1 if a_end > a_start else a_start
        b_hdr_start = b_start + 1 if b_end > b_start else b_start
        header = f"@@ -{a_hdr_start},{a_end - a_start} +{b_hdr_start},{b_end - b_start} @@"
        hunks.append({
            "header": header,
            "a_start": a_start,
            "a_end": a_end,
            "b_start": b_start,
            "b_end": b_end,
            "gap_before": gap_before,
            "rows": rows,
            "has_changes": (added > 0 or removed > 0),
        })

    gap_after: dict[str, int] | None = None
    if context >= 0 and hunks and (len(lines_a) > prev_a_end or len(lines_b) > prev_b_end):
        gap_after = {
            "a_start": prev_a_end,
            "a_end": len(lines_a),
            "b_start": prev_b_end,
            "b_end": len(lines_b),
            "count": max(len(lines_a) - prev_a_end, len(lines_b) - prev_b_end),
        }

    bom_differs = bool(info_a["bom"]) != bool(info_b["bom"])
    line_endings_differ = (
        info_a["eol"] != info_b["eol"]
        and info_a["eol"] != "None"
        and info_b["eol"] != "None"
    )
    trailing_nl_differs = bool(info_a["trailing_nl"]) != bool(info_b["trailing_nl"])
    text_identical = total_added == 0 and total_removed == 0

    full_identical: bool | None = None
    sha_a: str | None = None
    sha_b: str | None = None
    if truncated:
        sha_a = _diff_maybe_sha256(path_a, total_a)
        sha_b = _diff_maybe_sha256(path_b, total_b)
        if sha_a is not None and sha_b is not None:
            full_identical = sha_a == sha_b
        elif total_a != total_b:
            full_identical = False

    meta_a.update({
        "lines": len(lines_a),
        "bom": bool(info_a["bom"]),
        "eol": info_a["eol"],
        "trailing_nl": bool(info_a["trailing_nl"]),
        "truncated": bool(info_a["truncated"]),
        "sha256": sha_a,
    })
    meta_b.update({
        "lines": len(lines_b),
        "bom": bool(info_b["bom"]),
        "eol": info_b["eol"],
        "trailing_nl": bool(info_b["trailing_nl"]),
        "truncated": bool(info_b["truncated"]),
        "sha256": sha_b,
    })

    identical_text = (
        text_identical
        and not bom_differs
        and not line_endings_differ
        and not trailing_nl_differs
        and (not truncated or full_identical is True)
    )
    changed_hunks = sum(1 for h in hunks if h["has_changes"])
    return {
        "ok": True,
        "mode": "text",
        "a": meta_a,
        "b": meta_b,
        "context": context,
        "ignore_ws": ignore_ws,
        "tail": tail,
        "truncated": truncated,
        "full_identical": full_identical,
        "bom_differs": bom_differs,
        "line_endings_differ": line_endings_differ,
        "trailing_nl_differs": trailing_nl_differs,
        "text_identical": text_identical,
        "identical": identical_text,
        "size_delta": total_b - total_a,
        "stats": {
            "added": total_added,
            "removed": total_removed,
            "changed_hunks": changed_hunks,
            "total_diff_rows": total_rows,
        },
        "hunks": hunks,
        "gap_after": gap_after,
    }


def slice_diff_gap(
    path_a: Path,
    path_b: Path,
    slice_a: tuple[int, int],
    slice_b: tuple[int, int],
    tail: bool = False,
) -> tuple[dict[str, object] | None, str | None]:
    """Return unchanged context rows for a collapsed diff gap slice (capped at 200 lines)."""
    a_start, a_end = slice_a
    b_start, b_end = slice_b
    if a_start < 0 or b_start < 0 or a_end < a_start or b_end < b_start:
        return None, "invalid slice range"
    count_a = a_end - a_start
    count_b = b_end - b_start
    if max(count_a, count_b) > _DIFF_MAX_SLICE_LINES:
        return None, f"slice exceeds maximum of {_DIFF_MAX_SLICE_LINES} lines"

    raw_a, total_a, trunc_a = _diff_read_window(path_a, tail=tail)
    raw_b, total_b, trunc_b = _diff_read_window(path_b, tail=tail)
    lines_a: list[str] = _diff_inspect_text(raw_a, total_a, trunc_a, tail=tail)["lines"]  # type: ignore[assignment]
    lines_b: list[str] = _diff_inspect_text(raw_b, total_b, trunc_b, tail=tail)["lines"]  # type: ignore[assignment]

    a_end_c = min(a_end, len(lines_a))
    b_end_c = min(b_end, len(lines_b))
    rows: list[dict[str, object]] = []
    span = max(max(0, a_end_c - a_start), max(0, b_end_c - b_start))
    for offset in range(span):
        idx_a = a_start + offset
        idx_b = b_start + offset
        has_a = idx_a < a_end_c
        has_b = idx_b < b_end_c
        rows.append({
            "type": "eq",
            "ln_a": idx_a + 1 if has_a else None,
            "ln_b": idx_b + 1 if has_b else None,
            "text_a": lines_a[idx_a] if has_a else "",
            "text_b": lines_b[idx_b] if has_b else "",
        })
    return {"ok": True, "rows": rows}, None
