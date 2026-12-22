# Future Ideas & Backlog — `labwatch`

> Prioritized ideas specific to `labwatch` (classroom / lab extension) parked for evaluation after v2.0.0.

## P1 — High Impact (v2.1)

- ~~**Interactive Remote Control from the Teacher Portal (`:8443`):**~~ **Implemented & verified live (v2.1)** — Native Debian 13 `novnc` + pure-stdlib RFC 6455 WebSocket↔VNC proxy inside `labwatch-server` (`:8443`) + on-demand `krfb --nodialog` via `app-org.kde.krfb@labwatch.service` and XDG `PermissionStore` (`kde-authorized`/`remote-desktop`/`org.kde.krfb`), Wayland fractional `display_scale` pointer compensation (`kscreen-doctor -j`), zero student popups, zero KWallet, automatic teardown on disconnect.
- ~~**Portal AD Group Access Management (`admin_groups`, `teacher_groups`, `allowed_groups`):**~~ **Implemented & verified live (v2.1)** — Admin-only Portal UI chip picker (fed by Core Contract v1 `/api/v1/directory/groups`) for `admin_groups` & `teacher_groups` (persisted atomically in `/var/lib/labwatch/access-groups.json` under unprivileged `User=labwatch`, immediate effect with zero restart) + same AD group chip picker & quick room Edit in *Manage Rooms* (`allowed_groups`), and narrowed default `TEACHER_GROUPS` (removed overly broad `staff`).
- ~~**Per-Host Speaker Mute Override:**~~ **Implemented & verified live (v2.1)** — Per-host `mute_speakers` override in `host_overrides` + speaker icon button on every online host card (preserves individual mute when returning room to `normal`, resets on room-wide speaker toggle, zero client reinstall required).

## P1 — Next Release (v2.2)

- **Remote Control Transparency Notification:** Desktop notification (`notify-send`) on the student workstation whenever a teacher opens or closes an interactive noVNC remote assistance session (`"Remote assistance started by <teacher>"`).
- **Instant Open URL / Broadcast Message to Room:** One-click teacher action to open a URL (`xdg-open`) or show a non-blocking toast notification across all active workstations in a room (or selected hosts).
- **Classroom Printing Control:**
  - Live teacher toggle to pause/resume printing in a room during exams (integrating with `linux-ad-gpo` CUPS hooks).

## P2 — Future Evaluation (v2.3+)

- **Teacher Screen Broadcast ("Demo Mode"):** Stream teacher screen to classroom workstations (requires careful bandwidth/compression throttling for weak Wi-Fi networks).
- **Offline-First Compressed Student Folder Sync:** Moved to `linux-ad-gpo` Core P2 backlog (belongs in fleet/profile layer rather than classroom monitoring; can also be deployed standalone via Logon Scripts for weak-Wi-Fi schools).
- ~~**Teacher Portal Login Password Eye Toggle:**~~ **Done (`dev`, 2026-12-20)** — Accessible show/hide password toggle (`#btn_login_pw_toggle`) on the Teacher Portal login form.
- ~~**Teacher Portal Custom Background:**~~ **Done (`dev`, 2026-12-21)** — Client-side background picker (`#btn_bg_picker`) with 5 presets + custom local image upload (≤2 MB) persisted in `localStorage["labwatch:portal_bg"]` (zero server bloat).
- ~~**Per-Room Drag-and-Drop Card Ordering:**~~ **Done (`dev`, 2026-12-20)** — Drag & drop student cards in `#hosts_grid` with per-room order persisted in `localStorage` (`labwatch:card_order:<room.id>`).
- **Login Screen Appearance & Layout Presets:** Extend `labwatch` login screen (`:8443`) with SDDM-style options: wallpaper/background picker (accessible from `.login-foot` or server-wide default in `server.conf`), layout preset (`center` vs `split`/left), and Light/Dark theme toggle.
