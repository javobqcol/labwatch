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

from .i18n_util import tr

UNIT_NAME = "app-org.kde.krfb@labwatch.service"
GRD_UNIT_NAME = "gnome-remote-desktop.service"
REMOTE_DIRECTIVE_FILE = "labwatch-remote.json"
DISPLAY_META_FILE = "labwatch-display.json"


def is_gnome_session() -> bool:
    """Return True when the active graphical session is GNOME."""
    desk = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
    return "gnome" in desk


def _grd_is_active() -> bool:
    res = subprocess.run(
        ["systemctl", "--user", "is-active", "--quiet", GRD_UNIT_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
    )
    return res.returncode == 0


def detect_grd_capabilities() -> tuple[bool, bool]:
    """Inspect `grdctl --help` (no D-Bus required) and return (has_vnc, has_rdp)."""
    grd = shutil.which("grdctl")
    if not grd:
        return False, False
    try:
        res = subprocess.run(
            [grd, "--help"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        out = (res.stdout or "") + "\n" + (res.stderr or "")
    except Exception:
        return False, False
    has_vnc = "\n  vnc " in out or "\n  vnc\t" in out or " - VNC subcommands:" in out
    has_rdp = "\n  rdp " in out or "\n  rdp\t" in out or " - RDP subcommands:" in out
    return has_vnc, has_rdp


def detect_remote_backend() -> str:
    """Return preferred remote backend id ('grd-vnc', 'grd-rdp', 'krfb', or '')."""
    if is_gnome_session():
        has_vnc, has_rdp = detect_grd_capabilities()
        if has_vnc:
            return "grd-vnc"
        if has_rdp:
            return "grd-rdp"
    if shutil.which("krfb"):
        return "krfb"
    return ""


def stop_gnome_remote_vnc(runtime_dir: Path) -> None:
    """Disable GNOME Remote Desktop VNC, clear ephemeral password, and stop daemon."""
    if shutil.which("grdctl"):
        for args in (["vnc", "disable"], ["vnc", "clear-password"]):
            subprocess.run(
                ["grdctl", *args],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, check=False,
            )
    subprocess.run(
        ["systemctl", "--user", "stop", GRD_UNIT_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
    )
    vnc_dir = runtime_dir / "labwatch-vnc"
    if vnc_dir.is_dir():
        shutil.rmtree(vnc_dir, ignore_errors=True)


def stop_gnome_remote_rdp(runtime_dir: Path) -> None:
    """Disable GNOME Remote Desktop RDP, clear ephemeral credentials, and stop daemon."""
    if shutil.which("grdctl"):
        for args in (["rdp", "disable"], ["rdp", "clear-credentials"]):
            subprocess.run(
                ["grdctl", *args],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, check=False,
            )
    subprocess.run(
        ["systemctl", "--user", "stop", GRD_UNIT_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
    )
    vnc_dir = runtime_dir / "labwatch-vnc"
    if vnc_dir.is_dir():
        shutil.rmtree(vnc_dir, ignore_errors=True)


def _generate_ephemeral_rdp_cert(vnc_dir: Path) -> tuple[Path, Path] | None:
    """Generate a short-lived self-signed TLS cert/key in 0700 runtime dir for grdctl RDP."""
    openssl = shutil.which("openssl")
    if not openssl:
        return None
    cert_path = vnc_dir / "rdp.crt"
    key_path = vnc_dir / "rdp.key"
    res = subprocess.run(
        [
            openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-days", "1", "-subj", "/CN=labwatch",
            "-keyout", str(key_path), "-out", str(cert_path),
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False,
    )
    if res.returncode != 0 or not cert_path.is_file() or not key_path.is_file():
        return None
    try:
        os.chmod(cert_path, 0o600)
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return cert_path, key_path


def _start_gnome_remote_rdp(
    runtime_dir: Path,
    *,
    port: int,
    username: str,
    password: str,
    allow_control: bool,
) -> bool:
    grd = shutil.which("grdctl")
    if not grd:
        return False
    vnc_dir = runtime_dir / "labwatch-vnc"
    certs = _generate_ephemeral_rdp_cert(vnc_dir)
    if certs is None:
        return False
    cert_path, key_path = certs
    view_flag = "disable-view-only" if allow_control else "enable-view-only"
    cmds = [
        [grd, "rdp", "set-port", str(int(port))],
        [grd, "rdp", "disable-port-negotiation"],
        [grd, "rdp", "set-tls-cert", str(cert_path)],
        [grd, "rdp", "set-tls-key", str(key_path)],
        [grd, "rdp", "set-auth-methods", "credentials"],
        [grd, "rdp", "set-credentials", username, password],
        [grd, "rdp", view_flag],
        [grd, "rdp", "enable"],
    ]
    for cmd in cmds:
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
        if res.returncode != 0:
            return False
    res_up = subprocess.run(
        ["systemctl", "--user", "restart", GRD_UNIT_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8, check=False,
    )
    return res_up.returncode == 0


def _start_gnome_remote_vnc(*, port: int, password: str, allow_control: bool) -> bool:
    grd = shutil.which("grdctl")
    if not grd:
        return False
    view_flag = "disable-view-only" if allow_control else "enable-view-only"
    cmds = [
        [grd, "vnc", "set-port", str(int(port))],
        [grd, "vnc", "disable-port-negotiation"],
        [grd, "vnc", "set-auth-method", "password"],
        [grd, "vnc", view_flag],
        [grd, "vnc", "set-password", password],
        [grd, "vnc", "enable"],
    ]
    for cmd in cmds:
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
        if res.returncode != 0:
            return False
    res_up = subprocess.run(
        ["systemctl", "--user", "restart", GRD_UNIT_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8, check=False,
    )
    return res_up.returncode == 0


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
    """Stage Wayland display scale & remote backend in XDG_RUNTIME_DIR/labwatch-display.json."""
    scale = detect_wayland_display_scale(runtime_dir)
    backend = detect_remote_backend()
    target = runtime_dir / DISPLAY_META_FILE
    payload = json.dumps({"display_scale": scale, "remote_backend": backend}) + "\n"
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
    use_gnome = is_gnome_session() and bool(shutil.which("grdctl"))

    if not directive.get("active"):
        if use_gnome:
            if vnc_dir.exists() or _grd_is_active():
                proto_file = vnc_dir / "protocol"
                last_proto = proto_file.read_text(encoding="utf-8").strip() if proto_file.is_file() else ""
                if last_proto == "rdp":
                    stop_gnome_remote_rdp(runtime_dir)
                else:
                    stop_gnome_remote_vnc(runtime_dir)
                _notify_remote(tr("remote_title"), tr("remote_ended"))
        elif vnc_dir.exists() or _unit_is_active():
            stop_remote_vnc(runtime_dir)
            _notify_remote(tr("remote_title"), tr("remote_ended"))
        return False

    protocol = str(directive.get("protocol") or "vnc").strip().lower()
    ticket_id = str(directive.get("ticket_id") or "").strip()
    username = str(directive.get("username") or "labwatch").strip() or "labwatch"
    password = str(directive.get("password") or "")
    port = int(directive.get("port") or (3389 if protocol == "rdp" else 5920))
    allow_control = not bool(directive.get("view_only", False))

    if use_gnome:
        if not ticket_id or not password:
            return False
        cur_ticket = ticket_file.read_text(encoding="utf-8").strip() if ticket_file.is_file() else ""
        if cur_ticket == ticket_id and _grd_is_active():
            return True
        if protocol == "rdp":
            stop_gnome_remote_rdp(runtime_dir)
        else:
            stop_gnome_remote_vnc(runtime_dir)
        vnc_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(vnc_dir, 0o700)
        (vnc_dir / "protocol").write_text(protocol + "\n", encoding="utf-8")
        os.chmod(vnc_dir / "protocol", 0o600)
        started = (
            _start_gnome_remote_rdp(runtime_dir, port=port, username=username, password=password, allow_control=allow_control)
            if protocol == "rdp"
            else _start_gnome_remote_vnc(port=port, password=password, allow_control=allow_control)
        )
        if started:
            ticket_file.write_text(ticket_id + "\n", encoding="utf-8")
            os.chmod(ticket_file, 0o600)
            mode_lbl = tr("remote_mode_interactive") if allow_control else tr("remote_mode_view_only")
            _notify_remote(tr("remote_title"), tr("remote_started", mode=mode_lbl))
            return True
        return False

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
        mode_lbl = tr("remote_mode_interactive") if allow_control else tr("remote_mode_view_only")
        _notify_remote(tr("remote_title"), tr("remote_started", mode=mode_lbl))
        return True
    return False
