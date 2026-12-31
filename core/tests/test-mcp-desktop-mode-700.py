#!/usr/bin/env python3
"""get_system_info and bug report drafts share one desktop mode source (#700)."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"
HYPR = CORE / "desktops/shared/hypr"
sys.path.insert(0, str(HYPR))

import desktop_mode  # noqa: E402
import mcp_system  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bugreport = load("mode_test_bugreport", HYPR / "assistant_bugreport.py")
windows_settings = load("mode_test_windows", HYPR / "windows-settings.py")


class FakeSession:
    def __init__(self):
        self.report = bugreport.Report(bugreport.Redactor(discover=False))
        self.report.logs["system"] = "demiArch: test"

    def approve(self):
        pass

    def collect(self):
        return self.report


class ModeFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="demiarch-mode-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.root = self.base / "root"
        (self.root / "etc/demiarch").mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def saved(self, value):
        path = self.home / ".local/state/demiarch/desktop-mode"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)

    def link(self, profile):
        path = self.home / ".config/hypr/mode.lua"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.exists():
            path.unlink()
        path.symlink_to(CORE / "desktops" / profile / "mode.lua")

    def profile(self, value):
        (self.root / "etc/demiarch/state.conf").write_text(f'DEMIARCH_PROFILE="{value}"\n')

    def system_info_mode(self):
        reader = mcp_system.SystemReader(self.root, self.home, CORE)
        return reader.call("get_system_info")["desktop_mode"]

    def draft(self):
        return bugreport.create_draft(
            CORE, "The bar disappears", ["Log in"], "The bar stays",
            approve=lambda: True, session_factory=FakeSession)

    def settings_mode(self):
        result = subprocess.run(
            ["bash", str(HYPR / "windows.sh"), "status"],
            capture_output=True, text=True, timeout=30, check=False)
        return windows_settings.parse_status(result.stdout)["mode"]


class SharedSourceTests(ModeFixture):
    def test_both_tools_report_the_mocked_mode(self):
        for mode in ("tiling", "floating"):
            with self.subTest(mode=mode):
                with mock.patch.object(desktop_mode, "current_mode", return_value=mode), \
                        mock.patch.object(
                            bugreport.shared_desktop_mode, "current_mode", return_value=mode):
                    self.assertEqual(self.system_info_mode(), mode)
                    result = self.draft()
                self.assertEqual(result.get("status"), "draft", result)
                self.assertEqual(result["desktop_mode"], mode)
                summary = (self.home / result["draft"][2:]).read_text()
                self.assertIn(f"Desktop mode: {mode}", summary)

    def test_tools_agree_when_the_install_profile_differs_from_the_saved_mode(self):
        # The VM case: a Floating install switched to Tiling.
        self.profile("floating")
        self.link("floating")
        self.saved("tiling\n")
        self.assertEqual(self.system_info_mode(), "tiling")
        result = self.draft()
        self.assertEqual(result["desktop_mode"], "tiling")
        self.assertEqual(self.settings_mode(), "tiling")

        self.profile("tiling")
        self.link("tiling")
        self.saved("floating\n")
        self.assertEqual(self.system_info_mode(), "floating")
        self.assertEqual(self.draft()["desktop_mode"], "floating")
        self.assertEqual(self.settings_mode(), "floating")


class SettingsSourceTests(ModeFixture):
    CASES = [
        ("tiling\n", "floating", "tiling"),
        ("floating\n", "tiling", "floating"),
        ("standard\n", "tiling", "floating"),
        ("  tiling  \n", "floating", "tiling"),
        (None, "tiling", "tiling"),
        (None, "floating", "floating"),
        ("", "tiling", "tiling"),
        ("unknown\n", "tiling", "tiling"),
        (None, None, "floating"),
    ]

    def test_helper_matches_settings_windows(self):
        for saved, profile, expected in self.CASES:
            with self.subTest(saved=saved, profile=profile):
                path = self.home / ".local/state/demiarch/desktop-mode"
                if path.exists():
                    path.unlink()
                if saved is not None:
                    self.saved(saved)
                link = self.home / ".config/hypr/mode.lua"
                if link.is_symlink():
                    link.unlink()
                if profile is not None:
                    self.link(profile)
                settings = self.settings_mode()
                self.assertEqual(settings, expected)
                self.assertEqual(desktop_mode.current_mode(), settings)
                self.assertEqual(desktop_mode.current_mode(self.home), settings)
                self.assertEqual(self.system_info_mode(), settings)
                self.assertEqual(self.draft()["desktop_mode"], settings)

    def test_helper_honours_xdg_directories(self):
        state = self.base / "state"
        config = self.base / "config"
        (state / "demiarch").mkdir(parents=True)
        (state / "demiarch/desktop-mode").write_text("tiling\n")
        os.environ["XDG_STATE_HOME"] = str(state)
        os.environ["XDG_CONFIG_HOME"] = str(config)
        self.assertEqual(desktop_mode.current_mode(), "tiling")
        self.assertEqual(self.settings_mode(), "tiling")
        (state / "demiarch/desktop-mode").unlink()
        (config / "hypr").mkdir(parents=True)
        (config / "hypr/mode.lua").symlink_to(CORE / "desktops/tiling/mode.lua")
        self.assertEqual(desktop_mode.current_mode(), "tiling")
        self.assertEqual(self.settings_mode(), "tiling")


if __name__ == "__main__":
    unittest.main()
