#!/usr/bin/env python3
"""Tests for demiArch #609: the Displays window fits on a 1280x800 screen.

The monitor settings used one four-column homogeneous grid, so every column took the width of
the widest one (the X/Y position spins) and the window could not shrink below about 1426px.
The settings are now two label/control grids side by side.

GTK checks need a display: xvfb-run -a python3 core/tests/test-displays-width-609.py
"""
import importlib.util
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "desktops", "shared", "hypr"))

spec = importlib.util.spec_from_file_location(
    "displays_popup_fixture", os.path.join(TESTS_DIR, "test-displays-popup-426.py")
)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

SMALL_SCREEN_WIDTH = 1280


@unittest.skipUnless(fixture.HAVE_DISPLAY, "needs a display (run under xvfb-run)")
class TestDisplaysWindowWidth(fixture.PopupTestCase):
    def test_minimum_width_fits_small_screen_with_margin(self):
        app = self.gui_window()
        min_width = app.win.get_preferred_width()[0]
        # Leave room for window borders and desktop scaling on a 1280px-wide screen.
        self.assertLessEqual(min_width, SMALL_SCREEN_WIDTH - 200, f"minimum width {min_width}")

    def test_controls_stay_inside_a_1280px_window(self):
        from gi.repository import Gtk

        app = self.gui_window()
        app.win.move(0, 0)
        app.win.resize(SMALL_SCREEN_WIDTH, 800)
        self.pump_until(lambda: app.win.get_size().width <= SMALL_SCREEN_WIDTH)
        self.assertLessEqual(app.win.get_size().width, SMALL_SCREEN_WIDTH)

        widgets = {
            "Apply": app.apply_btn,
            "Discard": app.discard_btn,
            "X position": app.pos_x,
            "Y position": app.pos_y,
            "Enabled": app.enable_switch,
        }
        if app.auto_hdr is not None:
            for key, row in app.auto_hdr.rows.items():
                widgets[f"Automatic HDR {key}"] = row["widget"]
        for name, widget in widgets.items():
            with self.subTest(control=name):
                self.assertTrue(widget.get_mapped() or widget.get_visible(), name)
                coords = widget.translate_coordinates(app.win, 0, 0)
                ok = coords is not None
                x = coords[0] if ok else -1
                self.assertTrue(ok, name)
                self.assertGreaterEqual(x, 0, name)
                self.assertLessEqual(x + widget.get_allocated_width(), SMALL_SCREEN_WIDTH, name)
        self.assertIsInstance(app.pos_x, Gtk.SpinButton)

    def test_position_spins_still_edit_the_draft(self):
        app = self.gui_window()
        app.pos_x.set_value(120)
        app.pos_y.set_value(-40)
        self.assertEqual(app.draft[app.selected_name]["x"], 120)
        self.assertEqual(app.draft[app.selected_name]["y"], -40)


if __name__ == "__main__":
    unittest.main(verbosity=2)
