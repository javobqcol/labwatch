# Project Status — `labwatch`

> **Purpose:** Single source of truth for resuming work seamlessly across machines (desktop ↔ laptop). Update this file at the end of every milestone or session.

- **Last updated:** 2026-12-14
- **Active milestone:** v2.1 P1 #1 **Interactive Remote Control (`noVNC` + on-demand `krfb` Wayland)** — Implemented pure-stdlib RFC 6455 WebSocket↔VNC proxy on `:8443` (`server/app/remote.py`), native Debian 13 `novnc` serving (`/novnc/*`), on-demand client `krfb` Wayland controller (`client/agent/remote_vnc.py` with `org.kde.krfb` XDG `PermissionStore`, `app-org.kde.krfb@labwatch.service`, ephemeral `0600` `krfbrc`, `firewalld` server-IP-only rule), Wayland fractional `display_scale` pointer compensation (`kscreen-doctor -j` -> `noVNC` `absX`/`absY`), and embedded Portal interactive/view-only viewer (EN/ES). **Verified live E2E & pixel-accurate in browser on `v2-dc01` ↔ `V2-ARCH` (Plasma 6.8.4 Wayland @ `1.2x` scale)**; 13/13 unit/integration tests passing.
- **Next agreed milestone:** Pair of simple group-driven access improvements agreed for next session: (1) `linux-ad-gpo` Machine GPO `sudo_groups` (`/etc/sudoers.d/50-linux-ad-gpo` validated with `visudo -cf`), and (2) `labwatch` Portal AD Group picker for `admin_groups`, `teacher_groups`, and room `allowed_groups` (via Core `/api/v1/directory/groups`). See `docs/BACKLOG.md`.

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
