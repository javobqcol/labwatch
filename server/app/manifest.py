# SPDX-License-Identifier: GPL-3.0-or-later
"""Contract v1 extension manifest builder for labwatch (including gpo-wizard presets)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app import CONTRACT_VERSION, LABWATCH_VERSION

MANIFEST_VERSION = LABWATCH_VERSION

# Classroom-specific GPO presets injected into linux-ad-gpo's optional gpo-wizard Cockpit addon.
# All rule keys strictly conform to linux-ad-gpo Contract v1 / gpo-wizard ALLOWED_WIZARD_RULE_KEYS.
WIZARD_PRESETS: list[dict[str, Any]] = [
    {
        "id": "classroom-students",
        "scope": "user",
        "label": {
            "en": "Classroom Students",
            "es": "Estudiantes de Aula",
        },
        "description": {
            "en": "Managed student desktop: lock panels, hide Discover & Settings, block terminal/USB/incognito/extensions/profiles, enforce SafeSearch & AD DNS (no DoH), and clean Downloads on login.",
            "es": "Escritorio gestionado para estudiantes: bloquea paneles, oculta Discover y Preferencias, bloquea terminal, USB, incógnito, extensiones y perfiles, activa SafeSearch y DNS de AD (sin DoH) y limpia Descargas al iniciar sesión.",
        },
        "suggested_name": {
            "en": "Classroom Students Policy",
            "es": "Política de Estudiantes de Aula",
        },
        "suggested_ou": "OU=Students,OU=Users",
        "rules": {
            "kiosk_unlocked_desktop": True,
            "kiosk_configure_locked": True,
            "kiosk_config_desktop": True,
            "kiosk_menuedit": True,
            "kiosk_run_command": True,
            "kiosk_user_switching": True,
            "block_terminal_apps": True,
            "disable_discover": True,
            "block_systemsettings": True,
            "kcm_networkmanagement": True,
            "block_usb_storage": True,
            "clean_downloads_on_login": True,
            "block_incognito": True,
            "block_devtools": True,
            "block_extensions": True,
            "block_add_person": True,
            "safe_search": True,
            "disable_doh": True,
        },
    },
    {
        "id": "classroom-teachers",
        "scope": "user",
        "label": {
            "en": "Classroom Teachers",
            "es": "Docentes de Aula",
        },
        "description": {
            "en": "Unrestricted teacher desktop: explicitly unlocks Kiosk, terminal, Discover, Settings, USB, browser tools, and preserves Downloads to override parent OU restrictions.",
            "es": "Escritorio docente sin restricciones: desbloquea explícitamente Kiosk, terminal, Discover, Preferencias, USB y navegador, y conserva Descargas para anular políticas de OUs superiores.",
        },
        "suggested_name": {
            "en": "Classroom Teachers Policy",
            "es": "Política de Docentes de Aula",
        },
        "suggested_ou": "OU=Teachers,OU=Users",
        "rules": {
            "kiosk_unlocked_desktop": False,
            "kiosk_configure_locked": False,
            "kiosk_config_desktop": False,
            "kiosk_menuedit": False,
            "kiosk_run_command": False,
            "kiosk_user_switching": False,
            "block_terminal_apps": False,
            "disable_discover": False,
            "block_systemsettings": False,
            "kcm_networkmanagement": False,
            "block_usb_storage": False,
            "clean_downloads_on_login": False,
            "block_incognito": False,
            "block_devtools": False,
            "block_extensions": False,
            "block_add_person": False,
        },
    },
    {
        "id": "classroom-workstations",
        "scope": "machine",
        "label": {
            "en": "Classroom Workstations",
            "es": "Equipos de Aula",
        },
        "description": {
            "en": "Lab PC baseline: prevent auto-sleep (WoL/monitoring ready), turn off idle screen after 15 min, disable Baloo & Bluetooth, reduce KWin effects, and disable local TTY consoles.",
            "es": "Base para PCs de aula: evita suspensión automática (listo para WoL y monitoreo), apaga pantalla tras 15 min, desactiva Baloo y Bluetooth, reduce efectos de KWin y deshabilita consolas TTY locales.",
        },
        "suggested_name": {
            "en": "Classroom Workstations Baseline",
            "es": "Base de Equipos de Aula",
        },
        "suggested_ou": "OU=Classrooms,OU=Workstations",
        "rules": {
            "disable_baloo": True,
            "kwin_low_effects": True,
            "disable_sleep": True,
            "screen_off_minutes": 15,
            "disable_bluetooth": True,
            "disable_tty": True,
        },
    },
]


def build_extension_manifest(
    *,
    ui_url: str,
    health_url: str = "",
    version: str = MANIFEST_VERSION,
) -> dict[str, Any]:
    """Return the Contract v1 manifest dictionary for /etc/linux-ad-gpo/extensions.d/labwatch.json."""
    manifest: dict[str, Any] = {
        "id": "labwatch",
        "name": "LabWatch Classroom Control",
        "version": version,
        "contract_version": CONTRACT_VERSION,
        "description": "Real-time multi-room classroom monitoring, exam/attention modes, WoL, and HTTPS Teacher Portal.",
        "ui_url": ui_url.strip(),
    }
    if health_url.strip():
        manifest["health_url"] = health_url.strip()
    manifest["client_deploy"] = {
        "script": "/opt/labwatch/client/deploy.sh",
        "label": {
            "en": "Install / Update LabWatch Agent",
            "es": "Instalar / Actualizar Agente LabWatch",
        },
    }
    manifest["wizard_presets"] = json.loads(json.dumps(WIZARD_PRESETS))
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate labwatch Contract v1 extension manifest.")
    parser.add_argument("--ui-url", required=True, help="External Teacher Portal HTTPS URL")
    parser.add_argument("--health-url", default="", help="Local health check URL")
    parser.add_argument("--out", default="-", help="Output path (default: stdout)")
    args = parser.parse_args(argv)

    payload = json.dumps(
        build_extension_manifest(ui_url=args.ui_url, health_url=args.health_url),
        indent=2,
        ensure_ascii=False,
    ) + "\n"

    if args.out == "-":
        sys.stdout.write(payload)
    else:
        dest = Path(args.out)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(payload, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
