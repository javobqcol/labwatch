# SPDX-License-Identifier: GPL-3.0-or-later
"""Graphical user-session agent for labwatch (screen capture, Focus Turbo-FPS, speaker mute, Attention overlay).

Hard Rule: labwatch-agent.service MUST NEVER have PartOf=graphical-session.target
(only labwatch-agent.timer has it) so Plasma 6 logout remains clean and instant.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .capture import capture_screen_jpeg
from .config import ClientConfig, is_spanish_locale
from .demo_view import sync_demo_view
from .remote_vnc import sync_remote_vnc, write_display_meta


def _read_state(config: ClientConfig) -> dict[str, Any]:
    if not config.state_file.is_file():
        return {"mode": "normal", "mute_speakers": False, "focus": False, "message": ""}
    try:
        data = json.loads(config.state_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_staged_screen(jpeg_bytes: bytes) -> bool:
    """Stage captured JPEG inside XDG_RUNTIME_DIR for root labwatch-heartbeat to upload.

    Skips rewriting when the frame SHA-256 is unchanged so idle student screens avoid
    redundant uploads over Wi-Fi. Returns True if staged, False if unchanged.
    """
    rt = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    if not rt.is_dir():
        return False
    digest = hashlib.sha256(jpeg_bytes).hexdigest()
    sha_file = rt / "labwatch-screen.sha256"
    target = rt / "labwatch-screen.jpg"
    try:
        if target.is_file() and sha_file.is_file() and sha_file.read_text(encoding="utf-8").strip() == digest:
            return False
    except OSError:
        pass
    tmp = rt / f".labwatch-screen.{os.getpid()}.tmp"
    tmp.write_bytes(jpeg_bytes)
    os.chmod(tmp, 0o644)
    os.replace(tmp, target)
    try:
        sha_file.write_text(digest + "\n", encoding="utf-8")
        os.chmod(sha_file, 0o644)
    except OSError:
        pass
    return True


def _apply_audio_mute(muted: bool) -> None:
    if shutil.which("wpctl"):
        subprocess.run(
            ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if muted else "0"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )
    elif shutil.which("pactl"):
        subprocess.run(
            ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if muted else "0"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )


ATTENTION_UNIT = "labwatch-attention.service"


def _sync_attention_overlay(config: ClientConfig, active: bool) -> None:
    """Launch/stop the fullscreen Attention overlay in its own systemd --user transient unit.

    Running directly via Popen inside Type=oneshot labwatch-agent.service causes systemd's
    default KillMode=control-group to SIGTERM the overlay every 4s when the tick finishes.
    """
    systemd_run = shutil.which("systemd-run")
    systemctl = shutil.which("systemctl")
    if systemd_run and systemctl:
        is_running = (
            subprocess.run(
                [systemctl, "--user", "is-active", "--quiet", ATTENTION_UNIT],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            ).returncode
            == 0
        )
        if active and not is_running:
            subprocess.run(
                [systemctl, "--user", "reset-failed", ATTENTION_UNIT],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            cmd = [
                systemd_run,
                "--user",
                f"--unit={ATTENTION_UNIT}",
                "--collect",
                "--quiet",
                "--property=PartOf=graphical-session.target",
                f"--setenv=PYTHONPATH={os.environ.get('PYTHONPATH') or '/usr/local/lib/labwatch'}",
            ]
            for env_k in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR"):
                if os.environ.get(env_k):
                    cmd.append(f"--setenv={env_k}={os.environ[env_k]}")
            cmd += [sys.executable, "-m", "agent.attention_ui", str(config.state_file)]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
        elif not active and is_running:
            subprocess.run(
                [systemctl, "--user", "stop", ATTENTION_UNIT],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        return

    # Fallback when systemd --user is absent
    pid_file = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "labwatch-attention.pid"
    running_pid = 0
    if pid_file.is_file():
        try:
            cand = int(pid_file.read_text(encoding="utf-8").strip())
            os.kill(cand, 0)
            running_pid = cand
        except Exception:
            pid_file.unlink(missing_ok=True)

    if active and not running_pid:
        proc = subprocess.Popen(
            [sys.executable, "-m", "agent.attention_ui", str(config.state_file)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        pid_file.write_text(str(proc.pid) + "\n", encoding="utf-8")
    elif not active and running_pid:
        try:
            os.kill(running_pid, 15)
        except OSError:
            pass
        pid_file.unlink(missing_ok=True)


def handle_broadcast_directive(rt_dir: Path) -> bool:
    """Execute a one-time room broadcast (notify-send message or xdg-open http(s) URL)."""
    src = rt_dir / "labwatch-broadcast.json"
    last_file = rt_dir / "labwatch-broadcast.last"
    if not src.is_file() or src.is_symlink():
        return False
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
        bid = str(data.get("id") or "").strip()
        kind = str(data.get("kind") or "").strip().lower()
        val = str(data.get("value") or "").strip()
    except Exception:
        return False
    if not bid or not val or kind not in ("message", "url"):
        return False
    prev_id = last_file.read_text(encoding="utf-8", errors="ignore").strip() if last_file.is_file() else ""
    if prev_id == bid:
        return False
    try:
        last_file.write_text(bid + "\n", encoding="utf-8")
        os.chmod(last_file, 0o600)
    except OSError:
        pass
    if kind == "message":
        notify = shutil.which("notify-send")
        if notify:
            title = "Mensaje del docente" if is_spanish_locale() else "Message from teacher"
            subprocess.run(
                [notify, "--app-name=LabWatch", "--urgency=normal", title, val],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, check=False,
            )
            return True
    elif kind == "url" and (val.startswith("http://") or val.startswith("https://")):
        opener = shutil.which("xdg-open")
        if opener:
            subprocess.Popen([opener, val], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return True
    return False


def run_session_tick(config: ClientConfig) -> int:
    state = _read_state(config)
    mode = str(state.get("mode") or "normal").lower()
    focus = bool(state.get("focus", False))
    rt = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")

    _apply_audio_mute(bool(state.get("mute_speakers", False)) or mode == "attention")
    _sync_attention_overlay(config, mode == "attention")
    if rt.is_dir():
        write_display_meta(rt)
        sync_remote_vnc(rt)
        sync_demo_view(rt, config.server_url)
        handle_broadcast_directive(rt)

    # Normal mode: 1 compact capture per timer tick (~4-5s).
    # Focus Turbo-FPS mode (teacher zoomed this host): capture 4 frames @ 1 FPS in HD!
    frames = 4 if focus else 1
    for i in range(frames):
        jpg = capture_screen_jpeg(focus=focus)
        if jpg:
            _write_staged_screen(jpg)
        if i + 1 < frames:
            time.sleep(0.9)
            if not _read_state(config).get("focus"):
                break
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="labwatch user session agent")
    parser.add_argument("--config", default=None, help="Path to /etc/labwatch/agent.conf")
    args = parser.parse_args()
    return run_session_tick(ClientConfig.from_file(args.config))


if __name__ == "__main__":
    raise SystemExit(main())
