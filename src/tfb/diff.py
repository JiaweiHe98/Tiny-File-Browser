"""Pure-stdlib text, binary, and image diff engine for Tiny File Browser."""

from __future__ import annotations

import difflib
import hashlib
import os
from pathlib import Path
import re

from .exif import extract_image_exif
from .fs import (
    display_path_for,
    format_time,
    guess_mime,
    human_size,
    is_binary_bytes,
    make_content_rev,
    make_entry_rev,
    preview_kind_for,
    rev_matches_entry,
    web_path_for,
)
from .integrity import (
    _fs_stat_sig,
    verify_open_file_sha256,
    verify_open_range_sha256,
)


_DIFF_MAX_BYTES = 1024 * 1024
_DIFF_MAX_LINES = 15_000
_DIFF_MAX_SLICE_LINES = 200
_DIFF_AUTO_SHA_BYTES = 100 * 1024 * 1024
_DIFF_MAX_INTRALINE_CHARS = 500
_DIFF_MIN_SIMILARITY = 0.25
_DIFF_TAIL_ALIGN_SCAN = 4096
_DIFF_TOKEN_RE = re.compile(r"\w+|\s+|[^\w\s]")
_DIFF_EOL_RE = re.compile(r"\r\n|\n|\r")


def _diff_split_lines(text: str) -> tuple[list[str], list[str]]:
    if not text:
        return [], []
    lines: list[str] = []
    ends: list[str] = []
    pos = 0
    for m in _DIFF_EOL_RE.finditer(text):
        lines.append(text[pos : m.start()])
        ends.append(m.group(0))
        pos = m.end()
    if pos < len(text):
        lines.append(text[pos:])
        ends.append("")
    return lines, ends


class DiffFileChangedError(OSError):
    """Raised when a file changes while computing a diff, digest, or gap slice."""


def _diff_stat_sig(st: os.stat_result) -> tuple[int, int, int, int, int]:
    return _fs_stat_sig(st)


def _diff_read_bounded(file_obj: object, limit: int) -> bytes:
    """Read up to limit bytes from an unbuffered or buffered binary stream until limit or EOF."""
    if limit <= 0:
        return b""
    chunks: list[bytes] = []
    remaining = limit
    while remaining > 0:
        part = file_obj.read(remaining)  # type: ignore[attr-defined]
        if not part:
            break
        chunks.append(part)
        remaining -= len(part)
    if not chunks:
        return b""
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


def _diff_read_window(
    path: Path,
    tail: bool,
    max_bytes: int = _DIFF_MAX_BYTES,
) -> tuple[bytes, int, bool, os.stat_result, str | None]:
    """Read a bounded byte window (head or newline-aligned tail) verifying single-revision stability."""
    with path.open("rb", buffering=0) as f:
        st_before = os.fstat(f.fileno())
        total_size = st_before.st_size
        if total_size <= max_bytes:
            read_start = 0
            raw_exact = _diff_read_bounded(f, max_bytes + 1)
            truncated = False
            if len(raw_exact) != total_size:
                raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
            raw = raw_exact
        elif tail:
            read_start = max(0, total_size - max_bytes)
            f.seek(read_start)
            raw_exact = _diff_read_bounded(f, max_bytes)
            if len(raw_exact) != min(max_bytes, total_size - read_start):
                raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
            nl_idx = raw_exact.find(b"\n", 0, min(len(raw_exact), _DIFF_TAIL_ALIGN_SCAN))
            if nl_idx != -1 and nl_idx + 1 < len(raw_exact):
                raw = raw_exact[nl_idx + 1 :]
            else:
                raw = raw_exact
            truncated = True
        else:
            read_start = 0
            raw_exact = _diff_read_bounded(f, max_bytes)
            if len(raw_exact) != max_bytes:
                raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
            raw = raw_exact
            truncated = True
        st_after = os.fstat(f.fileno())
        sig = _fs_stat_sig(st_before)
        if sig != _fs_stat_sig(st_after):
            raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
        sha_exact = hashlib.sha256(raw_exact).hexdigest()
        if not verify_open_range_sha256(f, read_start, len(raw_exact), sha_exact, st_before):
            raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
    try:
        st_path = path.stat()
    except FileNotFoundError:
        raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
    if sig != _fs_stat_sig(st_path):
        raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
    sha_full = sha_exact if not truncated else None
    return raw, total_size, truncated, st_after, sha_full


def _diff_stable_sha256(
    path: Path,
    expected_st: os.stat_result | None = None,
) -> tuple[str | None, os.stat_result]:
    """Compute two-pass SHA-256 on one open fd within the auto-hash cap, verifying revision stability."""
    with path.open("rb", buffering=0) as f:
        st_before = os.fstat(f.fileno())
        if expected_st is not None and _fs_stat_sig(st_before) != _fs_stat_sig(expected_st):
            raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
        if st_before.st_size > _DIFF_AUTO_SHA_BYTES:
            return None, st_before
        digest, st_after, stable = verify_open_file_sha256(f)
    try:
        st_path = path.stat()
    except FileNotFoundError:
        raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
    if (
        not stable
        or _fs_stat_sig(st_before) != _fs_stat_sig(st_after)
        or _fs_stat_sig(st_after) != _fs_stat_sig(st_path)
    ):
        raise DiffFileChangedError(f"'{path.name}' changed during comparison; please reload")
    return digest, st_after


def _diff_detect_eol(text: str) -> str:
    """Return 'CRLF', 'LF', 'CR', 'Mixed', or 'None' for a decoded text buffer."""
    crlf = text.count("\r\n")
    bare_lf = text.count("\n") - crlf
    bare_cr = text.count("\r") - crlf
    kinds = (1 if crlf > 0 else 0) + (1 if bare_lf > 0 else 0) + (1 if bare_cr > 0 else 0)
    if kinds > 1:
        return "Mixed"
    if crlf > 0:
        return "CRLF"
    if bare_lf > 0:
        return "LF"
    if bare_cr > 0:
        return "CR"
    return "None"


def _diff_inspect_text(
    raw: bytes,
    total_size: int,
    bytes_truncated: bool,
    tail: bool,
    max_lines: int = _DIFF_MAX_LINES,
) -> dict[str, object]:
    """Decode bounded raw bytes into normalized line metadata for diffing."""
    payload = raw
    if bytes_truncated and tail:
        lead = 0
        while lead < 3 and lead < len(payload) and 0x80 <= payload[lead] < 0xC0:
            lead += 1
        if lead:
            payload = payload[lead:]
    bom = payload.startswith(b"\xef\xbb\xbf")
    if bom:
        payload = payload[3:]
    lossy = False
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        lossy = True
        text = payload.decode("utf-8", errors="replace")
    eol = _diff_detect_eol(text)
    trailing_nl = text.endswith("\n") or text.endswith("\r")
    lines, all_ends = _diff_split_lines(text)
    lines_truncated = len(lines) > max_lines
    line_ends: list[str] = all_ends if (eol == "Mixed" and not lines_truncated) else []
    if lines_truncated:
        lines = lines[-max_lines:] if tail else lines[:max_lines]
    return {
        "lines": lines,
        "bom": bom,
        "eol": eol,
        "trailing_nl": trailing_nl,
        "lossy": lossy,
        "line_ends": line_ends,
        "bytes_truncated": bytes_truncated,
        "lines_truncated": lines_truncated,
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
        "mtime": mtime,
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


def _diff_patch_gate(
    *,
    truncated: bool,
    tail: bool,
    ignore_ws: bool,
    lossy_decode: bool,
    bom_differs: bool,
    bom_a: bool,
    bom_b: bool,
    line_endings_differ: bool,
    eol_a: str,
    eol_b: str,
    text_identical: bool,
    trailing_nl_differs: bool,
    exact_identical: bool | None,
) -> tuple[bool, str]:
    if truncated or tail:
        return False, "Comparison is truncated or windowed"
    if ignore_ws:
        return False, "Disable Ignore spaces to export an exact patch"
    if lossy_decode:
        return False, "Files contain invalid UTF-8 bytes (lossy decode)"
    if bom_differs or bom_a or bom_b:
        return False, "UTF-8 BOM files cannot reliably round-trip in a unified patch"
    if line_endings_differ or eol_a in ("CR", "Mixed") or eol_b in ("CR", "Mixed"):
        return False, "Mixed, bare CR, or mismatched line endings cannot round-trip in a unified patch"
    if text_identical and not trailing_nl_differs and exact_identical is False:
        return False, "Metadata-only difference cannot round-trip in a unified patch"
    return True, ""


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
        sha_a, st_a = _diff_stable_sha256(path_a, st_a)
        sha_b, st_b = _diff_stable_sha256(path_b, st_b)
        exif_a = extract_image_exif(path_a)
        exif_b = extract_image_exif(path_b)
        rev_a = make_content_rev(st_a, sha_a) if sha_a is not None else make_entry_rev(path_a, st_a, allow_probe=False)
        rev_b = make_content_rev(st_b, sha_b) if sha_b is not None else make_entry_rev(path_b, st_b, allow_probe=False)
        meta_a.update({"width": exif_a.get("width"), "height": exif_a.get("height"), "format": exif_a.get("format"), "sha256": sha_a, "rev": rev_a})
        meta_b.update({"width": exif_b.get("width"), "height": exif_b.get("height"), "format": exif_b.get("format"), "sha256": sha_b, "rev": rev_b})
        identical: bool | None = (sha_a == sha_b) if (sha_a is not None and sha_b is not None) else (False if size_a != size_b else None)
        return {
            "ok": True,
            "mode": "image",
            "a": meta_a,
            "b": meta_b,
            "identical": identical,
            "verdict": "identical" if identical is True else ("unknown" if identical is None else "different"),
            "size_delta": size_b - size_a,
        }

    raw_a, total_a, trunc_a, st_a, sha_a_full = _diff_read_window(path_a, tail=tail)
    raw_b, total_b, trunc_b, st_b, sha_b_full = _diff_read_window(path_b, tail=tail)
    if _diff_is_binary(raw_a, trunc_a and tail) or _diff_is_binary(raw_b, trunc_b and tail):
        sha_a = sha_a_full
        sha_b = sha_b_full
        if sha_a is None:
            sha_a, st_a = _diff_stable_sha256(path_a, st_a)
        if sha_b is None:
            sha_b, st_b = _diff_stable_sha256(path_b, st_b)
        rev_a = make_content_rev(st_a, sha_a) if sha_a is not None else make_entry_rev(path_a, st_a, allow_probe=False)
        rev_b = make_content_rev(st_b, sha_b) if sha_b is not None else make_entry_rev(path_b, st_b, allow_probe=False)
        meta_a.update({"sha256": sha_a, "rev": rev_a})
        meta_b.update({"sha256": sha_b, "rev": rev_b})
        identical_bin: bool | None = (sha_a == sha_b) if (sha_a is not None and sha_b is not None) else (False if total_a != total_b else None)
        return {
            "ok": True,
            "mode": "binary",
            "a": meta_a,
            "b": meta_b,
            "identical": identical_bin,
            "verdict": "identical" if identical_bin is True else ("unknown" if identical_bin is None else "different"),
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

    eol_a = str(info_a["eol"])
    eol_b = str(info_b["eol"])
    bom_differs = bool(info_a["bom"]) != bool(info_b["bom"])
    line_endings_differ = (
        eol_a != "None"
        and eol_b != "None"
        and (
            eol_a != eol_b
            or (eol_a == "Mixed" and info_a["line_ends"] != info_b["line_ends"])
        )
    )
    trailing_nl_differs = bool(info_a["trailing_nl"]) != bool(info_b["trailing_nl"])
    lossy_decode = bool(info_a["lossy"] or info_b["lossy"])
    text_identical = total_added == 0 and total_removed == 0

    sha_a = sha_a_full
    sha_b = sha_b_full
    if truncated:
        if sha_a is None:
            sha_a, st_a = _diff_stable_sha256(path_a, st_a)
        if sha_b is None:
            sha_b, st_b = _diff_stable_sha256(path_b, st_b)

    if not trunc_a and not trunc_b:
        exact_identical: bool | None = raw_a == raw_b
    elif sha_a is not None and sha_b is not None:
        exact_identical = sha_a == sha_b
    elif total_a != total_b:
        exact_identical = False
    else:
        exact_identical = None

    full_identical: bool | None = exact_identical if truncated else None
    if exact_identical is True:
        verdict = "identical"
    elif exact_identical is None:
        verdict = "unknown"
    elif truncated:
        verdict = "different"
    elif text_identical and ignore_ws:
        verdict = "equivalent_ignore_ws"
    elif text_identical:
        verdict = "text_identical"
    else:
        verdict = "different"

    last_hunk_covers_eof = bool(
        hunks and int(hunks[-1]["a_end"]) >= len(lines_a) and int(hunks[-1]["b_end"]) >= len(lines_b)
    )
    trailing_nl_hunk: dict[str, object] | None = None
    if (
        trailing_nl_differs
        and not last_hunk_covers_eof
        and not truncated
        and not ignore_ws
        and not lossy_decode
        and not bom_differs
        and not bool(info_a["bom"])
        and not bool(info_b["bom"])
        and not line_endings_differ
        and eol_a not in ("CR", "Mixed")
        and eol_b not in ("CR", "Mixed")
        and lines_a
        and lines_b
    ):
        ctx_n = max(0, context) if context >= 0 else max(len(lines_a), len(lines_b))
        min_a_start = int(hunks[-1]["a_end"]) if hunks else 0
        min_b_start = int(hunks[-1]["b_end"]) if hunks else 0
        tail_avail = min(len(lines_a) - 1 - min_a_start, len(lines_b) - 1 - min_b_start)
        ctx_take = max(0, min(ctx_n, tail_avail))
        a_ctx_start = len(lines_a) - 1 - ctx_take
        b_ctx_start = len(lines_b) - 1 - ctx_take
        t_rows: list[dict[str, object]] = []
        for off in range(ctx_take):
            t_rows.append({
                "type": "eq",
                "ln_a": a_ctx_start + off + 1,
                "ln_b": b_ctx_start + off + 1,
                "text_a": lines_a[a_ctx_start + off],
                "text_b": lines_b[b_ctx_start + off],
            })
        t_rows.append({
            "type": "rep",
            "ln_a": len(lines_a),
            "ln_b": len(lines_b),
            "text_a": lines_a[-1],
            "text_b": lines_b[-1],
            "marks_a": [],
            "marks_b": [],
        })
        trailing_nl_hunk = {
            "header": f"@@ -{a_ctx_start + 1},{len(lines_a) - a_ctx_start} +{b_ctx_start + 1},{len(lines_b) - b_ctx_start} @@",
            "a_start": a_ctx_start,
            "a_end": len(lines_a),
            "b_start": b_ctx_start,
            "b_end": len(lines_b),
            "gap_before": None,
            "rows": t_rows,
            "has_changes": True,
        }

    patch_exportable, patch_block_reason = _diff_patch_gate(
        truncated=truncated,
        tail=tail,
        ignore_ws=ignore_ws,
        lossy_decode=lossy_decode,
        bom_differs=bom_differs,
        bom_a=bool(info_a["bom"]),
        bom_b=bool(info_b["bom"]),
        line_endings_differ=line_endings_differ,
        eol_a=eol_a,
        eol_b=eol_b,
        text_identical=text_identical,
        trailing_nl_differs=trailing_nl_differs,
        exact_identical=exact_identical,
    )

    rev_a = make_content_rev(st_a, sha_a) if sha_a is not None else make_entry_rev(path_a, st_a, allow_probe=False)
    rev_b = make_content_rev(st_b, sha_b) if sha_b is not None else make_entry_rev(path_b, st_b, allow_probe=False)

    meta_a.update({
        "lines": len(lines_a),
        "bom": bool(info_a["bom"]),
        "eol": eol_a,
        "trailing_nl": bool(info_a["trailing_nl"]),
        "lossy": bool(info_a["lossy"]),
        "truncated": bool(info_a["truncated"]),
        "sha256": sha_a,
        "rev": rev_a,
    })
    meta_b.update({
        "lines": len(lines_b),
        "bom": bool(info_b["bom"]),
        "eol": eol_b,
        "trailing_nl": bool(info_b["trailing_nl"]),
        "lossy": bool(info_b["lossy"]),
        "truncated": bool(info_b["truncated"]),
        "sha256": sha_b,
        "rev": rev_b,
    })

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
        "lossy_decode": lossy_decode,
        "text_identical": text_identical,
        "identical": exact_identical,
        "verdict": verdict,
        "patch_exportable": patch_exportable,
        "patch_block_reason": patch_block_reason,
        "trailing_nl_hunk": trailing_nl_hunk,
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
    expected_rev_a: str = "",
    expected_rev_b: str = "",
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

    raw_a, total_a, trunc_a, st_a, sha_a = _diff_read_window(path_a, tail=tail)
    raw_b, total_b, trunc_b, st_b, sha_b = _diff_read_window(path_b, tail=tail)
    if expected_rev_a:
        if expected_rev_a.startswith("v1:file:") and expected_rev_a.count(":") == 7 and sha_a is None:
            sha_a, st_a = _diff_stable_sha256(path_a, st_a)
        if not rev_matches_entry(expected_rev_a, path_a, st_a, sha_a):
            raise DiffFileChangedError("file A changed on disk; please reload diff")
    if expected_rev_b:
        if expected_rev_b.startswith("v1:file:") and expected_rev_b.count(":") == 7 and sha_b is None:
            sha_b, st_b = _diff_stable_sha256(path_b, st_b)
        if not rev_matches_entry(expected_rev_b, path_b, st_b, sha_b):
            raise DiffFileChangedError("file B changed on disk; please reload diff")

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
