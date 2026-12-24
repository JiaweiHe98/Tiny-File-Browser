"""Streaming RFC-compliant multipart/form-data parser using only Python stdlib."""

from __future__ import annotations

from urllib.parse import unquote


def parse_content_type_boundary(content_type: str) -> str | None:
    """Extract the multipart boundary parameter, ignoring trailing parameters."""
    if not content_type:
        return None
    parts = _split_header_params(content_type)
    if not parts or parts[0].strip().lower() != "multipart/form-data":
        return None
    for part in parts[1:]:
        if "=" not in part:
            continue
        key, val = part.split("=", 1)
        if key.strip().lower() == "boundary":
            val = val.strip()
            if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
                val = val[1:-1].replace('\\"', '"')
            return val or None
    return None


def _split_header_params(value: str) -> list[str]:
    """Split a header value on ';' outside double-quoted strings."""
    pieces: list[str] = []
    current: list[str] = []
    in_quotes = False
    escaped = False
    for ch in value:
        if escaped:
            current.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_quotes:
            current.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            current.append(ch)
            continue
        if ch == ";" and not in_quotes:
            pieces.append("".join(current))
            current = []
            continue
        current.append(ch)
    if current:
        pieces.append("".join(current))
    return pieces


def parse_content_disposition(value: str) -> dict[str, str]:
    """Parse Content-Disposition parameters safely, including quoted ';' and RFC 5987 filename*=."""
    params: dict[str, str] = {}
    for piece in _split_header_params(value):
        piece = piece.strip()
        if "=" not in piece:
            continue
        key, raw = piece.split("=", 1)
        key = key.strip().lower()
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
            raw = raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        params[key] = raw

    # RFC 5987 extended parameter (e.g., filename*=UTF-8''my%20file.txt) takes precedence.
    ext = params.get("filename*")
    if ext and "''" in ext:
        charset, encoded_name = ext.split("''", 1)
        encoding = charset.strip() or "utf-8"
        try:
            params["filename"] = unquote(encoded_name, encoding=encoding, errors="replace")
        except LookupError:
            params["filename"] = unquote(encoded_name, encoding="utf-8", errors="replace")
    return params


class MultipartStreamReader:
    """Rolling-buffer streaming multipart reader for arbitrarily large uploads."""

    def __init__(self, stream: object, length: int, boundary: str, chunk_size: int = 512 * 1024) -> None:
        self.stream = stream
        self.remaining = length
        self.boundary = boundary.encode("utf-8")
        self.chunk_size = max(64 * 1024, chunk_size)
        self.buffer = bytearray()

    def fill(self) -> bool:
        """Read the next chunk from the request stream into the rolling buffer."""
        if self.remaining <= 0:
            return False
        chunk = self.stream.read(min(self.chunk_size, self.remaining))  # type: ignore[attr-defined]
        if not chunk:
            self.remaining = 0
            return False
        self.remaining -= len(chunk)
        self.buffer.extend(chunk)
        return True

    def read_until(self, delimiter: bytes, limit: int | None = None) -> bytes:
        """Read buffered bytes up to delimiter, enforcing an optional byte cap."""
        while True:
            index = self.buffer.find(delimiter)
            if index >= 0:
                data = bytes(self.buffer[:index])
                del self.buffer[: index + len(delimiter)]
                return data
            if limit is not None and len(self.buffer) > limit:
                raise ValueError("multipart section is too large")
            if not self.fill():
                raise ValueError("malformed multipart upload")

    def consume_first_boundary(self) -> bool:
        """Consume the opening multipart boundary line."""
        line = self.read_until(b"\r\n", 4096)
        return line == b"--" + self.boundary

    def stream_part_to(self, output: object) -> bool:
        """Stream one multipart part to output; return True at final boundary."""
        delimiter = b"\r\n--" + self.boundary
        keep = len(delimiter) - 1
        while True:
            index = self.buffer.find(delimiter)
            if index >= 0:
                if index:
                    output.write(self.buffer[:index])  # type: ignore[attr-defined]
                del self.buffer[: index + len(delimiter)]
                return self.consume_boundary_suffix()
            if len(self.buffer) > keep:
                writable = len(self.buffer) - keep
                output.write(self.buffer[:writable])  # type: ignore[attr-defined]
                del self.buffer[:writable]
            if not self.fill():
                raise ValueError("multipart boundary not found")

    def consume_boundary_suffix(self) -> bool:
        """Consume CRLF or '--' after a boundary; True means final boundary."""
        while len(self.buffer) < 2 and self.fill():
            pass
        if self.buffer.startswith(b"--"):
            del self.buffer[:2]
            if self.buffer.startswith(b"\r\n"):
                del self.buffer[:2]
            return True
        if self.buffer.startswith(b"\r\n"):
            del self.buffer[:2]
            return False
        raise ValueError("malformed multipart boundary")


class NullWriter:
    """Discard streamed bytes for unused multipart fields."""

    def write(self, data: bytes | bytearray | memoryview) -> int:
        return len(data)
