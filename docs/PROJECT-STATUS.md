# Project Status — `labwatch`

> **Purpose:** Single source of truth for resuming work seamlessly across machines (desktop ↔ laptop). Update this file at the end of every milestone or session.

- **Last updated:** 2026-12-26
- **Active milestone:** **v2.2.0 Released (`main`) + `guacd` RDP backend implemented on `dev`** — Added opt-in `install-guacd.sh` (`podman` + `guacamole/guacd:1.6.0` on `127.0.0.1:4822`), pure-stdlib `server/app/guac_proxy.py`, self-hosted `guacamole-common.min.js` v1.6.0 (76 KB), `/api/v1/rooms/<room>/remote/<host>/rdp-ws`, automatic `grd-rdp` capability reporting & `grdctl rdp` ephemeral TLS/credentials lifecycle in `client/agent/remote_vnc.py`, and Portal modal integration (preserving `noVNC` for KDE/`grd-vnc`). **28/28 unit/integration tests passing**.
- **Next agreed milestone:** Test `guacd`/RDP live against Ubuntu 26.04 GNOME 50.2 (`v2-ubuntu`), then run real-school Demo Mode testing.

---

## Roadmap & Progress

| Milestone | Scope | Status |
|---|---|---|
| **Hito 0** | Governance, Git continuity (`AGENTS.md`, `PROJECT-STATUS.md`), `ARCHITECTURE.md`, `LICENSE`, starter CI | **Done** (`be4da84`) |
| **Hito 4** | `server/`: Unified HTTPS `:8443` server (`labwatch-server`), `core_client.py` (Contract v1), Multi-Room isolation (`rooms.json` by OU/prefix/all), direct AD LDAPS/StartTLS Teacher Portal (EN/ES), RAM `tmpfs` screens, WoL, AD-confirmed poweroff, Debian 13 installer (`server/install.sh`), tests | **Done** (`4e4a833`, live on `v2-dc01`) |
| **Hito 5** | `client/`: Multi-distro `deploy.sh` + modular `client/agent/` wired into all 5 `linux-ad-gpo` `*.d/` hooks (XDG layer, Chrome/Brave/Edge/Firefox, `konsole.labwatch`, Polkit USB, `inventory.d/labwatch.json`), Focus Turbo-FPS wide HD zoom, 2/3/4/5 column selector, checkbox multi-select batch actions, SVG icon buttons, safe opt-in `apply-classroom-preset.sh` + bilingual `README` v2.0.0 + tests | **Done** (verified live 4/4 distros + 8/8 tests) |

---

## Verification Commands

```bash
find server client -name '*.sh' -exec bash -n {} +
find server client tests -name '*.py' -exec python3 -m py_compile {} +
node --check server/portal/app.js
python3 -m unittest discover -s tests -v
```
