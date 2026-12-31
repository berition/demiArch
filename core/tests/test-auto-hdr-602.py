#!/usr/bin/env python3
"""Automatic HDR default and Displays toggle (#602).

GTK checks need a display: xvfb-run -a python3 core/tests/test-auto-hdr-602.py
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(TESTS_DIR)
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")

spec = importlib.util.spec_from_file_location(
    "displays_popup_fixture", os.path.join(TESTS_DIR, "test-displays-popup-426.py")
)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

KEY = "render:cm_auto_hdr"
SETTINGS = os.path.join(HYPR, "hyprland-settings.py")

LUA = r"""
local proxy
proxy = setmetatable({}, {
  __index = function() return proxy end,
  __call = function() return proxy end,
})
local value = nil
hl = setmetatable({
  config = function(c)
    if type(c) == "table" and type(c.render) == "table" and c.render.cm_auto_hdr ~= nil then
      value = c.render.cm_auto_hdr
    end
  end,
  on = function() end,
  get_config = function() return nil end,
}, { __index = function() return proxy end })
dofile(os.getenv("TEST_HYPR_DIR") .. "/visuals.lua")
dofile(os.getenv("TEST_HYPR_DIR") .. "/user-settings.lua")
print(type(value), tostring(value))
"""


class AutoHdrBase(fixture.PopupTestCase):
    def setUp(self):
        super().setUp()
        os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "test-instance"
        os.environ["XDG_DATA_HOME"] = os.path.join(self.home_dir, ".local", "share")

    def cli(self, *args, check=True):
        return subprocess.run(
            [sys.executable, SETTINGS, *args],
            env=dict(os.environ), capture_output=True, text=True, check=check, timeout=10,
        )

    def saved(self):
        path = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "hyprland-settings.json")
        if not os.path.exists(path):
            return {}
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def lua(self):
        result = subprocess.run(
            ["lua", "-"], input=LUA, env=dict(os.environ, TEST_HYPR_DIR=HYPR),
            capture_output=True, text=True, check=True, timeout=10,
        )
        return result.stdout.strip()


class TestAutoHdr(AutoHdrBase):
    @unittest.skipUnless(shutil.which("lua"), "needs lua")
    def test_default_persistence_and_reset(self):
        self.assertEqual(self.lua(), "number\t0")
        dump = json.loads(self.cli("dump").stdout)
        option = next(o for o in dump["options"] if o["key"] == KEY)
        self.assertEqual((option["value"], option["default"], option["modified"]), (0, 0, False))

        self.cli("set", "general:border_size", "4")
        self.clear_hypr_log()
        self.cli("set", KEY, "1", "--dry-run")
        self.assertNotIn(KEY, self.saved())

        for value in (1, 2, 0):
            with self.subTest(value=value):
                self.cli("set", KEY, str(value))
                self.assertEqual(self.saved()[KEY], value)
                self.assertIs(type(self.saved()[KEY]), int)
                self.assertEqual(self.lua(), f"number\t{value}")
        self.assertIn("reload", self.hypr_calls())

        for bad in ("-1", "3", "true"):
            with self.subTest(bad=bad):
                self.assertNotEqual(self.cli("set", KEY, bad, check=False).returncode, 0)
                self.assertEqual(self.saved()[KEY], 0)

        self.cli("set", KEY, "1")
        self.cli("reset", KEY)
        self.assertEqual(self.saved(), {"general:border_size": 4})
        self.assertEqual(self.lua(), "number\t0")

    def test_both_desktop_profiles_install_managed_files(self):
        for profile in ("floating", "tiling"):
            with open(os.path.join(CORE, "desktops", profile, "profile.conf"), encoding="utf-8") as fh:
                words = fh.read().replace('"', " ").replace("=", " ").split()
            for name in (
                "visuals.lua", "displays.py", "common-settings.py",
                "hyprland-settings.py", "hyprland-settings-schema.json", "user-settings.lua",
            ):
                with self.subTest(profile=profile, name=name):
                    self.assertIn(f"shared/hypr/{name}:hypr/{name}", words)
        with open(os.path.join(HYPR, "hyprland.lua"), encoding="utf-8") as fh:
            main = fh.read()
        self.assertLess(main.index('require("visuals")'), main.index('require, "user-settings"'))


@unittest.skipUnless(fixture.HAVE_DISPLAY, "needs a display (run under xvfb-run)")
class TestSdrTransferDefault(AutoHdrBase):
    @unittest.skipUnless(shutil.which("lua"), "needs lua")
    def test_shipped_gamma22_and_user_override(self):
        script = LUA.replace("cm_auto_hdr", "cm_sdr_eotf")

        def value():
            return subprocess.run(
                ["lua", "-"], input=script, env=dict(os.environ, TEST_HYPR_DIR=HYPR),
                capture_output=True, text=True, check=True, timeout=10,
            ).stdout.strip()

        key = "render:cm_sdr_eotf"
        self.assertEqual(value(), "string\tgamma22")
        dump = json.loads(self.cli("dump").stdout)
        option = next(o for o in dump["options"] if o["key"] == key)
        self.assertEqual((option["value"], option["default"], option["modified"]),
                         ("gamma22", "gamma22", False))
        self.cli("set", key, "srgb")
        self.assertEqual(value(), "string\tsrgb")
        self.cli("reset", key)
        self.assertEqual(value(), "string\tgamma22")


class TestAutoHdrDisplays(AutoHdrBase):
    def test_toggle_reset_and_shared_store(self):
        app = self.gui_window()
        self.assertIsNotNone(app.auto_hdr)
        row = app.auto_hdr.rows[KEY]
        switch, reset = row["widget"], row["reset"]
        self.assertFalse(switch.get_active())
        self.assertFalse(reset.get_sensitive())
        self.assertEqual(self.saved(), {})

        app.draft["DP-1"]["scale"] = 1.5
        self.clear_hypr_log()
        switch.emit("state-set", True)
        self.assertEqual(self.saved().get(KEY), 1)
        self.assertIs(type(self.saved()[KEY]), int)
        self.assertTrue(switch.get_active())
        self.assertTrue(reset.get_sensitive())
        self.assertIn("reload", self.hypr_calls())
        self.assertEqual(app.draft["DP-1"]["scale"], 1.5)
        self.assertIsNone(self.read_lua())

        switch.emit("state-set", False)
        self.assertEqual(self.saved().get(KEY), 0)
        self.assertFalse(switch.get_active())

        # An EDID HDR value chosen in Advanced is shown as on and left unchanged.
        self.cli("set", KEY, "2")
        app.reload_live()
        self.assertTrue(switch.get_active())
        self.assertEqual(self.saved()[KEY], 2)

        reset.clicked()
        self.assertNotIn(KEY, self.saved())
        self.assertFalse(switch.get_active())
        self.assertFalse(reset.get_sensitive())

        self.start_preview(app)
        self.assertFalse(app.auto_hdr_card.is_sensitive())
        app.finish_safe_apply(keep=False)
        self.assertTrue(app.auto_hdr_card.is_sensitive())


if __name__ == "__main__":
    unittest.main(verbosity=2)
