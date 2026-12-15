#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# labwatch — Multi-Distro Client Deployment Orchestrator

set -euo pipefail

CLIENT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

SERVER_IP="10.10.0.10"
SERVER_URL="https://10.10.0.10:8443"
CA_CERT="/etc/linux-ad-gpo/ca.pem"
SSH_USER="sysadmin"
DC_SSH_USER="admin"

if [ -r "${CLIENT_DIR}/client.conf" ]; then
    # shellcheck source=/dev/null
    source "${CLIENT_DIR}/client.conf"
fi

# shellcheck source=/dev/null
source "${CLIENT_DIR}/lib/install-agent.sh"

usage() {
    cat << 'EOF_USAGE'
Usage: deploy.sh [options]

Options:
  --host <h1,h2>      Comma-separated target workstations (hostname or IP)
  --ssh-user <user>   Local sudo user on target workstations
  --ssh-pass <pass>   SSH / sudo password (prompted if omitted)
  --server-url <url>  Override LabWatch HTTPS :8443 URL
  --fetch-creds       Download /etc/labwatch/agent.token from server into client/
  --uninstall         Uninstall labwatch-agent cleanly from target workstations
  -h, --help          Show this help
EOF_USAGE
}

fetch_creds() {
    echo "▶ Fetching /etc/labwatch/agent.token from ${DC_SSH_USER}@${SERVER_IP}..."
    local tmp_tok
    tmp_tok=$(mktemp /tmp/lw_tok_XXXXXX)
    trap 'rm -f "$tmp_tok"' RETURN
    if ssh -o ConnectTimeout=6 -o StrictHostKeyChecking=accept-new "${DC_SSH_USER}@${SERVER_IP}" \
        'sudo cat /etc/labwatch/agent.token' > "$tmp_tok" && [ -s "$tmp_tok" ]; then
        install -m 0600 "$tmp_tok" "${CLIENT_DIR}/agent.token"
        echo "✔ Saved ${CLIENT_DIR}/agent.token (mode 0600)"
    else
        echo "✘ Failed to fetch /etc/labwatch/agent.token from ${SERVER_IP}." >&2
        return 1
    fi
}

_run_auth() {
    local pass="$1"
    shift
    if [ -n "$pass" ] && command -v sshpass >/dev/null 2>&1; then
        SSHPASS="$pass" sshpass -e "$@"
        return $?
    fi
    "$@"
}

HOSTS_ARG=""
SUDO_PASS=""
DO_FETCH=0
DO_UNINSTALL=0

while [ "$#" -gt 0 ]; do
    case "$1" in
        --host)       HOSTS_ARG="${HOSTS_ARG:+${HOSTS_ARG},}$2"; shift 2 ;;
        --ssh-user)   SSH_USER="$2"; shift 2 ;;
        --ssh-pass)   SUDO_PASS="$2"; shift 2 ;;
        --server-url) SERVER_URL="$2"; shift 2 ;;
        --fetch-creds) DO_FETCH=1; shift ;;
        --uninstall)  DO_UNINSTALL=1; shift ;;
        -h|--help)    usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

if [ "$DO_FETCH" = "1" ]; then
    fetch_creds
    exit 0
fi

if [ -z "$HOSTS_ARG" ]; then
    usage
    exit 1
fi

if [ "$DO_UNINSTALL" = "0" ] && [ ! -r "${CLIENT_DIR}/agent.token" ]; then
    if [ -r /etc/labwatch/agent.token ]; then
        install -m 0600 /etc/labwatch/agent.token "${CLIENT_DIR}/agent.token"
    else
        echo "▶ ${CLIENT_DIR}/agent.token not found — fetching automatically from ${DC_SSH_USER}@${SERVER_IP}..."
        fetch_creds || {
            echo "✘ Cannot deploy labwatch-agent without agent.token. Run './client/deploy.sh --fetch-creds' first." >&2
            exit 1
        }
    fi
fi

if [ -z "$SUDO_PASS" ]; then
    read -r -s -p "SSH / sudo password for ${SSH_USER}: " SUDO_PASS
    echo ""
fi

AGENT_TGZ=$(mktemp /tmp/labwatch_agent_XXXXXX.tar.gz)
TASK_SCRIPT=$(mktemp /tmp/labwatch_install_XXXXXX.sh)
trap 'rm -f "$AGENT_TGZ" "$TASK_SCRIPT"' EXIT

if [ "$DO_UNINSTALL" = "1" ]; then
    cp "${CLIENT_DIR}/uninstall.sh" "$TASK_SCRIPT"
    chmod 0700 "$TASK_SCRIPT"
else
    tar -C "$CLIENT_DIR" -czf "$AGENT_TGZ" agent
    {
        echo '#!/usr/bin/env bash'
        echo 'set -euo pipefail'
        payload_install_labwatch_agent
    } > "$TASK_SCRIPT"
    chmod 0700 "$TASK_SCRIPT"
fi

SSH_OPTS=(-o ConnectTimeout=6 -o StrictHostKeyChecking=accept-new)
IFS=',' read -r -a HOSTS <<< "$HOSTS_ARG"
FAILED=0

for h in "${HOSTS[@]}"; do
    h=$(printf '%s' "$h" | tr -d '[:space:]')
    [ -n "$h" ] || continue
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    if [ "$DO_UNINSTALL" = "1" ]; then
        echo "▶ [$h] Uninstalling labwatch-agent..."
        if ! _run_auth "$SUDO_PASS" scp "${SSH_OPTS[@]}" "$TASK_SCRIPT" "${SSH_USER}@${h}:/tmp/labwatch_uninstall.sh"; then
            echo "✘ [$h] SCP failed for uninstaller script." >&2; FAILED=$((FAILED + 1)); continue
        fi
        _rcmd="set -e; IFS= read -r _P; trap 'rm -f /tmp/labwatch_uninstall.sh 2>/dev/null || true' EXIT; chmod 0700 /tmp/labwatch_uninstall.sh; printf '%s\n' \"\$_P\" | sudo -S -p '' bash -c 'exec bash \"\$1\" --yes </dev/null' _ /tmp/labwatch_uninstall.sh"
        if printf '%s\n' "$SUDO_PASS" | _run_auth "$SUDO_PASS" ssh -T "${SSH_OPTS[@]}" "${SSH_USER}@${h}" "$_rcmd"; then
            echo "✔ [$h] labwatch-agent uninstalled."
        else
            echo "✘ [$h] Uninstall failed." >&2
            FAILED=$((FAILED + 1))
        fi
        continue
    fi
    echo "▶ [$h] Deploying labwatch-agent..."
    if ! _run_auth "$SUDO_PASS" scp "${SSH_OPTS[@]}" "$AGENT_TGZ" "${SSH_USER}@${h}:/tmp/labwatch-agent.tar.gz"; then
        echo "✘ [$h] SCP failed for tarball." >&2; FAILED=$((FAILED + 1)); continue
    fi
    if [ -r "${CLIENT_DIR}/agent.token" ]; then
        if ! _run_auth "$SUDO_PASS" scp "${SSH_OPTS[@]}" "${CLIENT_DIR}/agent.token" "${SSH_USER}@${h}:/tmp/labwatch-agent.token"; then
            echo "✘ [$h] SCP failed for agent.token." >&2; FAILED=$((FAILED + 1)); continue
        fi
    fi
    if ! _run_auth "$SUDO_PASS" scp "${SSH_OPTS[@]}" "$TASK_SCRIPT" "${SSH_USER}@${h}:/tmp/labwatch_install.sh"; then
        echo "✘ [$h] SCP failed for installer script." >&2; FAILED=$((FAILED + 1)); continue
    fi
    _rcmd="set -e; IFS= read -r _P; trap 'rm -f /tmp/labwatch_install.sh /tmp/labwatch-agent.tar.gz /tmp/labwatch-agent.token 2>/dev/null || true' EXIT; chmod 0700 /tmp/labwatch_install.sh; printf '%s\n' \"\$_P\" | sudo -S -p '' bash -c 'exec bash \"\$1\" </dev/null' _ /tmp/labwatch_install.sh"
    if printf '%s\n' "$SUDO_PASS" | _run_auth "$SUDO_PASS" ssh -T "${SSH_OPTS[@]}" "${SSH_USER}@${h}" "$_rcmd"; then
        echo "✔ [$h] labwatch-agent deployed."
    else
        echo "✘ [$h] Deployment failed." >&2
        FAILED=$((FAILED + 1))
    fi
done

exit "$FAILED"
