#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# labwatch — Extension #1 Server Uninstaller
# Cleanly removes labwatch-server and its Contract v1 registration without touching linux-ad-gpo Core.

set -euo pipefail

AUTO_YES=0
PURGE=0
CLEAN_PRESET=0

usage() {
    cat << 'EOF_USAGE'
Usage: sudo ./server/uninstall.sh [options]

Cleanly uninstall labwatch-server (:8443), revoke its Core API token, and
remove its Contract v1 manifest without touching linux-ad-gpo Core.

Options:
  --yes, -y        Uninstall without interactive confirmation
  --purge          Also remove /etc/labwatch, /var/lib/labwatch, /var/log/labwatch and user 'labwatch'
  --clean-preset   Also remove optional labwatch-* classroom starter GPOs
  -h, --help       Show this help and exit

Examples:
  sudo ./server/uninstall.sh
  sudo ./server/uninstall.sh --yes --purge --clean-preset

See also: man labwatch(8)
EOF_USAGE
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --yes|-y)       AUTO_YES=1; shift ;;
        --purge)        PURGE=1; shift ;;
        --clean-preset) CLEAN_PRESET=1; shift ;;
        -h|--help)      usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

[ "${EUID:-$(id -u)}" -eq 0 ] || { echo "ERROR: Run with sudo." >&2; exit 1; }

if [ "$AUTO_YES" = "0" ]; then
    echo "This will stop and remove labwatch-server (:8443), revoke its Core API token, and unregister extensions.d/labwatch.json."
    [ "$PURGE" = "1" ] && echo "  --purge enabled: /etc/labwatch, /var/lib/labwatch, /var/log/labwatch and user 'labwatch' will be deleted."
    [ "$CLEAN_PRESET" = "1" ] && echo "  --clean-preset enabled: labwatch-* starter GPOs will be removed."
    printf "Continue? [y/N]: "
    ans=""
    IFS= read -r ans || true
    case "$ans" in
        y|Y|yes|YES|s|S|si|SI) ;;
        *) echo "Aborted."; exit 0 ;;
    esac
fi

echo "==> Uninstalling labwatch-server..."

# 1. Optional classroom starter preset cleanup (before removing /opt/labwatch)
if [ "$CLEAN_PRESET" = "1" ] && [ -x /opt/labwatch/server/scripts/apply-classroom-preset.sh ]; then
    /opt/labwatch/server/scripts/apply-classroom-preset.sh --clean || true
fi

# 2. Stop and disable systemd service & tmpfs mount
systemctl disable --now labwatch-server.service >/dev/null 2>&1 || true
systemctl disable --now run-labwatch-screens.mount >/dev/null 2>&1 || true
rm -f /etc/systemd/system/labwatch-server.service \
      /etc/systemd/system/run-labwatch-screens.mount \
      /etc/tmpfiles.d/labwatch.conf \
      /etc/logrotate.d/labwatch
systemctl daemon-reload >/dev/null 2>&1 || true

# 3. Unregister Contract v1 extension manifest & revoke scoped extension:read token
rm -f /etc/linux-ad-gpo/extensions.d/labwatch.json
if command -v linux-ad-gpo-token >/dev/null 2>&1; then
    linux-ad-gpo-token revoke labwatch-server >/dev/null 2>&1 || true
fi

# 4. Remove application tree, man page, and runtime directory
rm -rf /opt/labwatch /run/labwatch
rm -f /usr/local/share/man/man8/labwatch.8

# 5. Optional full data/config purge
if [ "$PURGE" = "1" ]; then
    rm -rf /etc/labwatch /var/lib/labwatch /var/log/labwatch
    if id -u labwatch >/dev/null 2>&1; then
        userdel labwatch >/dev/null 2>&1 || true
    fi
fi

echo "✔ labwatch-server uninstalled cleanly (linux-ad-gpo Core untouched)."
if [ "$PURGE" = "0" ]; then
    echo "  Note: /etc/labwatch, /var/lib/labwatch and /var/log/labwatch were preserved (use --purge to remove them)."
fi
