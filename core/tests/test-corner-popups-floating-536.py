#!/usr/bin/env python3
"""Corner popups are normal floating windows (demiArch #536).

Sound, Bluetooth, Network (CornerPanelWindow) and the Calendar open as floating windows
with class org.demiarch.panel.<anchor> / org.demiarch.panel.calendar instead of
gtk-layer-shell surfaces. rules.lua floats, pins and places them, demiarch-bar keeps them
out of the taskbar and counts them as open panels for auto-hide, and they close on
focus-out and Escape.

Run: xvfb-run -a python3 core/tests/test-corner-popups-floating-536.py
"""
import importlib.machinery
import importlib.util
import os
import re
import sys
import tempfile
import unittest

TESTS = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.normpath(os.path.join(TESTS, "..", "desktops", "shared", "hypr"))
sys.path.insert(0, HYPR)

_runtime = tempfile.mkdtemp(prefix="demiarch-536-")
os.environ["XDG_RUNTIME_DIR"] = _runtime
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp(prefix="demiarch-536-cfg-"))


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def read(filename):
    with open(os.path.join(HYPR, filename), encoding="utf-8") as fh:
        return fh.read()


try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk
    GTK = Gtk if Gtk.init_check()[0] else None
except (ImportError, ValueError):
    GTK = None
    Gdk = GLib = None

bar = load("demiarch_bar_536", "demiarch-bar.py")
calendar_panel = load("calendar_panel_536", "calendar-panel.py")


def window_rules(text):
    """Parse hl.window_rule({...}) blocks into dicts of raw field text."""
    rules = []
    for m in re.finditer(r"hl\.window_rule\(\{(.*?)\n\}\)", text, re.S):
        rules.append(m.group(1))
    return rules


class RulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read("rules.lua")
        cls.rules = window_rules(cls.text)

    def rule_for(self, name):
        for body in self.rules:
            if f'name = "{name}"' in body:
                return body
        self.fail(f"missing window rule {name}")

    def test_each_anchor_has_float_pin_move_and_own_size(self):
        for anchor in ("southeast", "southwest", "northeast", "northwest",
                       "south", "north", "east", "west"):
            body = self.rule_for(f"bar-corner-panel-{anchor}")
            self.assertIn(f"panel[.]{anchor}", body.replace("([.]southeast)?", "[.]southeast"))
            for field in ("float = true", "pin = true", "move = {",
                          'size = { "window_w", "window_h" }',
                          "persistent_size = false", 'tag = "+no-place"'):
                self.assertIn(field, body, f"{anchor}: missing {field}")

    def test_corner_moves_match_anchors(self):
        expect = {
            "southeast": '"monitor_w-window_w-8", "monitor_h-window_h-8"',
            "southwest": '"8", "monitor_h-window_h-8"',
            "northeast": '"monitor_w-window_w-8", "8"',
            "northwest": '"8", "8"',
        }
        for anchor, move in expect.items():
            self.assertIn("move = { " + move + " }", self.rule_for(f"bar-corner-panel-{anchor}"))

    def test_calendar_rule(self):
        body = self.rule_for("bar-calendar-popup")
        self.assertIn("panel[.]calendar", body)
        for field in ("float = true", "pin = true", 'move = { "monitor_w/2-window_w/2", "48" }',
                      "persistent_size = false", 'tag = "+no-place"'):
            self.assertIn(field, body)

    def test_obsolete_calendar_layer_rule_removed(self):
        self.assertNotIn("calendar-panel-blur", self.text)

    def test_layer_shell_surfaces_keep_their_rules(self):
        for name in ("bar-blur", "desktop-menu-blur", "desktop-menu-catcher-below-bar",
                     "notifications-blur", "bar-panel-backdrop-dim"):
            self.assertIn(f'name = "{name}"', self.text)


class BarTests(unittest.TestCase):
    def test_popup_classes_are_recognised(self):
        for cls in ("org.demiarch.panel", "org.demiarch.panel.southeast",
                    "org.demiarch.panel.calendar", "Org.demiArch.panel.northwest"):
            self.assertTrue(bar.is_bar_popup_class(cls), cls)
        for cls in ("org.demiarch.float", "org.demiarch.panelx", "firefox", ""):
            self.assertFalse(bar.is_bar_popup_class(cls), cls)

    def test_popups_stay_out_of_the_taskbar(self):
        clients = [
            {"address": "0x1", "class": "firefox", "mapped": True},
            {"address": "0x2", "class": "org.demiarch.panel.southeast", "mapped": True},
            {"address": "0x3", "class": "org.demiarch.panel.calendar", "mapped": True},
            {"address": "0x4", "class": "org.demiarch.float", "mapped": True},
        ]
        kept = [c["address"] for c in bar.filter_taskbar_clients(clients)]
        self.assertEqual(kept, ["0x1", "0x4"])

    def test_auto_hide_sees_popup_windows(self):
        self.assertTrue(bar.bar_popup_window_is_open(
            [{"class": "org.demiarch.panel.southeast", "mapped": True}]))
        self.assertTrue(bar.bar_popup_window_is_open(
            [{"class": "org.demiarch.panel.calendar"}]))
        self.assertFalse(bar.bar_popup_window_is_open(
            [{"class": "org.demiarch.panel.calendar", "mapped": False},
             {"class": "firefox", "mapped": True}]))
        self.assertFalse(bar.bar_popup_window_is_open(None))

    def test_layer_namespaces_still_count(self):
        self.assertTrue(bar.bar_panel_is_open({"a": [{"namespace": "demiarch-menu"}]}))


class SourceTests(unittest.TestCase):
    def test_corner_panel_does_not_use_layer_shell(self):
        src = read("demiarch_gtk.py")
        body = src[src.index("class CornerPanelWindow"):src.index("def open_settings_window")]
        self.assertNotIn("LayerShell", body)
        self.assertNotIn("_PanelBackdrop(", body)
        self.assertIn("focus-out-event", body)

    def test_panel_frame_has_no_css_border(self):
        src = read("demiarch_gtk.py")
        self.assertNotIn("border-radius: 7px 0 0 0", src)

    def test_calendar_does_not_use_layer_shell(self):
        src = read("calendar-panel.py")
        self.assertNotIn("GtkLayerShell", src)
        self.assertEqual(calendar_panel.APP_CLASS, "org.demiarch.panel.calendar")

    def test_layer_shell_surfaces_stay_layer_shell(self):
        for filename in ("demiarch-bar.py", "desktop-context-menu.py"):
            self.assertIn("LayerShell", read(filename), filename)


@unittest.skipIf(GTK is None, "GTK display not available")
class GtkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import demiarch_gtk as dg
        cls.dg = dg
        dg.init()

    def pump(self, ms=250):
        end = GLib.get_monotonic_time() + ms * 1000
        while GLib.get_monotonic_time() < end:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)

    def test_corner_panel_class_follows_anchor(self):
        dg = self.dg
        self.assertEqual(dg.panel_window_class("northwest"), "org.demiarch.panel.northwest")
        self.assertEqual(dg.panel_window_class("center"), "org.demiarch.panel.southeast")
        self.assertEqual(dg.panel_window_class("bogus"), "org.demiarch.panel.southeast")
        win = dg.CornerPanelWindow("Sound", anchor="southwest", app_id="t536")
        self.assertEqual(win.window_class, "org.demiarch.panel.southwest")
        self.assertEqual(GLib.get_prgname(), "org.demiarch.panel.southwest")
        self.assertIsNone(getattr(win, "_backdrop", None))
        win.destroy()
        self.pump()

    def test_corner_panel_closes_on_escape_unless_held(self):
        win = self.dg.CornerPanelWindow("Sound", anchor="southeast", app_id="t536")
        closed = []
        win.close = lambda: closed.append(True)

        class Key:
            keyval = Gdk.KEY_Escape
        win.set_hold_open(True)
        self.assertFalse(win.on_key_press(win, Key()))
        self.assertEqual(closed, [])
        win.set_hold_open(False)
        self.assertTrue(win.on_key_press(win, Key()))
        self.assertEqual(closed, [True])
        win.destroy()
        self.pump()

    def test_corner_panel_closes_on_focus_out(self):
        win = self.dg.CornerPanelWindow("Network", anchor="southeast", app_id="t536")
        closed = []
        win.close = lambda: closed.append(True)
        win.has_toplevel_focus = lambda: False
        win._on_focus_out()
        self.pump(300)
        self.assertEqual(closed, [True])
        win.destroy()
        self.pump()

    def test_corner_panel_clearance_offset_is_inside_corner(self):
        win = self.dg.CornerPanelWindow("Sound", anchor="southeast", app_id="t536")
        self.assertEqual(tuple(win._clearance_offset()), (-8, -8))
        win.destroy()
        nw = self.dg.CornerPanelWindow("Sound", anchor="northwest", app_id="t536")
        self.assertEqual(tuple(nw._clearance_offset()), (8, 8))
        nw.destroy()
        self.pump()

    def test_calendar_is_a_card_window_that_closes_on_focus_out_and_escape(self):
        dg = self.dg
        dg.init(calendar_panel.APP_CLASS)
        app = calendar_panel.CalendarPanel(dg, Gtk, GLib, Gdk)
        self.assertIs(app.win.get_child(), app.panel)
        self.assertFalse(hasattr(app, "overlay"))
        closed = []
        app.win.close = lambda: closed.append(True)
        app.win.has_toplevel_focus = lambda: False
        app._on_focus_out()
        self.pump(300)
        self.assertEqual(closed, [True])

        class Key:
            keyval = Gdk.KEY_Escape
        self.assertTrue(app.on_key(app.win, Key()))
        self.assertEqual(closed, [True, True])
        app.win.destroy()
        self.pump()


if __name__ == "__main__":
    unittest.main(verbosity=2)
