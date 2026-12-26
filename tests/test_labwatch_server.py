# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit & integration tests for labwatch-server (Multi-Room, AD auth, CSRF, screens, WoL, Portal)."""

from __future__ import annotations

import http.client
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from app.auth_ad import ADAuthenticator  # noqa: E402
from app.config import LabwatchConfig  # noqa: E402
from app.manifest import build_extension_manifest  # noqa: E402
from app.rooms import RoomManager  # noqa: E402
from app.screens import MAX_JPEG_BYTES, ScreenStore  # noqa: E402
from app.server import LabwatchContext, create_server  # noqa: E402
from app.sessions import SessionManager  # noqa: E402
from app.wol import build_magic_packet  # noqa: E402


class FakeCoreClient:
    """In-memory mock of linux-ad-gpo Contract v1 Core API."""

    def get_ous(self) -> list[dict[str, Any]]:
        return [
            {"rel_dn": "OU=Lab1,OU=Workstations", "name": "Lab1"},
            {"rel_dn": "OU=Lab2,OU=Workstations", "name": "Lab2"},
        ]

    def get_groups(self, *, include_system: bool = False) -> list[dict[str, Any]]:
        return [
            {"name": "Teachers", "description": "Classroom teachers"},
            {"name": "Lab-Coordinators", "description": "Lab supervisors"},
            {"name": "lab1-teachers", "description": "Lab 1 faculty"},
        ]

    def get_host_catalog(self) -> dict[str, dict[str, Any]]:
        return {
            "LAB1-PC01": {
                "host": "LAB1-PC01",
                "ou_rel": "OU=Lab1,OU=Workstations",
                "ad_enabled": True,
                "ip": "10.10.0.51",
                "mac": "AA:BB:CC:DD:EE:01",
                "distro": "Arch Linux",
                "active_user": "student1",
            },
            "LAB2-PC01": {
                "host": "LAB2-PC01",
                "ou_rel": "OU=Lab2,OU=Workstations",
                "ad_enabled": True,
                "ip": "10.10.0.52",
                "mac": "AA:BB:CC:DD:EE:02",
                "distro": "Debian 13",
                "active_user": "student2",
            },
        }


def make_fake_ldap():
    """Simulate ldapsearch / ldapwhoami for admin, teacher1 (lab1), and student1 (denied)."""
    users = {
        "admin1": ("Admin One", "adminpass", ["Domain Admins"]),
        "teacher1": ("Prof. Ada", "teachpass", ["Teachers", "lab1-teachers"]),
        "labcoord": ("Coord Eva", "coordpass", ["Lab-Coordinators"]),
        "student1": ("Student Bob", "studpass", ["Domain Users"]),
    }

    def runner(cmd: list[str], _env: dict[str, str]) -> tuple[int, str]:
        bind_dn = cmd[cmd.index("-D") + 1]
        pw_file = cmd[cmd.index("-y") + 1]
        pw = Path(pw_file).read_text(encoding="utf-8")
        uname = bind_dn.split("@", 1)[0].lower()
        info = users.get(uname)
        if not info or pw != info[1]:
            return 49, ""
        if cmd[0] == "ldapwhoami":
            return 0, f"u:{uname}\n"
        members = "".join(f"memberOf: CN={g},OU=Groups,DC=ad,DC=example,DC=internal\n" for g in info[2])
        return 0, f"dn: CN={info[0]},OU=Users,DC=ad,DC=example,DC=internal\ndisplayName: {info[0]}\n{members}\n"

    return runner


class TestLabwatchComponents(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_wol_magic_packet(self) -> None:
        pkt = build_magic_packet("AA:BB:CC:DD:EE:01")
        self.assertEqual(len(pkt), 102)
        self.assertEqual(pkt[:6], b"\xff" * 6)
        self.assertEqual(pkt[6:12], bytes.fromhex("aabbccddee01"))
        with self.assertRaises(ValueError):
            build_magic_packet("not-a-mac")

    def test_screens_store_validation_and_traversal(self) -> None:
        store = ScreenStore(self.base / "screens")
        valid_jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 64
        self.assertTrue(store.save_screen("LAB1-PC01", valid_jpg))
        self.assertEqual(store.read_screen("LAB1-PC01"), valid_jpg)
        self.assertFalse(store.save_screen("../etc/passwd", valid_jpg))
        self.assertFalse(store.save_screen("LAB1-PC01", b"not-a-jpeg"))
        self.assertFalse(store.save_screen("LAB1-PC01", b"\xff\xd8\xff" + b"0" * MAX_JPEG_BYTES))

    def test_sessions_hmac_and_tamper_detection(self) -> None:
        sm = SessionManager(b"super-secret-key-for-testing-32bytes", ttl_sec=600, secure_cookie=True)
        tok, data = sm.create_session(username="teacher1", display_name="Prof. Ada", role="teacher", groups={"teachers"})
        verified = sm.verify_token(tok)
        self.assertIsNotNone(verified)
        assert verified is not None
        self.assertEqual(verified["u"], "teacher1")
        self.assertEqual(verified["csrf"], data["csrf"])
        self.assertIsNone(sm.verify_token(tok[:-1] + ("0" if tok[-1] != "0" else "1")))
        cookie = sm.build_set_cookie(tok)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("Secure", cookie)

    def test_auth_roles_and_rate_limiting(self) -> None:
        cfg = LabwatchConfig(domain="ad.example.internal")
        auth = ADAuthenticator(cfg, ldap_runner=make_fake_ldap())
        u_adm, st, _ = auth.authenticate("admin1", "adminpass", client_ip="10.0.0.1")
        self.assertEqual(st, 200)
        self.assertEqual(u_adm.role, "admin")  # type: ignore[union-attr]

        u_stud, st, err = auth.authenticate("student1", "studpass", client_ip="10.0.0.1")
        self.assertIsNone(u_stud)
        self.assertEqual(st, 403)
        self.assertEqual(err, "not_authorized_role")

        # 5 failures trigger 429 rate limit
        for _ in range(5):
            _, st_fail, _ = auth.authenticate("teacher1", "wrong", client_ip="10.0.0.9")
            self.assertEqual(st_fail, 401)
        _, st_rl, err_rl = auth.authenticate("teacher1", "teachpass", client_ip="10.0.0.9")
        self.assertEqual(st_rl, 429)
        self.assertEqual(err_rl, "too_many_attempts")

    def test_portal_i18n_key_parity(self) -> None:
        en = json.loads((REPO_ROOT / "server" / "portal" / "i18n" / "en.json").read_text(encoding="utf-8"))
        es = json.loads((REPO_ROOT / "server" / "portal" / "i18n" / "es.json").read_text(encoding="utf-8"))
        self.assertEqual(set(en.keys()), set(es.keys()))

    def test_extension_manifest_and_wizard_presets(self) -> None:
        from app.manifest import main as manifest_main

        allowed_keys = {
            "disable_tty", "disable_baloo", "kwin_low_effects", "disable_faillock",
            "faillock_deny", "faillock_unlock_time", "disable_sleep", "screen_off_minutes",
            "disable_bluetooth", "scheduled_shutdown", "scheduled_shutdown_time", "sddm_theme_style",
            "kiosk_unlocked_desktop", "kiosk_configure_locked", "kiosk_config_desktop",
            "kiosk_menuedit", "kiosk_movable_toolbars", "kiosk_editable_toolbars",
            "kiosk_run_command", "kiosk_shell_access", "block_terminal_apps", "kiosk_lock_screen",
            "screen_lock_autolock", "screen_lock_timeout_minutes", "kiosk_user_switching",
            "kiosk_start_new_session", "disable_discover", "block_systemsettings",
            "kcm_networkmanagement", "kcm_kscreen", "kcm_powerdevil", "kcm_users", "kcm_autostart",
            "block_usb_storage", "clean_downloads_on_login", "block_incognito", "block_devtools",
            "block_add_person", "safe_search", "disable_doh", "block_extensions",
        }
        out_path = self.base / "labwatch.json"
        rc = manifest_main([
            "--ui-url", "https://10.10.0.10:8443",
            "--health-url", "https://127.0.0.1:8443/api/v1/health",
            "--out", str(out_path),
        ])
        self.assertEqual(rc, 0)
        manifest = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "labwatch")
        self.assertEqual(manifest["contract_version"], "1.0")
        self.assertEqual(manifest["ui_url"], "https://10.10.0.10:8443")
        self.assertEqual(manifest["health_url"], "https://127.0.0.1:8443/api/v1/health")

        presets = manifest["wizard_presets"]
        self.assertEqual([p["id"] for p in presets], [
            "classroom-students", "classroom-teachers", "classroom-workstations",
        ])
        for p in presets:
            self.assertIn(p["scope"], ("user", "machine"))
            for field in ("label", "description", "suggested_name"):
                self.assertTrue(p[field]["en"].strip())
                self.assertTrue(p[field]["es"].strip())
            self.assertTrue(p["rules"])
            self.assertTrue(set(p["rules"].keys()).issubset(allowed_keys), f"Unknown keys in {p['id']}")
        self.assertEqual(manifest, build_extension_manifest(
            ui_url="https://10.10.0.10:8443",
            health_url="https://127.0.0.1:8443/api/v1/health",
        ))

    def test_server_uninstall_script_contract_v1_cleanup(self) -> None:
        uninstall = (REPO_ROOT / "server" / "uninstall.sh").read_text(encoding="utf-8")
        for expected in (
            "labwatch-server.service",
            "run-labwatch-screens.mount",
            "/etc/linux-ad-gpo/extensions.d/labwatch.json",
            "linux-ad-gpo-token revoke labwatch-server",
            "apply-classroom-preset.sh --clean",
            "--purge",
        ):
            self.assertIn(expected, uninstall)
        self.assertNotIn("/etc/linux-ad-gpo/server.conf", uninstall)


class TestLabwatchHTTPServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.agent_token = "labwatch-agent-secret-token"
        tok_path = self.base / "agent.token"
        tok_path.write_text(self.agent_token + "\n", encoding="utf-8")

        self.cfg = LabwatchConfig(
            org_name="Test Academy",
            domain="ad.example.internal",
            bind_host="127.0.0.1",
            port=0,
            tls_enabled=False,
            agent_token_file=str(tok_path),
            session_secret_file=str(self.base / "session.secret"),
            rooms_file=str(self.base / "rooms.json"),
            state_dir=str(self.base / "state"),
            screens_dir=str(self.base / "screens"),
            audit_log=str(self.base / "audit.jsonl"),
        )
        self.wol_calls: list[tuple[str, str]] = []
        rooms = RoomManager(self.cfg.rooms_file, self.cfg.state_dir)
        rooms.upsert_room({
            "id": "lab1", "name": "Lab 1", "match_type": "ou",
            "match_value": "OU=Lab1,OU=Workstations", "allowed_groups": ["lab1-teachers"],
        })
        rooms.upsert_room({
            "id": "lab2", "name": "Lab 2", "match_type": "ou",
            "match_value": "OU=Lab2,OU=Workstations", "allowed_groups": ["lab2-teachers"],
        })

        self.ctx = LabwatchContext(
            self.cfg,
            core_client=FakeCoreClient(),  # type: ignore[arg-type]
            rooms=rooms,
            screens=ScreenStore(self.cfg.screens_dir),
            auth=ADAuthenticator(self.cfg, ldap_runner=make_fake_ldap()),
            wol_sender=lambda mac, broadcast="255.255.255.255": self.wol_calls.append((mac, broadcast)) or True,
        )
        self.srv = create_server(self.cfg, self.ctx)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        payload = None
        if isinstance(body, (dict, list)):
            payload = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            payload = body
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, resp_hdrs, raw

    def _login(self, user: str, pw: str) -> tuple[str, str]:
        st, hdrs, raw = self._req("POST", "/api/v1/auth/login", {"username": user, "password": pw})
        self.assertEqual(st, 200)
        data = json.loads(raw.decode("utf-8"))
        cookie = hdrs["set-cookie"].split(";", 1)[0]
        return cookie, data["csrf_token"]

    def test_end_to_end_multi_room_isolation_csrf_wol_and_poweroff(self) -> None:
        # 1. Public health + portal HTML
        st, _, raw = self._req("GET", "/api/v1/health")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["service"], "labwatch")
        st_html, _, html = self._req("GET", "/")
        self.assertEqual(st_html, 200)
        self.assertIn(b"LabWatch", html)

        # 2. Agent API rejects missing token, accepts valid token
        st, _, _ = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01")
        self.assertEqual(st, 401)
        agent_hdr = {"X-Labwatch-Token": self.agent_token}
        st, _, _ = self._req("POST", "/api/v1/agent/heartbeat", {"host": "LAB1-PC01", "active_user": "student1"}, agent_hdr)
        self.assertEqual(st, 200)
        st, _, _ = self._req("POST", "/api/v1/agent/screen?host=LAB1-PC01", b"\xff\xd8\xff\xe0" + b"\x11" * 32, agent_hdr)
        self.assertEqual(st, 200)

        # 3. Teacher1 logs in -> sees ONLY Lab 1 (not Lab 2)
        cookie, csrf = self._login("teacher1", "teachpass")
        st, _, raw = self._req("GET", "/api/v1/rooms", headers={"Cookie": cookie})
        self.assertEqual(st, 200)
        room_ids = [r["id"] for r in json.loads(raw)["rooms"]]
        self.assertIn("lab1", room_ids)
        self.assertNotIn("lab2", room_ids)

        # 4. CSRF required on mutations
        st, _, _ = self._req("POST", "/api/v1/rooms/lab1/mode", {"mode": "exam"}, {"Cookie": cookie})
        self.assertEqual(st, 403)

        # 5. Teacher1 cannot touch Lab 2 (room isolation -> 403)
        st, _, _ = self._req("POST", "/api/v1/rooms/lab2/mode", {"mode": "exam"}, {"Cookie": cookie, "X-CSRF-Token": csrf})
        self.assertEqual(st, 403)

        # 6. Teacher1 enables Exam mode on Lab 1 -> reflected in agent policy
        st, _, _ = self._req(
            "POST", "/api/v1/rooms/lab1/mode",
            {"mode": "exam", "exam_allowlist": ["moodle.school.edu"], "mute_speakers": True},
            {"Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(st, 200)
        st, _, raw = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01", headers=agent_hdr)
        pol = json.loads(raw)
        self.assertEqual(pol["mode"], "exam")
        self.assertEqual(pol["exam_allowlist"], ["moodle.school.edu"])
        self.assertTrue(pol["mute_speakers"])
        # Lab 2 remains untouched (normal)
        st, _, raw2 = self._req("GET", "/api/v1/agent/policy?host=LAB2-PC01", headers=agent_hdr)
        self.assertEqual(json.loads(raw2)["mode"], "normal")

        # 7. Teacher1 can fetch Lab 1 live screen and toggle Focus Turbo-FPS
        st, _, jpg = self._req("GET", "/api/v1/screens/LAB1-PC01.jpg", headers={"Cookie": cookie})
        self.assertEqual(st, 200)
        self.assertTrue(jpg.startswith(b"\xff\xd8\xff"))
        st, _, _ = self._req(
            "POST", "/api/v1/rooms/lab1/focus", {"host": "LAB1-PC01", "active": True},
            {"Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(st, 200)
        st, _, raw_f = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01", headers=agent_hdr)
        self.assertTrue(json.loads(raw_f)["focus"])
        st, _, _ = self._req(
            "POST", "/api/v1/rooms/lab1/focus", {"host": "LAB1-PC01", "active": False},
            {"Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(st, 200)
        st, _, raw_f2 = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01", headers=agent_hdr)
        self.assertFalse(json.loads(raw_f2)["focus"])

        # 8. Wake-on-LAN sends Magic Packet using Core inventory MAC
        st, _, raw = self._req("POST", "/api/v1/rooms/lab1/wol", {}, {"Cookie": cookie, "X-CSRF-Token": csrf})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["sent"], ["LAB1-PC01"])
        self.assertEqual(self.wol_calls[0][0], "AA:BB:CC:DD:EE:01")

        # 9. Poweroff requires valid AD password re-verification and clears on ack_poweroff
        st, _, _ = self._req(
            "POST", "/api/v1/rooms/lab1/poweroff", {"password": "wrong"}, {"Cookie": cookie, "X-CSRF-Token": csrf}
        )
        self.assertEqual(st, 403)
        st, _, raw = self._req(
            "POST", "/api/v1/rooms/lab1/poweroff", {"password": "teachpass"}, {"Cookie": cookie, "X-CSRF-Token": csrf}
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["queued"], ["LAB1-PC01"])

        st, _, raw = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01", headers=agent_hdr)
        self.assertTrue(json.loads(raw)["poweroff"])

        # Agent acknowledges poweroff -> cleared
        st, _, _ = self._req("POST", "/api/v1/agent/heartbeat", {"host": "LAB1-PC01", "ack_poweroff": True}, agent_hdr)
        self.assertEqual(st, 200)
        st, _, raw = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01", headers=agent_hdr)
        self.assertFalse(json.loads(raw)["poweroff"])

    def test_remote_control_room_isolation_and_websocket_vnc_proxy(self) -> None:
        from app.remote import compute_ws_accept, read_ws_frame

        # Spin up a tiny loopback mock VNC server that sends RFB banner and echoes client bytes
        received_by_vnc: list[bytes] = []
        vnc_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        vnc_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        vnc_srv.bind(("127.0.0.1", 0))
        vnc_port = vnc_srv.getsockname()[1]
        vnc_srv.listen(1)

        def _vnc_worker() -> None:
            try:
                conn, _ = vnc_srv.accept()
                conn.sendall(b"RFB 003.008\n")
                data = conn.recv(64)
                if data:
                    received_by_vnc.append(data)
                    conn.sendall(b"OK:" + data)
                conn.close()
            except OSError:
                pass
            finally:
                vnc_srv.close()

        t_vnc = threading.Thread(target=_vnc_worker, daemon=True)
        t_vnc.start()

        # Point RemoteSessionManager to loopback mock VNC port & override LAB1-PC01 IP via heartbeat
        self.ctx.remote.vnc_port = vnc_port
        agent_hdr = {"X-Labwatch-Token": self.agent_token}
        cookie, csrf = self._login("teacher1", "teachpass")

        # Room isolation: teacher1 cannot start remote on lab2
        st, _, _ = self._req("POST", "/api/v1/rooms/lab2/remote/start", {"host": "LAB2-PC01"}, {"Cookie": cookie, "X-CSRF-Token": csrf})
        self.assertEqual(st, 403)

        # Start remote on LAB1-PC01 (patch catalog IP to 127.0.0.1 for loopback proxy test)
        orig_cat = self.ctx.core.get_host_catalog
        def _loopback_cat():
            c = orig_cat()
            c["LAB1-PC01"]["ip"] = "127.0.0.1"
            return c
        self.ctx.core.get_host_catalog = _loopback_cat  # type: ignore[method-assign]

        st, _, raw = self._req(
            "POST", "/api/v1/rooms/lab1/remote/start",
            {"host": "LAB1-PC01", "view_only": False},
            {"Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(st, 200)
        rinfo = json.loads(raw)
        self.assertEqual(len(rinfo["password"]), 8)
        self.assertIn("/ws?ticket=", rinfo["ws_path"])

        # Agent policy exposes active remote directive
        st, _, raw_pol = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01", headers=agent_hdr)
        pol = json.loads(raw_pol)
        self.assertTrue(pol["remote"]["active"])
        self.assertEqual(pol["remote"]["password"], rinfo["password"])

        # Perform real RFC 6455 WebSocket upgrade over raw socket with teacher session cookie
        ws_key = "dGhlIHNhbXBsZSBub25jZQ=="
        ws_sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            req_raw = (
                f"GET {rinfo['ws_path']} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                f"Cookie: {cookie}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n"
                f"Sec-WebSocket-Protocol: binary\r\n\r\n"
            ).encode("ascii")
            ws_sock.sendall(req_raw)
            resp_hdr = b""
            while b"\r\n\r\n" not in resp_hdr:
                resp_hdr += ws_sock.recv(1024)
            hdr_text = resp_hdr.split(b"\r\n\r\n", 1)[0].decode("ascii")
            self.assertIn("101 Switching Protocols", hdr_text)
            self.assertIn(compute_ws_accept(ws_key), hdr_text)
            self.assertIn("Sec-WebSocket-Protocol: binary", hdr_text)

            # Read server RFB banner frame forwarded through WebSocket
            frame1 = read_ws_frame(ws_sock)
            self.assertIsNotNone(frame1)
            assert frame1 is not None
            self.assertEqual(frame1[0], 0x2)
            self.assertEqual(frame1[1], b"RFB 003.008\n")

            # Send masked client RFB version frame -> mock VNC echoes OK:...
            payload = b"RFB 003.008\n"
            mask = os.urandom(4)
            masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
            ws_sock.sendall(bytes([0x82, 0x80 | len(payload)]) + mask + masked)

            frame2 = read_ws_frame(ws_sock)
            self.assertIsNotNone(frame2)
            assert frame2 is not None
            self.assertEqual(frame2[1], b"OK:RFB 003.008\n")
        finally:
            ws_sock.close()
        t_vnc.join(timeout=3)
        self.assertEqual(received_by_vnc, [b"RFB 003.008\n"])

        # After WS closes, remote directive automatically clears so krfb shuts down on workstation
        for _ in range(15):
            if not self.ctx.remote.get_agent_directive("LAB1-PC01")["active"]:
                break
            import time
            time.sleep(0.1)
        self.assertFalse(self.ctx.remote.get_agent_directive("LAB1-PC01")["active"])

    def test_portal_access_groups_api_persistence_and_live_auth(self) -> None:
        """Admin manages admin_groups/teacher_groups via Portal API with immediate auth effect & persistence."""
        # 1. Narrowed default teacher_groups must NOT contain overly broad 'staff'
        self.assertNotIn("staff", LabwatchConfig().teacher_groups)

        # 2. Portal EN/ES i18n key parity
        en = json.loads((SERVER_DIR / "portal" / "i18n" / "en.json").read_text(encoding="utf-8"))
        es = json.loads((SERVER_DIR / "portal" / "i18n" / "es.json").read_text(encoding="utf-8"))
        self.assertEqual(set(en.keys()), set(es.keys()))

        # 3. labcoord is initially denied (not in default teacher_groups)
        st, _, _ = self._req("POST", "/api/v1/auth/login", {"username": "labcoord", "password": "coordpass"})
        self.assertEqual(st, 403)

        # 4. Teacher cannot read or modify /api/v1/settings/access or /api/v1/core/groups
        t_cookie, t_csrf = self._login("teacher1", "teachpass")
        st, _, _ = self._req("GET", "/api/v1/settings/access", headers={"Cookie": t_cookie})
        self.assertEqual(st, 403)
        st, _, _ = self._req("GET", "/api/v1/core/groups", headers={"Cookie": t_cookie})
        self.assertEqual(st, 403)
        st, _, _ = self._req(
            "POST", "/api/v1/settings/access",
            {"admin_groups": ["domain admins"], "teacher_groups": ["teachers"]},
            {"Cookie": t_cookie, "X-CSRF-Token": t_csrf},
        )
        self.assertEqual(st, 403)

        # 5. Admin lists Core AD groups (includes Domain Admins + Core groups)
        a_cookie, a_csrf = self._login("admin1", "adminpass")
        st, _, raw = self._req("GET", "/api/v1/core/groups", headers={"Cookie": a_cookie})
        self.assertEqual(st, 200)
        gnames = [g["name"] for g in json.loads(raw)["groups"]]
        self.assertIn("Domain Admins", gnames)
        self.assertIn("Lab-Coordinators", gnames)

        # 6. Admin cannot submit empty admin_groups or skip CSRF
        st, _, _ = self._req(
            "POST", "/api/v1/settings/access",
            {"admin_groups": ["domain admins"], "teacher_groups": ["teachers"]},
            {"Cookie": a_cookie},
        )
        self.assertEqual(st, 403)
        st, _, _ = self._req(
            "POST", "/api/v1/settings/access",
            {"admin_groups": [], "teacher_groups": ["teachers"]},
            {"Cookie": a_cookie, "X-CSRF-Token": a_csrf},
        )
        self.assertEqual(st, 400)

        # 7. Admin adds Lab-Coordinators to teacher_groups -> persisted in state_dir & effective immediately
        st, _, raw = self._req(
            "POST", "/api/v1/settings/access",
            {
                "admin_groups": ["Domain Admins", "bad;group"],
                "teacher_groups": ["Teachers", "Lab-Coordinators"],
            },
            {"Cookie": a_cookie, "X-CSRF-Token": a_csrf},
        )
        self.assertEqual(st, 200)
        res = json.loads(raw)
        self.assertEqual(res["admin_groups"], ["domain admins"])
        self.assertEqual(res["teacher_groups"], ["teachers", "lab-coordinators"])
        self.assertEqual(res["source"], "portal")

        # Persisted file exists with 0640 and survives LabwatchConfig.from_files() reload
        ov_path = Path(self.cfg.state_dir) / "access-groups.json"
        self.assertTrue(ov_path.is_file())
        self.assertEqual(oct(ov_path.stat().st_mode & 0o777), "0o640")
        conf_tmp = self.base / "server.conf"
        conf_tmp.write_text(f'STATE_DIR="{self.cfg.state_dir}"\n', encoding="utf-8")
        reloaded = LabwatchConfig.from_files(conf_path=conf_tmp, core_conf_path=self.base / "missing.conf")
        self.assertEqual(reloaded.teacher_groups, ["teachers", "lab-coordinators"])

        # 8. labcoord can now sign in immediately with zero restart!
        c_cookie, _ = self._login("labcoord", "coordpass")
        st, _, raw_me = self._req("GET", "/api/v1/auth/me", headers={"Cookie": c_cookie})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw_me)["user"]["role"], "teacher")

    def test_stale_screen_cleared_on_logout_to_sddm(self) -> None:
        from app.screens import ScreenStore

        screens_dir = self.base / "screens-logout"
        store = ScreenStore(screens_dir, online_ttl_sec=25.0)
        jpg = b"\xff\xd8\xff\xe0MOCKSCREEN" * 4

        store.record_heartbeat("LAB-01", ip="10.10.0.101", active_user="alice", session_state="active")
        self.assertTrue(store.save_screen("LAB-01", jpg))
        st1 = store.get_host_status("LAB-01")
        self.assertTrue(st1["online"])
        self.assertTrue(st1["has_screen"])
        self.assertEqual(st1["active_user"], "alice")
        self.assertTrue((screens_dir / "LAB-01.jpg").is_file())

        # User logs out -> SDDM heartbeat clears stale JPEG and flips has_screen=False
        store.record_heartbeat("LAB-01", ip="10.10.0.101", active_user="", session_state="sddm")
        st2 = store.get_host_status("LAB-01")
        self.assertTrue(st2["online"])
        self.assertFalse(st2["has_screen"])
        self.assertEqual(st2["active_user"], "")
        self.assertEqual(st2["session_state"], "sddm")
        self.assertFalse((screens_dir / "LAB-01.jpg").exists())

    def test_nested_ou_room_specificity_beats_parent_ou(self) -> None:
        from app.rooms import RoomManager

        rm = RoomManager(self.base / "nested-rooms.json", self.base / "nested-state")
        rm.upsert_room({"id": "default", "name": "All Workstations", "match_type": "ou", "match_value": "OU=Workstations", "allowed_groups": ["domain admins"]})
        rm.upsert_room({"id": "sala-1", "name": "Sala 1", "match_type": "ou", "match_value": "OU=Sala 1,OU=Workstations", "allowed_groups": ["docente-sala1"]})
        rm.upsert_room({"id": "sala-2", "name": "Sala 2", "match_type": "ou", "match_value": "OU=Sala 2,OU=Workstations", "allowed_groups": ["docente-sala2"]})

        self.assertEqual(rm.resolve_host_room("V2-ARCH", "OU=Sala 1,OU=Workstations")["id"], "sala-1")
        self.assertEqual(rm.resolve_host_room("V2-DEBIAN", "OU=Sala 2,OU=Workstations")["id"], "sala-2")
        self.assertEqual(rm.resolve_host_room("V2-OTHER", "OU=Workstations")["id"], "default")

    def test_demo_mode_mediamtx_control_and_signal_proxy(self) -> None:
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from app.demo import DemoSessionManager, rewrite_mediamtx_location

        # 1. Location header rewriting for trickle-ICE PATCH/DELETE
        self.assertEqual(
            rewrite_mediamtx_location("/lw_lab1_abcd1234/whip/session-9", "lw_lab1_abcd1234", "whip", "tok123"),
            "/api/v1/demo/signal/lw_lab1_abcd1234/whip/session-9?token=tok123",
        )

        # 2. Not installed -> 503 demo_not_installed
        a_cookie, a_csrf = self._login("admin1", "adminpass")
        t_cookie, t_csrf = self._login("teacher1", "teachpass")
        self.ctx.demo = DemoSessionManager(mediamtx_bin=str(self.base / "missing-mediamtx"), mediamtx_url="http://127.0.0.1:1")
        st, _, raw = self._req("POST", "/api/v1/rooms/lab1/demo/start", {}, {"Cookie": t_cookie, "X-CSRF-Token": t_csrf})
        self.assertEqual(st, 503)
        self.assertEqual(json.loads(raw)["error"], "demo_not_installed")

        # 3. Mock loopback MediaMTX WHIP/WHEP endpoint
        seen_upstream: list[tuple[str, str, bytes]] = []

        class MockMTX(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                seen_upstream.append(("POST", self.path, self.rfile.read(n)))
                ans = b"v=0\r\ns=answer\r\n"
                self.send_response(201)
                self.send_header("Content-Type", "application/sdp")
                self.send_header("Location", f"{self.path}/sess1")
                self.send_header("ETag", '"e1"')
                self.send_header("Content-Length", str(len(ans)))
                self.end_headers()
                self.wfile.write(ans)

            def do_PATCH(self):
                n = int(self.headers.get("Content-Length", "0"))
                seen_upstream.append(("PATCH", self.path, self.rfile.read(n)))
                self.send_response(204)
                self.end_headers()

            def do_DELETE(self):
                seen_upstream.append(("DELETE", self.path, b""))
                self.send_response(200)
                self.end_headers()

        mtx_srv = HTTPServer(("127.0.0.1", 0), MockMTX)
        mtx_port = mtx_srv.server_address[1]
        mtx_thread = threading.Thread(target=mtx_srv.serve_forever, daemon=True)
        mtx_thread.start()
        try:
            fake_bin = self.base / "mediamtx"
            fake_bin.write_bytes(b"#!/bin/sh\n")
            mtx_url = f"http://127.0.0.1:{mtx_port}"
            self.ctx.config.mediamtx_url = mtx_url
            self.ctx.demo = DemoSessionManager(mediamtx_bin=str(fake_bin), mediamtx_url=mtx_url)

            # Room isolation: prof1 (lab1) cannot start demo in lab2
            st, _, _ = self._req("POST", "/api/v1/rooms/lab2/demo/start", {}, {"Cookie": t_cookie, "X-CSRF-Token": t_csrf})
            self.assertEqual(st, 403)

            # prof1 starts demo in lab1
            st, _, raw = self._req("POST", "/api/v1/rooms/lab1/demo/start", {}, {"Cookie": t_cookie, "X-CSRF-Token": t_csrf})
            self.assertEqual(st, 200)
            started = json.loads(raw)
            stream = started["stream"]
            pub_tok = started["publish_token"]
            view_tok = started["view_token"]
            self.assertNotEqual(pub_tok, view_tok)

            # Health reports demo_available=True
            st, _, raw = self._req("GET", "/api/v1/health")
            self.assertEqual(st, 200)
            self.assertTrue(json.loads(raw)["demo_available"])

            # Agent policy exposes demo directive ONLY to hosts in lab1
            st, _, raw = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01", headers={"X-Labwatch-Token": self.agent_token})
            self.assertEqual(st, 200)
            pol1 = json.loads(raw)
            self.assertTrue(pol1["demo"]["active"])
            self.assertEqual(pol1["demo"]["stream"], stream)
            self.assertEqual(pol1["demo"]["view_token"], view_tok)

            st, _, raw = self._req("GET", "/api/v1/agent/policy?host=LAB2-PC01", headers={"X-Labwatch-Token": self.agent_token})
            self.assertEqual(st, 200)
            self.assertFalse(json.loads(raw)["demo"]["active"])

            # Security: viewer token cannot publish (WHIP) -> 403
            st, _, _ = self._req(
                "POST", f"/api/v1/demo/signal/{stream}/whip",
                b"v=0\r\n",
                headers={"X-Demo-Token": view_tok, "Content-Type": "application/sdp"},
            )
            self.assertEqual(st, 403)

            # Publisher WHIP POST -> 201 with rewritten Location
            st, hdrs, resp_sdp = self._req(
                "POST", f"/api/v1/demo/signal/{stream}/whip",
                b"v=0\r\ns=offer\r\n",
                headers={"X-Demo-Token": pub_tok, "Content-Type": "application/sdp"},
            )
            self.assertEqual(st, 201)
            self.assertIn(b"s=answer", resp_sdp)
            loc = hdrs.get("Location") or hdrs.get("location") or ""
            self.assertEqual(loc, f"/api/v1/demo/signal/{stream}/whip/sess1?token={pub_tok}")

            # Trickle-ICE PATCH & DELETE forward cleanly
            st, _, _ = self._req(
                "PATCH", loc,
                b"a=candidate:1\r\n",
                headers={"Content-Type": "application/trickle-ice-sdpfrag", "If-Match": '"e1"'},
            )
            self.assertEqual(st, 204)
            st, _, _ = self._req("DELETE", loc)
            self.assertEqual(st, 200)

            # Viewer WHEP POST succeeds with view_token
            st, _, _ = self._req(
                "POST", f"/api/v1/demo/signal/{stream}/whep",
                b"v=0\r\ns=view\r\n",
                headers={"X-Demo-Token": view_tok, "Content-Type": "application/sdp"},
            )
            self.assertEqual(st, 201)

            # Stop demo -> invalidates tokens & clears agent policy
            st, _, raw = self._req("POST", "/api/v1/rooms/lab1/demo/stop", {}, {"Cookie": a_cookie, "X-CSRF-Token": a_csrf})
            self.assertEqual(st, 200)
            self.assertTrue(json.loads(raw)["stopped"])
            st, _, _ = self._req(
                "POST", f"/api/v1/demo/signal/{stream}/whep",
                b"v=0\r\n",
                headers={"X-Demo-Token": view_tok, "Content-Type": "application/sdp"},
            )
            self.assertEqual(st, 403)
            self.assertEqual(len(seen_upstream), 4)

            # Student showcase mode: exclude_hosts keeps the source student from receiving the viewer
            st, _, raw = self._req(
                "POST", "/api/v1/rooms/lab1/demo/start",
                {"exclude_hosts": ["LAB1-PC01"]},
                {"Cookie": t_cookie, "X-CSRF-Token": t_csrf},
            )
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw)["exclude_hosts"], ["LAB1-PC01"])
            st, _, raw = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01", headers={"X-Labwatch-Token": self.agent_token})
            self.assertEqual(st, 200)
            self.assertFalse(json.loads(raw)["demo"]["active"])
            self._req("POST", "/api/v1/rooms/lab1/demo/stop", {}, {"Cookie": a_cookie, "X-CSRF-Token": a_csrf})
        finally:
            mtx_srv.shutdown()
            mtx_srv.server_close()

    def test_room_broadcast_message_url_and_isolation(self) -> None:
        t_cookie, t_csrf = self._login("teacher1", "teachpass")
        # Reject non-http(s) URL
        st, _, _ = self._req(
            "POST", "/api/v1/rooms/lab1/broadcast",
            {"kind": "url", "value": "javascript:alert(1)"},
            {"Cookie": t_cookie, "X-CSRF-Token": t_csrf},
        )
        self.assertEqual(st, 400)
        # Room isolation
        st, _, _ = self._req(
            "POST", "/api/v1/rooms/lab2/broadcast",
            {"kind": "message", "value": "Hi"},
            {"Cookie": t_cookie, "X-CSRF-Token": t_csrf},
        )
        self.assertEqual(st, 403)
        # Valid URL targeted to LAB1-PC01 only
        st, _, raw = self._req(
            "POST", "/api/v1/rooms/lab1/broadcast",
            {"kind": "url", "value": "https://moodle.example.org", "hosts": ["LAB1-PC01"]},
            {"Cookie": t_cookie, "X-CSRF-Token": t_csrf},
        )
        self.assertEqual(st, 200)
        bc_id = json.loads(raw)["broadcast"]["id"]
        st, _, raw = self._req("GET", "/api/v1/agent/policy?host=LAB1-PC01", headers={"X-Labwatch-Token": self.agent_token})
        self.assertEqual(json.loads(raw)["broadcast"]["id"], bc_id)
        st, _, raw = self._req("GET", "/api/v1/agent/policy?host=LAB2-PC01", headers={"X-Labwatch-Token": self.agent_token})
        self.assertNotIn("broadcast", json.loads(raw))

    def test_guac_protocol_encode_decode_and_handshake(self) -> None:
        from app.guac_proxy import GuacBuffer, encode_instruction, handshake_guacd_rdp

        encoded = encode_instruction("select", "rdp")
        self.assertEqual(encoded, "6.select,3.rdp;")
        gb = GuacBuffer()
        gb.feed("4.size,4.1280,")
        self.assertIsNone(gb.next_instruction())
        gb.feed("3.720;3.nop;")
        self.assertEqual(gb.next_instruction(), ["size", "1280", "720"])
        self.assertEqual(gb.next_instruction(), ["nop"])
        self.assertIsNone(gb.next_instruction())

        # Mock guacd TCP peer for select -> args -> connect -> ready
        import socket as _sock
        client_s, server_s = _sock.socketpair()
        seen_connect: list[list[str]] = []

        def fake_guacd() -> None:
            sbuf = GuacBuffer()
            try:
                while True:
                    chunk = server_s.recv(4096)
                    if not chunk:
                        break
                    sbuf.feed(chunk.decode("utf-8"))
                    while (inst := sbuf.next_instruction()) is not None:
                        if inst[0] == "select" and inst[1] == "rdp":
                            server_s.sendall(encode_instruction("args", "hostname", "port", "username", "password", "ignore-cert").encode("utf-8"))
                        elif inst[0] == "connect":
                            seen_connect.append(inst)
                            server_s.sendall(encode_instruction("ready", "$mock-rdp-uuid").encode("utf-8"))
                            return
            finally:
                server_s.close()

        t = threading.Thread(target=fake_guacd, daemon=True)
        t.start()
        try:
            conn_id, _ = handshake_guacd_rdp(
                client_s,
                hostname="10.10.0.55",
                port=3389,
                username="labwatch",
                password="SecretPassword12",
                wait_sec=5.0,
            )
            self.assertEqual(conn_id, "$mock-rdp-uuid")
        finally:
            client_s.close()
            t.join(timeout=2.0)

        self.assertEqual(seen_connect, [["connect", "10.10.0.55", "3389", "labwatch", "SecretPassword12", "true"]])


if __name__ == "__main__":
    unittest.main()
