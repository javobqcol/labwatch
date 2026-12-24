# SPDX-License-Identifier: GPL-3.0-or-later
"""Configuration loader for labwatch workstation agent."""

from __future__ import annotations

import locale
import os
import socket
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_AGENT_CONF = "/etc/labwatch/agent.conf"


def is_spanish_locale() -> bool:
    """Return True when the workstation/session locale is Spanish (else default English)."""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = (os.environ.get(var) or "").strip().lower()
        if val:
            return val.startswith("es")
    try:
        lang, _ = locale.getlocale()
        if lang:
            return str(lang).lower().startswith("es")
    except Exception:
        pass
    return False


def parse_kv_file(path: str | Path) -> dict[str, str]:
    out: dict[str, str] = {}
    p = Path(path)
    try:
        if not p.is_file():
            return out
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


@dataclass
class ClientConfig:
    server_url: str = "https://127.0.0.1:8443"
    ca_cert: str = "/etc/linux-ad-gpo/ca.pem"
    token_file: str = "/etc/labwatch/agent.token"
    run_dir: str = "/run/labwatch"
    core_run_dir: str = "/run/linux-ad-gpo"
    merge_firefox_bin: str = "/usr/local/bin/linux-ad-gpo-merge-firefox"
    chrome_policy_dirs: list[str] = field(
        default_factory=lambda: [
            "/etc/opt/chrome/policies/managed",
            "/etc/chromium/policies/managed",
            "/etc/brave/policies/managed",
            "/etc/opt/edge/policies/managed",
        ]
    )

    @property
    def hostname_short(self) -> str:
        try:
            raw = Path("/etc/hostname").read_text(encoding="utf-8").strip()
        except OSError:
            raw = socket.gethostname()
        return (raw.split(".", 1)[0] or "UNKNOWN").upper()

    @property
    def xdg_base(self) -> Path:
        return Path(self.run_dir) / "xdg"

    @property
    def state_file(self) -> Path:
        return Path(self.run_dir) / "state.json"

    @property
    def core_guards_base(self) -> Path:
        return Path(self.core_run_dir) / "guards"

    @property
    def core_firefox_dropin_dir(self) -> Path:
        return Path(self.core_run_dir) / "firefox-policies.d"

    @property
    def core_inventory_dropin_dir(self) -> Path:
        return Path(self.core_run_dir) / "inventory.d"

    @classmethod
    def from_file(cls, conf_path: str | Path | None = None) -> "ClientConfig":
        raw = parse_kv_file(conf_path or os.environ.get("LABWATCH_AGENT_CONF", DEFAULT_AGENT_CONF))
        return cls(
            server_url=raw.get("SERVER_URL", "https://127.0.0.1:8443").rstrip("/"),
            ca_cert=raw.get("CA_CERT", "/etc/linux-ad-gpo/ca.pem"),
            token_file=raw.get("TOKEN_FILE", "/etc/labwatch/agent.token"),
            run_dir=raw.get("RUN_DIR", "/run/labwatch"),
            core_run_dir=raw.get("CORE_RUN_DIR", "/run/linux-ad-gpo"),
            merge_firefox_bin=raw.get("MERGE_FIREFOX_BIN", "/usr/local/bin/linux-ad-gpo-merge-firefox"),
        )
