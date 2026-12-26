# SPDX-License-Identifier: GPL-3.0-or-later
"""On-demand interactive remote desktop sessions and pure-stdlib RFC 6455 WebSocket-to-VNC proxy."""

from __future__ import annotations

import base64
import hashlib
import secrets
import select
import socket
import ssl
import string
import struct
import threading
import time
from dataclasses import dataclass
from typing import Any

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
DEFAULT_VNC_PORT = 5920
DEFAULT_RDP_PORT = 3389
DEFAULT_REMOTE_TTL_SEC = 90.0
_PW_ALPHABET = string.ascii_letters + string.digits


def generate_ephemeral_vnc_password(length: int = 8) -> str:
    """Generate a single-use ASCII password (8 chars for RFB 3.8 DES, up to 16 for RDP)."""
    return "".join(secrets.choice(_PW_ALPHABET) for _ in range(max(6, min(16, length))))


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
    protocol: str = "vnc"
    username: str = ""


class RemoteSessionManager:
    """Thread-safe ephemeral remote desktop ticket manager (one active session per workstation)."""

    def __init__(
        self,
        *,
        vnc_port: int = DEFAULT_VNC_PORT,
        rdp_port: int = DEFAULT_RDP_PORT,
        ttl_sec: float = DEFAULT_REMOTE_TTL_SEC,
    ) -> None:
        self.vnc_port = int(vnc_port)
        self.rdp_port = int(rdp_port)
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
        protocol: str = "vnc",
        ttl_sec: float | None = None,
    ) -> RemoteSession:
        h_up = host.strip().upper()
        proto = "rdp" if str(protocol).strip().lower() == "rdp" else "vnc"
        now = time.time()
        ttl = float(ttl_sec if ttl_sec is not None else self.ttl_sec)
        with self._lock:
            self._prune_unlocked(now)
            existing = self._sessions.get(h_up)
            if (
                existing
                and existing.room_id == room_id
                and existing.actor == actor
                and existing.host_ip == host_ip
                and existing.protocol == proto
            ):
                existing.expires_at = now + ttl
                existing.view_only = bool(view_only)
                return existing
            sess = RemoteSession(
                ticket_id=secrets.token_urlsafe(18),
                host=h_up,
                room_id=room_id,
                actor=actor,
                host_ip=host_ip.strip(),
                port=self.rdp_port if proto == "rdp" else self.vnc_port,
                password=generate_ephemeral_vnc_password(12 if proto == "rdp" else 8),
                view_only=bool(view_only),
                created_at=now,
                expires_at=now + ttl,
                protocol=proto,
                username="labwatch" if proto == "rdp" else "",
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
                "protocol": sess.protocol,
                "ticket_id": sess.ticket_id,
                "port": sess.port,
                "username": sess.username,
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


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def _negotiate_rfb_tls_if_needed(client_sock: socket.socket, vnc_sock: socket.socket) -> socket.socket | None:
    """Transparently unwrap RFB security type 18 (TLS 1.2 anon-DH used by gnome-remote-desktop).

    noVNC does not implement RFB type 18 directly, while gnome-remote-desktop requires it
    and speaks standard VncAuth (type 2) inside the TLS tunnel. For KDE krfb (type 2 directly),
    bytes are forwarded untouched with zero behavior change.
    """
    banner = _recv_exact(vnc_sock, 12)
    if len(banner) < 12 or not banner.startswith(b"RFB "):
        return None
    client_sock.sendall(encode_ws_frame(banner, opcode=0x2))

    # Wait for client RFB version frame (e.g. b"RFB 003.008\n")
    while True:
        frame = read_ws_frame(client_sock)
        if frame is None:
            return None
        opcode, payload = frame
        if opcode == 0x8:
            return None
        if opcode == 0x9:
            client_sock.sendall(encode_ws_frame(payload, opcode=0xA))
            continue
        if opcode in (0x1, 0x2, 0x0) and payload:
            vnc_sock.sendall(payload)
            break

    chunk = vnc_sock.recv(65536)
    if not chunk:
        return None
    if len(chunk) >= 2 and 1 <= chunk[0] <= 8 and len(chunk) == 1 + chunk[0]:
        sec_types = chunk[1:]
        if 18 in sec_types and 2 not in sec_types:
            vnc_sock.sendall(b"\x12")
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.maximum_version = ssl.TLSVersion.TLSv1_2
            ctx.set_ciphers("ADH:AECDH:@SECLEVEL=0")
            tls_sock = ctx.wrap_socket(vnc_sock)
            tls_sock.setblocking(True)
            inner_cnt = _recv_exact(tls_sock, 1)
            if not inner_cnt:
                tls_sock.close()
                return None
            inner_types = _recv_exact(tls_sock, inner_cnt[0])
            client_sock.sendall(encode_ws_frame(inner_cnt + inner_types, opcode=0x2))
            return tls_sock

    client_sock.sendall(encode_ws_frame(chunk, opcode=0x2))
    return vnc_sock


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
        negotiated = _negotiate_rfb_tls_if_needed(client_sock, vnc_sock)
        if negotiated is None:
            return
        vnc_sock = negotiated

        while True:
            client_pending = getattr(client_sock, "pending", lambda: 0)() > 0
            vnc_pending = getattr(vnc_sock, "pending", lambda: 0)() > 0
            if client_pending or vnc_pending:
                readable = []
                if client_pending:
                    readable.append(client_sock)
                if vnc_pending:
                    readable.append(vnc_sock)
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
