# Project Status — `labwatch`

> **Purpose:** Single source of truth for resuming work seamlessly across machines (desktop ↔ laptop). Update this file at the end of every milestone or session.

- **Last updated:** 2026-12-15
- **Active milestone:** v2.1 P1 #2 **Portal AD Group Access Management (`admin_groups`, `teacher_groups`, `allowed_groups`)** — Added Contract v1 Core group lookup (`GET /api/v1/core/groups` via Core `/api/v1/directory/groups`), admin-only `GET`/`POST /api/v1/settings/access` persisted cleanly to `/var/lib/labwatch/access-groups.json` (`0640`, compatible with unprivileged `User=labwatch` & read-only `/etc/labwatch/server.conf`, zero-restart live effect), reusable AD Group Chip Picker in the Teacher Portal (*Portal Access Groups* + *Manage Rooms* with quick Edit), and narrowed default `TEACHER_GROUPS` (removed `staff`). Also hardened Attention overlay to run in its own `labwatch-attention.service` systemd user unit (preventing oneshot cgroup SIGTERM flicker) and made `client/deploy.sh` auto-fetch `agent.token`. Builds on v2.1 P1 #1 **Interactive Remote Control (`noVNC` + on-demand `krfb` Wayland)**; **15/15 unit/integration tests passing**.
- **Next agreed milestone:** Evaluate remaining v2.1 P1 items in `docs/BACKLOG.md` (Offline-First Student Folder Sync or Classroom Printing Control) and coordinate with `linux-ad-gpo` next P1.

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
