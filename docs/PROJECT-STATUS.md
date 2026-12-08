# Project Status — `labwatch`

> **Purpose:** Single source of truth for resuming work seamlessly across machines (desktop ↔ laptop). Update this file at the end of every milestone or session.

- **Last updated:** 2026-12-07
- **Active milestone:** Hito 0 — Governance, continuity & extension architecture (**completed, pending review**)
- **Waiting on:** `linux-ad-gpo` Hitos 1–3 (Core API, Server, Multi-distro Client + `*.d/` hooks)
- **Next milestone in this repo:** Hito 4 — `labwatch-server` Multi-Room engine + HTTPS Teacher Portal (`:8443`) with direct AD auth + `pytest`

---

## Roadmap & Progress

| Milestone | Scope | Status |
|---|---|---|
| **Hito 0** | Governance, Git continuity (`AGENTS.md`, `PROJECT-STATUS.md`), `ARCHITECTURE.md`, `LICENSE`, starter CI | **Done** |
| **Hito 4** | `server/`: Unified HTTPS `:8443` server (`labwatch-server`), `core_client.py` (Contract v1), Multi-Room isolation (`rooms.json` by OU or prefix), direct AD LDAPS/StartTLS Teacher Portal, `tmpfs` screens, `pytest` | Pending |
| **Hito 5** | `client/`: Multi-distro `deploy.sh` + modular `client/agent/` wired into `linux-ad-gpo` `*.d/` hooks (XDG layer, Chrome/Firefox, guards, Polkit, `inventory.d`) + end-to-end VM validation | Pending |

---

## Locked Decisions

1. **Extension #1 on `linux-ad-gpo` Contract v1:** Registered via `/etc/linux-ad-gpo/extensions.d/labwatch.json` and authenticated to Core API using a scoped `extension:read` token.
2. **Unified HTTPS `:8443`:** Single HTTPS port for Teacher Portal + Agent API, leveraging `/etc/linux-ad-gpo/pki/ca.pem`.
3. **Zero Cockpit / zero `sudo` for teachers:** Direct AD LDAP bind (`user@DOMAIN`) with signed `HttpOnly; Secure; SameSite=Strict` HMAC sessions, CSRF protection, rate limiting, and AD password re-verification for destructive poweroff actions.
4. **Multi-Room (`Rooms`):** Independent room modes (`normal`, `exam`, `attention`), per-room allowlists, speaker mute, WoL, and batch poweroff matched by AD OU or host prefix.
5. **Non-destructive client hooks:** Uses `xdg-layers.d/20-labwatch.conf`, `firefox-policies.d/20-labwatch.json`, `guards/$USER/konsole.labwatch`, `20-labwatch-usb.rules`, and `inventory.d/labwatch.json`.

---

## Verification Commands

```bash
# Once Hito 4+ code exists:
pytest -v
```
