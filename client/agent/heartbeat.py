# SPDX-License-Identifier: GPL-3.0-or-later
"""System-level heartbeat, Contract v1 hook applicator, Polkit USB helper, and remote poweroff."""

from __future__ import annotations

import argparse
import json
import pwd
import subprocess
import time
from pathlib import Path

from . import AGENT_VERSION
from .api_client import LabwatchApiClient
from .config import ClientConfig
from .hooks import apply_system_hooks


def detect_active_session() -> tuple[str, int, int]:
    """Return (username, uid, gid) of active graphical user, or ('', 0, 0)."""
    try:
        out = subprocess.check_output(
            ["loginctl", "list-sessions", "--no-legend"],
            text=True, stderr=subprocess.DEVNULL, timeout=3,
        )
    except Exception:
        return "", 0, 0

    fallback = ("", 0, 0)
    for line in out.splitlines():
        parts = line.split()
        if not parts or not parts[0].isdigit():
            continue
        sid = parts[0]
        try:
            u = subprocess.check_output(["loginctl", "show-session", sid, "-p", "Name", "--value"], text=True, stderr=subprocess.DEVNULL, timeout=2).strip()
            uid = int(subprocess.check_output(["loginctl", "show-session", sid, "-p", "User", "--value"], text=True, stderr=subprocess.DEVNULL, timeout=2).strip())
            active = subprocess.check_output(["loginctl", "show-session", sid, "-p", "Active", "--value"], text=True, stderr=subprocess.DEVNULL, timeout=2).strip()
        except Exception:
            continue
        if not u or u in ("sddm", "plasmalogin", "root") or uid < 1000:
            continue
        try:
            gid = pwd.getpwnam(u).pw_gid
        except KeyError:
            gid = uid
        if active == "yes" and uid >= 10000:
            return u, uid, gid
        if not fallback[0]:
            fallback = (u, uid, gid)
    return fallback


def run_check_usb(config: ClientConfig) -> int:
    """Polkit helper for 20-labwatch-usb.rules: exit 1 during exam/attention, else 0 (delegate)."""
    st_file = config.state_file
    if not st_file.is_file():
        return 0
    try:
        data = json.loads(st_file.read_text(encoding="utf-8"))
        return 1 if str(data.get("mode") or "normal").lower() in ("exam", "attention") else 0
    except Exception:
        return 0


def _upload_staged_screen_if_fresh(client: LabwatchApiClient, host: str, uid: int, *, max_age_sec: float = 15.0) -> float:
    """Upload staged JPEG from /run/user/<uid>/labwatch-screen.jpg if fresh. Returns mtime uploaded."""
    if uid < 1000:
        return 0.0
    staged = Path(f"/run/user/{uid}/labwatch-screen.jpg")
    if not staged.is_file() or staged.is_symlink():
        return 0.0
    try:
        st = staged.stat()
        if (time.time() - st.st_mtime) > max_age_sec or st.st_size <= 0:
            return 0.0
        blob = staged.read_bytes()
        if blob.startswith(b"\xff\xd8\xff") and client.upload_screen(host, blob):
            return st.st_mtime
    except OSError:
        return 0.0
    return 0.0


def run_heartbeat_tick(config: ClientConfig) -> int:
    host = config.hostname_short
    user, uid, gid = detect_active_session()
    client = LabwatchApiClient(config)
    policy = client.fetch_policy(host)

    mode = "normal"
    focus = False
    if policy:
        mode = str(policy.get("mode") or "normal").lower()
        focus = bool(policy.get("focus", False))
        apply_system_hooks(config, policy=policy, active_user=user, active_gid=gid)
        if policy.get("poweroff") is True:
            client.send_heartbeat({
                "host": host,
                "active_user": user,
                "session_state": "poweroff",
                "mode": mode,
                "agent_version": AGENT_VERSION,
                "ack_poweroff": True,
            })
            subprocess.run(["systemctl", "poweroff"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            return 0

    client.send_heartbeat({
        "host": host,
        "active_user": user,
        "session_state": "active" if user else "sddm",
        "mode": mode,
        "agent_version": AGENT_VERSION,
    })

    # Upload fresh staged screenshot (single shot normally, or 1s burst while teacher zoomed this host)
    last_mt = _upload_staged_screen_if_fresh(client, host, uid)
    if focus and uid >= 1000:
        for _ in range(3):
            time.sleep(0.95)
            staged = Path(f"/run/user/{uid}/labwatch-screen.jpg")
            try:
                mt = staged.stat().st_mtime if staged.is_file() else 0.0
            except OSError:
                mt = 0.0
            if mt > last_mt:
                last_mt = _upload_staged_screen_if_fresh(client, host, uid) or last_mt
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="labwatch system heartbeat & Contract v1 hook daemon")
    parser.add_argument("--config", default=None, help="Path to /etc/labwatch/agent.conf")
    parser.add_argument("--check-usb", action="store_true", help="Exit 1 if exam/attention blocks USB")
    args = parser.parse_args()

    cfg = ClientConfig.from_file(args.config)
    if args.check_usb:
        return run_check_usb(cfg)
    return run_heartbeat_tick(cfg)


if __name__ == "__main__":
    raise SystemExit(main())
