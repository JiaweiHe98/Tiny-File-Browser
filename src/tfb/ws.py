"""Thread-safe minimal RFC 6455 WebSocket hub with non-blocking broadcast and heartbeat."""

from __future__ import annotations

import base64
import hashlib
import json
import queue
import socket
import struct
import threading


WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def ws_accept_key(client_key: str) -> str:
    """Compute the RFC 6455 Sec-WebSocket-Accept header value."""
    digest = hashlib.sha1((client_key + WS_MAGIC_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def encode_ws_frame(payload: bytes, opcode: int = 1) -> bytes:
    """Encode one unmasked server-to-client WebSocket frame."""
    first = 0x80 | (opcode & 0x0F)
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", first, length)
    elif length < 65536:
        header = struct.pack("!BBH", first, 126, length)
    else:
        header = struct.pack("!BBQ", first, 127, length)
    return header + payload


def recv_exact(sock: socket.socket, size: int) -> bytes:
    """Read exactly size bytes from sock or raise OSError on EOF."""
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise OSError("socket closed")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_ws_frame(sock: socket.socket, max_payload_size: int = 64 * 1024) -> dict[str, object] | None:
    """Read one client WebSocket frame safely with exact reads and payload size cap."""
    try:
        header = recv_exact(sock, 2)
    except OSError:
        return None
    first, second = header
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length = second & 0x7F
    if length == 126:
        length = struct.unpack("!H", recv_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", recv_exact(sock, 8))[0]
    if length > max_payload_size:
        raise ValueError(f"websocket frame exceeds maximum size ({max_payload_size} bytes)")
    mask = recv_exact(sock, 4) if masked else b""
    payload = recv_exact(sock, length) if length else b""
    if masked and payload:
        payload = bytes(byte ^ mask[index & 3] for index, byte in enumerate(payload))
    return {"opcode": opcode, "payload": payload}


class WebSocketClient:
    """Per-connection WebSocket wrapper enforcing serialized writes and timeouts."""

    def __init__(self, sock: socket.socket, write_timeout: float = 5.0) -> None:
        self.sock = sock
        self.write_timeout = write_timeout
        self._write_lock = threading.Lock()
        self.closed = False

    def send_frame(self, payload: bytes, opcode: int = 1) -> bool:
        """Send one frame under per-client lock; return False if socket failed."""
        frame = encode_ws_frame(payload, opcode=opcode)
        with self._write_lock:
            if self.closed:
                return False
            prev_timeout = self.sock.gettimeout()
            try:
                self.sock.settimeout(self.write_timeout)
                self.sock.sendall(frame)
                return True
            except OSError:
                self.closed = True
                return False
            finally:
                try:
                    self.sock.settimeout(prev_timeout)
                except OSError:
                    pass

    def send_json(self, data: dict[str, object]) -> bool:
        return self.send_frame(json.dumps(data).encode("utf-8"), opcode=1)

    def close(self) -> None:
        with self._write_lock:
            if self.closed:
                return
            self.closed = True
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass


class WebSocketHub:
    """Manages active WebSocket clients with async broadcast delivery and ping heartbeats."""

    def __init__(self, ping_interval: float = 25.0) -> None:
        self._clients: set[WebSocketClient] = set()
        self._lock = threading.Lock()
        self._queue: queue.Queue[tuple[int, bytes] | None] = queue.Queue()
        self._stop_event = threading.Event()
        self._ping_interval = ping_interval
        self._broadcaster = threading.Thread(target=self._broadcast_loop, name="tfb-ws-broadcast", daemon=True)
        self._broadcaster.start()
        self._pinger = threading.Thread(target=self._ping_loop, name="tfb-ws-ping", daemon=True)
        self._pinger.start()

    def add(self, client: WebSocketClient) -> None:
        with self._lock:
            if not self._stop_event.is_set():
                self._clients.add(client)

    def remove(self, client: WebSocketClient) -> None:
        with self._lock:
            self._clients.discard(client)

    def broadcast(self, data: dict[str, object]) -> None:
        """Enqueue a JSON message for asynchronous delivery to all connected clients."""
        if self._stop_event.is_set():
            return
        payload = json.dumps(data).encode("utf-8")
        self._queue.put((1, payload))

    def _deliver_all(self, opcode: int, payload: bytes) -> None:
        with self._lock:
            snapshot = list(self._clients)
        dead: list[WebSocketClient] = []
        for client in snapshot:
            if not client.send_frame(payload, opcode=opcode):
                dead.append(client)
        if dead:
            with self._lock:
                for client in dead:
                    self._clients.discard(client)
            for client in dead:
                client.close()

    def _broadcast_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break
            opcode, payload = item
            self._deliver_all(opcode, payload)

    def _ping_loop(self) -> None:
        if self._ping_interval <= 0:
            return
        while not self._stop_event.wait(self._ping_interval):
            with self._lock:
                has_clients = bool(self._clients)
            if has_clients:
                self._deliver_all(9, b"ping")

    def close_all(self) -> None:
        """Stop background workers and close all active WebSocket sockets cleanly."""
        self._stop_event.set()
        self._queue.put(None)
        with self._lock:
            snapshot = list(self._clients)
            self._clients.clear()
        for client in snapshot:
            client.close()
