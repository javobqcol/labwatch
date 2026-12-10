# Future Ideas & Backlog — `labwatch`

> Ideas specific to `labwatch` (classroom / lab extension) parked for evaluation after v2.0.0.

- **Offline-First Compressed Student Folder Sync (Alternative to Folder Redirection):**
  - Classroom networks are often unreliable, so live network Folder Redirection can freeze or break sessions when the network drops.
  - Design an asynchronous, offline-first sync mechanism for selected folders (e.g. `Documents`, `Projects`):
    - Stores compressed archives/snapshots (e.g. `zstd` / incremental sync) on the server so bandwidth and disk usage stay low.
    - Never blocks or crashes the desktop if the network is down (works locally, syncs opportunistically when the server is reachable and cleanly on logout/login).
    - Follows the student across workstations: logging into a different classroom PC automatically pulls and syncs their latest backup.
- **Classroom Printing Control:**
  - Live teacher toggle to pause/resume printing in a room during exams (integrating with `linux-ad-gpo` CUPS hooks once implemented).
