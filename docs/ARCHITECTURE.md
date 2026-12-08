# Architecture — `labwatch` (Extension #1 for `linux-ad-gpo`)

`labwatch` is a classroom monitoring and teacher control suite designed as an independent extension layered on top of **`linux-ad-gpo` Extension Contract v1** (`../linux-ad-gpo/docs/CONTRACT-V1.md`).

---

## 1. Server Components (`labwatch-server`, HTTPS `:8443`)

- **Core Integration (`core_client.py`):**
  - Reads `/etc/linux-ad-gpo/server.conf` during installation to auto-detect `DOMAIN`, `REALM`, `DC_SERVERS`, `GPO_API_PORT`, and `/etc/linux-ad-gpo/pki/ca.pem`.
  - Registers `/etc/linux-ad-gpo/extensions.d/labwatch.json`.
  - Queries `GET /api/v1/directory/computers`, `GET /api/v1/directory/ous`, and `GET /api/v1/inventory` (MAC addresses for Wake-on-LAN) using a scoped `extension:read` token.
  - Can run either co-located on the Domain Controller or on a dedicated monitoring host.
- **Multi-Room Engine (`rooms.py`):**
  - Rooms defined in `/etc/labwatch/rooms.json` map hosts by **AD OU** (`match_type: "ou"`) or **hostname prefix** (`match_type: "prefix"`).
  - Each room maintains independent mode (`normal`, `exam`, `attention`), exam URL allowlist, speaker mute, per-host overrides, and poweroff queue.
- **HTTPS Teacher Portal (`portal/`, `auth_ad.py`, `sessions.py`):**
  - Standalone web UI outside Cockpit `:9090` — teachers never receive local Linux accounts or `sudo`.
  - Direct Samba AD authentication (`ldaps://<DC>:636` or `ldap://` + StartTLS).
  - Roles: `admin` (`Domain Admins` / configured IT group — sees all rooms + room management) vs `teacher` (configured group or per-room `allowed_groups` — sees only assigned rooms).
  - HMAC-SHA256 signed cookies (`HttpOnly`, `Secure`, `SameSite=Strict`), CSRF tokens on state-changing requests, login rate-limiting, and AD password re-confirmation before queueing poweroff.
- **SSD-Safe Live Screens (`screens.py`):**
  - Live JPEG thumbnails and SDDM/session heartbeats stored in RAM (`tmpfs` mounted at `/run/labwatch/screens`, 32–64 MB).

---

## 2. Client Components (`labwatch-agent`, Multi-Distro KDE Plasma 6)

Plugs exclusively into `linux-ad-gpo` client extension hooks:

| Mechanism | File / Hook Owned by `labwatch` | Effect |
|---|---|---|
| KDE Kiosk overlay | `/etc/linux-ad-gpo/xdg-layers.d/20-labwatch.conf` -> `/run/labwatch/xdg/$USER/` | Overrides base GPO (`50-core`) during `exam`/`attention`; deleted cleanly on `normal`. Never edits `$HOME/.config/kdeglobals`. |
| Chrome / Chromium | `/etc/opt/chrome/policies/managed/20-labwatch.json` (and `/etc/chromium/...`) | Restricts URLs in `exam` or blocks browsing in `attention`; `{}` in `normal`. |
| Firefox / ESR | `/run/linux-ad-gpo/firefox-policies.d/20-labwatch.json` + `linux-ad-gpo-merge-firefox` | Composes exam/attention browser restrictions on top of `10-core.json` atomically. |
| Terminal guard | `/run/linux-ad-gpo/guards/$USER/konsole.labwatch` | Blocks `konsole` during `exam`/`attention` without touching core's `konsole.core`. |
| USB blocking | `/etc/polkit-1/rules.d/20-labwatch-usb.rules` | Denies USB mounts during `exam`/`attention`; returns `undefined` otherwise to delegate to `49-linux-ad-gpo-usb.rules`. |
| Inventory telemetry | `/run/linux-ad-gpo/inventory.d/labwatch.json` | Reports `labwatch` agent version, assigned room, and mode into central Core inventory. |
| Systemd units | `labwatch-agent.service` (no `PartOf`), `labwatch-agent.timer` (`PartOf=graphical-session.target`), `labwatch-heartbeat.{service,timer}` | Safe Plasma 6 logout + SDDM online status & remote poweroff when no user is logged in. |
