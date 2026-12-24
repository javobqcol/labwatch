# SPDX-License-Identifier: GPL-3.0-or-later
"""Contract v1 non-destructive workstation hooks for labwatch.

Integrates exclusively via linux-ad-gpo *.d/ extension hooks:
  1. XDG layer:       /run/labwatch/xdg/$USER/kdeglobals (registered in xdg-layers.d/20-labwatch.conf)
  2. Browsers:        Chrome/Chromium/Brave/Edge 20-labwatch.json + firefox-policies.d/20-labwatch.json
  3. Exec guards:     /run/linux-ad-gpo/guards/$USER/konsole.labwatch (never touches *.core)
  4. Polkit USB:      /run/labwatch/state.json consumed by 20-labwatch-usb.rules
  5. Core inventory:  /run/linux-ad-gpo/inventory.d/labwatch.json
"""

from __future__ import annotations

import json
import os
import pwd
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from . import AGENT_VERSION
from .config import ClientConfig, is_spanish_locale

EXAM_BROWSER_PROCS: tuple[str, ...] = (
    "firefox",
    "firefox-esr",
    "firefox-bin",
    "librewolf",
    "chrome",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "brave",
    "brave-browser",
    "msedge",
    "microsoft-edge",
)
EXAM_CLOSE_DELAY_SEC = 2.0


def _write_atomic(path: Path, text: str, mode: int = 0o644) -> bool:
    old = path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else None
    if old == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    return True


def _to_firefox_pattern(entry: str) -> str:
    t = str(entry or "").strip()
    if t == "*":
        return "<all_urls>"
    if "://" in t:
        return t.rstrip("/") + "/*" if t.count("/") < 3 else t
    dom = t.lstrip("*.").strip("/")
    return f"*://*.{dom}/*"


def build_labwatch_browser_policies(mode: str, allowlist: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build (chrome_20_policy, firefox_20_policy) for normal / exam / attention."""
    m = str(mode or "normal").lower()
    if m == "exam":
        clean_allow = [str(u).strip() for u in (allowlist or []) if str(u).strip()]
        chrome = {
            "URLBlocklist": ["*"],
            "URLAllowlist": clean_allow,
            "IncognitoModeAvailability": 1,
            "DeveloperToolsAvailability": 2,
            "ExtensionInstallBlocklist": ["*"],
        }
        ff: dict[str, Any] = {
            "DisablePrivateBrowsing": True,
            "DisableDeveloperTools": True,
            "WebsiteFilter": {
                "Block": ["<all_urls>"],
                "Exceptions": [_to_firefox_pattern(u) for u in clean_allow],
            },
        }
        return chrome, ff

    if m == "attention":
        return (
            {"URLBlocklist": ["*"], "IncognitoModeAvailability": 1},
            {"DisablePrivateBrowsing": True, "WebsiteFilter": {"Block": ["<all_urls>"]}},
        )

    return {}, {}


def _read_prev_mode(state_file: Path) -> str:
    if not state_file.is_file():
        return ""
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        return str(data.get("mode") or "").strip().lower()
    except Exception:
        return ""


def close_user_browsers_for_exam(active_user: str, *, delay_sec: float = EXAM_CLOSE_DELAY_SEC) -> list[str]:
    """Notify the active user and gracefully SIGTERM running browsers once on -> exam transition."""
    if not active_user or active_user in ("root", "sddm", "plasmalogin"):
        return []
    try:
        pw = pwd.getpwnam(active_user)
        uid, gid = pw.pw_uid, pw.pw_gid
    except KeyError:
        return []

    pgrep_bin = shutil.which("pgrep")
    pkill_bin = shutil.which("pkill")
    if not pgrep_bin or not pkill_bin:
        return []

    running: list[str] = []
    for proc in EXAM_BROWSER_PROCS:
        res = subprocess.run(
            [pgrep_bin, "-u", str(uid), "-x", proc],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )
        if res.returncode == 0:
            running.append(proc)

    if not running:
        return []

    notify_bin = shutil.which("notify-send")
    bus_path = Path(f"/run/user/{uid}/bus")
    if notify_bin and bus_path.exists():
        env = {
            **os.environ,
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={bus_path}",
            "XDG_RUNTIME_DIR": f"/run/user/{uid}",
        }
        kwargs: dict[str, Any] = {
            "env": env,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "timeout": 4,
            "check": False,
        }
        if os.geteuid() == 0:
            kwargs["user"] = uid
            kwargs["group"] = gid
        try:
            if is_spanish_locale():
                title, body = "Modo Examen", "Cerrando navegadores abiertos para aplicar las restricciones de examen."
            else:
                title, body = "Exam Mode", "Closing open browsers to apply exam restrictions."
            subprocess.run(
                [notify_bin, "--app-name=LabWatch", "--urgency=critical", title, body],
                **kwargs,
            )
        except Exception:
            pass

    if delay_sec > 0:
        time.sleep(delay_sec)

    for proc in running:
        subprocess.run(
            [pkill_bin, "-TERM", "-u", str(uid), "-x", proc],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )
    return running


def apply_system_hooks(
    config: ClientConfig,
    *,
    policy: dict[str, Any],
    active_user: str = "",
    active_gid: int = 0,
) -> dict[str, Any]:
    """Apply all 5 Contract v1 hooks idempotently without mutating core-owned files."""
    prev_mode = _read_prev_mode(config.state_file)
    mode = str(policy.get("mode") or "normal").lower()
    allowlist = policy.get("exam_allowlist") if isinstance(policy.get("exam_allowlist"), list) else []
    restricted = mode in ("exam", "attention")

    # Hook #1: XDG overlay under /run/labwatch/xdg/$USER (higher priority than 50-core.conf)
    if active_user and active_user not in ("root", "sddm", "plasmalogin"):
        udir = config.xdg_base / active_user
        kdeg = udir / "kdeglobals"
        if restricted:
            udir.mkdir(parents=True, exist_ok=True)
            os.chmod(udir, 0o755)
            txt = (
                "[KDE Action Restrictions]\n"
                "action/shell_access[$i]=false\n"
                "shell_access[$i]=false\n"
                "action/run_command[$i]=false\n"
                "run_command[$i]=false\n"
                "action/switch_user[$i]=false\n"
                "action/start_new_session[$i]=false\n"
            )
            _write_atomic(kdeg, txt, mode=0o644)
        else:
            kdeg.unlink(missing_ok=True)

        # Hook #3: Non-destructive execution guard (/run/linux-ad-gpo/guards/$USER/konsole.labwatch)
        guard_file = config.core_guards_base / active_user / "konsole.labwatch"
        if restricted:
            guard_file.parent.mkdir(parents=True, exist_ok=True)
            msg = "Terminal is disabled during Exam Mode." if mode == "exam" else "Workstation is in Attention Mode."
            _write_atomic(guard_file, msg + "\n", mode=0o644)
        else:
            guard_file.unlink(missing_ok=True)

    # Hook #2: Managed browser overrides (20-labwatch.json + Firefox drop-in merge)
    chrome_pol, ff_pol = build_labwatch_browser_policies(mode, allowlist)
    chrome_txt = json.dumps(chrome_pol, indent=2, ensure_ascii=False) + "\n"
    for cdir in config.chrome_policy_dirs:
        p = Path(cdir)
        if p.is_dir():
            _write_atomic(p / "20-labwatch.json", chrome_txt, mode=0o644)

    ff_dropin = config.core_firefox_dropin_dir / "20-labwatch.json"
    ff_txt = json.dumps(ff_pol, indent=2, ensure_ascii=False) + "\n"
    ff_changed = _write_atomic(ff_dropin, ff_txt, mode=0o644)
    if ff_changed and os.path.isfile(config.merge_firefox_bin):
        subprocess.run([config.merge_firefox_bin], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)

    # Hook #4 + session state: /run/labwatch/state.json (read by Polkit 20-labwatch-usb.rules & session agent)
    state_payload = {
        "room_id": str(policy.get("room_id") or "default"),
        "room_name": str(policy.get("room_name") or ""),
        "mode": mode,
        "mute_speakers": bool(policy.get("mute_speakers", False)),
        "message": str(policy.get("message") or ""),
        "focus": bool(policy.get("focus", False)),
        "updated_at": str(policy.get("updated_at") or ""),
    }
    _write_atomic(config.state_file, json.dumps(state_payload, indent=2, ensure_ascii=False) + "\n", mode=0o644)

    # Hook #5: Core inventory snippet (/run/linux-ad-gpo/inventory.d/labwatch.json)
    inv_snippet = {
        "version": AGENT_VERSION,
        "room_id": state_payload["room_id"],
        "room_name": state_payload["room_name"],
        "mode": mode,
    }
    _write_atomic(
        config.core_inventory_dropin_dir / "labwatch.json",
        json.dumps(inv_snippet, indent=2, ensure_ascii=False) + "\n",
        mode=0o644,
    )

    # Strictly once on transition into exam mode (never loop on exam -> exam, never kill on exam -> normal).
    if prev_mode != "exam" and mode == "exam" and active_user:
        close_user_browsers_for_exam(active_user)

    return state_payload
