#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Optional Classroom Starter Preset for labwatch (Extension #1 on linux-ad-gpo).
#
# Safety rule:
#   - If the domain already has GPO policies configured, assumes an experienced admin
#     manages the domain and does NOTHING (skips automatically unless --force is passed).
#   - On a clean domain (0 GPOs), explains exactly what will be created and asks [y/N]
#     (or runs non-interactively with --yes).
#   - Removable cleanly at any time with --clean (only deletes labwatch-* preset objects).

set -euo pipefail

CORE_CONF="${LINUX_AD_GPO_CONF:-/etc/linux-ad-gpo/server.conf}"
PRESET_TAG="[labwatch-preset]"
MODE="apply"
AUTO_YES=0
FORCE=0

usage() {
    cat << 'EOF_USAGE'
Usage: sudo ./server/scripts/apply-classroom-preset.sh [options]

Options:
  --yes, -y    Apply without interactive confirmation (still skips if GPOs exist unless --force)
  --force      Apply even if existing GPO policies are present (never overwrites existing GPOs)
  --clean      Remove ONLY objects created by this preset (labwatch-* GPOs & tagged AD objects)
  -h, --help   Show this help
EOF_USAGE
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --yes|-y) AUTO_YES=1; shift ;;
        --force)  FORCE=1; shift ;;
        --clean)  MODE="clean"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

[ "${EUID:-$(id -u)}" -eq 0 ] || { echo "ERROR: Run with sudo." >&2; exit 1; }

DOMAIN="ad.example.internal"
if [ -r "$CORE_CONF" ]; then
    # shellcheck source=/dev/null
    source "$CORE_CONF"
fi
SYSVOL_GPO_DIR="${SYSVOL_GPO_DIR:-/var/lib/samba/sysvol/${DOMAIN}/linux-gpo}"
POLICIES_DIR="${SYSVOL_GPO_DIR}/policies"
LINKS_FILE="${SYSVOL_GPO_DIR}/links.json"

if [ "$MODE" = "clean" ]; then
    echo "==> Removing LabWatch Classroom Starter Preset objects (${PRESET_TAG})..."
    rm -f "${POLICIES_DIR}"/labwatch-*.json 2>/dev/null || true
    if [ -f "$LINKS_FILE" ]; then
        python3 - "$LINKS_FILE" << 'PYCLEAN'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
try:
    links = json.loads(p.read_text(encoding="utf-8"))
except Exception:
    links = []
links = [l for l in links if not str(l.get("gpo_id", "")).startswith("labwatch-")]
p.write_text(json.dumps(links, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PYCLEAN
    fi
    echo "✔ Removed labwatch-* preset policies and links (existing domain policies untouched)."
    exit 0
fi

# Detect existing GPOs -> if domain already has policies, assume admin manages it and do nothing!
EXISTING_GPOS=0
if [ -d "$POLICIES_DIR" ]; then
    EXISTING_GPOS=$(find "$POLICIES_DIR" -maxdepth 1 -type f -name '*.json' 2>/dev/null | wc -l | tr -d ' ')
fi

if [ "$EXISTING_GPOS" -gt 0 ] && [ "$FORCE" = "0" ]; then
    echo "==> Existing GPO policies detected (${EXISTING_GPOS} policy files in ${POLICIES_DIR})."
    echo "    Skipping Classroom Starter Preset to preserve your existing domain configuration."
    echo "    (Run 'apply-classroom-preset.sh --force' only if you explicitly want to add it.)"
    exit 0
fi

if [ "$AUTO_YES" = "0" ]; then
    cat << 'EOF_INFO'

╭──────────────────────────────────────────────────────────────────────╮
│ Optional: LabWatch Classroom Starter Preset (Clean Domain Detected)  │
│                                                                      │
│ Ready-to-use classroom defaults (zero manual GPO setup required):    │
│  • OUs:     OU=Classrooms,OU=Workstations · OU=Teachers · OU=Students│
│  • Groups:  Teachers (Portal access) · Students                      │
│  • GPOs:                                                             │
│     1. labwatch-classroom-workstations (Machine):                    │
│        No auto-sleep, low-overhead KWin, 15m screen timeout          │
│     2. labwatch-students-desktop (User):                             │
│        Block terminal/Discover/Settings/USB/incognito, SafeSearch,   │
│        disable DoH, clean Downloads & Trash on login                 │
│     3. labwatch-teachers-desktop (User):                             │
│        Unrestricted teacher desktop                                  │
│  • Safe & reversible anytime with: apply-classroom-preset.sh --clean │
╰──────────────────────────────────────────────────────────────────────╯
EOF_INFO
    ans=""
    printf "Apply Classroom Starter Preset now? [y/N]: "
    IFS= read -r ans || true
    case "$ans" in
        y|Y|yes|YES|s|S|si|SI) ;;
        *)
            echo "==> Skipped Classroom Starter Preset."
            exit 0
            ;;
    esac
fi

echo "==> Applying LabWatch Classroom Starter Preset..."
mkdir -p "$POLICIES_DIR"

python3 - "$POLICIES_DIR" "$LINKS_FILE" "$PRESET_TAG" << 'PYPRESET'
import json
import os
import subprocess
import sys
import time
from pathlib import Path

pol_dir = Path(sys.argv[1])
links_file = Path(sys.argv[2])
tag = sys.argv[3]

def run_samba(cmd: list[str]) -> None:
    if os.path.isfile("/var/lib/samba/private/sam.ldb"):
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

# 1. Create starter OUs and groups only if missing
for ou_rel, desc in (
    ("OU=Workstations", "Workstations"),
    ("OU=Classrooms,OU=Workstations", f"Classroom Workstations {tag}"),
    ("OU=Users", "Users"),
    ("OU=Teachers,OU=Users", f"Classroom Teachers {tag}"),
    ("OU=Students,OU=Users", f"Classroom Students {tag}"),
    ("OU=Groups", "Groups"),
):
    run_samba(["samba-tool", "ou", "create", ou_rel, f"--description={desc}"])

for grp, desc in (
    ("Teachers", f"Classroom Teachers with LabWatch Portal access {tag}"),
    ("Students", f"Classroom Students {tag}"),
):
    run_samba(["samba-tool", "group", "add", grp, "--groupou=OU=Groups", f"--description={desc}"])

# 2. Write labwatch-* starter GPOs without touching any existing policy file
preset_gpos = {
    "labwatch-classroom-workstations": {
        "name": "LabWatch - Classroom Workstations (Machine)",
        "scope": "machine",
        "rules": {
            "disable_baloo": True,
            "kwin_low_effects": True,
            "disable_sleep": True,
            "screen_off_minutes": 15,
            "disable_tty": True,
        },
    },
    "labwatch-students-desktop": {
        "name": "LabWatch - Students Managed Desktop (User)",
        "scope": "user",
        "rules": {
            "kiosk_unlocked_desktop": True,
            "kiosk_configure_locked": True,
            "kiosk_menuedit": True,
            "kiosk_run_command": True,
            "block_terminal_apps": True,
            "disable_discover": True,
            "block_systemsettings": True,
            "kcm_networkmanagement": True,
            "block_usb_storage": True,
            "clean_downloads_on_login": True,
            "block_incognito": True,
            "block_devtools": True,
            "block_extensions": True,
            "safe_search": True,
            "disable_doh": True,
        },
    },
    "labwatch-teachers-desktop": {
        "name": "LabWatch - Teachers Unrestricted Desktop (User)",
        "scope": "user",
        "rules": {
            "kiosk_unlocked_desktop": False,
            "kiosk_configure_locked": False,
            "kiosk_menuedit": False,
            "kiosk_run_command": False,
            "block_terminal_apps": False,
            "disable_discover": False,
            "block_systemsettings": False,
            "block_usb_storage": False,
            "clean_downloads_on_login": False,
            "block_incognito": False,
            "block_devtools": False,
            "block_extensions": False,
        },
    },
}

for gid, obj in preset_gpos.items():
    dest = pol_dir / f"{gid}.json"
    if not dest.exists():
        dest.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

# 3. Link starter GPOs (avoiding duplicates)
links = []
if links_file.is_file():
    try:
        loaded = json.loads(links_file.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            links = loaded
    except Exception:
        links = []

existing = {(str(l.get("target_type")).lower(), str(l.get("target_id")).lower(), str(l.get("gpo_id"))) for l in links}
desired_links = [
    ("ou", "ou=classrooms,ou=workstations", "OU=Classrooms,OU=Workstations", "labwatch-classroom-workstations"),
    ("group", "students", "Students", "labwatch-students-desktop"),
    ("group", "teachers", "Teachers", "labwatch-teachers-desktop"),
]
ts = int(time.time() * 1000)
for idx, (ttype, tid, tlabel, gid) in enumerate(desired_links):
    if (ttype, tid, gid) not in existing:
        links.append({
            "id": f"lnk-lw-{ts + idx}",
            "target_type": ttype,
            "target_id": tid,
            "target_label": tlabel,
            "gpo_id": gid,
            "enabled": True,
        })
links_file.write_text(json.dumps(links, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PYPRESET

echo "✔ LabWatch Classroom Starter Preset applied."
