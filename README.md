# labwatch

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Extension: linux-ad-gpo Contract v1](https://img.shields.io/badge/linux--ad--gpo-Contract%20v1.0-2ea44f.svg)](https://github.com/javobqcol/linux-ad-gpo/blob/main/docs/CONTRACT-V1.md)
[![Portal: Standalone HTTPS :8443](https://img.shields.io/badge/Teacher%20Portal-HTTPS%20%3A8443-0066CC.svg)](#quick-start-server-installation)
[![Clients: Multi-Distro Plasma 6](https://img.shields.io/badge/Clients-Arch%20%7C%20Fedora%20%7C%20Debian%20%7C%20openSUSE-1793D1.svg)](#deploying-clients-multi-distro)

> **Open-source multi-room classroom monitoring, exam control, and standalone HTTPS Teacher Portal — built as Extension #1 on top of [`linux-ad-gpo`](https://github.com/javobqcol/linux-ad-gpo).**
>
> *Versión en español: [README.es.md](README.es.md)*

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph CORE["linux-ad-gpo Core (Contract v1)"]
        AD["Samba 4 AD DC<br/>(LDAPS :636)"]
        API["linux-ad-gpo-api (:8760)<br/>OUs · Computers · Inventory/MACs"]
    end

    subgraph LW["labwatch (Extension #1 — Unified HTTPS :8443)"]
        SRV["labwatch-server<br/>Multi-Room State · tmpfs Screens · WoL · Poweroff"]
        PORTAL["Teacher Portal (/)<br/>Direct AD Auth (Zero Cockpit / Zero sudo)"]
    end

    subgraph CLIENT["KDE Plasma 6 Workstation (Arch · Fedora · Debian · openSUSE)"]
        AG["labwatch-heartbeat + labwatch-agent<br/>Hooks into *.d/ layers (20-labwatch)"]
    end

    SRV -- "extension:read token" --> API
    PORTAL -- "Direct LDAPS bind (user@DOMAIN)" --> AD
    AG -- "HTTPS :8443 (/api/v1/*)" --> SRV
```

## Key Capabilities

- **Multi-Room Isolation (`Rooms`):** Independent computer labs and exam rooms matched automatically by Active Directory OU (`match_type: "ou"`), hostname prefix (`match_type: "prefix"`), or fallback `all`, each with isolated mode, URL allowlist, speaker mute, and power controls.
- **Standalone Bilingual HTTPS Teacher Portal (`:8443`, EN/ES):**
  - Direct Samba AD authentication (`LDAPS :636`) — zero Cockpit `:9090`, zero local Linux accounts, zero `sudo` for teachers.
  - Role isolation: IT admins (`Domain Admins` / `labwatch-admins`) manage rooms across the whole organization; teachers see only their assigned rooms (`allowed_groups`).
  - **2 / 3 / 4 / 5 column** grid switcher, **checkbox multi-select** batch actions, circular SVG icon controls, and **Wide HD Focus Zoom (1 FPS)** that boosts capture resolution & framerate only on the single zoomed screen.
- **Real-Time Classroom Controls:**
  - Live Wayland/KDE desktop thumbnails stored in RAM (`tmpfs`, 64 MB, zero SSD wear) + SDDM login-screen online status.
  - Three modes per room or per host: `normal`, `exam` (editable URL allowlist + USB & terminal block), and `attention` (fullscreen lock overlay with teacher message).
  - Speaker mute (`wpctl`), Wake-on-LAN (using MACs from `linux-ad-gpo` inventory), and single/batch/room remote poweroff with AD password re-verification.
- **Zero-Conflict Client Integration:** Plugs strictly into `linux-ad-gpo` client `*.d/` hooks (`xdg-layers.d/20-labwatch.conf`, Chrome/Chromium/Brave/Edge/Firefox `20-labwatch.json`, `guards/$USER/konsole.labwatch`, `20-labwatch-usb.rules`, `inventory.d/labwatch.json`) and preserves Plasma 6 clean logout (`PartOf` on `.timer` only).

---

## Quick Start: Server Installation

Requires a running `linux-ad-gpo` server (Debian 13 + Samba 4 AD DC). Run on the Domain Controller:

```bash
git clone https://github.com/javobqcol/labwatch.git
cd labwatch
sudo ./server/install.sh
```

What `server/install.sh` automatically configures:
1. Auto-reads `/etc/linux-ad-gpo/server.conf` and provisions a scoped `extension:read` token via `linux-ad-gpo-token`.
2. Signs the HTTPS `:8443` certificate with the Domain CA (`/etc/linux-ad-gpo/pki/ca.pem`).
3. Registers `/etc/linux-ad-gpo/extensions.d/labwatch.json` so LabWatch appears automatically inside Cockpit → **Linux GPO Policies → Registered Extensions**.
4. Mounts 64 MB RAM `tmpfs` at `/run/labwatch/screens` and starts hardened `labwatch-server.service`.

### New Domain vs. Existing AD Domain (Classroom Starter Preset)

- **Existing domain with GPOs:** `apply-classroom-preset.sh` detects existing policy files and **skips automatically** — zero changes to your OUs, groups, or GPOs. Simply map your existing OUs/prefixes under **Manage Rooms** in `https://<DC-IP>:8443`.
- **Clean domain (0 GPOs):** Prompts `[y/N]` to apply 3 ready-to-use classroom GPOs (`labwatch-classroom-workstations`, `labwatch-students-desktop`, `labwatch-teachers-desktop`) plus `Teachers`/`Students` groups so schools can start immediately without manual GPO authoring. Removable anytime via:
  ```bash
  sudo /opt/labwatch/server/scripts/apply-classroom-preset.sh --clean
  ```

---

## Deploying Clients (Multi-Distro)

Tested live on **Arch Linux**, **Fedora KDE (SELinux Enforcing)**, **Debian 13 KDE**, and **openSUSE Tumbleweed** (must already have `linux-ad-gpo` client installed):

```bash
cp client/client.conf.example client/client.conf
# Edit SERVER_IP and SERVER_URL (https://dc01.<domain>:8443)

./client/deploy.sh --fetch-creds
./client/deploy.sh --host WKST-01,WKST-02 --ssh-user sysadmin
```

Open **`https://<DC-IP>:8443`** and sign in with any AD account in `Domain Admins` or `Teachers` (`TEACHER_GROUPS`).

---

## Documentation & Tests

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Extension architecture & Contract v1 hooks
- [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) — Milestone progress & verification commands
- Run tests locally: `python3 -m unittest discover -s tests -v`

## License

GNU General Public License v3.0 or later ([LICENSE](LICENSE)).
