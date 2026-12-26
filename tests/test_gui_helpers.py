"""Autostart helper tests (no GTK needed)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import stillpad.gui as gui


class AutostartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"HOME": str(self.home)})
        self.env.start()
        self.calls = []

        def fake_run(cmd, **kwargs):
            self.calls.append(cmd)
            if "is-enabled" in cmd:
                enabled = any("enable" in c and "is-enabled" not in c
                              for c in self.calls[:-1])
                return SimpleNamespace(returncode=0,
                                       stdout="enabled\n" if enabled else "disabled\n",
                                       stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        self.run_patch = patch.object(gui.subprocess, "run", fake_run)
        self.run_patch.start()

    def tearDown(self):
        self.run_patch.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_enable_writes_tray_desktop_and_enables_service(self):
        ok, error = gui.set_autostart(True)
        self.assertTrue(ok, error)
        path = gui.autostart_desktop_path()
        self.assertTrue(path.exists())
        self.assertIn(" tray", path.read_text())
        self.assertIn(["systemctl", "--user", "enable", "stillpad.service"],
                      self.calls)

    def test_disable_removes_desktop_and_disables_service(self):
        gui.set_autostart(True)
        ok, error = gui.set_autostart(False)
        self.assertTrue(ok, error)
        self.assertFalse(gui.autostart_desktop_path().exists())
        self.assertIn(["systemctl", "--user", "disable", "stillpad.service"],
                      self.calls)


if __name__ == "__main__":
    unittest.main()
