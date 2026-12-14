# Future Ideas & Backlog — `labwatch`

> Prioritized ideas specific to `labwatch` (classroom / lab extension) parked for evaluation after v2.0.0.

## P1 — High Impact (v2.1)

- ~~**Interactive Remote Control from the Teacher Portal (`:8443`):**~~ **Implemented & verified live (v2.1)** — Native Debian 13 `novnc` + pure-stdlib RFC 6455 WebSocket↔VNC proxy inside `labwatch-server` (`:8443`) + on-demand `krfb --nodialog` via `app-org.kde.krfb@labwatch.service` and XDG `PermissionStore` (`kde-authorized`/`remote-desktop`/`org.kde.krfb`), Wayland fractional `display_scale` pointer compensation (`kscreen-doctor -j`), zero student popups, zero KWallet, automatic teardown on disconnect.
- **Portal AD Group Access Management (`admin_groups`, `teacher_groups`, `allowed_groups`):**
  - Allow LabWatch admins to configure `admin_groups` and `teacher_groups` directly from the Teacher Portal UI (persisted cleanly without SSH edits to `/etc/labwatch/server.conf`), using an AD group chip picker fed by Core Contract v1 `/api/v1/directory/groups`.
  - Add the same AD group autocomplete/chip picker to *Manage Rooms* (`allowed_groups`) and narrow the default `TEACHER_GROUPS` (remove overly broad `staff` default).
- **Offline-First Compressed Student Folder Sync (Alternative to Folder Redirection):**
  - Classroom networks are often unreliable, so live network Folder Redirection can freeze or break sessions when the network drops.
  - Asynchronous, offline-first sync for selected folders (e.g. `Documents`, `Projects`): compressed archives/incremental sync (`zstd`) on the server, never blocks the desktop when offline, and follows the student automatically when switching classroom PCs.
- **Classroom Printing Control:**
  - Live teacher toggle to pause/resume printing in a room during exams (integrating with `linux-ad-gpo` CUPS hooks once implemented).
