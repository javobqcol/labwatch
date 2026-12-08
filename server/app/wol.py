# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure-Python Wake-on-LAN magic packet sender using MACs from linux-ad-gpo Core inventory."""

from __future__ import annotations

import re
import socket

MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")


def build_magic_packet(mac: str) -> bytes:
    clean = str(mac or "").strip()
    if not MAC_RE.match(clean):
        raise ValueError(f"Invalid MAC address: {mac!r}")
    octets = bytes.fromhex(clean.replace(":", "").replace("-", ""))
    return (b"\xff" * 6) + (octets * 16)


def send_wol(mac: str, broadcast: str = "255.255.255.255", port: int = 9) -> bool:
    packet = build_magic_packet(mac)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast or "255.255.255.255", int(port)))
    return True
