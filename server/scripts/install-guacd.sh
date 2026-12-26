#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Installs or removes pinned Apache Guacamole guacd (via rootless-friendly podman, loopback ONLY)
# for universal RDP remote control in LabWatch v2.3+.
#
# Usage:
#   sudo bash install-guacd.sh              # install podman + pull pinned guacd + start unit
#   sudo bash install-guacd.sh --check      # print service status & loopback port check
#   sudo bash install-guacd.sh --uninstall  # stop & remove unit (keeps podman installed)
set -euo pipefail

GUACD_VERSION="${GUACD_VERSION:-1.6.0}"
GUACD_IMAGE="docker.io/guacamole/guacd:${GUACD_VERSION}"
UNIT_PATH="/etc/systemd/system/labwatch-guacd.service"
CONTAINER_NAME="labwatch-guacd"
LISTEN_HOST="127.0.0.1"
LISTEN_PORT="${GUACD_PORT:-4822}"

ACTION="${1:-install}"

case "$ACTION" in
  --check)
    if systemctl is-active --quiet labwatch-guacd.service 2>/dev/null; then
      echo "service: active"
    else
      echo "service: inactive"
    fi
    if command -v podman >/dev/null 2>&1; then
      podman ps --filter "name=^${CONTAINER_NAME}$" --format "container: {{.Names}} ({{.Status}}) {{.Image}}" 2>/dev/null || true
    else
      echo "podman: not installed"
    fi
    if ss -tln 2>/dev/null | grep -q "${LISTEN_HOST}:${LISTEN_PORT}"; then
      echo "port: ${LISTEN_HOST}:${LISTEN_PORT} listening"
    else
      echo "port: ${LISTEN_HOST}:${LISTEN_PORT} not listening"
    fi
    exit 0
    ;;
  --uninstall)
    systemctl disable --now labwatch-guacd.service 2>/dev/null || true
    rm -f "$UNIT_PATH"
    systemctl daemon-reload
    if command -v podman >/dev/null 2>&1; then
      podman rm -f "$CONTAINER_NAME" 2>/dev/null || true
    fi
    echo "Removed labwatch-guacd.service"
    exit 0
    ;;
  install)
    ;;
  *)
    echo "Usage: $0 [install|--check|--uninstall]" >&2
    exit 2
    ;;
esac

if [ "$(id -u)" -ne 0 ]; then
  echo "ERROR: run as root (sudo)." >&2
  exit 1
fi

if ! command -v podman >/dev/null 2>&1; then
  echo "Installing podman..."
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=60 update -qq
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=60 install -y -qq podman
fi

echo "Pulling ${GUACD_IMAGE}..."
podman pull "$GUACD_IMAGE"

cat > "$UNIT_PATH" << EOF_UNIT
[Unit]
Description=LabWatch Apache Guacamole guacd (RDP relay, loopback only)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
Restart=on-failure
RestartSec=3
ExecStartPre=-/usr/bin/podman rm -f ${CONTAINER_NAME}
ExecStart=/usr/bin/podman run --rm --name ${CONTAINER_NAME} \
  --publish ${LISTEN_HOST}:${LISTEN_PORT}:4822 \
  --security-opt no-new-privileges \
  --cap-drop=ALL \
  ${GUACD_IMAGE}
ExecStop=/usr/bin/podman stop -t 5 ${CONTAINER_NAME}

[Install]
WantedBy=multi-user.target
EOF_UNIT

systemctl daemon-reload
systemctl enable --now labwatch-guacd.service
sleep 2
"$0" --check
echo "Installed ${GUACD_IMAGE} on ${LISTEN_HOST}:${LISTEN_PORT}"
