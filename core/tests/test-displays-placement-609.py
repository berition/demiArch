#!/usr/bin/env python3
"""Tests for the Displays placement follow-up to #609: settings windows open fully on screen.

The "utilities-float" rule sizes org.demiarch.float windows to 45% x 55% of the monitor and
centres them at that size; the window then takes its own size from the same top-left corner.
On 1280x800, Displays opened at [352, 180] and 1028x540, about 100px off the right edge.
Settings windows now fit and centre themselves in the usable area of their monitor.

  python3 core/tests/test-displays-placement-609.py
"""
import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(TESTS_DIR), "desktops", "shared", "hypr")
sys.path.insert(0, HYPR)

spec = importlib.util.spec_from_file_location("demiarch_gtk", os.path.join(HYPR, "demiarch_gtk.py"))
dg = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(dg)
    HAVE_GTK = True
except Exception:  # GTK3 / python-gobject missing
    HAVE_GTK = False

# 1280x800 primary with a 32px top bar, and a 1920x1080 monitor at x=1920 scaled 1.25
# (logical 1536x864) with a 32px top bar.
MONITORS = [
    {"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 1280, "height": 800, "scale": 1.0,
     "transform": 0, "reserved": [0, 32, 0, 0]},
    {"id": 1, "name": "HDMI-A-1", "x": 1920, "y": 0, "width": 1920, "height": 1080, "scale": 1.25,
     "transform": 0, "reserved": [0, 32, 0, 0]},
]


def client(monitor, at, size, **kw):
    c = {"address": "0xd15", "pid": os.getpid(), "title": "Displays", "initialTitle": "Displays",
         "class": "org.demiarch.float", "floating": True, "monitor": monitor,
         "at": list(at), "size": list(size)}
    c.update(kw)
    return c


def inside(geom, area):
    x, y, w, h = geom[:4]
    ax, ay, aw, ah = area
    return x >= ax and y >= ay and x + w <= ax + aw and y + h <= ay + ah


@unittest.skipUnless(HAVE_GTK, "needs GTK3 python bindings")
class FitGeometry(unittest.TestCase):
    def test_displays_on_1280x800_is_centred_inside_the_usable_area(self):
        area = dg.monitor_work_area(MONITORS[0])
        self.assertEqual(area, (0, 32, 1280, 768))
        g = dg.fit_settings_geometry(client(0, (352, 180), (1028, 540)), MONITORS, 1020, 700)
        self.assertTrue(inside(g, area), g)
        x, y, w, h = g[:4]
        self.assertEqual((w, h), (1028, 700))
        self.assertEqual(x, (1280 - 1028) // 2)
        self.assertEqual(y, 32 + (768 - 700) // 2)
        self.assertTrue(g[4])

    def test_smoke_position_was_off_screen(self):
        self.assertGreater(352 + 1028, 1280)

    def test_offset_scaled_second_monitor(self):
        area = dg.monitor_work_area(MONITORS[1])
        self.assertEqual(area, (1920, 32, 1536, 832))
        # Centred for 45% x 55% of the logical size, then grown to its own size.
        g = dg.fit_settings_geometry(client(1, (1920 + 422, 194), (1028, 540)), MONITORS, 1020, 700)
        self.assertTrue(inside(g, area), g)
        x, y, w, h = g[:4]
        self.assertEqual((w, h), (1028, 700))
        self.assertEqual(x, 1920 + (1536 - 1028) // 2)
        self.assertEqual(y, 32 + (832 - 700) // 2)

    def test_window_larger_than_the_usable_area_shrinks_to_it(self):
        small = [{"id": 0, "x": 0, "y": 0, "width": 1024, "height": 600, "scale": 1.0,
                  "reserved": [0, 32, 0, 40]}]
        area = dg.monitor_work_area(small[0])
        g = dg.fit_settings_geometry(client(0, (300, 150), (1100, 540)), small, 1020, 700)
        self.assertEqual(g[:4], (0, 32, 1024, 528))
        self.assertTrue(inside(g, area), g)

    def test_rotated_monitor_swaps_width_and_height(self):
        rot = [{"id": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0,
                "transform": 1, "reserved": [0, 0, 0, 0]}]
        self.assertEqual(dg.monitor_work_area(rot[0]), (0, 0, 1080, 1920))

    def test_unknown_monitor_is_left_alone(self):
        self.assertIsNone(dg.fit_settings_geometry(client(7, (0, 0), (800, 600)), MONITORS, 1020, 700))


@unittest.skipUnless(HAVE_GTK, "needs GTK3 python bindings")
class PlaceWithMockHyprctl(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-place-609-")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.log = os.path.join(self.tmp, "dispatch.log")
        mock = os.path.join(self.bin, "hyprctl")
        with open(mock, "w") as f:
            f.write('#!/bin/bash\nd=%s\n[[ $1 == -j ]] && { cat "$d/$2.json"; exit; }\n'
                    '[[ $1 == dispatch ]] && echo "$2" >> "$d/dispatch.log"\n' % self.tmp)
        os.chmod(mock, os.stat(mock).st_mode | stat.S_IXUSR)
        with open(os.path.join(self.tmp, "monitors.json"), "w") as f:
            json.dump(MONITORS, f)
        self.old_env = dict(os.environ)
        os.environ["PATH"] = self.bin + os.pathsep + os.environ["PATH"]
        os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "test"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)

    def set_clients(self, *cs):
        with open(os.path.join(self.tmp, "clients.json"), "w") as f:
            json.dump(list(cs), f)

    def dispatches(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return f.read().splitlines()

    def test_displays_is_resized_and_moved_onto_its_monitor(self):
        self.set_clients(client(0, (352, 180), (1028, 540)))
        self.assertTrue(dg.place_settings_window("Displays", 1020, 700))
        d = self.dispatches()
        self.assertEqual(len(d), 2, d)
        self.assertIn("window.resize({ x = 1028, y = 700", d[0])
        self.assertIn("window.move({ x = 126, y = 66", d[1])
        self.assertIn("address:0xd15", d[1])

    def test_second_monitor_uses_its_offset_and_scale(self):
        self.set_clients(client(1, (2342, 194), (1028, 540)))
        self.assertTrue(dg.place_settings_window("Displays", 1020, 700))
        d = self.dispatches()
        self.assertIn("window.move({ x = %d, y = %d" % (1920 + (1536 - 1028) // 2, 32 + (832 - 700) // 2), d[-1])

    def test_other_windows_and_popups_are_left_alone(self):
        popup = client(0, (400, 300), (420, 160), title="Keep these display settings?",
                       initialTitle="Keep these display settings?")
        other = client(0, (400, 300), (800, 600), pid=os.getpid() + 1)
        tiled = client(0, (0, 32), (1280, 768), floating=False)
        self.set_clients(popup, other, tiled)
        self.assertFalse(dg.place_settings_window("Displays", 1020, 700))
        self.assertEqual(self.dispatches(), [])

    def test_already_placed_window_is_not_moved_again(self):
        self.set_clients(client(0, (126, 66), (1028, 700)))
        self.assertTrue(dg.place_settings_window("Displays", 1020, 700))
        self.assertEqual(self.dispatches(), [])

    def test_outside_hyprland_nothing_happens(self):
        os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE")
        self.set_clients(client(0, (352, 180), (1028, 540)))
        self.assertFalse(dg.place_settings_window("Displays", 1020, 700))
        self.assertEqual(self.dispatches(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
