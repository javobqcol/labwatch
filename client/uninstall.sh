#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# labwatch — Extension #1 Workstation Client Uninstaller
# Cleanly removes labwatch-agent and all 5 Contract v1 *.d/ hooks without mutating Core-owned files.

set -euo pipefail

AUTO_YES=0

usage() {
    cat << 'EOF_USAGE'
Usage: sudo ./client/uninstall.sh [options]

Cleanly remove labwatch-agent and all 5 labwatch Contract v1 *.d/ hooks
from this workstation without mutating any linux-ad-gpo Core files.

Options:
  --yes, -y    Uninstall without interactive confirmation
  -h, --help   Show this help and exit

Example:
  sudo ./client/uninstall.sh --yes

See also: man labwatch(8)
EOF_USAGE
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --yes|-y)  AUTO_YES=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

[ "${EUID:-$(id -u)}" -eq 0 ] || { echo "ERROR: Run with sudo." >&2; exit 1; }

if [ "$AUTO_YES" = "0" ]; then
    printf "Remove labwatch-agent and all labwatch Contract v1 hooks from this workstation? [y/N]: "
    ans=""
    IFS= read -r ans || true
    case "$ans" in
        y|Y|yes|YES|s|S|si|SI) ;;
        *) echo "Aborted."; exit 0 ;;
    esac
fi

_LW_H=$(cat /etc/hostname 2>/dev/null || uname -n | cut -d. -f1)
echo "[$_LW_H] ==> Uninstalling labwatch-agent..."

# 1. Stop and disable system heartbeat units
systemctl disable --now labwatch-heartbeat.timer >/dev/null 2>&1 || true
systemctl stop labwatch-heartbeat.service >/dev/null 2>&1 || true

# 2. Remove system & user systemd units (never touch Core units)
rm -f /etc/systemd/system/labwatch-heartbeat.service \
      /etc/systemd/system/labwatch-heartbeat.timer \
      /etc/systemd/user/graphical-session.target.wants/labwatch-agent.timer \
      /etc/systemd/user/labwatch-agent.timer \
      /etc/systemd/user/labwatch-agent.service
systemctl daemon-reload >/dev/null 2>&1 || true

# 3. Remove all 5 Contract v1 extension hooks (Core files remain untouched)
# Hook #1: XDG layer drop-in
rm -f /etc/linux-ad-gpo/xdg-layers.d/20-labwatch.conf

# Hook #2: Browser managed policy drop-ins (Chrome/Chromium/Brave/Edge + Firefox merge)
rm -f /etc/opt/chrome/policies/managed/20-labwatch.json \
      /etc/chromium/policies/managed/20-labwatch.json \
      /etc/brave/policies/managed/20-labwatch.json \
      /etc/opt/edge/policies/managed/20-labwatch.json \
      /run/linux-ad-gpo/firefox-policies.d/20-labwatch.json
if [ -x /usr/local/bin/linux-ad-gpo-merge-firefox ]; then
    /usr/local/bin/linux-ad-gpo-merge-firefox >/dev/null 2>&1 || true
fi

# Hook #3: Execution guards (ONLY *.labwatch — never *.core)
if [ -d /run/linux-ad-gpo/guards ]; then
    find /run/linux-ad-gpo/guards -type f -name '*.labwatch' -delete 2>/dev/null || true
fi

# Hook #4: Polkit USB rule (20-labwatch-usb.rules — never 49-linux-ad-gpo-usb.rules)
rm -f /etc/polkit-1/rules.d/20-labwatch-usb.rules

# Hook #5: Core inventory extension snippet
rm -f /run/linux-ad-gpo/inventory.d/labwatch.json

# 4. Remove labwatch binaries, code, config, tmpfiles & runtime state
rm -f /usr/local/bin/labwatch-heartbeat \
      /usr/local/bin/labwatch-check-usb \
      /usr/local/bin/labwatch-session-agent \
      /etc/tmpfiles.d/labwatch-client.conf
rm -rf /usr/local/lib/labwatch /etc/labwatch /run/labwatch \
       /usr/share/gnome-shell/extensions/labwatch-capture@labwatch \
       /etc/linux-ad-gpo/gnome-extensions.d/20-labwatch.list

echo "[$_LW_H] ✔ labwatch-agent uninstalled cleanly (linux-ad-gpo Core hooks untouched)."
