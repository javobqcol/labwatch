# SPDX-License-Identifier: GPL-3.0-or-later
"""SSD-safe RAM (tmpfs) screen thumbnail & live heartbeat store."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any

MAX_JPEG_BYTES = 512 * 1024
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")


def sanitize_host(raw: str) -> str:
    clean = str(raw or "").split(".", 1)[0].strip().upper()
    if not clean or not HOST_RE.match(clean):
        return ""
    return clean


class ScreenStore:
    """Stores live JPEG thumbnails in tmpfs and tracks per-host heartbeats in memory."""

    def __init__(self, screens_dir: str | Path, *, online_ttl_sec: float = 25.0) -> None:
        self.screens_dir = Path(screens_dir)
        self.online_ttl_sec = max(5.0, float(online_ttl_sec))
        self._lock = threading.RLock()
        self._heartbeats: dict[str, dict[str, Any]] = {}

    def save_screen(self, host: str, jpeg_bytes: bytes) -> bool:
        safe = sanitize_host(host)
        if not safe:
            return False
        if not jpeg_bytes or len(jpeg_bytes) > MAX_JPEG_BYTES:
            return False
        if not jpeg_bytes.startswith(b"\xff\xd8\xff"):
            return False

        self.screens_dir.mkdir(parents=True, exist_ok=True)
        dest = self.screens_dir / f"{safe}.jpg"
        tmp = self.screens_dir / f".{safe}.{os.getpid()}.{threading.get_ident()}.tmp"
        tmp.write_bytes(jpeg_bytes)
        os.chmod(tmp, 0o640)
        os.replace(tmp, dest)

        now = time.time()
        with self._lock:
            hb = self._heartbeats.setdefault(safe, {"host": safe})
            hb["last_screen_ts"] = now
            hb["last_seen_ts"] = now
        return True

    def read_screen(self, host: str) -> bytes | None:
        safe = sanitize_host(host)
        if not safe:
            return None
        path = self.screens_dir / f"{safe}.jpg"
        if not path.is_file():
            return None
        try:
            return path.read_bytes()
        except OSError:
            return None

    def record_heartbeat(
        self,
        host: str,
        *,
        ip: str = "",
        active_user: str = "",
        session_state: str = "sddm",
        mode: str = "normal",
        agent_version: str = "",
        display_scale: float = 1.0,
        remote_backend: str = "",
        remote_ticket_id: str = "",
    ) -> dict[str, Any]:
        safe = sanitize_host(host)
        if not safe:
            return {}
        try:
            scale = float(display_scale)
            scale = round(scale, 4) if 0.5 <= scale <= 4.0 else 1.0
        except (TypeError, ValueError):
            scale = 1.0
        now = time.time()
        clean_user = str(active_user or "").strip()
        clean_backend = str(remote_backend or "").strip().lower()[:32]
        eff_state = str(session_state or ("active" if clean_user else "sddm")).strip().lower()
        if not clean_user and eff_state != "offline":
            eff_state = "sddm"
        with self._lock:
            hb = self._heartbeats.setdefault(safe, {"host": safe})
            hb.update({
                "host": safe,
                "ip": ip or hb.get("ip", ""),
                "active_user": clean_user,
                "session_state": eff_state,
                "mode": mode or "normal",
                "agent_version": agent_version or hb.get("agent_version", ""),
                "display_scale": scale,
                "remote_backend": clean_backend or hb.get("remote_backend", ""),
                "remote_ticket_id": str(remote_ticket_id or "").strip()[:64],
                "last_seen_ts": now,
            })
            if not clean_user or eff_state == "sddm":
                hb["last_screen_ts"] = 0.0
                try:
                    (self.screens_dir / f"{safe}.jpg").unlink(missing_ok=True)
                except OSError:
                    pass
            return dict(hb)

    def get_host_status(self, host: str) -> dict[str, Any]:
        safe = sanitize_host(host)
        now = time.time()
        with self._lock:
            hb = dict(self._heartbeats.get(safe) or {})
        last_seen = float(hb.get("last_seen_ts") or 0.0)
        online = bool(last_seen and (now - last_seen) <= self.online_ttl_sec)
        active_user = str(hb.get("active_user") or "") if online else ""
        eff_state = "offline" if not online else str(hb.get("session_state") or ("active" if active_user else "sddm"))
        last_screen = float(hb.get("last_screen_ts") or 0.0)
        # With SHA-256 skip-if-unchanged on the client, an idle screen does not re-upload;
        # keep showing the last frame as long as the user session is online (logout unlinks it).
        has_screen = bool(
            safe
            and online
            and eff_state != "sddm"
            and active_user
            and last_screen > 0.0
            and (self.screens_dir / f"{safe}.jpg").is_file()
        )
        return {
            "online": online,
            "active_user": active_user,
            "session_state": eff_state,
            "reported_mode": str(hb.get("mode") or "normal"),
            "display_scale": float(hb.get("display_scale") or 1.0),
            "remote_backend": str(hb.get("remote_backend") or ""),
            "remote_ticket_id": str(hb.get("remote_ticket_id") or ""),
            "has_screen": has_screen,
            "last_seen_ts": int(last_seen) if last_seen else 0,
            "last_screen_ts": int(last_screen) if (has_screen and last_screen) else 0,
        }

    def list_known_hosts(self) -> list[str]:
        with self._lock:
            return sorted(self._heartbeats.keys())
