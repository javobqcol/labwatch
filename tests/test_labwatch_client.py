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


if __name__ == "__main__":
    unittest.main()
