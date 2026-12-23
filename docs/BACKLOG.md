# Future Ideas & Backlog — `labwatch`

> Prioritized ideas specific to `labwatch` (classroom / lab extension) parked for evaluation after v2.0.0.

## P1 — High Impact (v2.1)

- ~~**Interactive Remote Control from the Teacher Portal (`:8443`):**~~ **Implemented & verified live (v2.1)** — Native Debian 13 `novnc` + pure-stdlib RFC 6455 WebSocket↔VNC proxy inside `labwatch-server` (`:8443`) + on-demand `krfb --nodialog` via `app-org.kde.krfb@labwatch.service` and XDG `PermissionStore` (`kde-authorized`/`remote-desktop`/`org.kde.krfb`), Wayland fractional `display_scale` pointer compensation (`kscreen-doctor -j`), zero student popups, zero KWallet, automatic teardown on disconnect.
- ~~**Portal AD Group Access Management (`admin_groups`, `teacher_groups`, `allowed_groups`):**~~ **Implemented & verified live (v2.1)** — Admin-only Portal UI chip picker (fed by Core Contract v1 `/api/v1/directory/groups`) for `admin_groups` & `teacher_groups` (persisted atomically in `/var/lib/labwatch/access-groups.json` under unprivileged `User=labwatch`, immediate effect with zero restart) + same AD group chip picker & quick room Edit in *Manage Rooms* (`allowed_groups`), and narrowed default `TEACHER_GROUPS` (removed overly broad `staff`).
- ~~**Per-Host Speaker Mute Override:**~~ **Implemented & verified live (v2.1)** — Per-host `mute_speakers` override in `host_overrides` + speaker icon button on every online host card (preserves individual mute when returning room to `normal`, resets on room-wide speaker toggle, zero client reinstall required).

## P1 — Next Release (v2.2)

- ~~**Exam Mode — Close/Restart Open Browsers on `→ exam`:**~~ **Done (`dev`, 2026-12-23)** — In `client/agent/hooks.py`, `close_user_browsers_for_exam()` checks running browser processes (`pgrep -u <uid> -x`), sends a one-time `notify-send` warning on the user's session bus, waits 2 s, and sends graceful `SIGTERM` (`pkill -TERM`) strictly on transitions into `exam` mode (`prev_mode != "exam" and mode == "exam"`). Never loops on `exam → exam`, never kills on `exam → normal`.
- **Remote Control Transparency Notification:** Desktop notification (`notify-send`) on the student workstation whenever a teacher opens or closes an interactive noVNC remote assistance session (`"Remote assistance started by <teacher>"`).
- **Instant Open URL / Broadcast Message to Room:** One-click teacher action to open a URL (`xdg-open`) or show a non-blocking toast notification across all active workstations in a room (or selected hosts).
- **Classroom Printing Control:**
  - Live teacher toggle to pause/resume printing in a room during exams (integrating with `linux-ad-gpo` CUPS hooks).
- **Exam Mode — Optional Network Outbound Allowlist (`nftables` / Proxy):** For intranet-only exams (e.g. Moodle at a fixed LAN IP), evaluate an optional kernel-level outbound `80/443` allowlist (`nftables`) permitting only AD/DC + allowlisted LAN IPs (never IP-based domain blocklists due to rotating CDNs). For external CDN domains, recommend DNS filtering or HTTP proxy (`Squid`/`AdGuard`).

## P2 — Future Evaluation (v2.3+)

- **Toolbar Button Display Preference (Appearance Modal):** Add optional setting in the Appearance modal (`localStorage`) to render room toolbar actions as **icons only**, **icons + text**, or **text only**.
- **GNOME Wayland (Mutter) Screen Capture:** Extend `client/agent/capture.py` beyond `spectacle` (KDE Plasma) and `grim` (wlroots) to support GNOME Wayland (`org.gnome.Shell.Screenshot` / XDG Screenshot Portal / PipeWire) — currently GNOME workstations (e.g. Fedora Workstation `10.10.0.66`) register `En línea` in LabWatch but show *"Sin vista previa"* because Mutter blocks `spectacle`.
- ~~**Teacher Screen Broadcast ("Demo Mode"):**~~ **Implemented (`dev`, 2026-12-23)** — Pinned `MediaMTX v1.23.0` opt-in installer (`server/scripts/install-mediamtx.sh` with SHA-256 + `.bak` rollback, loopback signaling `127.0.0.1:8889`, UDP `:8189`), `server/app/demo.py` (`DemoSessionManager` + WHIP/WHEP signaling proxy + `Location` rewrite), `/api/v1/rooms/<id>/demo/{start,stop}` + `/api/v1/demo/signal/<stream>/<whip|whep>` in `labwatch-server` (`:8443`), Portal **Broadcast Screen** WHIP button (`#btn_demo_toggle`), fullscreen WHEP viewer (`demo-viewer.{html,js}`), and `client/agent/demo_view.py` kiosk browser launcher (`systemd-run --user`). *(1-to-1 remote control stays on `krfb` + `noVNC`.)*
- **Offline-First Compressed Student Folder Sync:** Moved to `linux-ad-gpo` Core P2 backlog (belongs in fleet/profile layer rather than classroom monitoring; can also be deployed standalone via Logon Scripts for weak-Wi-Fi schools).
- ~~**Teacher Portal Login Password Eye Toggle:**~~ **Done (`dev`, 2026-12-20)** — Accessible show/hide password toggle (`#btn_login_pw_toggle`) on the Teacher Portal login form.
- ~~**Teacher Portal Custom Background:**~~ **Done (`dev`, 2026-12-21)** — Client-side background picker (`#btn_bg_picker`) with 5 presets + custom local image upload (≤2 MB) persisted in `localStorage["labwatch:portal_bg"]` (zero server bloat).
- ~~**Per-Room Drag-and-Drop Card Ordering:**~~ **Done (`dev`, 2026-12-20)** — Drag & drop student cards in `#hosts_grid` with per-room order persisted in `localStorage` (`labwatch:card_order:<room.id>`).
- ~~**Login Screen Appearance & Layout Presets:**~~ **Done (`dev`, 2026-12-22, `8dbad09`)** — Unified Appearance modal on both login screen (`#btn_login_appearance`) and portal (`#btn_bg_picker`) with Dark/Light theme, `center` vs `split` (left) login layout, and background/wallpaper visible behind the login card (`localStorage`).
