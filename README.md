# labwatch

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Release: v2.2.0](https://img.shields.io/badge/Release-v2.2.0-0066CC.svg)](#key-capabilities-v220)
[![Extension: linux-ad-gpo Contract v1](https://img.shields.io/badge/linux--ad--gpo-Contract%20v1.0-2ea44f.svg)](https://github.com/javobqcol/linux-ad-gpo/blob/main/docs/CONTRACT-V1.md)
[![Portal: Standalone HTTPS :8443](https://img.shields.io/badge/Teacher%20Portal-HTTPS%20%3A8443-0066CC.svg)](#quick-start-installation)
[![Clients: Multi-Distro Plasma 6](https://img.shields.io/badge/Clients-Arch%20%7C%20Fedora%20%7C%20Debian%20%7C%20openSUSE-1793D1.svg)](#deploying-clients-multi-distro)

> **Open-source multi-room classroom monitoring, exam/attention control, on-demand noVNC remote control, and standalone HTTPS Teacher Portal — built as Extension #1 on top of [`linux-ad-gpo`](https://github.com/javobqcol/linux-ad-gpo).**
>
> *Versión en español: [README.es.md](README.es.md)*

---

## Screenshots

![LabWatch Teacher Portal Classroom Grid](docs/screenshots/portal-grid.png)
*Standalone HTTPS `:8443` Teacher Portal: multi-room selector, Normal / Exam / Attention modes, per-host mute, Wake-on-LAN, and live workstation thumbnails (including AD `thumbnailPhoto` on lockscreen).*

![LabWatch On-Demand Interactive Remote Control (noVNC + Wayland krfb)](docs/screenshots/remote-control-novnc.png)
*On-demand interactive remote control over HTTPS `:8443` (WebSocket noVNC proxy + Plasma 6 Wayland `krfb` with fractional display scaling compensation).*

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph CORE["linux-ad-gpo Core (Contract v1)"]
        AD["Samba 4 AD DC<br/>(LDAPS :636)"]
        API["linux-ad-gpo-api (:8760)<br/>OUs · Computers · Groups · Inventory/MACs"]
    end

    subgraph LW["labwatch v2.1 (Extension #1 — Unified HTTPS :8443)"]
        SRV["labwatch-server<br/>Multi-Room State · tmpfs Screens · WebSocket noVNC Proxy · WoL"]
        PORTAL["Teacher Portal (/)<br/>Direct AD Auth (Zero Cockpit / Zero sudo)"]
    end

    subgraph CLIENT["KDE Plasma 6 Workstation (Arch · Fedora · Debian · openSUSE)"]
        AG["labwatch-heartbeat + labwatch-agent + on-demand krfb<br/>Hooks into *.d/ layers (20-labwatch)"]
    end

    SRV -- "extension:read token" --> API
    PORTAL -- "Direct LDAPS bind (user@DOMAIN)" --> AD
    AG -- "HTTPS :8443 (/api/v1/*)" --> SRV
```

---

## Key Capabilities (`v2.2.0`)

- **Multi-Room Isolation (`Rooms`):** Independent computer labs matched automatically by Active Directory OU (`match_type: "ou"`), hostname prefix (`match_type: "prefix"`), or fallback `all`, each with isolated mode, URL allowlist, speaker mute, and power controls.
- **Standalone Bilingual HTTPS Teacher Portal (`:8443`, EN/ES):**
  - Direct Samba AD authentication (`LDAPS :636`) — zero Cockpit `:9090`, zero local Linux accounts, zero `sudo` for teachers.
  - **Built-in AD Group Picker:** Configure `admin_groups`, `teacher_groups`, and per-room `allowed_groups` directly from the portal without editing config files.
  - **2 / 3 / 4 / 5 column** grid switcher, checkbox multi-select batch actions, and **Wide HD Focus Zoom (1 FPS)** boosting capture resolution only on the single focused screen.
- **On-Demand Interactive Remote Control (noVNC + Wayland `krfb`):**
  - Embedded noVNC client served over the same HTTPS `:8443` port via a pure-Python RFC 6455 WebSocket-to-TCP proxy (zero extra open server ports).
  - Launches `krfb` on the student's KDE Plasma 6 Wayland session strictly on demand (ephemeral one-time VNC password, automatic fractional `display_scale` compensation, idle auto-stop, and firewalld rich rule restricted to the LabWatch server IP).
- **Real-Time Classroom Controls:**
  - Live Wayland/KDE desktop thumbnails stored in RAM (`tmpfs`, 64 MB, zero SSD wear) + SDDM login-screen online status.
  - Three modes per room or per individual workstation: `normal`, `exam` (editable URL allowlist + USB & terminal block), and `attention` (fullscreen lock overlay with teacher message).
  - **Room-wide & per-host speaker mute** (`wpctl`/`pactl`), Wake-on-LAN (using MACs from `linux-ad-gpo` inventory), and single/batch/room remote poweroff with AD password re-verification.
- **Zero-Conflict Contract v1 Integration:**
  - Registers `extensions.d/labwatch.json` with 3 school **GPO Wizard presets** and the **`client_deploy`** hook (one checkbox inside Cockpit *Client Deploy*).
  - Plugs strictly into `linux-ad-gpo` client `*.d/` hooks (`20-labwatch.*`), preserves Plasma 6 clean logout (`PartOf` on `.timer` only), and includes full server & client uninstallers (`man labwatch(8)`).

> **Desktop requirement:** `labwatch-agent` targets **KDE Plasma 6** workstations (Wayland `spectacle` + `krfb` + XDG Kiosk). Core `linux-ad-gpo` supports both KDE Plasma 6 and GNOME.

---

## Quick Start: Installation

Requires a running `linux-ad-gpo` server (Debian 13 + Samba 4 AD DC). On the Domain Controller, run **1 command**:

```bash
sudo linux-ad-gpo-ext install https://github.com/javobqcol/labwatch.git
```

*(Or clone manually and run `sudo ./server/install.sh`.)*

What `server/install.sh` automatically configures:
1. Reads `/etc/linux-ad-gpo/server.conf` and creates a scoped `extension:read` token via `linux-ad-gpo-token`.
2. Signs the HTTPS `:8443` certificate with the Domain CA (`/etc/linux-ad-gpo/pki/ca.pem`).
3. Installs `novnc`, mounts 64 MB RAM `tmpfs` at `/run/labwatch/screens`, starts hardened `labwatch-server.service`, installs `man labwatch(8)`, and registers `/etc/linux-ad-gpo/extensions.d/labwatch.json`.

### Deploying Clients (Multi-Distro KDE Plasma 6)

- **Via Cockpit (recommended):** Open **Cockpit (`:9090`) → Client Deploy**, select workstations, check **Install LabWatch client**, and click **Run Deployment**.
- **Via CLI:**
  ```bash
  sudo /opt/labwatch/client/deploy.sh --host 10.0.10.50,10.0.10.51 --ssh-user linux-ad-gpo-deploy
  ```

### Clean Uninstall (Zero Impact on `linux-ad-gpo` Core)

```bash
# Remove client agent & all 5 labwatch *.d/ hooks from workstations
sudo /opt/labwatch/client/deploy.sh --host 10.0.10.50,10.0.10.51 --ssh-user linux-ad-gpo-deploy --uninstall

# Remove server cleanly via Contract v1 (add --purge to wipe /etc/labwatch and /var/lib/labwatch)
sudo linux-ad-gpo-ext uninstall labwatch --yes
```

---

## Multi-Room Deployment Playbook (Best Practice for Schools)

Avoid creating OUs named after individual teachers (`OU=Teacher1`) — teachers rotate rooms and grades every year. Separate **physical structure (OUs)** from **permissions (AD Security Groups)**:

```text
OU=Workstations                ← Shared machine GPOs (Flatpaks, browser, power)
 ├── OU=Room-1                 ← Physical PCs in Room 1 (and Room 1 CUPS printer)
 ├── OU=Room-2                 ← Physical PCs in Room 2
 └── OU=Room-3                 ← Physical PCs in Room 3

OU=Users
 ├── OU=Teachers               ← Teachers (no student Kiosk restrictions)
 └── OU=Students               ← Shared student GPOs (Kiosk, USB, browser)
```

### Guaranteeing Each Teacher Sees Only Their Own Room(s)
1. **Create AD security groups** per physical room (`teachers-room1`, `teachers-room2`, …) and add each teacher only to the room(s) they teach in — **do not** put regular teachers in `Domain Admins` (admins see all rooms).
2. **In LabWatch (`https://<DC-IP>:8443`) → Manage Rooms (as Admin):**
   - Create `Room 1` (`Match: AD OU` → `OU=Room-1,OU=Workstations`, `Allowed Groups`: `teachers-room1`).
   - Repeat for `Room 2`, `Room 3`, etc. *(Members of any room's `allowed_groups` can sign in as teachers automatically.)*
3. **Delete or restrict the default `All Workstations` room** (any room with empty `allowed_groups` is visible to all teachers).

The server enforces isolation on every endpoint (`403 Forbidden` for thumbnails, Attention/Exam modes, poweroff, or noVNC outside a teacher's authorized rooms). If two teachers share Room 2 (morning/afternoon), add both to `teachers-room2`. Next school year, reassigning a teacher is a 5-second group change.

---

## Documentation & Tests

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Extension architecture & Contract v1 hooks
- [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) — Milestone progress & verification commands
- [docs/BACKLOG.md](docs/BACKLOG.md) — Planned `v2.2` features (remote control desktop notification, instant open URL / broadcast message, exam printing pause)
- Manual page on server: `man labwatch(8)`

```bash
# Run unit & integration tests
python3 -m unittest discover -s tests -v
```

## License

GNU General Public License v3.0 or later ([LICENSE](LICENSE)).
