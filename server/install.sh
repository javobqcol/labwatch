#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# labwatch — Extension #1 Server Installer (Unified HTTPS :8443 Teacher Portal + Agent API)
# Integrates strictly via linux-ad-gpo Extension Contract v1.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

CORE_CONF="/etc/linux-ad-gpo/server.conf"
LABWATCH_PORT="${LABWATCH_PORT:-8443}"
LABWATCH_BIND="${LABWATCH_BIND:-0.0.0.0}"
CORE_API_URL=""
CORE_TOKEN=""
DOMAIN=""
DC_FQDN=""
SERVER_IP=""
ORG_NAME=""
ADMIN_GROUPS="${ADMIN_GROUPS:-domain admins,labwatch-admins}"
TEACHER_GROUPS="${TEACHER_GROUPS:-teachers,docentes,labwatch-teachers}"
SKIP_PRESET="${SKIP_PRESET:-0}"
APPLY_PRESET="${APPLY_PRESET:-0}"

usage() {
    cat << 'EOF_USAGE'
Usage: sudo ./server/install.sh [options]

Install labwatch-server (Extension #1 for linux-ad-gpo): unified HTTPS :8443
Teacher Portal, WebSocket noVNC remote control proxy, and workstation agent API.
Integrates strictly through linux-ad-gpo Extension Contract v1.

Options:
  --port <port>              Unified HTTPS port (default: 8443)
  --core-url <url>           Override linux-ad-gpo Core API URL
  --core-token <token>       Provide pre-created extension:read token (for remote install)
  --admin-groups <csv>       AD groups granted admin role
  --teacher-groups <csv>     AD groups granted teacher role
  --apply-preset             Apply classroom starter GPOs if domain has no GPOs yet
  --skip-preset              Skip classroom starter preset prompt
  --yes, -y                  Non-interactive install (skips interactive preset prompt)
  -h, --help                 Show this help and exit

Examples:
  sudo ./server/install.sh
  sudo ./server/install.sh --port 8443 --skip-preset
  sudo ./server/install.sh --teacher-groups "teachers,faculty" --apply-preset

See also: man labwatch(8), man linux-ad-gpo(8)
EOF_USAGE
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --port)           LABWATCH_PORT="$2"; shift 2 ;;
        --core-url)       CORE_API_URL="$2"; shift 2 ;;
        --core-token)     CORE_TOKEN="$2"; shift 2 ;;
        --admin-groups)   ADMIN_GROUPS="$2"; shift 2 ;;
        --teacher-groups) TEACHER_GROUPS="$2"; shift 2 ;;
        --apply-preset)   APPLY_PRESET=1; shift ;;
        --skip-preset)    SKIP_PRESET=1; shift ;;
        --yes|-y)         SKIP_PRESET=1; shift ;;
        -h|--help)        usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

[ "${EUID:-$(id -u)}" -eq 0 ] || { echo "ERROR: Run with sudo." >&2; exit 1; }

# 1. Auto-discover linux-ad-gpo Contract v1 configuration
if [ -r "$CORE_CONF" ]; then
    # shellcheck source=/dev/null
    source "$CORE_CONF"
fi

DOMAIN="${DOMAIN:-ad.example.internal}"
ORG_NAME="${ORG_NAME:-Organization}"
DC_HOSTNAME="${DC_HOSTNAME:-dc01}"
DC_FQDN="${DC_FQDN:-${DC_HOSTNAME}.${DOMAIN}}"
SERVER_IP="${SERVER_IP:-$(hostname -I 2>/dev/null | awk '{print $1}')}"
GPO_API_PORT="${GPO_API_PORT:-8760}"
GPO_API_TLS="${GPO_API_TLS:-1}"
if [ -z "$CORE_API_URL" ]; then
    _scheme="https"
    [ "$GPO_API_TLS" = "0" ] && _scheme="http"
    CORE_API_URL="${_scheme}://127.0.0.1:${GPO_API_PORT}"
fi

echo "==> Installing labwatch-server v2.1 (domain: ${DOMAIN}, HTTPS :${LABWATCH_PORT})"

# 2. Packages (ldap-utils for LDAPS/StartTLS AD authentication, openssl for TLS cert, novnc for interactive remote control)
DEBIAN_FRONTEND=noninteractive apt-get update -qq >/dev/null 2>&1 || true
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 ldap-utils openssl curl novnc >/dev/null

# 3. Dedicated unprivileged service user & directories
if ! id -u labwatch >/dev/null 2>&1; then
    useradd --system --no-create-home --shell /usr/sbin/nologin labwatch
fi

install -d -m 0755 /opt/labwatch/server /etc/labwatch/pki /var/lib/labwatch /var/log/labwatch /run/labwatch/screens
install -d -m 0770 -o root -g labwatch /etc/labwatch
chown root:labwatch /etc/labwatch /etc/labwatch/pki
chmod 0770 /etc/labwatch
chmod 0750 /etc/labwatch/pki
chown -R labwatch:labwatch /var/lib/labwatch /var/log/labwatch /run/labwatch

# 4. Install Python application, helper scripts & bilingual Teacher Portal assets
rm -rf /opt/labwatch/server/app /opt/labwatch/server/portal /opt/labwatch/server/scripts
cp -a "${SCRIPT_DIR}/app" /opt/labwatch/server/app
cp -a "${SCRIPT_DIR}/portal" /opt/labwatch/server/portal
if [ -d "${SCRIPT_DIR}/scripts" ]; then
    cp -a "${SCRIPT_DIR}/scripts" /opt/labwatch/server/scripts
    chmod 0755 /opt/labwatch/server/scripts/*.sh 2>/dev/null || true
fi
if [ -f "${SCRIPT_DIR}/uninstall.sh" ]; then
    install -m 0755 "${SCRIPT_DIR}/uninstall.sh" /opt/labwatch/server/uninstall.sh
fi
chmod -R a+rX /opt/labwatch/server

# 4b. Stage client bundle under /opt/labwatch/client/ for Contract v1 client_deploy hook
REPO_CLIENT_DIR="${SCRIPT_DIR}/../client"
if [ -f "${REPO_CLIENT_DIR}/deploy.sh" ]; then
    install -d -m 0755 /opt/labwatch/client/lib /opt/labwatch/client/agent
    install -m 0755 -o root -g root "${REPO_CLIENT_DIR}/deploy.sh" /opt/labwatch/client/deploy.sh
    [ -f "${REPO_CLIENT_DIR}/uninstall.sh" ] && install -m 0755 -o root -g root "${REPO_CLIENT_DIR}/uninstall.sh" /opt/labwatch/client/uninstall.sh
    cp -a "${REPO_CLIENT_DIR}/lib/." /opt/labwatch/client/lib/
    cp -a "${REPO_CLIENT_DIR}/agent/." /opt/labwatch/client/agent/
    chown -R root:root /opt/labwatch/client
    chmod -R a+rX /opt/labwatch/client
fi

# 4c. Install man page labwatch(8)
if [ -f "${SCRIPT_DIR}/../docs/man/labwatch.8" ]; then
    install -d -m 0755 /usr/local/share/man/man8
    install -m 0644 -o root -g root "${SCRIPT_DIR}/../docs/man/labwatch.8" /usr/local/share/man/man8/labwatch.8
    if command -v mandb >/dev/null 2>&1; then
        mandb -q /usr/local/share/man >/dev/null 2>&1 || true
    fi
fi

# 5. Scoped Core API token (extension:read), agent token, and HMAC session secret
if [ -n "$CORE_TOKEN" ]; then
    (umask 077; printf '%s\n' "$CORE_TOKEN" > /etc/labwatch/core-read.token)
elif [ ! -s /etc/labwatch/core-read.token ] && command -v linux-ad-gpo-token >/dev/null 2>&1; then
    echo "==> Provisioning scoped 'extension:read' token from linux-ad-gpo..."
    if ! linux-ad-gpo-token create labwatch-server extension:read --out /etc/labwatch/core-read.token >/dev/null 2>&1; then
        echo "WARN: Could not auto-create core token; create manually with: linux-ad-gpo-token create labwatch-server extension:read --out /etc/labwatch/core-read.token" >&2
    fi
fi

if [ ! -s /etc/labwatch/agent.token ]; then
    (umask 077; openssl rand -hex 24 > /etc/labwatch/agent.token)
fi
if [ ! -s /etc/labwatch/session.secret ]; then
    (umask 077; openssl rand -hex 32 > /etc/labwatch/session.secret)
fi
chown root:labwatch /etc/labwatch/core-read.token /etc/labwatch/agent.token /etc/labwatch/session.secret 2>/dev/null || true
chmod 0640 /etc/labwatch/core-read.token /etc/labwatch/agent.token /etc/labwatch/session.secret 2>/dev/null || true

# 6. HTTPS :8443 Certificate (signed by linux-ad-gpo Domain CA when available)
CERT_CRT="/etc/labwatch/pki/server.crt"
CERT_KEY="/etc/labwatch/pki/server.key"
CA_PEM="/etc/linux-ad-gpo/pki/ca.pem"
CA_KEY="/etc/linux-ad-gpo/pki/ca.key"

if [ ! -s "$CERT_CRT" ] || [ ! -s "$CERT_KEY" ]; then
    _host_short=$(hostname -s 2>/dev/null || echo "labwatch")
    _san="DNS:${DC_FQDN},DNS:${_host_short}.${DOMAIN},DNS:${_host_short},DNS:localhost,IP:127.0.0.1"
    [ -n "$SERVER_IP" ] && _san+=",IP:${SERVER_IP}"

    _ext_cfg=$(mktemp /tmp/lw_ext_XXXXXX.cnf)
    trap 'rm -f "$_ext_cfg" /tmp/lw_srv.csr' EXIT
    cat > "$_ext_cfg" << EOF_EXT
[v3_req]
basicConstraints = CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = ${_san}
EOF_EXT

    openssl genrsa -out "$CERT_KEY" 2048 >/dev/null 2>&1
    if [ -r "$CA_PEM" ] && [ -r "$CA_KEY" ]; then
        echo "==> Signing HTTPS :${LABWATCH_PORT} certificate with Domain CA (${CA_PEM})..."
        openssl req -new -key "$CERT_KEY" -subj "/CN=${DC_FQDN}/O=${ORG_NAME}" -out /tmp/lw_srv.csr >/dev/null 2>&1
        openssl x509 -req -in /tmp/lw_srv.csr -CA "$CA_PEM" -CAkey "$CA_KEY" -CAcreateserial \
            -out "$CERT_CRT" -days 1825 -sha256 -extfile "$_ext_cfg" -extensions v3_req >/dev/null 2>&1
        rm -f /tmp/lw_srv.csr
    else
        echo "==> Generating self-signed HTTPS :${LABWATCH_PORT} certificate..."
        openssl req -x509 -new -key "$CERT_KEY" -out "$CERT_CRT" -days 1825 -sha256 \
            -subj "/CN=${DC_FQDN}/O=${ORG_NAME}" -addext "subjectAltName=${_san}" >/dev/null 2>&1
    fi
    chown root:labwatch "$CERT_KEY" "$CERT_CRT"
    chmod 0640 "$CERT_KEY"
    chmod 0644 "$CERT_CRT"
fi

# 7. Default rooms.json (if missing) & /etc/labwatch/server.conf
if [ ! -f /etc/labwatch/rooms.json ]; then
    cat > /etc/labwatch/rooms.json << 'EOF_ROOMS'
[
  {
    "id": "default",
    "name": "All Workstations",
    "match_type": "all",
    "match_value": "",
    "allowed_groups": [],
    "wol_broadcast": ""
  }
]
EOF_ROOMS
    chown root:labwatch /etc/labwatch/rooms.json
    chmod 0660 /etc/labwatch/rooms.json
fi

# Copy Domain CA & Samba AD DC TLS CA so unprivileged labwatch verifies both Core API and LDAPS strictly
DOMAIN_CA_COPY="/etc/labwatch/pki/domain-ca.pem"
if [ -r "$CA_PEM" ]; then
    install -m 0644 -o root -g labwatch "$CA_PEM" "$DOMAIN_CA_COPY"
fi
LDAP_CA_CERT="/etc/labwatch/pki/samba-ca.pem"
if [ -r /var/lib/samba/private/tls/ca.pem ]; then
    install -m 0644 -o root -g labwatch /var/lib/samba/private/tls/ca.pem "$LDAP_CA_CERT"
fi

cat > /etc/labwatch/server.conf << EOF_CONF
# labwatch Server Configuration (Extension #1 on linux-ad-gpo Contract v1)
ORG_NAME="${ORG_NAME}"
DOMAIN="${DOMAIN}"
REALM="${DOMAIN^^}"
DC_FQDN="${DC_FQDN}"
LDAP_URL="ldaps://${DC_FQDN}:636"
LDAP_STARTTLS="0"
LDAP_CA_CERT="${LDAP_CA_CERT}"
LABWATCH_BIND="${LABWATCH_BIND}"
LABWATCH_PORT="${LABWATCH_PORT}"
LABWATCH_TLS="1"
TLS_CERT="${CERT_CRT}"
TLS_KEY="${CERT_KEY}"
CA_CERT="${DOMAIN_CA_COPY}"
CORE_API_URL="${CORE_API_URL}"
CORE_TOKEN_FILE="/etc/labwatch/core-read.token"
AGENT_TOKEN_FILE="/etc/labwatch/agent.token"
SESSION_SECRET_FILE="/etc/labwatch/session.secret"
ROOMS_FILE="/etc/labwatch/rooms.json"
STATE_DIR="/var/lib/labwatch"
SCREENS_DIR="/run/labwatch/screens"
AUDIT_LOG="/var/log/labwatch/audit.jsonl"
PORTAL_DIR="/opt/labwatch/server/portal"
ADMIN_GROUPS="${ADMIN_GROUPS}"
TEACHER_GROUPS="${TEACHER_GROUPS}"
EOF_CONF
chown root:labwatch /etc/labwatch/server.conf
chmod 0640 /etc/labwatch/server.conf

# 8. Register Extension #1 manifest in linux-ad-gpo Contract v1 extensions.d/ (with school wizard_presets)
if [ -d /etc/linux-ad-gpo/extensions.d ]; then
    PYTHONPATH=/opt/labwatch/server python3 -m app.manifest \
        --ui-url "https://${SERVER_IP:-$DC_FQDN}:${LABWATCH_PORT}" \
        --health-url "https://127.0.0.1:${LABWATCH_PORT}/api/v1/health" \
        --out /etc/linux-ad-gpo/extensions.d/labwatch.json
    chmod 0644 /etc/linux-ad-gpo/extensions.d/labwatch.json
fi

# 9. SSD-safe tmpfs mount for live JPEG thumbnails + hardened systemd service + logrotate
cat > /etc/tmpfiles.d/labwatch.conf << 'EOF_TMPF'
d /run/labwatch 0755 labwatch labwatch -
d /run/labwatch/screens 0750 labwatch labwatch -
EOF_TMPF
systemd-tmpfiles --create /etc/tmpfiles.d/labwatch.conf >/dev/null 2>&1 || true

cat > /etc/systemd/system/run-labwatch-screens.mount << 'EOF_MNT'
[Unit]
Description=RAM tmpfs for LabWatch live screen thumbnails
After=local-fs.target

[Mount]
What=tmpfs
Where=/run/labwatch/screens
Type=tmpfs
Options=mode=0750,uid=labwatch,gid=labwatch,size=64M,noexec,nosuid,nodev

[Install]
WantedBy=multi-user.target
EOF_MNT

cat > /etc/systemd/system/labwatch-server.service << 'EOF_SVC'
[Unit]
Description=LabWatch Unified HTTPS Teacher Portal & Agent API (:8443)
After=network-online.target run-labwatch-screens.mount linux-ad-gpo-api.service
Wants=network-online.target run-labwatch-screens.mount

[Service]
Type=simple
User=labwatch
Group=labwatch
WorkingDirectory=/opt/labwatch/server
Environment=PYTHONPATH=/opt/labwatch/server
ExecStart=/usr/bin/python3 -m app.server --config /etc/labwatch/server.conf
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=/var/lib/labwatch /var/log/labwatch /run/labwatch/screens /etc/labwatch

[Install]
WantedBy=multi-user.target
EOF_SVC

cat > /etc/logrotate.d/labwatch << 'EOF_LR'
/var/log/labwatch/audit.jsonl {
    weekly
    rotate 12
    compress
    missingok
    notifempty
    create 0640 labwatch labwatch
}
EOF_LR

systemctl daemon-reload
systemctl enable --now run-labwatch-screens.mount >/dev/null 2>&1 || true
systemctl enable --now labwatch-server.service
systemctl restart labwatch-server.service
sleep 1

if curl -fsS --cacert "$CA_PEM" "https://127.0.0.1:${LABWATCH_PORT}/api/v1/health" >/dev/null 2>&1 \
   || curl -fsSk "https://127.0.0.1:${LABWATCH_PORT}/api/v1/health" >/dev/null 2>&1; then
    echo "✔ labwatch-server active and healthy at https://${SERVER_IP:-$DC_FQDN}:${LABWATCH_PORT}"
    echo "  Agent token: /etc/labwatch/agent.token"
    echo "  Extension registered: /etc/linux-ad-gpo/extensions.d/labwatch.json"

    if [ "$SKIP_PRESET" = "0" ] && [ -x /opt/labwatch/server/scripts/apply-classroom-preset.sh ]; then
        if [ "$APPLY_PRESET" = "1" ]; then
            /opt/labwatch/server/scripts/apply-classroom-preset.sh --yes || true
        elif [ -t 0 ]; then
            /opt/labwatch/server/scripts/apply-classroom-preset.sh || true
        fi
    fi
else
    echo "✘ labwatch-server health check failed; inspect 'journalctl -u labwatch-server -n 40'." >&2
    exit 1
fi
