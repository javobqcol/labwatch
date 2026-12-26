#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Installs or rolls back pinned MediaMTX (MIT) for LabWatch Demo Mode (1-to-N WebRTC relay).
# Never auto-updates in production mid-class; upgrades are explicit with .bak rollback.
#
# Usage:
#   sudo bash install-mediamtx.sh              # install pinned version
#   sudo bash install-mediamtx.sh --check      # print installed version & service status
#   sudo bash install-mediamtx.sh --rollback   # restore /usr/local/bin/mediamtx.bak
set -euo pipefail

MEDIAMTX_VERSION="${MEDIAMTX_VERSION:-v1.23.0}"
MEDIAMTX_SHA256_AMD64="cd82c51ba450f2a495a54e3a2780c63cfe06fc2686ef453171b71759f1c30bbc"
MEDIAMTX_SHA256="${MEDIAMTX_SHA256:-}"

BIN_PATH="/usr/local/bin/mediamtx"
BAK_PATH="/usr/local/bin/mediamtx.bak"
CONF_PATH="/etc/labwatch/mediamtx.yml"
UNIT_PATH="/etc/systemd/system/labwatch-mediamtx.service"

ACTION="${1:-install}"

case "$ACTION" in
  --check)
    if [ -x "$BIN_PATH" ]; then
      echo "installed: $("$BIN_PATH" --version 2>&1 | head -n1 || echo unknown)"
    else
      echo "installed: no"
    fi
    if systemctl is-active --quiet labwatch-mediamtx.service 2>/dev/null; then
      echo "service: active"
    else
      echo "service: inactive"
    fi
    exit 0
    ;;
  --rollback)
    if [ ! -x "$BAK_PATH" ]; then
      echo "ERROR: backup not found at ${BAK_PATH}" >&2
      exit 1
    fi
    install -m 0755 -o root -g root "$BAK_PATH" "$BIN_PATH"
    systemctl restart labwatch-mediamtx.service || true
    echo "Rolled back ${BIN_PATH} from ${BAK_PATH}"
    exit 0
    ;;
  install)
    ;;
  *)
    echo "Usage: $0 [install|--check|--rollback]" >&2
    exit 2
    ;;
esac

if [ "$(id -u)" -ne 0 ]; then
  echo "ERROR: run as root (sudo)." >&2
  exit 1
fi

ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64)
    MTX_ARCH="linux_amd64"
    if [ -z "$MEDIAMTX_SHA256" ] && [ "$MEDIAMTX_VERSION" = "v1.23.0" ]; then
      MEDIAMTX_SHA256="$MEDIAMTX_SHA256_AMD64"
    fi
    ;;
  aarch64|arm64)
    MTX_ARCH="linux_arm64"
    ;;
  *)
    echo "ERROR: unsupported architecture: ${ARCH}" >&2
    exit 1
    ;;
esac

if [ -z "$MEDIAMTX_SHA256" ]; then
  echo "ERROR: MEDIAMTX_SHA256 is required for ${MEDIAMTX_VERSION} (${MTX_ARCH})." >&2
  exit 1
fi

TARBALL="mediamtx_${MEDIAMTX_VERSION}_${MTX_ARCH}.tar.gz"
URL="https://github.com/bluenviron/mediamtx/releases/download/${MEDIAMTX_VERSION}/${TARBALL}"
TMPDIR="$(mktemp -d)"
trap 'rm -rf "$TMPDIR"' EXIT

echo "Downloading MediaMTX ${MEDIAMTX_VERSION} (${MTX_ARCH})..."
curl -fsSL -o "${TMPDIR}/${TARBALL}" "$URL"

echo "Verifying SHA-256 checksum..."
echo "${MEDIAMTX_SHA256}  ${TMPDIR}/${TARBALL}" | sha256sum -c -

tar -C "$TMPDIR" -xzf "${TMPDIR}/${TARBALL}" mediamtx

if [ -x "$BIN_PATH" ]; then
  cp -f "$BIN_PATH" "$BAK_PATH"
fi
install -m 0755 -o root -g root "${TMPDIR}/mediamtx" "$BIN_PATH"

install -d -m 0750 -o root -g labwatch /etc/labwatch
cat > "$CONF_PATH" << 'EOF_MTX'
# Managed by LabWatch install-mediamtx.sh (Demo Mode relay)
# Signaling binds to loopback ONLY; labwatch-server (:8443) authenticates & proxies WHIP/WHEP.
logLevel: warn
api: no
metrics: no
pprof: no
playback: no
rtsp: no
rtmp: no
hls: no
srt: no
moq: no

webrtc: yes
webrtcAddress: 127.0.0.1:8889
webrtcEncryption: no
webrtcAllowOrigins: []
webrtcLocalUDPAddress: :8189
webrtcLocalTCPAddress: ""
webrtcIPsFromInterfaces: yes

paths:
  all_others:
    source: publisher
EOF_MTX
chown root:labwatch "$CONF_PATH"
chmod 0640 "$CONF_PATH"

cat > "$UNIT_PATH" << 'EOF_UNIT'
[Unit]
Description=LabWatch MediaMTX Relay (Demo Mode WebRTC WHIP/WHEP)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=labwatch
Group=labwatch
ExecStart=/usr/local/bin/mediamtx /etc/labwatch/mediamtx.yml
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
EOF_UNIT

systemctl daemon-reload
systemctl enable --now labwatch-mediamtx.service
echo "Installed MediaMTX ${MEDIAMTX_VERSION} and started labwatch-mediamtx.service"
