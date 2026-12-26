# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for labwatch client agent Contract v1 *.d/ hooks and Plasma 6 logout safety."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
CLIENT_DIR = REPO_ROOT / "client"
if str(CLIENT_DIR) not in sys.path:
    sys.path.insert(0, str(CLIENT_DIR))

from agent.config import ClientConfig  # noqa: E402
from agent.heartbeat import run_check_usb  # noqa: E402
from agent.hooks import apply_system_hooks  # noqa: E402


class TestLabwatchClientHooks(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        chrome_dir = self.base / "chrome"
        chrome_dir.mkdir(parents=True)
        self.cfg = ClientConfig(
            server_url="https://127.0.0.1:8443",
            ca_cert=str(self.base / "ca.pem"),
            token_file=str(self.base / "agent.token"),
            run_dir=str(self.base / "run_lw"),
            core_run_dir=str(self.base / "run_core"),
            merge_firefox_bin=str(self.base / "fake-merge-ff"),
            chrome_policy_dirs=[str(chrome_dir)],
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_all_5_contract_v1_hooks_exam_and_clean_normal_revert(self) -> None:
        """Exam mode activates all 5 hooks without touching core files; normal mode reverts cleanly."""
        user = "student1"
        core_guard = self.cfg.core_guards_base / user / "konsole.core"
        core_guard.parent.mkdir(parents=True, exist_ok=True)
        core_guard.write_text("Core policy guard\n", encoding="utf-8")

        exam_policy = {
            "room_id": "lab1",
            "room_name": "Lab 1",
            "mode": "exam",
            "exam_allowlist": ["moodle.school.edu", "https://docs.python.org"],
            "mute_speakers": True,
            "message": "",
            "focus": True,
            "updated_at": "2026-12-08T12:00:00Z",
        }
        with mock.patch("agent.hooks.subprocess.run"):
            apply_system_hooks(self.cfg, policy=exam_policy, active_user=user)

        # Hook #1: XDG kdeglobals overlay
        kdeg = self.cfg.xdg_base / user / "kdeglobals"
        self.assertTrue(kdeg.is_file())
        self.assertIn("shell_access[$i]=false", kdeg.read_text(encoding="utf-8"))

        # Hook #2: Chrome 20-labwatch.json + Firefox 20-labwatch.json
        chrome_20 = json.loads((Path(self.cfg.chrome_policy_dirs[0]) / "20-labwatch.json").read_text(encoding="utf-8"))
        self.assertEqual(chrome_20["URLBlocklist"], ["*"])
        self.assertEqual(chrome_20["URLAllowlist"], ["moodle.school.edu", "https://docs.python.org"])
        ff_20 = json.loads((self.cfg.core_firefox_dropin_dir / "20-labwatch.json").read_text(encoding="utf-8"))
        self.assertEqual(ff_20["WebsiteFilter"]["Block"], ["<all_urls>"])

        # Hook #3: konsole.labwatch created alongside konsole.core
        lw_guard = self.cfg.core_guards_base / user / "konsole.labwatch"
        self.assertTrue(lw_guard.is_file())
        self.assertTrue(core_guard.is_file())

        # Hook #4: Polkit USB helper exits 1 in exam mode
        self.assertEqual(run_check_usb(self.cfg), 1)

        # Hook #5: Core inventory.d/labwatch.json telemetry
        inv = json.loads((self.cfg.core_inventory_dropin_dir / "labwatch.json").read_text(encoding="utf-8"))
        self.assertEqual(inv["room_id"], "lab1")
        self.assertEqual(inv["mode"], "exam")

        # Revert to normal -> extension overlays/guards removed, core guard untouched, USB returns 0
        normal_policy = {"room_id": "lab1", "room_name": "Lab 1", "mode": "normal", "exam_allowlist": [], "mute_speakers": False}
        with mock.patch("agent.hooks.subprocess.run"):
            apply_system_hooks(self.cfg, policy=normal_policy, active_user=user)

        self.assertFalse(kdeg.exists())
        self.assertFalse(lw_guard.exists())
        self.assertTrue(core_guard.is_file(), "labwatch must never delete core *.core guards")
        self.assertEqual(json.loads((Path(self.cfg.chrome_policy_dirs[0]) / "20-labwatch.json").read_text(encoding="utf-8")), {})
        self.assertEqual(json.loads((self.cfg.core_firefox_dropin_dir / "20-labwatch.json").read_text(encoding="utf-8")), {})
        self.assertEqual(run_check_usb(self.cfg), 0)

    def test_plasma6_clean_logout_unit_rule(self) -> None:
        """Hard Rule #3: PartOf=graphical-session.target must be on timer ONLY, never on service."""
        installer = (REPO_ROOT / "client" / "lib" / "install-agent.sh").read_text(encoding="utf-8")
        svc_block = installer.split("EOF_UA_SVC")[1]
        tmr_block = installer.split("EOF_UA_TMR")[1]
        self.assertNotIn("PartOf=graphical-session.target", svc_block)
        self.assertIn("PartOf=graphical-session.target", tmr_block)

    def test_client_uninstall_removes_only_labwatch_hooks(self) -> None:
        """client/uninstall.sh must clean all 5 labwatch hooks and never remove Core-owned files."""
        uninstall = (REPO_ROOT / "client" / "uninstall.sh").read_text(encoding="utf-8")
        for expected in (
            "/etc/linux-ad-gpo/xdg-layers.d/20-labwatch.conf",
            "/etc/opt/chrome/policies/managed/20-labwatch.json",
            "/run/linux-ad-gpo/firefox-policies.d/20-labwatch.json",
            "linux-ad-gpo-merge-firefox",
            "*.labwatch",
            "/etc/polkit-1/rules.d/20-labwatch-usb.rules",
            "/run/linux-ad-gpo/inventory.d/labwatch.json",
        ):
            self.assertIn(expected, uninstall)
        for forbidden_rm in (
            "rm -f /etc/linux-ad-gpo/xdg-layers.d/50-core.conf",
            "rm -f /etc/polkit-1/rules.d/49-linux-ad-gpo-usb.rules",
            "10-linux-ad-gpo.json",
            "10-core.json",
        ):
            self.assertNotIn(forbidden_rm, uninstall)

    def test_remote_vnc_krfbrc_and_lifecycle(self) -> None:
        """On-demand krfb controller writes 0600 ephemeral krfbrc, uses app-org.kde.krfb@labwatch, and cleans up."""
        from agent.remote_vnc import (
            REMOTE_DIRECTIVE_FILE,
            UNIT_NAME,
            build_krfbrc,
            kde_obscure_password,
            parse_kscreen_scale,
            sync_remote_vnc,
        )

        self.assertEqual(parse_kscreen_scale(json.dumps({
            "outputs": [{"name": "Virtual-1", "enabled": True, "priority": 0, "scale": 1.2}]
        })), 1.2)
        self.assertEqual(parse_kscreen_scale("invalid"), 1.0)

        # KDE KStringHandler::obscure is self-inverse for printable ASCII
        self.assertEqual(kde_obscure_password(kde_obscure_password("Ab12Xy90")), "Ab12Xy90")
        rc = build_krfbrc(port=5920, password="Ab12Xy90", allow_control=True, wayland=True)
        self.assertIn("noWallet=true", rc)
        self.assertIn("allowUnattendedAccess=true", rc)
        self.assertIn("preferredFrameBufferPlugin=pw", rc)
        self.assertIn("publishService=false", rc)
        self.assertNotIn("Ab12Xy90", rc)

        rt = self.base / "run_user"
        rt.mkdir()
        (rt / "wayland-0").write_text("", encoding="utf-8")
        (rt / REMOTE_DIRECTIVE_FILE).write_text(json.dumps({
            "active": True,
            "ticket_id": "tkt-123",
            "port": 5920,
            "password": "Ab12Xy90",
            "view_only": False,
        }), encoding="utf-8")

        calls: list[list[str]] = []

        def _fake_run(cmd, **_kwargs):
            calls.append(list(cmd))
            res = mock.Mock()
            res.returncode = 1 if ("is-active" in cmd) else 0
            return res

        with mock.patch("agent.remote_vnc.shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), \
             mock.patch("agent.remote_vnc.subprocess.run", side_effect=_fake_run):
            self.assertTrue(sync_remote_vnc(rt))

        rc_file = rt / "labwatch-vnc" / "krfbrc"
        self.assertTrue(rc_file.is_file())
        self.assertEqual(rc_file.stat().st_mode & 0o777, 0o600)
        self.assertTrue(any("PermissionStore.SetPermission" in " ".join(c) and "org.kde.krfb" in c for c in calls))
        self.assertTrue(any("systemd-run" in c and f"--unit={UNIT_NAME}" in c and "--nodialog" in c for c in calls))

        # Disable directive -> stops unit and wipes ephemeral config directory
        (rt / REMOTE_DIRECTIVE_FILE).unlink()
        with mock.patch("agent.remote_vnc.subprocess.run", side_effect=_fake_run):
            self.assertFalse(sync_remote_vnc(rt))
        self.assertFalse((rt / "labwatch-vnc").exists())

    def test_attention_overlay_runs_in_separate_systemd_user_unit(self) -> None:
        """Attention overlay must launch via systemd-run --user so oneshot cgroup cleanup never kills it."""
        from agent.session_agent import ATTENTION_UNIT, _sync_attention_overlay

        calls: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            calls.append(list(cmd))
            if "is-active" in cmd:
                started = any("systemd-run" in c[0] for c in calls)
                return mock.MagicMock(returncode=0 if started else 3)
            return mock.MagicMock(returncode=0)

        with mock.patch("agent.session_agent.shutil.which", side_effect=lambda b: f"/usr/bin/{b}"), \
             mock.patch("agent.session_agent.subprocess.run", side_effect=fake_run):
            _sync_attention_overlay(self.cfg, True)
            self.assertTrue(any("systemd-run" in c[0] and f"--unit={ATTENTION_UNIT}" in c for c in calls))

            _sync_attention_overlay(self.cfg, False)
            self.assertTrue(any("stop" in c and ATTENTION_UNIT in c for c in calls))

    def test_exam_mode_closes_browsers_only_on_transition_to_exam(self) -> None:
        """Browser warning + SIGTERM fires strictly once on -> exam, never on exam->exam or exam->normal."""
        from agent.hooks import close_user_browsers_for_exam

        user = "student1"
        with mock.patch("agent.hooks.close_user_browsers_for_exam") as m_close, \
             mock.patch("agent.hooks.subprocess.run"):
            # normal -> normal: no close
            apply_system_hooks(self.cfg, policy={"mode": "normal"}, active_user=user)
            m_close.assert_not_called()

            # normal -> attention: no close
            apply_system_hooks(self.cfg, policy={"mode": "attention"}, active_user=user)
            m_close.assert_not_called()

            # attention -> exam: close once
            apply_system_hooks(self.cfg, policy={"mode": "exam"}, active_user=user)
            m_close.assert_called_once_with(user)

            # exam -> exam: never loop
            apply_system_hooks(self.cfg, policy={"mode": "exam"}, active_user=user)
            self.assertEqual(m_close.call_count, 1)

            # exam -> normal: never kill on exit
            apply_system_hooks(self.cfg, policy={"mode": "normal"}, active_user=user)
            self.assertEqual(m_close.call_count, 1)

            # normal -> exam again: close once more
            apply_system_hooks(self.cfg, policy={"mode": "exam"}, active_user=user)
            self.assertEqual(m_close.call_count, 2)

        # Direct helper test: sends notify-send + graceful SIGTERM only for matched browser procs
        calls: list[list[str]] = []

        def fake_sub(cmd, **_kwargs):
            calls.append(list(cmd))
            if "pgrep" in cmd[0]:
                return mock.MagicMock(returncode=0 if cmd[-1] in ("firefox", "chromium") else 1)
            return mock.MagicMock(returncode=0)

        fake_pw = mock.MagicMock(pw_uid=10042, pw_gid=10000)
        with mock.patch("agent.hooks.pwd.getpwnam", return_value=fake_pw), \
             mock.patch("agent.hooks.shutil.which", side_effect=lambda b: f"/usr/bin/{b}"), \
             mock.patch("agent.hooks.Path.exists", return_value=True), \
             mock.patch("agent.hooks.os.geteuid", return_value=1000), \
             mock.patch("agent.hooks.subprocess.run", side_effect=fake_sub):
            closed = close_user_browsers_for_exam(user, delay_sec=0.0)

        self.assertEqual(closed, ["firefox", "chromium"])
        self.assertTrue(any("notify-send" in c[0] for c in calls))
        term_calls = [c for c in calls if "pkill" in c[0]]
        self.assertEqual(len(term_calls), 2)
        self.assertTrue(all("-TERM" in c and "-x" in c and "10042" in c for c in term_calls))

        # No running browsers -> no notify-send, no pkill
        no_calls: list[list[str]] = []
        with mock.patch("agent.hooks.pwd.getpwnam", return_value=fake_pw), \
             mock.patch("agent.hooks.shutil.which", side_effect=lambda b: f"/usr/bin/{b}"), \
             mock.patch("agent.hooks.subprocess.run", side_effect=lambda cmd, **_: (no_calls.append(list(cmd)) or mock.MagicMock(returncode=1))):
            self.assertEqual(close_user_browsers_for_exam(user, delay_sec=0.0), [])
        self.assertFalse(any("notify-send" in c[0] or "pkill" in c[0] for c in no_calls))

    def test_demo_view_kiosk_launcher_lifecycle(self) -> None:
        """Demo Mode viewer launches Chromium/Firefox kiosk in its own systemd --user unit and stops cleanly."""
        from agent.demo_view import DEMO_DIRECTIVE_FILE, DEMO_UNIT, build_demo_viewer_url, pick_kiosk_browser_cmd, sync_demo_view

        url = build_demo_viewer_url("https://dc01:8443", {"stream": "lw_lab1_abcd", "view_token": "vt1", "started_by": "prof"})
        self.assertIn("/demo-viewer.html?", url)
        self.assertIn("stream=lw_lab1_abcd", url)
        self.assertIn("token=vt1", url)

        with mock.patch("agent.demo_view.shutil.which", side_effect=lambda b: "/usr/bin/chromium" if b == "chromium" else None):
            cmd = pick_kiosk_browser_cmd(url)
        self.assertEqual(cmd[0], "/usr/bin/chromium")
        self.assertIn("--kiosk", cmd)
        self.assertIn(f"--app={url}", cmd)

        rt = self.base / "run_demo"
        rt.mkdir()
        (rt / DEMO_DIRECTIVE_FILE).write_text(json.dumps({
            "active": True,
            "stream": "lw_lab1_abcd",
            "view_token": "vt1",
            "started_by": "prof",
        }), encoding="utf-8")

        calls: list[list[str]] = []

        def fake_run(c, **_kwargs):
            calls.append(list(c))
            return mock.MagicMock(returncode=1 if "is-active" in c else 0)

        with mock.patch("agent.demo_view.shutil.which", side_effect=lambda b: f"/usr/bin/{b}" if b in ("systemctl", "systemd-run", "chromium") else None), \
             mock.patch("agent.demo_view.subprocess.run", side_effect=fake_run):
            self.assertTrue(sync_demo_view(rt, "https://dc01:8443"))
        self.assertTrue(any("systemd-run" in c[0] and f"--unit={DEMO_UNIT}" in c for c in calls))

        (rt / DEMO_DIRECTIVE_FILE).unlink()
        calls.clear()
        with mock.patch("agent.demo_view.shutil.which", side_effect=lambda b: f"/usr/bin/{b}" if b in ("systemctl", "systemd-run") else None), \
             mock.patch("agent.demo_view.subprocess.run", side_effect=lambda c, **_: (calls.append(list(c)) or mock.MagicMock(returncode=0))):
            self.assertFalse(sync_demo_view(rt, "https://dc01:8443"))
        self.assertTrue(any("stop" in c and DEMO_UNIT in c for c in calls))

    def test_gnome_wayland_extension_and_capture_fallback(self) -> None:
        """GNOME Wayland micro-extension manifest/JS + capture.py D-Bus/X11 fallback & uninstall cleanup."""
        from agent.capture import _capture_gnome_dbus, _capture_x11

        ext_dir = REPO_ROOT / "client" / "agent" / "gnome_extension"
        meta = json.loads((ext_dir / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["uuid"], "labwatch-capture@labwatch")
        self.assertIn("45", meta["shell-version"])
        js_src = (ext_dir / "extension.js").read_text(encoding="utf-8")
        self.assertIn("org.labwatch.Capture", js_src)
        self.assertIn("/tmp/lw_cap_", js_src)
        self.assertIn("GLib.Variant", js_src)

        uninstall = (REPO_ROOT / "client" / "uninstall.sh").read_text(encoding="utf-8")
        self.assertIn("/usr/share/gnome-shell/extensions/labwatch-capture@labwatch", uninstall)

        png_out = self.base / "screen.png"
        png_out.write_bytes(b"\x89PNG\r\n\x1a\nFAKE")

        def fake_gdbus(cmd, **_kwargs):
            self.assertIn("org.labwatch.Capture.Screenshot", cmd)
            return mock.MagicMock(returncode=0, stdout="(true,)\n")

        with mock.patch("agent.capture.shutil.which", return_value="/usr/bin/gdbus"), \
             mock.patch("agent.capture.subprocess.run", side_effect=fake_gdbus):
            self.assertTrue(_capture_gnome_dbus(png_out))

        # X11 fallback MUST refuse to run on Wayland
        with mock.patch.dict("os.environ", {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}), \
             mock.patch("agent.capture.shutil.which", return_value="/usr/bin/import"):
            self.assertFalse(_capture_x11(png_out))

    def test_skip_unchanged_staged_screen_and_remote_notify(self) -> None:
        """Idle screens skip rewriting staged JPEG (0 idle uploads) and remote VNC notifies user."""
        from agent.session_agent import _write_staged_screen
        from agent.remote_vnc import _notify_remote

        rt = self.base / "rt_skip"
        rt.mkdir()
        jpg1 = b"\xff\xd8\xff\xe0FRAME1"
        jpg2 = b"\xff\xd8\xff\xe0FRAME2"
        with mock.patch.dict("os.environ", {"XDG_RUNTIME_DIR": str(rt)}):
            self.assertTrue(_write_staged_screen(jpg1))
            self.assertFalse(_write_staged_screen(jpg1))
            self.assertTrue(_write_staged_screen(jpg2))

        with mock.patch("agent.remote_vnc.shutil.which", return_value="/usr/bin/notify-send"), \
             mock.patch("agent.remote_vnc.subprocess.run") as m_run:
            _notify_remote("Remote Assistance", "Started")
            m_run.assert_called_once()
            self.assertIn("notify-send", m_run.call_args[0][0][0])

    def test_broadcast_directive_message_url_and_once_only(self) -> None:
        """Room broadcast executes notify-send / xdg-open strictly once and rejects non-http URLs."""
        from agent.session_agent import handle_broadcast_directive

        rt = self.base / "rt_bc"
        rt.mkdir()
        (rt / "labwatch-broadcast.json").write_text(json.dumps({"id": "b1", "kind": "message", "value": "Hola"}), encoding="utf-8")
        with mock.patch("agent.session_agent.shutil.which", return_value="/usr/bin/notify-send"), \
             mock.patch("agent.session_agent.subprocess.run") as m_run:
            self.assertTrue(handle_broadcast_directive(rt))
            self.assertFalse(handle_broadcast_directive(rt))  # same id -> never repeats
            m_run.assert_called_once()

        (rt / "labwatch-broadcast.json").write_text(json.dumps({"id": "b2", "kind": "url", "value": "file:///etc/passwd"}), encoding="utf-8")
        with mock.patch("agent.session_agent.shutil.which", return_value="/usr/bin/xdg-open"), \
             mock.patch("agent.session_agent.subprocess.Popen") as m_pop:
            self.assertFalse(handle_broadcast_directive(rt))
            m_pop.assert_not_called()

        (rt / "labwatch-broadcast.json").write_text(json.dumps({"id": "b3", "kind": "url", "value": "https://example.org"}), encoding="utf-8")
        with mock.patch("agent.session_agent.shutil.which", return_value="/usr/bin/xdg-open"), \
             mock.patch("agent.session_agent.subprocess.Popen") as m_pop:
            self.assertTrue(handle_broadcast_directive(rt))
            m_pop.assert_called_once()

    def test_client_agent_i18n_json_parity_and_fallback(self) -> None:
        """Client agent i18n JSON catalogs must share identical keys and fall back to en.json."""
        from agent.i18n_util import I18N_DIR, tr

        en = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
        es = json.loads((I18N_DIR / "es.json").read_text(encoding="utf-8"))
        self.assertEqual(set(en.keys()), set(es.keys()))
        self.assertEqual(tr("exam_title", lang="es_CO"), "Modo Examen")
        self.assertEqual(tr("exam_title", lang="en_US"), "Exam Mode")
        # Unknown locale falls back cleanly to English
        self.assertEqual(tr("exam_title", lang="tb_TB"), "Exam Mode")
        self.assertIn("interactiva", tr("remote_started", lang="es", mode=tr("remote_mode_interactive", lang="es")))

    def test_gnome_grdctl_vnc_remote_control_lifecycle(self) -> None:
        """On GNOME sessions, remote_vnc uses native grdctl VNC backend and clears credentials on stop."""
        from agent.remote_vnc import REMOTE_DIRECTIVE_FILE, sync_remote_vnc

        rt = self.base / "rt_gnome_vnc"
        rt.mkdir()
        (rt / REMOTE_DIRECTIVE_FILE).write_text(json.dumps({
            "active": True,
            "ticket_id": "tkt-g1",
            "port": 5920,
            "password": "PassWord123",
            "view_only": False,
        }), encoding="utf-8")

        calls: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            calls.append(list(cmd))
            return mock.MagicMock(returncode=1 if "is-active" in cmd else 0)

        with mock.patch.dict("os.environ", {"XDG_CURRENT_DESKTOP": "GNOME"}), \
             mock.patch("agent.remote_vnc.shutil.which", side_effect=lambda b: f"/usr/bin/{b}" if b == "grdctl" else None), \
             mock.patch("agent.remote_vnc.subprocess.run", side_effect=fake_run):
            self.assertTrue(sync_remote_vnc(rt))

        flat = [" ".join(c) for c in calls]
        self.assertTrue(any("vnc set-port 5920" in s for s in flat))
        self.assertTrue(any("vnc set-auth-method password" in s for s in flat))
        self.assertTrue(any("vnc disable-view-only" in s for s in flat))
        self.assertTrue(any("vnc enable" in s for s in flat))
        self.assertTrue(any("restart gnome-remote-desktop.service" in s for s in flat))

        # Disable -> clears password & disables VNC
        calls.clear()
        (rt / REMOTE_DIRECTIVE_FILE).unlink()
        with mock.patch.dict("os.environ", {"XDG_CURRENT_DESKTOP": "GNOME"}), \
             mock.patch("agent.remote_vnc.shutil.which", side_effect=lambda b: f"/usr/bin/{b}" if b == "grdctl" else None), \
             mock.patch("agent.remote_vnc.subprocess.run", side_effect=fake_run):
            self.assertFalse(sync_remote_vnc(rt))
        flat_stop = [" ".join(c) for c in calls]
        self.assertTrue(any("vnc disable" in s for s in flat_stop))
        self.assertTrue(any("vnc clear-password" in s for s in flat_stop))
        self.assertTrue(any("stop gnome-remote-desktop.service" in s for s in flat_stop))

    def test_sync_remote_gnome_grdctl_rdp_lifecycle(self) -> None:
        from agent.remote_vnc import REMOTE_DIRECTIVE_FILE, detect_grd_capabilities, sync_remote_vnc

        rt = Path(self.tmp.name) / "rt-grd-rdp"
        rt.mkdir()
        (rt / REMOTE_DIRECTIVE_FILE).write_text(json.dumps({
            "active": True,
            "protocol": "rdp",
            "ticket_id": "t-grd-rdp-1",
            "port": 3389,
            "username": "labwatch",
            "password": "RdpPassword12",
            "view_only": False,
        }), encoding="utf-8")

        calls: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            calls.append(list(cmd))
            if "--help" in cmd:
                return mock.MagicMock(returncode=0, stdout="Commands:\n  rdp - RDP subcommands:\n", stderr="")
            if cmd[0].endswith("openssl"):
                key_idx = cmd.index("-keyout") + 1
                out_idx = cmd.index("-out") + 1
                Path(cmd[key_idx]).write_text("KEY", encoding="utf-8")
                Path(cmd[out_idx]).write_text("CRT", encoding="utf-8")
                return mock.MagicMock(returncode=0)
            return mock.MagicMock(returncode=1 if "is-active" in cmd else 0)

        with mock.patch.dict("os.environ", {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}), \
             mock.patch("agent.remote_vnc.shutil.which", side_effect=lambda b: f"/usr/bin/{b}" if b in ("grdctl", "openssl") else None), \
             mock.patch("agent.remote_vnc.subprocess.run", side_effect=fake_run):
            self.assertEqual(detect_grd_capabilities(), (False, True))
            self.assertTrue(sync_remote_vnc(rt))

        flat = [" ".join(c) for c in calls]
        self.assertTrue(any("rdp set-port 3389" in s for s in flat))
        self.assertTrue(any("rdp set-auth-methods credentials" in s for s in flat))
        self.assertTrue(any("rdp set-credentials labwatch RdpPassword12" in s for s in flat))
        self.assertTrue(any("rdp disable-view-only" in s for s in flat))
        self.assertTrue(any("rdp enable" in s for s in flat))
        self.assertTrue(any("restart gnome-remote-desktop.service" in s for s in flat))

        # Disable -> clears credentials & disables RDP
        calls.clear()
        (rt / REMOTE_DIRECTIVE_FILE).unlink()
        with mock.patch.dict("os.environ", {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}), \
             mock.patch("agent.remote_vnc.shutil.which", side_effect=lambda b: f"/usr/bin/{b}" if b in ("grdctl", "openssl") else None), \
             mock.patch("agent.remote_vnc.subprocess.run", side_effect=fake_run):
            self.assertFalse(sync_remote_vnc(rt))
        flat_stop = [" ".join(c) for c in calls]
        self.assertTrue(any("rdp disable" in s for s in flat_stop))
        self.assertTrue(any("rdp clear-credentials" in s for s in flat_stop))
        self.assertTrue(any("stop gnome-remote-desktop.service" in s for s in flat_stop))


if __name__ == "__main__":
    unittest.main()
