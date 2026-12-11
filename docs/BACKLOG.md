# Future Ideas & Backlog — `labwatch`

> Prioritized ideas specific to `labwatch` (classroom / lab extension) parked for evaluation after v2.0.0.

## P1 — High Impact (v2.1)

- **Interactive Remote Control from the Teacher Portal (`:8443`):**
  - Upgrade clicking a student thumbnail from view-only zoom to optional **interactive mouse/keyboard control** inside the same authenticated `:8443` portal (no second login, minimal footprint — explicitly avoid full Apache Guacamole Tomcat/Java/DB stack).
  - Preferred lightweight architectures to evaluate on KDE Plasma 6 (Wayland):
    1. **Standalone `guacd` (C daemon, ~15 MB RAM) + Plasma 6 native `krdp` (RDP):** `labwatch` Python server acts as the WebSocket bridge to `guacd`, reusing teacher AD auth and native RDP performance.
    2. **`noVNC` (pure JS) + `krfb` (Wayland VNC):** ultra-simple fallback with a tiny Python WebSocket proxy inside `labwatch`.
  - Key technical check before coding: unattended/policy-authorized session start on Wayland/KWin without prompting the student.
- **Offline-First Compressed Student Folder Sync (Alternative to Folder Redirection):**
  - Classroom networks are often unreliable, so live network Folder Redirection can freeze or break sessions when the network drops.
  - Asynchronous, offline-first sync for selected folders (e.g. `Documents`, `Projects`): compressed archives/incremental sync (`zstd`) on the server, never blocks the desktop when offline, and follows the student automatically when switching classroom PCs.
- **Classroom Printing Control:**
  - Live teacher toggle to pause/resume printing in a room during exams (integrating with `linux-ad-gpo` CUPS hooks once implemented).
