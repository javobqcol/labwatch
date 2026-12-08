# AGENTS.md — `labwatch`

> Read this file and [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) **first** whenever starting or resuming work (especially when switching between desktop and laptop).

## Mission & Boundaries

`labwatch` is **Extension #1** built on top of `linux-ad-gpo` ([Contract v1](../linux-ad-gpo/docs/CONTRACT-V1.md)). It provides real-time classroom monitoring, multi-room isolation (`Rooms`), exam/attention modes, Wake-on-LAN / remote poweroff, and an independent HTTPS Teacher Portal authenticated directly against Active Directory (zero Cockpit `:9090` or `sudo` access required for teachers).

### Hard Rules

1. **Consume Contract v1 cleanly:** Never duplicate AD directory discovery, GPO evaluation, or host MAC inventory owned by `linux-ad-gpo`. Consume `/etc/linux-ad-gpo/server.conf` and `/api/v1/{directory,inventory}` with a scoped `extension:read` token.
2. **Never mutate core-owned client files:** Integrate exclusively via `linux-ad-gpo` client `*.d/` hooks:
   - `/etc/linux-ad-gpo/xdg-layers.d/20-labwatch.conf` (never write to `$HOME/.config/kdeglobals`)
   - Chrome/Chromium `20-labwatch.json` + `/run/linux-ad-gpo/firefox-policies.d/20-labwatch.json`
   - Execution guards `/run/linux-ad-gpo/guards/$USER/<app>.labwatch`
   - Polkit `/etc/polkit-1/rules.d/20-labwatch-usb.rules`
   - Inventory snippet `/run/linux-ad-gpo/inventory.d/labwatch.json`
3. **Preserve Plasma 6 clean logout:** Never put `PartOf=graphical-session.target` on `labwatch-agent.service` (only on `labwatch-agent.timer`).
4. **Single unified HTTPS port (`:8443`):** Serve both the Teacher Portal (`/`) and agent API (`/api/v1/*`) on HTTPS `:8443`, reusing the domain CA (`/etc/linux-ad-gpo/pki/ca.pem`) when present.
5. **Agreement before big changes & Git continuity:** Align with the maintainer before starting a new milestone, and always update [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) before finishing a session.
6. **i18n by default:** English (`en`) default + complete Spanish (`es`) translations.

## Key References

- Current progress & next step: [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md)
- Extension architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Core Contract v1 (in sibling repo): `../linux-ad-gpo/docs/CONTRACT-V1.md`
- Legacy v1.x reference (read-only production repo): `../despliegue-inemmac`
