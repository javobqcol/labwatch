# SPDX-License-Identifier: GPL-3.0-or-later
"""On-demand KDE Plasma 6 Wayland/X11 VNC session controller via krfb + XDG PermissionStore.

Runs inside the graphical user session (never mutates ~/.config/krfbrc):
  - Ephemeral config lives in $XDG_RUNTIME_DIR/labwatch-vnc/krfbrc (mode 0600)
  - Pre-authorizes ONLY 'org.kde.krfb' via org.freedesktop.impl.portal.PermissionStore
  - Launches via systemd-run --user --unit=app-org.kde.krfb@labwatch so xdg-desktop-portal
    identifies app_id='org.kde.krfb' without any interactive prompt or wildcard '' grant
  - Stops the transient unit and wipes ephemeral config immediately when session ends
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .config import is_spanish_locale

UNIT_NAME = "app-org.kde.krfb@labwatch.service"
REMOTE_DIRECTIVE_FILE = "labwatch-remote.json"
DISPLAY_META_FILE = "labwatch-display.json"


def kde_obscure_password(password: str) -> str:
    """Encode password with KDE's KStringHandler::obscure algorithm (used by krfb when noWallet=true)."""
    return "".join(c if ord(c) < 0x21 else chr(0x1001F - ord(c)) for c in str(password or ""))


def build_krfbrc(*, port: int, password: str, allow_control: bool = True, wayland: bool = True) -> str:
    """Build ephemeral krfbrc content for unattended, prompt-free, KWallet-free VNC."""
    pw_obs = kde_obscure_password(password)
    fb_plugin = "pw" if wayland else "xcb"
    return (
        "[MainWindow]\n"
        "startMinimized=true\n\n"
        "[TCP]\n"
        "useDefaultPort=false\n"
        f"port={int(port)}\n"
        "listenIPv6=false\n"
        "publishService=false\n\n"
        "[Security]\n"
        "noWallet=true\n"
        f"allowDesktopControl={'true' if allow_control else 'false'}\n"
        "allowUnattendedAccess=true\n"
        f"unattendedPassword={pw_obs}\n"
        f"desktopPassword={pw_obs}\n\n"
        "[FrameBuffer]\n"
        f"preferredFrameBufferPlugin={fb_plugin}\n"
    )


def preauthorize_krfb_portal() -> bool:
    """Grant persistent XDG Portal remote-desktop permission strictly to org.kde.krfb (Plasma 6.3+)."""
    if shutil.which("gdbus"):
        res = subprocess.run(
            [
                "gdbus", "call", "--session",
                "--dest", "org.freedesktop.impl.portal.PermissionStore",
                "--object-path", "/org/freedesktop/impl/portal/PermissionStore",
                "--method", "org.freedesktop.impl.portal.PermissionStore.SetPermission",
                "kde-authorized", "true", "remote-desktop", "org.kde.krfb", "['yes']",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, check=False,
        )
        if res.returncode == 0:
            return True
    if shutil.which("flatpak"):
        res = subprocess.run(
            ["flatpak", "permission-set", "kde-authorized", "remote-desktop", "org.kde.krfb", "yes"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, check=False,
        )
        return res.returncode == 0
    return False


def _unit_is_active() -> bool:
    res = subprocess.run(
        ["systemctl", "--user", "is-active", "--quiet", UNIT_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
    )
    return res.returncode == 0


def stop_remote_vnc(runtime_dir: Path) -> None:
    """Stop transient krfb unit and wipe ephemeral config directory."""
    subprocess.run(
        ["systemctl", "--user", "stop", UNIT_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
    )
    subprocess.run(
        ["systemctl", "--user", "reset-failed", UNIT_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
    )
    vnc_dir = runtime_dir / "labwatch-vnc"
    if vnc_dir.is_dir():
        shutil.rmtree(vnc_dir, ignore_errors=True)


def _detect_wayland_display(runtime_dir: Path) -> str:
    env_wd = os.environ.get("WAYLAND_DISPLAY", "").strip()
    if env_wd and (runtime_dir / env_wd).exists():
        return env_wd
    for entry in sorted(runtime_dir.glob("wayland-*")):
        if not entry.name.endswith(".lock"):
            return entry.name
    return ""


def parse_kscreen_scale(raw_json: str) -> float:
    """Extract primary enabled output scale from `kscreen-doctor -j` JSON output."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return 1.0
    outputs = data.get("outputs") if isinstance(data, dict) else None
    if not isinstance(outputs, list):
        return 1.0
    enabled = [o for o in outputs if isinstance(o, dict) and o.get("enabled")]
    if not enabled:
        return 1.0
    enabled.sort(key=lambda o: int(o.get("priority", 99)))
    try:
        scale = float(enabled[0].get("scale", 1.0))
    except (TypeError, ValueError):
        return 1.0
    return round(scale, 4) if 0.5 <= scale <= 4.0 else 1.0


def detect_wayland_display_scale(runtime_dir: Path) -> float:
    """Return active KDE Wayland display scale (e.g. 1.2, 1.5, 2.0), or 1.0 on X11/unknown."""
    if not _detect_wayland_display(runtime_dir) or not shutil.which("kscreen-doctor"):
        return 1.0
    try:
        res = subprocess.run(
            ["kscreen-doctor", "-j"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        if res.returncode == 0 and res.stdout:
            return parse_kscreen_scale(res.stdout)
    except Exception:
        pass
    return 1.0


def write_display_meta(runtime_dir: Path) -> float:
    """Stage Wayland display scale in XDG_RUNTIME_DIR/labwatch-display.json for heartbeat reporting."""
    scale = detect_wayland_display_scale(runtime_dir)
    target = runtime_dir / DISPLAY_META_FILE
    payload = json.dumps({"display_scale": scale}) + "\n"
    try:
        old = target.read_text(encoding="utf-8", errors="ignore") if target.is_file() else ""
        if old != payload:
            tmp = runtime_dir / f".{DISPLAY_META_FILE}.{os.getpid()}.tmp"
            tmp.write_text(payload, encoding="utf-8")
            os.chmod(tmp, 0o644)
            os.replace(tmp, target)
    except OSError:
        pass
    return scale


def read_remote_directive(runtime_dir: Path) -> dict[str, Any]:
    path = runtime_dir / REMOTE_DIRECTIVE_FILE
    if not path.is_file() or path.is_symlink():
        return {"active": False}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"active": False}
    except Exception:
        return {"active": False}


def _notify_remote(title: str, body: str) -> None:
    """Best-effort desktop notification for remote assistance transparency."""
    notify = shutil.which("notify-send")
    if not notify:
        return
    try:
        subprocess.run(
            [notify, "--app-name=LabWatch", "--urgency=normal", title, body],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )
    except Exception:
        pass


def sync_remote_vnc(runtime_dir: Path) -> bool:
    """Reconcile running krfb transient service with the root-written remote directive.

    Returns True when a remote session is active, False otherwise.
    """
    directive = read_remote_directive(runtime_dir)
    vnc_dir = runtime_dir / "labwatch-vnc"
    ticket_file = vnc_dir / "ticket.id"

    if not directive.get("active"):
        if vnc_dir.exists() or _unit_is_active():
            stop_remote_vnc(runtime_dir)
            if is_spanish_locale():
                _notify_remote("Asistencia Remota", "La sesión de asistencia remota finalizó.")
            else:
                _notify_remote("Remote Assistance", "Remote assistance session ended.")
        return False

    ticket_id = str(directive.get("ticket_id") or "").strip()
    password = str(directive.get("password") or "")
    port = int(directive.get("port") or 5920)
    allow_control = not bool(directive.get("view_only", False))

    if not ticket_id or not password or not shutil.which("krfb") or not shutil.which("systemd-run"):
        return False

    cur_ticket = ticket_file.read_text(encoding="utf-8").strip() if ticket_file.is_file() else ""
    if cur_ticket == ticket_id and _unit_is_active():
        return True

    # Start or restart transient krfb with fresh ephemeral config and credentials
    stop_remote_vnc(runtime_dir)
    vnc_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(vnc_dir, 0o700)

    wdisp = _detect_wayland_display(runtime_dir)
    rc_path = vnc_dir / "krfbrc"
    rc_path.write_text(
        build_krfbrc(port=port, password=password, allow_control=allow_control, wayland=bool(wdisp)),
        encoding="utf-8",
    )
    os.chmod(rc_path, 0o600)
    ticket_file.write_text(ticket_id + "\n", encoding="utf-8")
    os.chmod(ticket_file, 0o600)

    if wdisp:
        preauthorize_krfb_portal()

    krfb_bin = shutil.which("krfb") or "/usr/bin/krfb"
    cmd = [
        "systemd-run", "--user",
        f"--unit={UNIT_NAME}",
        f"--setenv=XDG_CONFIG_HOME={vnc_dir}",
    ]
    if wdisp:
        cmd.extend([f"--setenv=WAYLAND_DISPLAY={wdisp}", "--setenv=QT_QPA_PLATFORM=wayland"])
    cmd.extend([krfb_bin, "--nodialog"])

    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8, check=False)
    if res.returncode == 0:
        if is_spanish_locale():
            mode_lbl = "interactiva" if allow_control else "solo vista"
            _notify_remote("Asistencia Remota", f"Un docente inició asistencia remota ({mode_lbl}).")
        else:
            mode_lbl = "interactive" if allow_control else "view only"
            _notify_remote("Remote Assistance", f"A teacher started remote assistance ({mode_lbl}).")
        return True
    return False
