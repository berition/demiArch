#!/usr/bin/env python3
"""Settings windows fit their monitor before mapping, and Hyprland centres them (#609).

  xvfb-run -a python3 core/tests/test-displays-placement-609.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(TESTS_DIR), "desktops", "shared", "hypr")
sys.path.insert(0, HYPR)

try:
    import demiarch_gtk as dg
    HAVE_GTK = True
except Exception:  # GTK3 / python-gobject missing
    HAVE_GTK = False


def rect(x, y, width, height):
    return SimpleNamespace(x=x, y=y, width=width, height=height)


class Monitor:
    """GDK reports application pixels; the inputs here are the monitor's physical pixels."""

    def __init__(self, x, y, width, height, scale=1, workarea=None):
        self.geometry = rect(x, y, int(width / scale), int(height / scale))
        self.workarea = workarea or self.geometry
        self.scale = scale

    def get_geometry(self):
        return self.geometry

    def get_workarea(self):
        return self.workarea

    def get_scale_factor(self):
        return int(self.scale) + (self.scale != int(self.scale))


@unittest.skipUnless(HAVE_GTK, "needs GTK3 python bindings")
class SettingsWindowSize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="demiarch-size-609-")
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": self.tmp.name,
            "HYPRLAND_INSTANCE_SIGNATURE": "test",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.primary = Monitor(0, 0, 1280, 800)
        # A second monitor to the right, at x=1920, scaled to 1536x864 logical pixels.
        self.second = Monitor(1920, 0, 1920, 1080, scale=1.25)
        self.monitors = [self.primary, self.second]
        self.pointer = (100, 100)
        self.save_bar({"bar_height": 32, "show_top": True, "show_bottom": False})

    def save_bar(self, cfg):
        folder = os.path.join(self.tmp.name, "demiarch")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "bar.json"), "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

    def open_window(self, *args):
        if not dg.Gtk.init_check()[0]:
            self.skipTest("needs a display (run under xvfb-run)")
        owner = self

        def at_point(x, y):
            for m in owner.monitors:
                g = m.geometry
                if g.x <= x < g.x + g.width and g.y <= y < g.y + g.height:
                    return m
            return None

        display = SimpleNamespace(
            get_default_seat=lambda: SimpleNamespace(
                get_pointer=lambda: SimpleNamespace(
                    get_position=lambda: (None, *owner.pointer))),
            get_monitor_at_point=at_point,
            get_n_monitors=lambda: len(owner.monitors),
            get_primary_monitor=lambda: owner.monitors[0] if owner.monitors else None,
            get_monitor=lambda i: owner.monitors[i] if i < len(owner.monitors) else None,
        )

        class MockGdk:
            Display = SimpleNamespace(get_default=lambda: display)

            def __getattr__(self, name):
                return getattr(real_gdk, name)

        real_gdk = dg.Gdk
        with mock.patch.object(dg, "Gdk", MockGdk()):
            win = dg.SettingsWindow(*args)
        self.addCleanup(win.destroy)
        win.disconnect_by_func(dg.Gtk.main_quit)
        self.assertFalse(win.get_mapped())
        return win

    def size(self, *args):
        return tuple(self.open_window(*args).get_default_size())

    def test_displays_on_1280x800_fits_before_mapping(self):
        self.assertEqual(self.size("Displays", 1020, 700), (1020, 700))
        self.assertEqual(self.size("Displays", 1400, 900), (1280, 768))

    def test_both_default_bars_are_subtracted(self):
        os.remove(os.path.join(self.tmp.name, "demiarch", "bar.json"))
        self.assertEqual(self.size("Startup", 720, 760), (720, 800 - 2 * 44))

    def test_offset_scaled_second_monitor(self):
        self.second = Monitor(1920, -100, 1920, 1080, scale=2)
        self.monitors[1] = self.second
        self.pointer = (2000, 100)
        # 1920x1080 at scale 2 is 960x540 logical pixels.
        self.assertEqual(self.size("Displays", 1020, 700), (960, 508))
        self.pointer = (100, 100)
        self.assertEqual(self.size("Displays", 1020, 700), (1020, 700))

    def test_fractional_scale_uses_logical_size(self):
        self.pointer = (2000, 100)
        self.assertEqual(self.size("Displays", 1020, 700), (1020, 700))
        self.assertEqual(self.size("Large", 2000, 2000), (1536, 832))

    def test_gdk_workarea_is_used_without_subtracting_bars_twice(self):
        self.pointer = (-900, 100)
        self.monitors.append(Monitor(-1024, 0, 1024, 600, workarea=rect(-1024, 32, 1024, 528)))
        self.assertEqual(self.size("Displays", 1100, 700), (1024, 528))

    def test_auto_hide_reserves_no_space(self):
        self.save_bar({"bar_height": 44, "auto_hide": True})
        self.assertEqual(self.size("Displays", 1020, 900), (1020, 800))

    def test_missing_size_and_unknown_monitor(self):
        self.assertEqual(dg.fit_settings_size(self.primary, -1, None), (900, 640))
        self.assertEqual(dg.fit_settings_size(None, 1020, 700), (1020, 700))

    def test_mapping_does_not_reposition_the_window(self):
        import inspect
        source = inspect.getsource(dg.SettingsWindow)
        self.assertNotIn("map-event", source)
        self.assertNotIn("timeout_add", source)
        self.assertFalse(hasattr(dg, "place_settings_window"))


class FloatingRules(unittest.TestCase):
    @unittest.skipUnless(shutil.which("lua"), "needs lua")
    def test_rules_centre_settings_windows_without_forcing_a_size(self):
        # Record the matching rules for each class and whether they set a size.
        script = r"""
local rules = {}
hl = setmetatable({}, { __index = function(_, key)
  if key == "window_rule" then return function(r) rules[#rules + 1] = r end end
  return function() end
end })
dofile(arg[1])
for i = 2, #arg do
  for _, r in ipairs(rules) do
    print(table.concat({ arg[i], r.name or "", r.match and tostring(r.match.class or "") or "",
      tostring(r.size ~= nil), tostring(r.float), tostring(r.center), tostring(r.tag) }, "	"))
  end
end
"""
        # Load with the script's own arguments, keeping the same paths.
        out = subprocess.run(
            ["lua", "-", os.path.join(HYPR, "rules.lua"), "org.demiarch.float"],
            input=script, capture_output=True, text=True, check=True, timeout=10,
        ).stdout
        rows = [line.split("	")[1:] for line in out.splitlines()]

        def matches(pattern, cls):
            negative = pattern.startswith("negative:")
            if negative:
                pattern = pattern[len("negative:"):]
            found = re.search(pattern, cls) is not None
            return not found if negative else found

        for cls in ("org.demiarch.float", "demiarch-float"):
            matched = [r for r in rows if r[1] and matches(r[1], cls)]
            utility = next(r for r in matched if r[0] == "utilities-float")
            self.assertEqual(utility[2:], ["false", "true", "true", "+no-place"])
            sized = [r[0] for r in matched if r[2] == "true"]
            # Only the Displays confirmation is sized, and only by its own title.
            self.assertEqual(sized, ["displays-confirm-popup"], cls)
        others = [r for r in rows if r[1] and matches(r[1], "org.pulseaudio.pavucontrol")]
        self.assertTrue(any(r[2] == "true" for r in others))

        with open(os.path.join(HYPR, "mode-common.lua"), encoding="utf-8") as fh:
            mode = fh.read()
        floating = mode.split('name = "floating-size"', 1)[1].split("})", 1)[0]
        pattern = re.search(r'class\s*=\s*"([^"]+)"', floating)
        self.assertIsNotNone(pattern, floating)
        for cls in ("org.demiarch.float", "demiarch-float"):
            self.assertFalse(matches(pattern.group(1), cls), cls)
        self.assertTrue(matches(pattern.group(1), "com.mitchellh.ghostty"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
