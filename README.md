# labwatch

> **Open-source multi-room classroom monitoring, exam control, and HTTPS Teacher Portal — built as Extension #1 for [`linux-ad-gpo`](../linux-ad-gpo).**
>
> *Versión en español: [README.es.md](README.es.md)*

## What It Provides

- **Multi-Room Isolation (`Rooms`):** Manage independent computer labs or exam rooms matched automatically by Active Directory OU or hostname prefix.
- **Standalone HTTPS Teacher Portal (`:8443`):** Direct Active Directory login for teachers without Cockpit `:9090`, local Linux accounts, or `sudo`; IT admins retain global visibility.
- **Real-Time Classroom Controls:** Live thumbnails stored in RAM (`tmpfs`), `normal` / `exam` (URL allowlist + USB/terminal lock) / `attention` (fullscreen lock) modes, audio mute, Wake-on-LAN, and batch remote poweroff.
- **Zero-Conflict Extension Design:** Built strictly on `linux-ad-gpo` Extension Contract v1 (`extensions.d/`, scoped tokens, and client `*.d/` hooks).

## Current Status

Under active v2.0 development — see [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## License

GNU General Public License v3.0 or later ([LICENSE](LICENSE)).
