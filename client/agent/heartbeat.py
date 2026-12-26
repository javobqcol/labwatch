# SPDX-License-Identifier: GPL-3.0-or-later
"""System-level heartbeat, Contract v1 hook applicator, Polkit USB helper, and remote poweroff."""

from __future__ import annotations

import argparse
import json
import os
import pwd
import subprocess
import time
from pathlib import Path
from typing import Any

from . import AGENT_VERSION
from .api_client import LabwatchApiClient
from .config import ClientConfig
from .demo_view import DEMO_DIRECTIVE_FILE
from .hooks import apply_system_hooks
from .remote_vnc import DISPLAY_META_FILE, REMOTE_DIRECTIVE_FILE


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


def _read_user_display_meta(uid: int) -> tuple[float, str]:
    if uid < 1000:
        return 1.0, ""
    p = Path(f"/run/user/{uid}") / DISPLAY_META_FILE
    if not p.is_file() or p.is_symlink():
        return 1.0, ""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        val = float(data.get("display_scale", 1.0))
        scale = round(val, 4) if 0.5 <= val <= 4.0 else 1.0
        backend = str(data.get("remote_backend") or "").strip().lower()
        return scale, backend
    except Exception:
        return 1.0, ""


def _read_user_remote_ticket(uid: int) -> str:
    if uid < 1000:
        return ""
    p = Path(f"/run/user/{uid}/labwatch-vnc/ticket.id")
    if not p.is_file() or p.is_symlink():
        return ""
    try:
        return p.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _read_user_display_scale(uid: int) -> float:
    return _read_user_display_meta(uid)[0]


def _sync_user_remote_directive(uid: int, gid: int, remote: dict[str, Any] | None) -> None:
    """Write or clear per-user 0600 remote directive in /run/user/<uid>/ and nudge session agent on change."""
    if uid < 1000:
        return
    rt_dir = Path(f"/run/user/{uid}")
    if not rt_dir.is_dir():
        return
    dest = rt_dir / REMOTE_DIRECTIVE_FILE
    active = bool(isinstance(remote, dict) and remote.get("active"))
    changed = False

    if active:
        proto = str(remote.get("protocol") or "vnc").strip().lower()
        payload = json.dumps({
            "active": True,
            "protocol": proto,
            "ticket_id": str(remote.get("ticket_id") or ""),
            "port": int(remote.get("port") or (3389 if proto == "rdp" else 5920)),
            "username": str(remote.get("username") or ""),
            "password": str(remote.get("password") or ""),
            "view_only": bool(remote.get("view_only", False)),
        }, ensure_ascii=False) + "\n"
        old = dest.read_text(encoding="utf-8", errors="ignore") if dest.is_file() and not dest.is_symlink() else ""
        if old != payload:
            tmp = rt_dir / f".{REMOTE_DIRECTIVE_FILE}.{os.getpid()}.tmp"
            tmp.write_text(payload, encoding="utf-8")
            os.chown(tmp, uid, gid)
            os.chmod(tmp, 0o600)
            os.replace(tmp, dest)
            changed = True
    else:
        if dest.exists() or dest.is_symlink():
            dest.unlink(missing_ok=True)
            changed = True

    if changed:
        # Trigger session agent immediately so krfb starts/stops in ~1s instead of waiting for 4s timer
        bus = rt_dir / "bus"
        if bus.exists():
            subprocess.run(
                ["systemctl", "--user", "-M", f"{uid}@.host", "start", "--no-block", "labwatch-agent.service"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
            )


def _sync_user_demo_directive(uid: int, gid: int, demo: dict[str, Any] | None) -> None:
    """Write or clear per-user 0600 Demo Mode directive in /run/user/<uid>/ and nudge session agent on change."""
    if uid < 1000:
        return
    rt_dir = Path(f"/run/user/{uid}")
    if not rt_dir.is_dir():
        return
    dest = rt_dir / DEMO_DIRECTIVE_FILE
    active = bool(isinstance(demo, dict) and demo.get("active"))
    changed = False

    if active:
        payload = json.dumps({
            "active": True,
            "stream": str(demo.get("stream") or ""),
            "view_token": str(demo.get("view_token") or ""),
            "started_by": str(demo.get("started_by") or ""),
        }, ensure_ascii=False) + "\n"
        old = dest.read_text(encoding="utf-8", errors="ignore") if dest.is_file() and not dest.is_symlink() else ""
        if old != payload:
            tmp = rt_dir / f".{DEMO_DIRECTIVE_FILE}.{os.getpid()}.tmp"
            tmp.write_text(payload, encoding="utf-8")
            os.chown(tmp, uid, gid)
            os.chmod(tmp, 0o600)
            os.replace(tmp, dest)
            changed = True
    else:
        if dest.exists() or dest.is_symlink():
            dest.unlink(missing_ok=True)
            changed = True

    if changed and (rt_dir / "bus").exists():
        subprocess.run(
            ["systemctl", "--user", "-M", f"{uid}@.host", "start", "--no-block", "labwatch-agent.service"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )


def _sync_user_broadcast_directive(uid: int, gid: int, broadcast: dict[str, Any] | None) -> None:
    """Write or clear per-user 0600 broadcast directive (message / open URL) and nudge session agent."""
    if uid < 1000:
        return
    rt_dir = Path(f"/run/user/{uid}")
    if not rt_dir.is_dir():
        return
    dest = rt_dir / "labwatch-broadcast.json"
    if not (isinstance(broadcast, dict) and broadcast.get("id") and broadcast.get("kind") in ("message", "url")):
        dest.unlink(missing_ok=True)
        return
    payload = json.dumps({
        "id": str(broadcast["id"]),
        "kind": str(broadcast["kind"]),
        "value": str(broadcast.get("value") or ""),
    }, ensure_ascii=False) + "\n"
    old = dest.read_text(encoding="utf-8", errors="ignore") if dest.is_file() and not dest.is_symlink() else ""
    if old != payload:
        tmp = rt_dir / f".labwatch-broadcast.{os.getpid()}.tmp"
        tmp.write_text(payload, encoding="utf-8")
        os.chown(tmp, uid, gid)
        os.chmod(tmp, 0o600)
        os.replace(tmp, dest)
        if (rt_dir / "bus").exists():
            subprocess.run(
                ["systemctl", "--user", "-M", f"{uid}@.host", "start", "--no-block", "labwatch-agent.service"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
            )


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
        _sync_user_remote_directive(uid, gid, policy.get("remote") if isinstance(policy.get("remote"), dict) else None)
        _sync_user_demo_directive(uid, gid, policy.get("demo") if isinstance(policy.get("demo"), dict) else None)
        _sync_user_broadcast_directive(uid, gid, policy.get("broadcast") if isinstance(policy.get("broadcast"), dict) else None)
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

    display_scale, remote_backend = _read_user_display_meta(uid)
    client.send_heartbeat({
        "host": host,
        "active_user": user,
        "session_state": "active" if user else "sddm",
        "mode": mode,
        "agent_version": AGENT_VERSION,
        "display_scale": display_scale,
        "remote_backend": remote_backend,
        "remote_ticket_id": _read_user_remote_ticket(uid),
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
