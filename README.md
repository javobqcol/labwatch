# labwatch

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Extension: linux-ad-gpo Contract v1](https://img.shields.io/badge/linux--ad--gpo-Contract%20v1.0-2ea44f.svg)](../linux-ad-gpo/docs/CONTRACT-V1.md)
[![Portal: Standalone HTTPS :8443](https://img.shields.io/badge/Teacher%20Portal-HTTPS%20%3A8443-0066CC.svg)](#standalone-https-teacher-portal)
[![Clients: Multi-Distro Plasma 6](https://img.shields.io/badge/Clients-Arch%20%7C%20Fedora%20%7C%20Debian%20%7C%20openSUSE-1793D1.svg)](#zero-conflict-client-integration)

> **Open-source multi-room classroom monitoring, exam control, and standalone HTTPS Teacher Portal — built as Extension #1 on top of [`linux-ad-gpo`](../linux-ad-gpo).**
>
> *Versión en español: [README.es.md](README.es.md)*

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph CORE["linux-ad-gpo Core (Contract v1)"]
        AD["Samba 4 AD DC<br/>(LDAPS / StartTLS)"]
        API["linux-ad-gpo-api (:8760)<br/>OUs · Computers · Inventory/MACs"]
    end

    subgraph LW["labwatch (Extension #1 — Unified HTTPS :8443)"]
        SRV["labwatch-server<br/>Multi-Room State · tmpfs Screens · WoL · Poweroff"]
        PORTAL["Teacher Portal (/)<br/>Direct AD Auth (Zero Cockpit / Zero sudo)"]
    end

    subgraph CLIENT["KDE Plasma 6 Workstation"]
        AG["labwatch-agent + heartbeat<br/>Hooks into *.d/ layers (20-labwatch)"]
    end

    SRV -- "extension:read token" --> API
    PORTAL -- "Direct LDAP bind (user@DOMAIN)" --> AD
    AG -- "HTTPS :8443 (/api/v1/*)" --> SRV
```

## Key Capabilities

- **Multi-Room Isolation (`Rooms`):** Independent computer labs and exam rooms resolved automatically by Active Directory OU (`match_type: "ou"`) or hostname prefix (`match_type: "prefix"`), each with its own mode, allowlist, audio mute, and power controls.
- **Standalone HTTPS Teacher Portal (`:8443`):** Direct AD authentication for teachers without Cockpit `:9090`, local Linux accounts, or `sudo`; IT administrators (`Domain Admins`) keep global visibility across all rooms.
- **Real-Time Classroom Controls:**
  - Live desktop thumbnails stored in RAM (`tmpfs`, protecting SSD endurance) + SDDM login-screen heartbeat.
  - Three modes per room or per host: `normal`, `exam` (editable URL allowlist + USB & terminal block), and `attention` (KWin fullscreen lock).
  - Speaker mute (`wpctl`), Wake-on-LAN (using MACs from `linux-ad-gpo` inventory), and single/batch/room remote poweroff with AD password re-verification.
- **Zero-Conflict Client Integration:** Plugs strictly into `linux-ad-gpo` client `*.d/` hooks (`xdg-layers.d/20-labwatch.conf`, Chrome/Firefox `20-labwatch.json`, `guards/$USER/konsole.labwatch`, `20-labwatch-usb.rules`, `inventory.d/labwatch.json`) and keeps Plasma 6 logout clean (`PartOf` only on `.timer`, never on `.service`).

## Status & Documentation

- [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) — Current milestone progress
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Extension architecture & hook contracts

## License

GNU General Public License v3.0 or later ([LICENSE](LICENSE)).
