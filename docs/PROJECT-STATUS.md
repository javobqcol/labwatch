# Project Status — `labwatch`

> **Purpose:** Single source of truth for resuming work seamlessly across machines (desktop ↔ laptop). Update this file at the end of every milestone or session.

- **Last updated:** 2026-12-23
- **Active milestone:** **v2.1.1 Released + Active `dev` (`v2.2` UX)** — Interactive Remote Control (`noVNC` + on-demand `krfb` Wayland with fractional `display_scale`), Portal AD Group Access Management, Contract v1 `client_deploy` hook, hardened `labwatch-attention.service`, per-host speaker mute override. On `dev`: login password eye toggle, per-room drag-and-drop card ordering (`localStorage`), unified Appearance modal (Dark/Light theme, `center` vs `split` left login layout, and admin-only background), Exam Mode one-time browser close (`notify-send` + `SIGTERM`) on `→ exam`, and **Demo Mode (`MediaMTX`) Step 1** (`install-mediamtx.sh` pinned `v1.23.0` + SHA-256, `server/app/demo.py` control plane & WHIP/WHEP signaling proxy on `:8443`). **19/19 unit/integration tests passing**.
- **Next agreed milestone:** Demo Mode Step 2 (Portal WHIP button + WHEP viewer page + `session_agent.py` kiosk browser launcher) and live test on `v2-dc01`.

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
