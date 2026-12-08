# Project Status — `labwatch`

> **Purpose:** Single source of truth for resuming work seamlessly across machines (desktop ↔ laptop). Update this file at the end of every milestone or session.

- **Last updated:** 2026-12-08
- **Active milestone:** Hito 4 — `labwatch-server` Unified HTTPS `:8443` Server + Multi-Room Engine + Direct AD Teacher Portal (**completed & locally verified**)
- **Next agreed milestone:** Hito 5 — `labwatch/client/` multi-distro agent wired strictly into `linux-ad-gpo` Contract v1 `*.d/` hooks + end-to-end live validation on `v2-dc01` and the 4 KDE Plasma 6 VMs

---

## Roadmap & Progress

| Milestone | Scope | Status |
|---|---|---|
| **Hito 0** | Governance, Git continuity (`AGENTS.md`, `PROJECT-STATUS.md`), `ARCHITECTURE.md`, `LICENSE`, starter CI | **Done** (`be4da84`) |
| **Hito 4** | `server/`: Unified HTTPS `:8443` server (`labwatch-server`), `core_client.py` (Contract v1), Multi-Room isolation (`rooms.json` by OU/prefix/all), direct AD LDAPS/StartTLS Teacher Portal (EN/ES), RAM `tmpfs` screens, WoL, AD-confirmed poweroff, Debian 13 installer (`server/install.sh`), unit & integration tests | **Done** (verified locally) |
| **Hito 5** | `client/`: Multi-distro `deploy.sh` + modular `client/agent/` wired into `linux-ad-gpo` `*.d/` hooks (XDG layer, Chrome/Firefox, guards, Polkit, `inventory.d`) + end-to-end VM validation | Pending |

---

## What Was Built & Verified in Hito 4

- **Unified HTTPS `:8443` Server (`server/app/`):**
  - `config.py` (inherits `DOMAIN`, `REALM`, `DC_SERVERS`, `GPO_API_PORT`, `ORG_NAME` from `/etc/linux-ad-gpo/server.conf`).
  - `core_client.py` (consumes `/api/v1/{directory/computers,directory/ous,inventory}` strictly with scoped `extension:read` token).
  - `rooms.py` (independent Multi-Room engine matching hosts by AD OU, hostname prefix, or `all`, per-room modes `normal`/`exam`/`attention`, allowlists, speaker mute, per-host overrides, TTL poweroff queue).
  - `auth_ad.py` (direct Samba 4 AD LDAPS/StartTLS auth via `ldapsearch`/`ldapwhoami` with `0600` temp password file, admin/teacher role mapping, sliding-window rate limiting, and AD password re-verification for poweroff).
  - `sessions.py` (HMAC-SHA256 `HttpOnly; Secure; SameSite=Strict` cookies + per-session CSRF tokens).
  - `screens.py` (RAM `tmpfs` JPEG store with magic-byte/size/traversal guards + live heartbeats) & `wol.py` (pure-Python UDP Magic Packet sender).
  - `server.py` (unified `ThreadingHTTPServer` serving Portal static files, Teacher/Admin API, Agent API, and JSONL audit log).
- **Bilingual Teacher Portal (`server/portal/`):** `index.html`, `style.css`, `app.js`, `i18n/{en,es}.json` (auto language detection, room selector, live thumbnail grid + zoom modal, Normal/Exam/Attention controls, Mute, WoL, AD-confirmed Poweroff, and admin Room Manager synced with Core AD OUs).
- **Installer (`server/install.sh`):** Provisions scoped `extension:read` token via `linux-ad-gpo-token`, signs HTTPS `:8443` cert with `/etc/linux-ad-gpo/pki/ca.pem`, registers `/etc/linux-ad-gpo/extensions.d/labwatch.json`, mounts 64 MB `tmpfs` `/run/labwatch/screens`, and enables hardened `labwatch-server.service`.
- **Verification:** `bash -n`, `py_compile`, `node --check`, JSON validation, i18n EN/ES key parity, and full unit/integration test suite passing (`tests/test_labwatch_server.py`).

---

## Verification Commands

```bash
bash -n server/install.sh
python3 -m py_compile $(find server tests -name '*.py')
node --check server/portal/app.js
python3 -m unittest discover -s tests -v
```
