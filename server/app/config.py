# SPDX-License-Identifier: GPL-3.0-or-later
"""Configuration loader for labwatch-server (consumes linux-ad-gpo server.conf defaults)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CORE_CONF = "/etc/linux-ad-gpo/server.conf"
DEFAULT_LABWATCH_CONF = "/etc/labwatch/server.conf"
DEFAULT_ADMIN_GROUPS: tuple[str, ...] = ("domain admins", "labwatch-admins")
DEFAULT_TEACHER_GROUPS: tuple[str, ...] = ("teachers", "docentes", "labwatch-teachers")
GROUP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,63}$")


def parse_kv_file(path: str | Path) -> dict[str, str]:
    out: dict[str, str] = {}
    p = Path(path)
    try:
        if not p.is_file():
            return out
        content = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _split_csv(raw: str, default: list[str] | tuple[str, ...]) -> list[str]:
    vals = sanitize_group_list(raw)
    return vals if vals else list(default)


def sanitize_group_list(raw: Any) -> list[str]:
    """Normalize and validate an AD group list (accepts list[str] or CSV string)."""
    if isinstance(raw, list):
        tokens = [str(x).strip() for x in raw]
    elif isinstance(raw, str):
        tokens = [x.strip() for x in re.split(r"[\r\n,;]+", raw)]
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if not tok or not GROUP_NAME_RE.match(tok):
            continue
        low = tok.lower()
        if low not in seen:
            seen.add(low)
            out.append(low)
        if len(out) >= 50:
            break
    return out


def load_access_groups_override(state_dir: str | Path) -> dict[str, list[str]] | None:
    """Read portal-managed access-groups.json from state_dir if present."""
    path = Path(state_dir) / "access-groups.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        admins = sanitize_group_list(data.get("admin_groups"))
        teachers = sanitize_group_list(data.get("teacher_groups"))
        if not admins:
            return None
        return {"admin_groups": admins, "teacher_groups": teachers}
    except Exception:
        return None


def save_access_groups_override(state_dir: str | Path, admin_groups: list[str], teacher_groups: list[str]) -> Path:
    """Persist portal-managed admin_groups & teacher_groups atomically inside state_dir."""
    path = Path(state_dir) / "access-groups.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    payload = {
        "admin_groups": sanitize_group_list(admin_groups),
        "teacher_groups": sanitize_group_list(teacher_groups),
    }
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)
    return path


@dataclass
class LabwatchConfig:
    org_name: str = "Organization"
    domain: str = "ad.example.internal"
    realm: str = "AD.EXAMPLE.INTERNAL"
    dc_fqdn: str = "dc01.ad.example.internal"
    ldap_url: str = "ldaps://dc01.ad.example.internal:636"
    ldap_starttls: bool = False

    bind_host: str = "0.0.0.0"
    port: int = 8443
    tls_enabled: bool = True
    tls_cert: str = "/etc/labwatch/pki/server.crt"
    tls_key: str = "/etc/labwatch/pki/server.key"
    ca_cert: str = "/etc/linux-ad-gpo/pki/ca.pem"
    ldap_ca_cert: str = "/etc/labwatch/pki/samba-ca.pem"

    core_api_url: str = "https://127.0.0.1:8760"
    core_token_file: str = "/etc/labwatch/core-read.token"
    agent_token_file: str = "/etc/labwatch/agent.token"
    session_secret_file: str = "/etc/labwatch/session.secret"

    rooms_file: str = "/etc/labwatch/rooms.json"
    state_dir: str = "/var/lib/labwatch"
    screens_dir: str = "/run/labwatch/screens"
    audit_log: str = "/var/log/labwatch/audit.jsonl"
    portal_dir: str = str(Path(__file__).resolve().parent.parent / "portal")
    novnc_dir: str = "/usr/share/novnc"
    vnc_port: int = 5920
    rdp_port: int = 3389
    guacd_host: str = "127.0.0.1"
    guacd_port: int = 4822
    mediamtx_bin: str = "/usr/local/bin/mediamtx"
    mediamtx_url: str = "http://127.0.0.1:8889"

    admin_groups: list[str] = field(default_factory=lambda: list(DEFAULT_ADMIN_GROUPS))
    teacher_groups: list[str] = field(default_factory=lambda: list(DEFAULT_TEACHER_GROUPS))
    session_ttl_sec: int = 28800
    wol_broadcast: str = "255.255.255.255"

    @classmethod
    def from_files(
        cls,
        conf_path: str | Path | None = None,
        core_conf_path: str | Path | None = None,
    ) -> "LabwatchConfig":
        core_raw = parse_kv_file(core_conf_path or os.environ.get("LINUX_AD_GPO_CONF", DEFAULT_CORE_CONF))
        raw = parse_kv_file(conf_path or os.environ.get("LABWATCH_CONF", DEFAULT_LABWATCH_CONF))

        def get(key: str, default: str = "") -> str:
            return raw.get(key) or core_raw.get(key) or default

        domain = get("DOMAIN", "ad.example.internal").strip().lower()
        realm = get("REALM", domain.upper()).strip().upper()
        dc_host = get("DC_HOSTNAME", "dc01").strip().lower()
        dc_servers = get("DC_SERVERS", f"{dc_host}.{domain}").split()
        dc_fqdn = raw.get("DC_FQDN") or (dc_servers[0] if dc_servers else f"{dc_host}.{domain}")

        gpo_port = get("GPO_API_PORT", "8760")
        gpo_scheme = "http" if get("GPO_API_TLS", "1") == "0" else "https"
        default_core_url = f"{gpo_scheme}://127.0.0.1:{gpo_port}"

        state_dir = raw.get("STATE_DIR", "/var/lib/labwatch")
        admin_groups = _split_csv(raw.get("ADMIN_GROUPS", ""), DEFAULT_ADMIN_GROUPS)
        teacher_groups = _split_csv(raw.get("TEACHER_GROUPS", ""), DEFAULT_TEACHER_GROUPS)
        override = load_access_groups_override(state_dir)
        if override:
            admin_groups = override["admin_groups"]
            teacher_groups = override["teacher_groups"]

        return cls(
            org_name=get("ORG_NAME", "Organization"),
            domain=domain,
            realm=realm,
            dc_fqdn=dc_fqdn,
            ldap_url=raw.get("LDAP_URL", f"ldaps://{dc_fqdn}:636"),
            ldap_starttls=raw.get("LDAP_STARTTLS", "0") == "1",
            bind_host=raw.get("LABWATCH_BIND", "0.0.0.0"),
            port=int(raw.get("LABWATCH_PORT", "8443")),
            tls_enabled=raw.get("LABWATCH_TLS", "1") != "0",
            tls_cert=raw.get("TLS_CERT", "/etc/labwatch/pki/server.crt"),
            tls_key=raw.get("TLS_KEY", "/etc/labwatch/pki/server.key"),
            ca_cert=raw.get("CA_CERT", "/etc/linux-ad-gpo/pki/ca.pem"),
            ldap_ca_cert=raw.get("LDAP_CA_CERT", "/etc/labwatch/pki/samba-ca.pem"),
            core_api_url=raw.get("CORE_API_URL", default_core_url).rstrip("/"),
            core_token_file=raw.get("CORE_TOKEN_FILE", "/etc/labwatch/core-read.token"),
            agent_token_file=raw.get("AGENT_TOKEN_FILE", "/etc/labwatch/agent.token"),
            session_secret_file=raw.get("SESSION_SECRET_FILE", "/etc/labwatch/session.secret"),
            rooms_file=raw.get("ROOMS_FILE", "/etc/labwatch/rooms.json"),
            state_dir=state_dir,
            screens_dir=raw.get("SCREENS_DIR", "/run/labwatch/screens"),
            audit_log=raw.get("AUDIT_LOG", "/var/log/labwatch/audit.jsonl"),
            portal_dir=raw.get("PORTAL_DIR", str(Path(__file__).resolve().parent.parent / "portal")),
            novnc_dir=raw.get("NOVNC_DIR", "/usr/share/novnc"),
            vnc_port=int(raw.get("VNC_PORT", "5920")),
            rdp_port=int(raw.get("RDP_PORT", "3389")),
            guacd_host=raw.get("GUACD_HOST", "127.0.0.1").strip() or "127.0.0.1",
            guacd_port=int(raw.get("GUACD_PORT", "4822")),
            mediamtx_bin=raw.get("MEDIAMTX_BIN", "/usr/local/bin/mediamtx"),
            mediamtx_url=raw.get("MEDIAMTX_URL", "http://127.0.0.1:8889").rstrip("/"),
            admin_groups=admin_groups,
            teacher_groups=teacher_groups,
            session_ttl_sec=max(300, int(raw.get("SESSION_TTL_SEC", "28800"))),
            wol_broadcast=raw.get("WOL_BROADCAST", "255.255.255.255"),
        )
