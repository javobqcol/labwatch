# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure-stdlib Guacamole wire protocol client and RFC 6455 WebSocket-to-guacd bridge.

Used to proxy RDP sessions (e.g. Ubuntu 26.04 GNOME 50.2 `gnome-remote-desktop`)
through a local loopback `guacd` daemon (`127.0.0.1:4822`) over labwatch's single
unified HTTPS/WSS port (`:8443`).
"""

from __future__ import annotations

import select
import socket
import time
from typing import Callable

from .remote import encode_ws_frame, read_ws_frame

DEFAULT_GUACD_HOST = "127.0.0.1"
DEFAULT_GUACD_PORT = 4822
DEFAULT_RDP_PORT = 3389
GUAC_WS_SUBPROTOCOL = "guacamole"


def encode_instruction(*elements: str) -> str:
    """Encode a single Guacamole protocol instruction (`len.val,...;`)."""
    parts = []
    for elem in elements:
        s = str(elem)
        parts.append(f"{len(s)}.{s}")
    return ",".join(parts) + ";"


class GuacBuffer:
    """Incremental parser for complete `;`-terminated Guacamole protocol instructions."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, chunk: str) -> None:
        if chunk:
            self._buf += chunk

    def next_instruction(self) -> list[str] | None:
        """Pop and decode the next complete instruction, or return None if incomplete."""
        buf = self._buf
        idx = 0
        n = len(buf)
        elems: list[str] = []
        while True:
            dot = buf.find(".", idx)
            if dot < 0:
                return None
            len_str = buf[idx:dot]
            if not len_str.isdigit():
                raise ValueError(f"Invalid Guacamole element length: {len_str!r}")
            elem_len = int(len_str)
            val_start = dot + 1
            val_end = val_start + elem_len
            if val_end >= n:
                return None
            elems.append(buf[val_start:val_end])
            term = buf[val_end]
            idx = val_end + 1
            if term == ",":
                continue
            if term == ";":
                self._buf = buf[idx:]
                return elems
            raise ValueError(f"Invalid Guacamole terminator: {term!r}")

    def drain_raw_complete(self) -> str:
        """Extract raw prefix containing all complete instructions (UTF-8 / frame safe)."""
        buf = self._buf
        idx = 0
        n = len(buf)
        last_complete = 0
        while idx < n:
            dot = buf.find(".", idx)
            if dot < 0:
                break
            len_str = buf[idx:dot]
            if not len_str.isdigit():
                break
            elem_len = int(len_str)
            val_start = dot + 1
            val_end = val_start + elem_len
            if val_end >= n:
                break
            term = buf[val_end]
            idx = val_end + 1
            if term == ",":
                continue
            if term == ";":
                last_complete = idx
                continue
            break
        if last_complete == 0:
            return ""
        out = buf[:last_complete]
        self._buf = buf[last_complete:]
        return out


def is_guacd_available(host: str = DEFAULT_GUACD_HOST, port: int = DEFAULT_GUACD_PORT, timeout: float = 0.5) -> bool:
    """Return True if a local guacd daemon is accepting TCP connections."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def connect_guacd(host: str = DEFAULT_GUACD_HOST, port: int = DEFAULT_GUACD_PORT, timeout: float = 5.0) -> socket.socket:
    """Connect to guacd TCP socket with TCP_NODELAY."""
    sock = socket.create_connection((host, int(port)), timeout=timeout)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return sock


def _read_instruction(sock: socket.socket, gbuf: GuacBuffer, *, deadline: float) -> list[str]:
    while True:
        inst = gbuf.next_instruction()
        if inst is not None:
            return inst
        remaining = deadline - time.time()
        if remaining <= 0:
            raise TimeoutError("Timed out waiting for guacd instruction")
        sock.settimeout(min(remaining, 2.0))
        data = sock.recv(65536)
        if not data:
            raise ConnectionError("guacd closed connection during handshake")
        gbuf.feed(data.decode("utf-8", errors="replace"))


def build_rdp_connect_args(
    arg_names: list[str],
    *,
    hostname: str,
    port: int,
    username: str,
    password: str,
    width: int = 1280,
    height: int = 720,
    dpi: int = 96,
    view_only: bool = False,
) -> list[str]:
    """Map labwatch RDP parameters onto guacd's `args` positional list."""
    values: dict[str, str] = {
        "hostname": str(hostname),
        "port": str(int(port)),
        "username": str(username),
        "password": str(password),
        "ignore-cert": "true",
        "security": "nla",
        "enable-wallpaper": "false",
        "enable-theming": "false",
        "enable-font-smoothing": "true",
        "enable-full-window-drag": "false",
        "enable-desktop-composition": "false",
        "enable-menu-animations": "false",
        "disable-audio": "true",
        "disable-copy": "false",
        "disable-paste": "false",
        "color-depth": "32",
        "width": str(int(width)),
        "height": str(int(height)),
        "dpi": str(int(dpi)),
        "resize-method": "display-update",
        "read-only": "true" if view_only else "false",
    }
    return [values.get(name, "") for name in arg_names]


def handshake_guacd_rdp(
    guac_sock: socket.socket,
    *,
    hostname: str,
    port: int = DEFAULT_RDP_PORT,
    username: str,
    password: str,
    width: int = 1280,
    height: int = 720,
    dpi: int = 96,
    view_only: bool = False,
    wait_sec: float = 12.0,
) -> tuple[str, GuacBuffer]:
    """Execute guacd `select -> args -> connect -> ready` handshake for RDP.

    Returns (connection_id, leftover_guac_buffer).
    """
    gbuf = GuacBuffer()
    deadline = time.time() + max(1.0, wait_sec)

    guac_sock.sendall(encode_instruction("select", "rdp").encode("utf-8"))
    args_inst = _read_instruction(guac_sock, gbuf, deadline=deadline)
    if not args_inst or args_inst[0] != "args":
        raise OSError(f"Unexpected guacd reply to select: {args_inst[:2] if args_inst else []}")

    arg_names = args_inst[1:]
    connect_vals = build_rdp_connect_args(
        arg_names,
        hostname=hostname,
        port=port,
        username=username,
        password=password,
        width=width,
        height=height,
        dpi=dpi,
        view_only=view_only,
    )

    init_msgs = (
        encode_instruction("size", str(int(width)), str(int(height)), str(int(dpi)))
        + encode_instruction("audio")
        + encode_instruction("video")
        + encode_instruction("image", "image/png", "image/jpeg", "image/webp")
        + encode_instruction("connect", *connect_vals)
    )
    guac_sock.sendall(init_msgs.encode("utf-8"))

    while True:
        reply = _read_instruction(guac_sock, gbuf, deadline=deadline)
        if not reply:
            continue
        op = reply[0]
        if op == "ready":
            conn_id = reply[1] if len(reply) > 1 else ""
            return conn_id, gbuf
        if op == "error":
            msg = reply[1] if len(reply) > 1 else "guacd_error"
            code = reply[2] if len(reply) > 2 else ""
            raise OSError(f"guacd error ({code}): {msg}")
        if op == "nop":
            guac_sock.sendall(encode_instruction("nop").encode("utf-8"))


def bridge_websocket_to_guacd(
    client_sock: socket.socket,
    guac_sock: socket.socket,
    *,
    connection_id: str = "",
    initial_buf: GuacBuffer | None = None,
    on_activity: Callable[[], bool] | None = None,
) -> None:
    """Bidirectional RFC 6455 text WebSocket <-> guacd TCP proxy loop (TLS-buffer safe)."""
    client_sock.setblocking(True)
    guac_sock.setblocking(True)
    gbuf = initial_buf or GuacBuffer()
    last_touch = time.time()

    try:
        # Notify Guacamole.WebSocketTunnel of assigned internal tunnel UUID
        if connection_id:
            tunnel_msg = encode_instruction("", connection_id).encode("utf-8")
            client_sock.sendall(encode_ws_frame(tunnel_msg, opcode=0x1))
        leftover = gbuf.drain_raw_complete()
        if leftover:
            client_sock.sendall(encode_ws_frame(leftover.encode("utf-8"), opcode=0x1))

        while True:
            client_pending = getattr(client_sock, "pending", lambda: 0)() > 0
            if client_pending:
                readable = [client_sock]
                errored: list[socket.socket] = []
            else:
                readable, _, errored = select.select([client_sock, guac_sock], [], [client_sock, guac_sock], 2.0)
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
                        guac_sock.sendall(encode_instruction("disconnect").encode("utf-8"))
                        client_sock.sendall(encode_ws_frame(b"", opcode=0x8))
                    except OSError:
                        pass
                    break
                if opcode == 0x9:  # Ping -> Pong
                    client_sock.sendall(encode_ws_frame(payload, opcode=0xA))
                    continue
                if opcode in (0x1, 0x2, 0x0) and payload:
                    # Handle guacamole-common-js internal tunnel ping (opcode "") locally
                    if payload.startswith(b"0.,4.ping,"):
                        try:
                            client_sock.sendall(encode_ws_frame(payload, opcode=0x1))
                        except OSError:
                            pass
                        continue
                    guac_sock.sendall(payload)

            if guac_sock in readable:
                data = guac_sock.recv(65536)
                if not data:
                    try:
                        client_sock.sendall(encode_ws_frame(b"", opcode=0x8))
                    except OSError:
                        pass
                    break
                gbuf.feed(data.decode("utf-8", errors="replace"))
                complete = gbuf.drain_raw_complete()
                if complete:
                    client_sock.sendall(encode_ws_frame(complete.encode("utf-8"), opcode=0x1))
    except OSError:
        pass
    finally:
        try:
            guac_sock.close()
        except OSError:
            pass
