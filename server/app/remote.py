# SPDX-License-Identifier: GPL-3.0-or-later
"""On-demand interactive remote desktop sessions and pure-stdlib RFC 6455 WebSocket-to-VNC proxy."""

from __future__ import annotations

import base64
import hashlib
import secrets
import select
import socket
import string
import struct
import threading
import time
from dataclasses import dataclass
from typing import Any

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
DEFAULT_VNC_PORT = 5920
DEFAULT_REMOTE_TTL_SEC = 90.0
_PW_ALPHABET = string.ascii_letters + string.digits


def generate_ephemeral_vnc_password(length: int = 8) -> str:
    """Generate a single-use 8-char ASCII password compatible with standard RFB 3.8 DES auth."""
    return "".join(secrets.choice(_PW_ALPHABET) for _ in range(max(6, min(8, length))))


def compute_ws_accept(client_key: str) -> str:
    """Compute RFC 6455 Sec-WebSocket-Accept header value."""
    digest = hashlib.sha1((client_key.strip() + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def encode_ws_frame(payload: bytes, opcode: int = 0x2) -> bytes:
    """Encode an unmasked server-to-client RFC 6455 WebSocket frame."""
    header = bytearray([0x80 | (opcode & 0x0F)])
    n = len(payload)
    if n < 126:
        header.append(n)
    elif n < 65536:
        header.append(126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", n))
    return bytes(header) + payload


def _recv_exact(sock: socket.socket, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except OSError:
            return None
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def read_ws_frame(sock: socket.socket, *, max_payload: int = 4 * 1024 * 1024) -> tuple[int, bytes] | None:
    """Read and unmask a single RFC 6455 frame from a client WebSocket. Returns (opcode, payload) or None."""
    head = _recv_exact(sock, 2)
    if head is None:
        return None
    b1, b2 = head[0], head[1]
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        ext = _recv_exact(sock, 2)
        if ext is None:
            return None
        length = struct.unpack("!H", ext)[0]
    elif length == 127:
        ext = _recv_exact(sock, 8)
        if ext is None:
            return None
        length = struct.unpack("!Q", ext)[0]
    if length > max_payload:
        return None
    mask_key = _recv_exact(sock, 4) if masked else b""
    if masked and mask_key is None:
        return None
    payload = _recv_exact(sock, length) if length > 0 else b""
    if payload is None:
        return None
    if masked and mask_key:
        payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
    return opcode, payload


@dataclass
class RemoteSession:
    ticket_id: str
    host: str
    room_id: str
    actor: str
    host_ip: str
    port: int
    password: str
    view_only: bool
    created_at: float
    expires_at: float


class RemoteSessionManager:
    """Thread-safe ephemeral remote desktop ticket manager (one active session per workstation)."""

    def __init__(self, *, vnc_port: int = DEFAULT_VNC_PORT, ttl_sec: float = DEFAULT_REMOTE_TTL_SEC) -> None:
        self.vnc_port = int(vnc_port)
        self.ttl_sec = float(ttl_sec)
        self._lock = threading.Lock()
        self._sessions: dict[str, RemoteSession] = {}

    def _prune_unlocked(self, now: float) -> None:
        expired = [h for h, s in self._sessions.items() if s.expires_at <= now]
        for h in expired:
            self._sessions.pop(h, None)

    def start_or_refresh(
        self,
        *,
        host: str,
        room_id: str,
        actor: str,
        host_ip: str,
        view_only: bool = False,
        ttl_sec: float | None = None,
    ) -> RemoteSession:
        h_up = host.strip().upper()
        now = time.time()
        ttl = float(ttl_sec if ttl_sec is not None else self.ttl_sec)
        with self._lock:
            self._prune_unlocked(now)
            existing = self._sessions.get(h_up)
            if existing and existing.room_id == room_id and existing.actor == actor and existing.host_ip == host_ip:
                existing.expires_at = now + ttl
                existing.view_only = bool(view_only)
                return existing
            sess = RemoteSession(
                ticket_id=secrets.token_urlsafe(18),
                host=h_up,
                room_id=room_id,
                actor=actor,
                host_ip=host_ip.strip(),
                port=self.vnc_port,
                password=generate_ephemeral_vnc_password(8),
                view_only=bool(view_only),
                created_at=now,
                expires_at=now + ttl,
            )
            self._sessions[h_up] = sess
            return sess

    def touch(self, host: str, ticket_id: str, *, ttl_sec: float | None = None) -> bool:
        h_up = host.strip().upper()
        now = time.time()
        ttl = float(ttl_sec if ttl_sec is not None else self.ttl_sec)
        with self._lock:
            self._prune_unlocked(now)
            sess = self._sessions.get(h_up)
            if not sess or sess.ticket_id != ticket_id:
                return False
            sess.expires_at = now + ttl
            return True

    def stop(self, host: str, *, room_id: str | None = None, ticket_id: str | None = None) -> bool:
        h_up = host.strip().upper()
        with self._lock:
            sess = self._sessions.get(h_up)
            if not sess:
                return False
            if room_id is not None and sess.room_id != room_id:
                return False
            if ticket_id is not None and sess.ticket_id != ticket_id:
                return False
            self._sessions.pop(h_up, None)
            return True

    def get_agent_directive(self, host: str) -> dict[str, Any]:
        h_up = host.strip().upper()
        now = time.time()
        with self._lock:
            self._prune_unlocked(now)
            sess = self._sessions.get(h_up)
            if not sess:
                return {"active": False}
            return {
                "active": True,
                "ticket_id": sess.ticket_id,
                "port": sess.port,
                "password": sess.password,
                "view_only": sess.view_only,
            }

    def validate_ws_ticket(self, *, room_id: str, host: str, ticket_id: str) -> RemoteSession | None:
        h_up = host.strip().upper()
        now = time.time()
        with self._lock:
            self._prune_unlocked(now)
            sess = self._sessions.get(h_up)
            if not sess:
                return None
            if sess.room_id != room_id or not secrets.compare_digest(sess.ticket_id, str(ticket_id or "")):
                return None
            sess.expires_at = now + self.ttl_sec
            return sess


def connect_vnc_with_retry(host_ip: str, port: int, *, wait_sec: float = 10.0) -> socket.socket:
    """Connect to workstation's on-demand VNC port, retrying briefly while krfb starts."""
    deadline = time.time() + max(0.5, wait_sec)
    last_err: Exception = OSError("connect timeout")
    while time.time() < deadline:
        try:
            sock = socket.create_connection((host_ip, port), timeout=2.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return sock
        except OSError as exc:
            last_err = exc
            time.sleep(0.35)
    raise last_err


def bridge_websocket_to_vnc(
    client_sock: socket.socket,
    vnc_sock: socket.socket,
    *,
    on_activity=None,
) -> None:
    """Bidirectional RFC 6455 binary WebSocket <-> raw TCP VNC proxy loop (TLS-buffer safe)."""
    client_sock.setblocking(True)
    vnc_sock.setblocking(True)
    last_touch = time.time()
    try:
        while True:
            pending_tls = getattr(client_sock, "pending", lambda: 0)() > 0
            if pending_tls:
                readable = [client_sock]
                errored: list[socket.socket] = []
            else:
                readable, _, errored = select.select([client_sock, vnc_sock], [], [client_sock, vnc_sock], 2.0)
            if errored:
                break
            now = time.time()
            if on_activity and (now - last_touch) >= 15.0:
                if not on_activity():
                    break
                last_touch = now

            if client_sock in readable:
                frame = read_ws_frame(client_sock)
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 0x8:  # Close
                    try:
                        client_sock.sendall(encode_ws_frame(b"", opcode=0x8))
                    except OSError:
                        pass
                    break
                if opcode == 0x9:  # Ping -> Pong
                    client_sock.sendall(encode_ws_frame(payload, opcode=0xA))
                    continue
                if opcode in (0x1, 0x2, 0x0) and payload:
                    vnc_sock.sendall(payload)

            if vnc_sock in readable:
                data = vnc_sock.recv(65536)
                if not data:
                    try:
                        client_sock.sendall(encode_ws_frame(b"", opcode=0x8))
                    except OSError:
                        pass
                    break
                client_sock.sendall(encode_ws_frame(data, opcode=0x2))
    except OSError:
        pass
    finally:
        try:
            vnc_sock.close()
        except OSError:
            pass
