# Future Ideas & Backlog — `labwatch`

> Prioritized ideas specific to `labwatch` (classroom / lab extension) parked for evaluation after v2.0.0.

## P1 — High Impact (v2.1)

- ~~**Interactive Remote Control from the Teacher Portal (`:8443`):**~~ **Implemented & verified live (v2.1)** — Native Debian 13 `novnc` + pure-stdlib RFC 6455 WebSocket↔VNC proxy inside `labwatch-server` (`:8443`) + on-demand `krfb --nodialog` via `app-org.kde.krfb@labwatch.service` and XDG `PermissionStore` (`kde-authorized`/`remote-desktop`/`org.kde.krfb`), Wayland fractional `display_scale` pointer compensation (`kscreen-doctor -j`), zero student popups, zero KWallet, automatic teardown on disconnect.
- ~~**Portal AD Group Access Management (`admin_groups`, `teacher_groups`, `allowed_groups`):**~~ **Implemented & verified live (v2.1)** — Admin-only Portal UI chip picker (fed by Core Contract v1 `/api/v1/directory/groups`) for `admin_groups` & `teacher_groups` (persisted atomically in `/var/lib/labwatch/access-groups.json` under unprivileged `User=labwatch`, immediate effect with zero restart) + same AD group chip picker & quick room Edit in *Manage Rooms* (`allowed_groups`), and narrowed default `TEACHER_GROUPS` (removed overly broad `staff`).
- **Offline-First Compressed Student Folder Sync (Alternative to Folder Redirection):**
  - Classroom networks are often unreliable, so live network Folder Redirection can freeze or break sessions when the network drops.
  - Asynchronous, offline-first sync for selected folders (e.g. `Documents`, `Projects`): compressed archives/incremental sync (`zstd`) on the server, never blocks the desktop when offline, and follows the student automatically when switching classroom PCs.
- **Classroom Printing Control:**
  - Live teacher toggle to pause/resume printing in a room during exams (integrating with `linux-ad-gpo` CUPS hooks once implemented).
