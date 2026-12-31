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
import json
import importlib.util
import os
from pathlib import Path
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

    def test_each_anchor_has_float_pin_and_own_size_without_move(self):
        body = self.rule_for("bar-corner-panel")
        m = re.search(r'class\s*=\s*"([^"]+)"', body)
        self.assertIsNotNone(m)
        pattern = m.group(1)
        for anchor in ("southeast", "southwest", "northeast", "northwest",
                       "south", "north", "east", "west", "calendar"):
            self.assertRegex(f"org.demiarch.panel.{anchor}", pattern)
        for field in ("float = true", "pin = true",
                      'size = { "window_w", "window_h" }',
                      "persistent_size = false", "border_size = 0",
                      "no_shadow = true", "no_anim = true", "no_wobble = true",
                      'tag = "+no-place"'):
            self.assertIn(field, body, f"bar-corner-panel: missing {field}")
        # Shared blur: panels must NOT disable blur on the shared rule.
        self.assertNotIn("no_blur = true", body)
        # The placer owns placement; no static move rule.
        self.assertNotIn("move = {", body)

    def test_calendar_rule(self):
        body = self.rule_for("bar-corner-panel")
        m = re.search(r'class\s*=\s*"([^"]+)"', body)
        self.assertIsNotNone(m)
        self.assertRegex("org.demiarch.panel.calendar", m.group(1))
        self.assertNotIn("no_blur = true", body)
        hidden = self.rule_for("bar-popup-hidden")
        self.assertIn('tag = "demiarch-popup-hidden"', hidden)
        self.assertIn("no_blur = true", hidden)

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
        self.assertIn("_PanelBackdrop(", body)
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
        win.get_mapped = lambda: True
        win.has_toplevel_focus = lambda: False
        # Placement guard suppresses focus-out while Hyprland moves the popup.
        win._guard_placement()
        win._on_focus_out()
        self.pump(220)
        self.assertEqual(closed, [])
        # Once the guard expires, the scheduled re-check closes an unfocused popup.
        self.pump(250)
        self.assertEqual(closed, [True])
        closed.clear()
        # A normal focus-out also closes the popup.
        win._on_focus_out()
        self.pump(260)
        self.assertEqual(closed, [True])
        win.get_mapped = lambda: False
        self.assertFalse(win._close_if_still_unfocused())
        self.assertEqual(closed, [True])
        win.destroy()
        self.pump()

    def test_available_height_is_cached_per_opening(self):
        from unittest import mock
        dg = self.dg
        win = dg.CornerPanelWindow("Sound", anchor="southeast", app_id="t536")
        calls = []
        monitors = [{"id": 0, "name": "DP-1", "x": 0, "y": 0, "width": 1920, "height": 1080,
                     "scale": 1, "transform": 0, "reserved": [0, 44, 0, 44], "focused": True}]

        def query(args, timeout=1.0):
            calls.append(args[0])
            if args[0] == "monitors":
                return monitors
            if args[0] == "cursorpos":
                return {"x": 10, "y": 10}
            if args[0] == "getoption":
                return {"int": 3}
            return None

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}), \
             mock.patch.object(dg, "hyprctl_json", side_effect=query):
            expected = 1080 - 88 - 16
            self.assertEqual(win.available_height(), expected)
            self.assertEqual(win.available_height(), expected)
            self.assertEqual(win.available_height(), expected)
            self.assertEqual(calls, ["monitors", "cursorpos"])
            with mock.patch.object(win, "_fit_height", side_effect=win.available_height), \
                 mock.patch.object(win, "_show_backdrop"), \
                 mock.patch.object(Gtk.Window, "show_all"):
                win.show_all()
            self.assertEqual(calls, ["monitors", "cursorpos"] * 2)
        win.destroy()
        self.pump()

    def test_fit_height_sends_target_to_placer(self):
        from unittest import mock
        dg = self.dg
        win = dg.CornerPanelWindow("Sound", anchor="southeast", app_id="t536")
        with mock.patch.object(win._placer, "set_fitted_size") as fitted:
            win._show_descendants(win)
            win._fit_height()
            self.assertEqual(fitted.call_count, 1)
            self.assertEqual(fitted.call_args[0][:2], (win._panel_width, win._fitted_height))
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
        app.win.get_mapped = lambda: True
        app._on_focus_out()
        self.pump(300)
        self.assertEqual(closed, [True])

        class Key:
            keyval = Gdk.KEY_Escape
        self.assertTrue(app.on_key(app.win, Key()))
        self.assertEqual(closed, [True, True])
        app.win.destroy()
        self.pump()



class RuntimePlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dg = load("demiarch_gtk_536_placement", "demiarch_gtk.py")

    def test_hyprbars_no_bar_rule_covers_panel_popups(self):
        mode = read("mode-common.lua")
        self.assertIn('name = "floating-no-bar-bar-panels"', mode)
        self.assertIn('^org[.]demiarch[.]panel([.].+)?$', mode)

    def test_second_monitor_negative_offset_and_reserved_bars(self):
        dg = self.dg
        monitors = [
            {
                "id": 0, "name": "DP-1", "x": 0, "y": 0,
                "width": 2560, "height": 1440, "scale": 1.0, "transform": 0,
                "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
            },
            {
                "id": 1, "name": "HDMI-A-1", "x": -1920, "y": 0,
                "width": 1920, "height": 1080, "scale": 1.0, "transform": 0,
                "reserved": [0, 44, 0, 44], "focused": False, "disabled": False,
            },
        ]
        # Pointer clicked on left monitor (negative x), while popup initially mapped on DP-1.
        dispatched = []
        client = {
            "address": "0xabc", "pid": 4242, "class": "org.demiarch.panel.southeast",
            "mapped": True, "monitor": 0, "at": [2100, 900], "size": [420, 300],
        }

        def fake_query(args):
            if args == ["cursorpos"]:
                return {"x": -100, "y": 1060}
            if args == ["clients"]:
                return [client]
            if args == ["monitors"]:
                return monitors
            if args == ["getoption", "general:border_size"]:
                return {"int": 3}
            return None

        guards = []
        placer = dg.FloatingPopupPlacer(
            None, "southeast", "org.demiarch.panel.southeast",
            gap=8, on_guard=lambda: guards.append(True),
            hypr_query=fake_query, hypr_dispatch=dispatched.append, pid=4242,
        )
        moved = placer.place_once(poll=False)
        self.assertTrue(moved)
        self.assertEqual(len(guards), 1)
        # Work area on HDMI-A-1: x=-1920, y=44, w=1920, h=992.
        # border_size = 0 in Hyprland -> inset = 8 -> tx = -1920 + 1920 - 420 - 8 = -428
        # ty = 44 + 992 - 300 - 8 = 728
        self.assertEqual(dispatched, [
            "hl.dsp.window.move({ x = -428, y = 728, window = 'address:0xabc' })",
        ])

    def test_fractional_scale_and_rotated_monitor_placement(self):
        dg = self.dg
        # 3840x2160 at 1.5x scale, rotated 90 degrees (transform=1) -> logical 1440x2560
        rotated = {
            "id": 2, "name": "DP-2", "x": 2560, "y": -500,
            "width": 3840, "height": 2160, "scale": 1.5, "transform": 1,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }
        mon_rect, work_rect = dg.monitor_logical_rect(rotated)
        self.assertEqual(mon_rect, (2560, -500, 1440, 2560))
        self.assertEqual(work_rect, (2560, -456, 1440, 2472))

        # Southeast corner with 8px gap + 3px border (inset=11)
        tx, ty = dg.compute_popup_position("southeast", 420, 500, rotated, gap=8, border=3)
        self.assertEqual((tx, ty), (2560 + 1440 - 420 - 11, -456 + 2472 - 500 - 11))

        # Calendar centered below top reserved bar (4px gap + 3px border)
        cx, cy = dg.compute_popup_position("calendar", 308, 280, rotated, border=3, calendar_top_gap=4)
        self.assertEqual((cx, cy), (2560 + (1440 - 308) // 2, -456 + 4 + 3))

    def test_centered_resize_is_not_treated_as_a_drag(self):
        dg = self.dg
        monitors = [{
            "id": 0, "name": "DP-1", "x": 0, "y": 0,
            "width": 1920, "height": 1080, "scale": 1.0, "transform": 0,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }]
        client = {
            "address": "0x1", "pid": 99, "class": "org.demiarch.panel.southeast",
            "mapped": True, "monitor": 0, "at": [100, 100], "size": [420, 220],
        }
        dispatched = []

        def fake_query(args):
            if args == ["cursorpos"]:
                return {"x": 1850, "y": 1060}
            if args == ["clients"]:
                return [client]
            if args == ["monitors"]:
                return monitors
            if args == ["getoption", "general:border_size"]:
                return {"int": 3}
            return None

        def fake_dispatch(expr):
            dispatched.append(expr)
            m = re.search(r"window\.resize\(\{\s*x = (\d+),\s*y = (\d+)", expr)
            if m:
                nw, nh = int(m.group(1)), int(m.group(2))
                ow, oh = client["size"]
                client["at"] = [
                    int(round(client["at"][0] - (nw - ow) / 2.0)),
                    int(round(client["at"][1] - (nh - oh) / 2.0)),
                ]
                client["size"] = [nw, nh]
            return True

        placer = dg.FloatingPopupPlacer(
            None, "southeast", "org.demiarch.panel.southeast",
            gap=8, hypr_query=fake_query, hypr_dispatch=fake_dispatch, pid=99,
        )
        self.assertTrue(placer.place_once())
        # Height grows by 40: Hyprland shifts at by -20, over the 12px drag threshold.
        client["size"] = [420, 260]
        client["at"] = [1492, 808 - 20]
        self.assertTrue(placer.place_once())
        self.assertFalse(placer._user_dragged)
        self.assertEqual(dispatched[-1], "hl.dsp.window.move({ x = 1492, y = 768, window = 'address:0x1' })")

    def test_shrink_dispatches_resize_to_fitted_size(self):
        dg = self.dg
        monitors = [{
            "id": 0, "name": "DP-1", "x": 0, "y": 0,
            "width": 1920, "height": 1080, "scale": 1.0, "transform": 0,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }]
        client = {
            "address": "0x1", "pid": 99, "class": "org.demiarch.panel.southeast",
            "mapped": True, "monitor": 0, "at": [1489, 565], "size": [420, 460],
        }
        dispatched = []

        def fake_query(args):
            if args == ["cursorpos"]:
                return {"x": 1850, "y": 1060}
            if args == ["clients"]:
                return [client]
            if args == ["monitors"]:
                return monitors
            if args == ["getoption", "general:border_size"]:
                return {"int": 3}
            return None

        def fake_dispatch(expr):
            dispatched.append(expr)
            m = re.search(r"window\.resize\(\{\s*x = (\d+),\s*y = (\d+)", expr)
            if m:
                nw, nh = int(m.group(1)), int(m.group(2))
                ow, oh = client["size"]
                client["at"] = [
                    int(round(client["at"][0] - (nw - ow) / 2.0)),
                    int(round(client["at"][1] - (nh - oh) / 2.0)),
                ]
                client["size"] = [nw, nh]
            return True

        placer = dg.FloatingPopupPlacer(
            None, "southeast", "org.demiarch.panel.southeast",
            gap=8, hypr_query=fake_query, hypr_dispatch=fake_dispatch, pid=99,
        )
        # The last allocation is the size Hyprland already gave the window. A shrink
        # does not produce a size-allocate, so the fitted size must drive the resize.
        placer._last_alloc = (420, 460)
        placer._fitted_size = (420, 460)
        placer.schedule = lambda initial=False: None
        placer.set_fitted_size(420, 220, True)
        self.assertTrue(placer.place_once())
        self.assertIn(
            "hl.dsp.window.resize({ x = 420, y = 220, window = 'address:0x1' })",
            dispatched,
        )
        self.assertEqual(dispatched[-1], "hl.dsp.window.move({ x = 1492, y = 808, window = 'address:0x1' })")

        # Growing: a stale smaller allocation must not shrink the window back.
        client["at"] = [1492, 808]
        client["size"] = [420, 220]
        placer._last_alloc = (420, 220)
        placer.set_fitted_size(420, 300, True)
        dispatched.clear()
        placer.place_once()
        self.assertEqual(dispatched[0], "hl.dsp.window.resize({ x = 420, y = 300, window = 'address:0x1' })")

        # Dragged: later content changes still resize, without moving back to the corner.
        client["at"] = [600, 300]
        client["size"] = [420, 300]
        dispatched.clear()
        self.assertFalse(placer.place_once())
        self.assertTrue(placer._user_dragged)
        placer.set_fitted_size(420, 200, True)
        self.assertTrue(placer.place_once())
        self.assertEqual(dispatched, ["hl.dsp.window.resize({ x = 420, y = 200, window = 'address:0x1' })"])

        # The calendar never sends a fitted size, so placement does not resize it.
        dispatched.clear()
        cal = dg.FloatingPopupPlacer(
            None, "calendar", "org.demiarch.panel.southeast",
            hypr_query=fake_query, hypr_dispatch=dispatched.append, pid=99,
        )
        cal._last_alloc = (300, 100)
        cal.place_once()
        self.assertFalse(any("window.resize" in d for d in dispatched))

    def test_floating_backdrop_leaves_bars_clear_for_panel_and_calendar(self):
        from unittest import mock
        dg = self.dg

        class Surface:
            def __init__(self, **kwargs):
                self.calls = {}
            def __getattr__(self, name):
                if name == "get_screen":
                    return lambda: self
                def record(*args):
                    self.calls.setdefault(name, []).append(args)
                return record

        class FakeLS:
            class Layer:
                TOP = "top"
                BOTTOM = "bottom"
            class KeyboardMode:
                NONE = "none"
            class Edge:
                TOP = "top"
                BOTTOM = "bottom"
                LEFT = "left"
                RIGHT = "right"
            def is_supported(self):
                return True
            def __getattr__(self, name):
                def record(window, *args):
                    if name == "set_margin":
                        window.calls.setdefault(name, {})[args[0]] = args[1]
                    else:
                        window.calls[name] = args[0] if args else True
                return record

        display = mock.Mock()
        display.get_n_monitors.return_value = 1
        gtk = mock.Mock()
        gtk.Window.side_effect = lambda: Surface()
        gtk.DrawingArea.side_effect = lambda: Surface()
        fake_gdk = mock.Mock()
        fake_gdk.Display.get_default.return_value = display
        cfgdir = tempfile.mkdtemp(prefix="demiarch-536-backdrop-")
        os.makedirs(os.path.join(cfgdir, "demiarch"))
        with mock.patch.object(dg, "_layer_shell", return_value=FakeLS()), \
             mock.patch.object(dg, "Gtk", gtk), mock.patch.object(dg, "Gdk", fake_gdk), \
             mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": cfgdir}):
            for auto_hide in (False, True):
                with open(os.path.join(cfgdir, "demiarch", "bar.json"), "w", encoding="utf-8") as fh:
                    json.dump({"auto_hide": auto_hide, "bar_height": 50,
                               "show_top": True, "show_bottom": True}, fh)
                panel = mock.Mock()
                panel._backdrop = None
                dg.CornerPanelWindow._show_backdrop(panel)
                cal = mock.Mock()
                cal._backdrop = None
                cal.dg = dg
                calendar_panel.CalendarPanel.show(cal)
                for backend in (panel._backdrop, cal._backdrop):
                    calls = backend.windows[0].calls
                    self.assertEqual(calls["set_namespace"], "demiarch-floating-popup-backdrop")
                    self.assertEqual(calls["set_layer"], "bottom")
                    self.assertEqual(calls["set_exclusive_zone"], 0)
                    if auto_hide:
                        self.assertEqual(calls["set_margin"], {"top": 50, "bottom": 50})
                    else:
                        self.assertNotIn("set_margin", calls)
            launcher = dg._PanelBackdrop(lambda: None).windows[0].calls
            self.assertEqual(launcher["set_namespace"], "demiarch-bar-panel-backdrop")
            self.assertEqual(launcher["set_layer"], "top")
            self.assertEqual(launcher["set_exclusive_zone"], -1)
        rules = read("rules.lua")
        # The floating backdrop fades in GTK only: no blur and no compositor dim.
        fade = rules[rules.index('name = "popup-backdrop-fade"'):]
        fade = fade[:fade.index("})")]
        self.assertIn('namespace = "^demiarch-floating-popup-backdrop$"', fade)
        self.assertIn("no_anim = true", fade)
        self.assertNotIn("animation =", fade)
        self.assertNotIn("blur", fade)
        self.assertNotIn("dim_around", fade)
        menus = rules[rules.index('name = "tray-menu-backdrop-fade"'):]
        menus = menus[:menus.index("})")]
        self.assertIn('namespace = "^demiarch-tray-menu-backdrop$"', menus)
        self.assertIn('animation = "fade"', menus)

    def test_auto_hide_placement_reserves_bar_height(self):
        from unittest import mock
        dg = self.dg
        mon = {"id": 0, "x": 0, "y": 0, "width": 1920, "height": 1080,
               "scale": 1, "transform": 0, "reserved": [0, 0, 0, 0]}
        with mock.patch.object(dg, "bar_settings", return_value=(44, True, True, True)):
            adjusted = dg.monitor_with_bar_reservation(mon)
        self.assertEqual(adjusted["reserved"], [0, 44, 0, 44])


    def test_resize_reanchors_until_user_drags(self):
        dg = self.dg
        monitors = [{
            "id": 0, "name": "DP-1", "x": 0, "y": 0,
            "width": 1920, "height": 1080, "scale": 1.0, "transform": 0,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }]
        client = {
            "address": "0x1", "pid": 99, "class": "org.demiarch.panel.southeast",
            "mapped": True, "monitor": 0, "at": [100, 100], "size": [420, 220],
        }
        dispatched = []

        def fake_query(args):
            if args == ["cursorpos"]:
                return {"x": 1850, "y": 1060}
            if args == ["clients"]:
                return [client]
            if args == ["monitors"]:
                return monitors
            if args == ["getoption", "general:border_size"]:
                return {"int": 3}
            return None

        placer = dg.FloatingPopupPlacer(
            None, "southeast", "org.demiarch.panel.southeast",
            gap=8, hypr_query=fake_query, hypr_dispatch=dispatched.append, pid=99,
        )
        # Initial placement for height 220 (border=0): ty = 44 + 992 - 220 - 8 = 808
        self.assertTrue(placer.place_once())
        self.assertEqual(dispatched[-1], "hl.dsp.window.move({ x = 1492, y = 808, window = 'address:0x1' })")

        # Async content grows panel to height 460 -> should re-anchor upward to y = 568
        client["at"] = [1492, 808]
        client["size"] = [420, 460]
        self.assertTrue(placer.place_once())
        self.assertEqual(dispatched[-1], "hl.dsp.window.move({ x = 1492, y = 568, window = 'address:0x1' })")

        # User drags popup to (600, 300), then content resizes again -> must NOT snap back
        client["at"] = [600, 300]
        client["size"] = [420, 500]
        count_before = len(dispatched)
        self.assertFalse(placer.place_once())
        self.assertTrue(placer._user_dragged)
        self.assertEqual(len(dispatched), count_before)

    def test_calendar_focus_close_toggle_race_guard(self):
        d = tempfile.mkdtemp(prefix="demiarch-536-cal-")
        calendar_panel.record_focus_close(d, now_ms=10_000)
        # Click arriving 150ms after focus-out closes as a toggle instead of reopening.
        self.assertEqual(calendar_panel.claim_panel(d, now_ms=10_150), "toggle")
        # Next click opens normally because the marker was consumed.
        self.assertEqual(calendar_panel.claim_panel(d, now_ms=10_200), "open")
        calendar_panel.release_panel(d)
        # A click 1 s after a focus-out close is still the same toggle.
        calendar_panel.record_focus_close(d, now_ms=20_000)
        self.assertEqual(calendar_panel.claim_panel(d, now_ms=21_000), "toggle")
        # Stale marker (>1500ms) does not suppress opening.
        calendar_panel.record_focus_close(d, now_ms=30_000)
        self.assertEqual(calendar_panel.claim_panel(d, now_ms=31_600), "open")
        calendar_panel.release_panel(d)

    def test_bar_panel_sh_focus_close_toggle_race_guard(self):
        import subprocess
        dg = self.dg
        rt = tempfile.mkdtemp(prefix="demiarch-536-rt-")
        os.chmod(rt, 0o700)
        old_rt = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = rt
        try:
            dg.record_panel_focus_close("sound")
            sh_path = os.path.join(HYPR, "bar-panel.sh")
            # Clicking the same app ("sound") right after focus-out should toggle (exit 0 before marker).
            same = subprocess.run(
                ["bash", "-c", f'source "{sh_path}"; bar_panel_prepare sound --anchor southeast; echo OPENED'],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(same.returncode, 0)
            self.assertEqual(same.stdout.strip(), "")

            # Clicking a different app ("bluetooth") right after "sound" closed should open normally.
            dg.record_panel_focus_close("sound")
            other = subprocess.run(
                ["bash", "-c", f'source "{sh_path}"; bar_panel_prepare bluetooth --anchor southeast; echo OPENED'],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(other.returncode, 0)
            self.assertEqual(other.stdout.strip(), "OPENED")
        finally:
            if old_rt is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old_rt


    def test_placer_does_not_place_from_map_or_settle(self):
        src = read("demiarch_gtk.py")
        body = src[src.index("class FloatingPopupPlacer"):src.index("def panel_window_class")]
        self.assertNotIn('window.connect("map", self._on_map)', body)
        self.assertNotIn('"map-event"', body)
        # The old 2 s settle poll stays removed. A one-shot post-reveal drift
        # correction (settle_check) is allowed; the poll loop and its constants are not.
        self.assertNotIn("PANEL_SETTLE", src)
        self.assertNotIn("_start_settle_watch", src)
        self.assertNotIn("_settle_watch", src)
        self.assertNotIn("_settle_thread", src)
        self.assertEqual(src.count("def monitor_logical_rect("), 1)

    def test_single_output_1280x800_network_southeast_clamped(self):
        """Network (630x449) on a single 1280x800 output anchors by bottom-right inside work area."""
        dg = self.dg
        monitors = [{
            "id": 0, "name": "Virtual-1", "x": 0, "y": 0,
            "width": 1280, "height": 800, "scale": 1.0, "transform": 0,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }]
        # Starts at rules.lua's initial 460x104 position [812, 652].
        client = {
            "address": "0xnet", "pid": 42, "class": "org.demiarch.panel.southeast",
            "mapped": True, "monitor": 0, "at": [812, 652], "size": [460, 104],
        }
        dispatched = []

        def fake_query(args):
            if args == ["cursorpos"]:
                return {"x": 1100, "y": 780}
            if args == ["clients"]:
                return [client]
            if args == ["monitors"]:
                return monitors
            if args == ["getoption", "general:border_size"]:
                return {"int": 3}
            return None

        def fake_dispatch(expr):
            dispatched.append(expr)
            # Simulate Hyprland clamping width to GTK's min_size=630 when resize asks for 460.
            m = re.search(r"window\.resize\(\{\s*x = (\d+),\s*y = (\d+)", expr)
            if m:
                nw = max(630, int(m.group(1)))
                nh = int(m.group(2))
                ow, oh = client["size"]
                client["at"] = [
                    int(round(client["at"][0] - (nw - ow) / 2.0)),
                    int(round(client["at"][1] - (nh - oh) / 2.0)),
                ]
                client["size"] = [nw, nh]
            mm = re.search(r"window\.move\(\{\s*x = (-?\d+),\s*y = (-?\d+)", expr)
            if mm:
                client["at"] = [int(mm.group(1)), int(mm.group(2))]
            return True

        placer = dg.FloatingPopupPlacer(
            None, "southeast", "org.demiarch.panel.southeast",
            gap=8, hypr_query=fake_query, hypr_dispatch=fake_dispatch, pid=42,
        )
        placer.schedule = lambda initial=False: None
        # Initial map moves 460x104 from [812, 652] to [812, 644] (gap=8, border=0).
        self.assertTrue(placer.place_once())
        self.assertEqual(client["at"], [812, 644])

        # Async nmcli render grows Network to 630x449; even if fitted_size asks for 460x449,
        # Hyprland clamps width to 630 and place_once reads back 630x449 so right/bottom fit.
        client["size"] = [630, 449]
        placer.set_fitted_size(460, 449, True)
        self.assertTrue(placer.place_once())
        self.assertEqual(client["at"], [642, 299])
        self.assertLessEqual(client["at"][0] + client["size"][0] + 3, 1280)
        self.assertLessEqual(client["at"][1] + client["size"][1] + 3, 800 - 44)
        self.assertGreaterEqual(client["at"][0] - 3, 0)
        self.assertGreaterEqual(client["at"][1] - 3, 44)

    def test_rotated_and_scaled_output_southeast_clamped(self):
        """90/270 rotated and scaled outputs swap width/height, divide by scale, and clamp."""
        dg = self.dg
        # 1280x800 rotated 90 deg at x=-800 -> logical 800x1280 at (-800, 0).
        rot90 = {
            "id": 1, "name": "HEADLESS-2", "x": -800, "y": 0,
            "width": 1280, "height": 800, "scale": 1.0, "transform": 1,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }
        (mx, my, mw, mh), (wx, wy, ww, wh) = dg.monitor_logical_rect(rot90)
        self.assertEqual((mx, my, mw, mh), (-800, 0, 800, 1280))
        self.assertEqual((wx, wy, ww, wh), (-800, 44, 800, 1192))
        tx, ty = dg.compute_popup_position("southeast", 630, 449, rot90, gap=8, border=3)
        self.assertEqual((tx, ty), (-641, 776))
        self.assertGreaterEqual(tx - 3, mx)
        self.assertLessEqual(tx + 630 + 3, mx + mw)
        self.assertGreaterEqual(ty - 3, wy)
        self.assertLessEqual(ty + 449 + 3, wy + wh)

        # 1280x800 rotated 270 deg at scale 1.25 -> logical 640x1024 at (-640, 0).
        # A 630px wide panel with 3px border (636px total) must clamp inside [-640, 0].
        rot270_scaled = {
            "id": 2, "name": "DP-2", "x": -640, "y": 0,
            "width": 1280, "height": 800, "scale": 1.25, "transform": 3,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }
        (mx2, my2, mw2, mh2), (wx2, wy2, ww2, wh2) = dg.monitor_logical_rect(rot270_scaled)
        self.assertEqual((mx2, my2, mw2, mh2), (-640, 0, 640, 1024))
        tx2, ty2 = dg.compute_popup_position("southeast", 630, 449, rot270_scaled, gap=8, border=3)
        self.assertEqual(tx2, -637)  # clamped to wx2 + border (-640 + 3)
        self.assertGreaterEqual(tx2 - 3, mx2)
        self.assertLessEqual(tx2 + 630 + 3, mx2 + mw2)
        self.assertGreaterEqual(ty2 - 3, wy2)
        self.assertLessEqual(ty2 + 449 + 3, wy2 + wh2)

    def test_switching_from_open_panel_to_another(self):
        """With Sound open, invoking Network or Bluetooth closes Sound and opens the new panel."""
        import subprocess
        rt = tempfile.mkdtemp(prefix="demiarch-536-switch-")
        os.chmod(rt, 0o700)
        old_rt = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = rt
        sh_path = os.path.join(HYPR, "bar-panel.sh")
        pidfile = os.path.join(rt, f"demiarch-bar-panel.{os.getuid()}")
        procs = []
        try:
            for target in ("network-manager", "bluetooth"):
                sound_proc = subprocess.Popen(["sleep", "30"])
                procs.append(sound_proc)
                with open(pidfile, "w", encoding="utf-8") as fh:
                    fh.write(f"sound {sound_proc.pid}\n")
                res = subprocess.run(
                    ["bash", "-c", f'source "{sh_path}"; bar_panel_prepare {target} --anchor southeast; echo OPENED'],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(res.returncode, 0)
                self.assertEqual(res.stdout.strip(), "OPENED")
                self.assertIsNotNone(sound_proc.wait(timeout=2))
                self.assertTrue(os.path.exists(pidfile))
                with open(pidfile, encoding="utf-8") as fh:
                    claimed = fh.read().strip().split()
                self.assertEqual(claimed[0], target)

            # Second click on the same panel closes it and does not reopen.
            sound_proc = subprocess.Popen(["sleep", "30"])
            procs.append(sound_proc)
            with open(pidfile, "w", encoding="utf-8") as fh:
                fh.write(f"sound {sound_proc.pid}\n")
            same = subprocess.run(
                ["bash", "-c", f'source "{sh_path}"; bar_panel_prepare sound --anchor southeast; echo OPENED'],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(same.returncode, 0)
            self.assertEqual(same.stdout.strip(), "")
            self.assertIsNotNone(sound_proc.wait(timeout=2))
            self.assertFalse(os.path.exists(pidfile))
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2)
            if old_rt is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old_rt

    def test_popup_debug_log_env_and_sentinel_file(self):
        """Debug logging writes to $XDG_RUNTIME_DIR/demiarch-popup.log via env or sentinel."""
        import subprocess
        from unittest import mock
        dg = self.dg
        rt = tempfile.mkdtemp(prefix="demiarch-536-dbg-")
        os.chmod(rt, 0o700)
        log_path = os.path.join(rt, "demiarch-popup.log")
        sentinel = os.path.join(rt, "demiarch-popup-debug")
        sh_path = os.path.join(HYPR, "bar-panel.sh")

        # Off by default: neither Python nor bar-panel.sh writes a log.
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": rt, "DEMIARCH_POPUP_DEBUG": "0"}):
            dg.popup_debug_log("placer", "should_not_write")
            self.assertFalse(os.path.exists(log_path))

        # Enabled via DEMIARCH_POPUP_DEBUG=1: logs placement decision & bar-panel.sh toggle.
        monitors = [{
            "id": 0, "name": "Virtual-1", "x": 0, "y": 0,
            "width": 1280, "height": 800, "scale": 1.0, "transform": 0,
            "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
        }]
        client = {
            "address": "0x9", "pid": 55, "class": "org.demiarch.panel.southeast",
            "mapped": True, "monitor": 0, "at": [832, 216], "size": [440, 540],
        }
        def fake_query(args):
            if args == ["cursorpos"]:
                return {"x": 1100, "y": 780}
            if args == ["clients"]:
                return [client]
            if args == ["monitors"]:
                return monitors
            if args == ["getoption", "general:border_size"]:
                return {"int": 3}
            return None

        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": rt, "DEMIARCH_POPUP_DEBUG": "1"}):
            placer = dg.FloatingPopupPlacer(
                None, "southeast", "org.demiarch.panel.southeast",
                gap=8, hypr_query=fake_query, hypr_dispatch=lambda _e: True, pid=55,
            )
            self.assertTrue(placer.place_once())
            subprocess.run(
                ["bash", "-c", f'source "{sh_path}"; bar_panel_prepare sound --anchor southeast'],
                env=dict(os.environ, XDG_RUNTIME_DIR=rt, DEMIARCH_POPUP_DEBUG="1"),
                capture_output=True, text=True, check=False,
            )
        with open(log_path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("[placer] move", text)
        self.assertIn("Virtual-1", text)
        self.assertIn("[bar-panel.sh] toggle app=sound", text)

        # Enabled via sentinel file even without env var.
        os.remove(log_path)
        with open(sentinel, "w", encoding="utf-8") as fh:
            fh.write("1\n")
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": rt, "DEMIARCH_POPUP_DEBUG": "0"}):
            dg.popup_debug_log("placer", "via_sentinel")
            bar._popup_debug_log("received_click", button="sound")
        with open(log_path, encoding="utf-8") as fh:
            text2 = fh.read()
        self.assertIn("via_sentinel", text2)
        self.assertIn("[bar-click] received_click", text2)

    def test_bar_panel_debug_log_records_pid(self):
        import subprocess
        rt = tempfile.mkdtemp(prefix="demiarch-536-pidlog-")
        os.chmod(rt, 0o700)
        sh_path = os.path.join(HYPR, "bar-panel.sh")
        subprocess.run(
            ["bash", "-c", f'source "{sh_path}"; bar_panel_prepare sound --anchor southeast'],
            env=dict(os.environ, XDG_RUNTIME_DIR=rt, DEMIARCH_POPUP_DEBUG="1"),
            capture_output=True, text=True, check=False,
        )
        with open(os.path.join(rt, "demiarch-popup.log"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("[bar-panel.sh] toggle app=sound", text)
        self.assertNotIn("pid=$", text)
        self.assertRegex(text, r"pid=\d+ \[bar-panel\.sh\]")


    def _corner_lua(self, anchor, wm_class, cursor=(1100, 780), pid=77):
        import subprocess
        from unittest import mock
        captured = {}

        def fake_run(cmd, **kw):
            captured["cmd"] = list(cmd)
            captured["lua"] = cmd[-1]

            class P:
                returncode = 0
                stdout = ""
                stderr = ""

            return P()

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}), \
             mock.patch.object(self.dg.subprocess, "run", side_effect=fake_run):
            self.assertTrue(self.dg.prepare_corner_placement(
                anchor, wm_class, border=3, cursor=cursor, pid=pid,
            ))
        self.assertEqual(captured["cmd"][:2], ["hyprctl", "eval"])
        return captured["lua"]

    def _run_corner_lua(self, lua, mon, size, pid=77, wm_class="org.demiarch.panel.southeast",
                        cursor=(1100, 780)):
        import subprocess
        reserved = list(mon.get("reserved") or [0, 0, 0, 0])
        while len(reserved) < 4:
            reserved.append(0)
        mon_lua = (
            "{ x = %s, y = %s, scale = %s, transform = %s, "
            "size = { width = %s, height = %s }, "
            "reserved = { left = %s, top = %s, right = %s, bottom = %s } }"
        ) % (
            mon.get("x", 0), mon.get("y", 0), mon.get("scale", 1), mon.get("transform", 0),
            mon["width"], mon["height"],
            reserved[0], reserved[1], reserved[2], reserved[3],
        )
        script = tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False)
        script.write(lua)
        script.close()
        harness = "\n".join([
            "local handlers = {}",
            "hl = {}",
            "function hl.on(name, fn)",
            "  handlers[name] = fn",
            "  return { remove = function() handlers[name] = nil end }",
            "end",
            "local moves = {}",
            "hl.dsp = { window = {",
            "  move = function(t) return { kind = 'move', x = t.x, y = t.y } end,",
            "  resize = function(t) return { kind = 'resize', x = t.x, y = t.y } end,",
            "  tag = function(t) return { kind = 'tag', tag = t.tag } end,",
            "} }",
            "function hl.dispatch(t) moves[#moves+1] = t end",
            "function hl.get_cursor_pos() return { x = %s, y = %s } end" % cursor,
            "local mon = " + mon_lua,
            "function hl.get_monitors() return { mon } end",
            "dofile(%s)" % json.dumps(script.name),
            "local w = {",
            "  pid = %d, class = %s, initial_class = %s," % (pid, json.dumps(wm_class), json.dumps(wm_class)),
            "  floating = true, address = '0xabc', monitor = mon,",
            "  size = { x = %s, y = %s }," % size,
            "}",
            "handlers['window.open'](w)",
            "for _, m in ipairs(moves) do if m.kind == 'move' or m.kind == 'resize' then print(m.kind, m.x, m.y) end end",
            "print('handler_left', handlers['window.open'] ~= nil)",
        ])
        try:
            proc = subprocess.run(["lua", "-"], input=harness, capture_output=True, text=True, check=False)
        finally:
            os.unlink(script.name)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return " ".join(proc.stdout.split())

    def _expected(self, anchor, size, mon, calendar_top_gap=4):
        adjusted = self.dg.monitor_with_bar_reservation(mon)
        return self.dg.compute_popup_position(
            anchor, size[0], size[1], adjusted, gap=8, border=3,
            calendar_top_gap=calendar_top_gap,
        )

    def test_handler_registers_one_shot_window_open_before_show(self):
        lua = self._corner_lua("southeast", "org.demiarch.panel.southeast")
        self.assertIn('hl.on("window.open"', lua)
        self.assertIn("sub:remove()", lua)
        self.assertIn("w.pid ~= 77", lua)
        self.assertIn("org.demiarch.panel.southeast", lua)
        self.assertIn("hl.dsp.window.move", lua)
        src = read("demiarch_gtk.py")
        corner = src[src.index("class CornerPanelWindow"):src.index("def open_settings_window")]
        self.assertLess(corner.index("FloatingPopupPlacer("), corner.index("def show_all"))
        placer = src[src.index("class FloatingPopupPlacer"):src.index("def panel_window_class")]
        self.assertIn("self._register_compositor_placement()", placer)
        self.assertIn("prepare_corner_placement(", placer)
        cal = read("calendar-panel.py")
        self.assertIn("FloatingPopupPlacer(", cal)

    def test_handler_target_single_1280x800_and_other_anchors(self):
        mon = {
            "x": 0, "y": 0, "width": 1280, "height": 800, "scale": 1, "transform": 0,
            "reserved": [0, 44, 0, 44],
        }
        lua = self._corner_lua("southeast", "org.demiarch.panel.southeast")
        out = self._run_corner_lua(lua, mon, (440, 540))
        self.assertIn("move 829 205", out)
        self.assertIn("handler_left false", out)
        out = self._run_corner_lua(lua, mon, (630, 449))
        self.assertIn("move 639 296", out)
        cases = [
            ("southwest", (440, 300)),
            ("northeast", (440, 300)),
            ("northwest", (440, 300)),
            ("south", (440, 200)),
            ("north", (440, 200)),
            ("east", (300, 300)),
            ("west", (300, 300)),
        ]
        for anchor, size in cases:
            lua = self._corner_lua(anchor, "org.demiarch.panel." + anchor)
            out = self._run_corner_lua(lua, mon, size, wm_class="org.demiarch.panel." + anchor)
            tx, ty = self._expected(anchor, size, mon)
            self.assertIn("move %d %d" % (tx, ty), out, anchor)
            self.assertIn("handler_left false", out)

    def test_handler_target_auto_hide_clears_revealed_bar(self):
        cfg = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch")
        os.makedirs(cfg, exist_ok=True)
        path = os.path.join(cfg, "bar.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({
                "auto_hide": True, "bar_height": 44,
                "show_top": True, "show_bottom": True,
            }, fh)
        try:
            lua = self._corner_lua("southeast", "org.demiarch.panel.southeast")
            self.assertIn("auto_hide = true", lua)
            mon = {
                "x": 0, "y": 0, "width": 1280, "height": 800, "scale": 1, "transform": 0,
                "reserved": [0, 0, 0, 0],
            }
            out = self._run_corner_lua(lua, mon, (440, 540))
            self.assertIn("move 829 205", out)
            # Without the added bar height the panel would sit at y = 252, over the revealed bar.
            self.assertNotIn("move 829 252", out)
        finally:
            os.remove(path)

    def test_handler_target_rotated_and_scaled_output(self):
        lua = self._corner_lua("southeast", "org.demiarch.panel.southeast", cursor=(-400, 600))
        rot90 = {
            "x": -800, "y": 0, "width": 1280, "height": 800, "scale": 1.0, "transform": 1,
            "reserved": [0, 44, 0, 44],
        }
        out = self._run_corner_lua(lua, rot90, (630, 449), cursor=(-400, 600))
        tx, ty = self._expected("southeast", (630, 449), rot90)
        self.assertEqual((tx, ty), (-641, 776))
        self.assertIn("move %d %d" % (tx, ty), out)

        rot270 = {
            "x": -640, "y": 0, "width": 1280, "height": 800, "scale": 1.25, "transform": 3,
            "reserved": [0, 44, 0, 44],
        }
        lua = self._corner_lua("southeast", "org.demiarch.panel.southeast", cursor=(-300, 500))
        out = self._run_corner_lua(lua, rot270, (630, 449), cursor=(-300, 500))
        tx2, ty2 = self._expected("southeast", (630, 449), rot270)
        self.assertEqual(tx2, -637)
        self.assertIn("move %d %d" % (tx2, ty2), out)

    def test_anchored_bluetooth_including_no_adapter_uses_floating_compositor_path(self):
        bt = read("bluetooth.py")
        self.assertIn("anchor=anchor, app_id=\"bluetooth\"", bt)
        self.assertNotIn("LayerShell.init_for_window", bt)
        self.assertIn("No Bluetooth adapter found", bt)
        src = read("demiarch_gtk.py")
        opener = src[src.index("def open_settings_window"):src.index("def add_extra_css")]
        self.assertIn("return CornerPanelWindow(", opener)
        corner = src[src.index("class CornerPanelWindow"):src.index("def open_settings_window")]
        self.assertNotIn("LayerShell.init_for_window", corner)
        self.assertIn('path="floating"', corner)
        self.assertIn("FloatingPopupPlacer(", corner)
        lua = self._corner_lua("southeast", "org.demiarch.panel.southeast")
        mon = {
            "x": 0, "y": 0, "width": 1280, "height": 800, "scale": 1, "transform": 0,
            "reserved": [0, 44, 0, 44],
        }
        out = self._run_corner_lua(lua, mon, (440, 107))
        # Staging's layer-shell panel sat flush at [840, 693]. The floating handler does not.
        self.assertNotIn("move 840 693", out)
        tx, ty = self._expected("southeast", (440, 107), mon)
        self.assertEqual((tx, ty), (829, 638))
        self.assertIn("move %d %d" % (tx, ty), out)

    def test_no_settle_poll_or_map_placement_left(self):
        src = read("demiarch_gtk.py")
        # The old 2 s settle poll stays removed. A one-shot post-reveal drift
        # correction (settle_check) is allowed; the poll loop and its constants are not.
        self.assertNotIn("PANEL_SETTLE", src)
        self.assertNotIn("_start_settle_watch", src)
        self.assertNotIn("_settle_watch", src)
        self.assertNotIn("_settle_thread", src)
        body = src[src.index("class FloatingPopupPlacer"):src.index("def panel_window_class")]
        self.assertNotIn('window.connect("map"', body)
        self.assertNotIn("_on_map", body)
        self.assertNotIn("time.sleep", body)
        self.assertEqual(src.count("def monitor_logical_rect("), 1)



    def test_network_early_size_places_final_southeast_rect(self):
        self.assertIsNone(self.dg.PANEL_EARLY_SIZES.get("network-manager"))
        lua = self._corner_lua("southeast", "org.demiarch.panel.southeast")
        # Existing helper does not pass the early size. Generate one that does.
        import subprocess
        from unittest import mock
        captured = {}

        def fake_run(cmd, **kw):
            captured["lua"] = cmd[-1]
            class P:
                returncode = 0
                stdout = ""
                stderr = ""
            return P()

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}), \
             mock.patch.object(self.dg.subprocess, "run", side_effect=fake_run):
            self.assertTrue(self.dg.prepare_corner_placement(
                "southeast", "org.demiarch.panel.southeast", border=3,
                cursor=(1100, 780), pid=77, size=(630, 449),
            ))
        lua = captured["lua"]
        self.assertIn("local want_w = 630", lua)
        self.assertIn("local want_h = 449", lua)
        mon = {
            "x": 0, "y": 0, "width": 1280, "height": 800, "scale": 1, "transform": 0,
            "reserved": [0, 44, 0, 44],
        }
        out = self._run_corner_lua(lua, mon, (460, 104))
        self.assertIn("resize 630 449", out)
        self.assertIn("move 639 296", out)
        self.assertNotIn("move 809 641", out)

        scaled = {
            "x": -1280, "y": 0, "width": 1920, "height": 1080, "scale": 1.5, "transform": 0,
            "reserved": [0, 44, 0, 44],
        }
        # 1920/1.5 = 1280, 1080/1.5 = 720. Logical rect (-1280, 0, 1280, 720).
        (mx, my, mw, mh), _ = self.dg.monitor_logical_rect(scaled)
        self.assertEqual((mx, my, mw, mh), (-1280, 0, 1280, 720))
        out = self._run_corner_lua(lua, scaled, (460, 104), cursor=(-640, 360))
        tx, ty = self._expected("southeast", (630, 449), scaled)
        self.assertEqual((tx, ty), (-641, 216))
        self.assertIn("move %d %d" % (tx, ty), out)

        rotated = {
            "x": -720, "y": 0, "width": 1920, "height": 1080, "scale": 1.5, "transform": 1,
            "reserved": [0, 44, 0, 44],
        }
        (mx, my, mw, mh), _ = self.dg.monitor_logical_rect(rotated)
        self.assertEqual((mx, mw), (-720, 720))
        out = self._run_corner_lua(lua, rotated, (460, 104), cursor=(-360, 640))
        tx, ty = self._expected("southeast", (630, 449), rotated)
        self.assertGreaterEqual(tx, mx)
        self.assertLessEqual(tx + 630, mx + mw)
        self.assertIn("move %d %d" % (tx, ty), out)

    def _growth_placer(self, mon, client, dispatched):
        def fake_query(args):
            if args == ["cursorpos"]:
                return {"x": mon["x"] + 100, "y": mon["y"] + 100}
            if args == ["clients"]:
                return [client]
            if args == ["monitors"]:
                return [mon]
            if args == ["getoption", "general:border_size"]:
                return {"int": 3}
            return None

        def fake_dispatch(expr):
            dispatched.append(expr)
            mm = re.search(r"window\.move\(\{\s*x = (-?\d+),\s*y = (-?\d+)", expr)
            if mm:
                client["at"] = [int(mm.group(1)), int(mm.group(2))]
            return True

        placer = self.dg.FloatingPopupPlacer(
            None, "southeast", "org.demiarch.panel.southeast",
            gap=8, hypr_query=fake_query, hypr_dispatch=fake_dispatch, pid=55,
        )
        placer._seen_size = (460, 104)
        return placer

    def test_growth_reanchors_from_hyprctl_size_and_own_shift_is_not_a_drag(self):
        cases = [
            ({
                "id": 0, "name": "Virtual-1", "x": 0, "y": 0,
                "width": 1280, "height": 800, "scale": 1.0, "transform": 0,
                "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
            }, (642, 299)),
            ({
                "id": 1, "name": "HEADLESS-2", "x": -1280, "y": 0,
                "width": 1920, "height": 1080, "scale": 1.5, "transform": 0,
                "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
            }, (-638, 219)),
            ({
                "id": 2, "name": "HEADLESS-2", "x": -720, "y": 0,
                "width": 1920, "height": 1080, "scale": 1.5, "transform": 1,
                "reserved": [0, 44, 0, 44], "focused": True, "disabled": False,
            }, None),
        ]
        for mon, expect in cases:
            client = {
                "address": "0xn", "pid": 55, "class": "org.demiarch.panel.southeast",
                "mapped": True, "monitor": 0, "at": [0, 0], "size": [630, 449],
            }
            dispatched = []
            placer = self._growth_placer(mon, client, dispatched)
            adjusted = self.dg.monitor_with_bar_reservation(mon)
            tx, ty = self.dg.compute_popup_position(
                "southeast", 630, 449, adjusted, gap=8, border=0,
            )
            if expect is not None:
                self.assertEqual((tx, ty), expect)
            (mx, my, mw, mh), _ = self.dg.monitor_logical_rect(mon)
            self.assertGreaterEqual(tx, mx)
            self.assertLessEqual(tx + 630, mx + mw)
            # Grown around the centre from the 460x104 corner, then our move.
            px, py = self.dg.compute_popup_position(
                "southeast", 460, 104, adjusted, gap=8, border=0,
            )
            client["at"] = [
                int(round(px - (630 - 460) / 2.0)),
                int(round(py - (449 - 104) / 2.0)),
            ]
            self.assertTrue(placer.place_once())
            self.assertEqual(client["at"], [tx, ty])
            # Resize after our move shifts by half the growth from 460x104.
            client["at"] = [int(round(tx - (630 - 460) / 2.0)), int(round(ty - (449 - 104) / 2.0))]
            dispatched.clear()
            self.assertTrue(placer.place_once())
            self.assertFalse(placer._user_dragged)
            self.assertEqual(client["at"], [tx, ty])



@unittest.skipUnless(GTK is not None, "GTK3 display required")
class Placement4KAndLongListTests(unittest.TestCase):
    """End-to-end corner popup sizing & placement on 4K@1.5 (bottom/top bar) and 1920x1080@1."""

    @classmethod
    def setUpClass(cls):
        cls.dg = load("demiarch_gtk_4k_tests", "demiarch_gtk.py")
        cls.dg.init()
        cls.nm = load("network_manager_4k_tests", "network-manager.py")
        cls.bt = load("bluetooth_4k_tests", "bluetooth.py")
        cls.snd = load("sound_4k_tests", "sound.py")

    def _pump(self, steps=8):
        import time
        for _ in range(steps):
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def _run_lua_open(self, lua_script, mon, init_size, wm_class, pid, cursor):
        import shutil
        import subprocess
        lua_bin = shutil.which("lua") or shutil.which("lua5.4")
        if not lua_bin:
            self.skipTest("lua interpreter not available")
        res = mon["reserved"]
        harness = f"""
local handler
hl = {{
  on = function(name, fn) handler = fn; return {{ remove = function() end }} end,
  get_cursor_pos = function() return {{ x = {cursor[0]}, y = {cursor[1]} }} end,
  get_monitors = function() return {{ m }} end,
  dispatch = function(d)
    if d.kind == "resize" then
      wx = wx - (d.x - ww) / 2
      wy = wy - (d.y - wh) / 2
      ww, wh = d.x, d.y
    elseif d.kind == "move" then
      wx, wy = d.x, d.y
    end
  end,
  dsp = {{ window = {{
    resize = function(t) t.kind = "resize"; return t end,
    move = function(t) t.kind = "move"; return t end,
    tag = function(t) t.kind = "tag"; return t end,
  }} }}
}}
m = {{
  name = "{mon['name']}", x = {mon['x']}, y = {mon['y']},
  size = {{ width = {mon['width']}, height = {mon['height']} }},
  scale = {mon['scale']}, transform = {mon['transform']},
  reserved = {{ left = {res[0]}, top = {res[1]}, right = {res[2]}, bottom = {res[3]} }}
}}
wx, wy, ww, wh = 100, 100, {init_size[0]}, {init_size[1]}
""" + lua_script + f"""
handler({{
  pid = {pid}, class = "{wm_class}", initial_class = "{wm_class}",
  monitor = m, floating = true, size = {{ x = ww, y = wh }}, address = "0x4k"
}})
print(math.floor(wx), math.floor(wy), math.floor(ww), math.floor(wh))
"""
        proc = subprocess.run([lua_bin, "-"], input=harness, capture_output=True, text=True, check=True)
        return tuple(int(v) for v in proc.stdout.strip().split())

    def _assert_in_work_area_and_anchored(self, anchor, comp, mon, border=0, gap=8):
        _, (wx, wy, ww, wh) = self.dg.monitor_logical_rect(mon)
        x, y, w, h = comp["x"], comp["y"], comp["w"], comp["h"]
        self.assertGreaterEqual(x, wx + border, f"{anchor}: left {x} < {wx + border}")
        self.assertGreaterEqual(y, wy + border, f"{anchor}: top {y} < {wy + border}")
        self.assertLessEqual(x + w, wx + ww - border, f"{anchor}: right {x + w} > {wx + ww - border}")
        self.assertLessEqual(y + h, wy + wh - border, f"{anchor}: bottom {y + h} > {wy + wh - border}")
        inset = gap + border
        if anchor == "calendar":
            self.assertLessEqual(abs((x + w / 2.0) - (wx + ww / 2.0)), 2)
            self.assertEqual(y, wy + calendar_panel.PANEL_GAP + border)
        else:
            if "east" in anchor:
                self.assertEqual(x + w, wx + ww - inset)
            if "south" in anchor:
                self.assertEqual(y + h, wy + wh - inset)
            elif "north" in anchor:
                self.assertEqual(y, wy + inset)

    def _long_bt_state(self):
        return {
            "available": True, "error": None,
            "adapter": {"name": "hci0", "address": "AA:BB:CC:DD:EE:FF",
                        "powered": True, "discovering": False},
            "powered": True, "discovering": False, "has_adapter": True,
            "devices": (
                [{"name": "Corne", "address": "DF:40:3D:7D:59:17",
                  "connected": True, "paired": True, "trusted": True}]
                + [{"name": f"Paired Device {i:02d}",
                    "address": f"00:11:22:33:44:{i:02X}",
                    "connected": False, "paired": True, "trusted": True}
                   for i in range(1, 26)]
            ),
        }

    def _long_nm_state(self):
        return {
            "nm_available": True, "error": None,
            "has_wifi": True, "wifi_enabled": True, "wifi_device": "wlan0",
            "active_connections": [{
                "connection": "Wired connection 1", "type": "802-3-ethernet",
                "device": "enp4s0", "uuid": "u0",
                "ipv4": ["192.168.50.233/24"], "gateway4": "192.168.50.1",
                "dns4": ["192.168.50.1", "1.1.1.1"],
                "ipv6": ["fe80::6373:53b1:413f:8a1d/64"],
                "speed": "1000 Mb/s", "signal": None, "security": "",
            }],
            "wifi_networks": [
                {"ssid": f"Office-WiFi-{i:02d}", "display_name": f"Office-WiFi-{i:02d}",
                 "hidden": False, "secured": True, "signal": max(10, 100 - i * 3),
                 "security": "WPA2", "freq": "5240 MHz",
                 "in_use": False, "saved": i < 3, "bssid": f"AA:BB:CC:DD:EE:{i:02X}"}
                for i in range(1, 26)
            ],
            "vpn_profiles": [],
            "saved_profiles": [
                {"name": f"Saved Profile {i:02d} With Long Name",
                 "uuid": f"u{i}", "type": "802-3-ethernet" if i == 1 else "802-11-wireless",
                 "active": i == 1, "autoconnect": True}
                for i in range(1, 16)
            ],
        }

    def _sound_state(self):
        return {
            "available": True, "error": None,
            "sinks": [
                {"name": f"sink-{i}", "description": f"Output Device {i}",
                 "volume": 65, "mute": False, "default": i == 0, "port": "Speakers"}
                for i in range(6)
            ],
            "sources": [
                {"name": "src-0", "description": "USB Microphone",
                 "volume": 80, "mute": False, "default": True, "port": "Mic"}
            ],
            "streams": [],
        }

    def test_all_corner_popups_4k_scaled_top_bottom_and_1080p(self):
        from unittest import mock
        import subprocess
        configs = [
            ("4k_scale15_bottom", {
                "id": 0, "name": "DP-1", "x": 0, "y": 0,
                "width": 3840, "height": 2160, "scale": 1.5, "transform": 0,
                "reserved": [0, 0, 0, 44], "focused": True, "disabled": False,
            }, "southeast", (2480, 1420), {"bar_height": 44, "show_top": False, "show_bottom": True, "auto_hide": False}),
            ("4k_scale15_top", {
                "id": 0, "name": "DP-1", "x": 0, "y": 0,
                "width": 3840, "height": 2160, "scale": 1.5, "transform": 0,
                "reserved": [0, 44, 0, 0], "focused": True, "disabled": False,
            }, "northeast", (2480, 20), {"bar_height": 44, "show_top": True, "show_bottom": False, "auto_hide": False}),
            ("1080p_scale1_bottom", {
                "id": 0, "name": "DP-1", "x": 0, "y": 0,
                "width": 1920, "height": 1080, "scale": 1.0, "transform": 0,
                "reserved": [0, 0, 0, 44], "focused": True, "disabled": False,
            }, "southeast", (1860, 1060), {"bar_height": 44, "show_top": False, "show_bottom": True, "auto_hide": False}),
        ]
        for label, mon, anchor, cursor, bar_cfg in configs:
            cfg_dir = tempfile.mkdtemp(prefix=f"demiarch-4k-{label}-")
            os.makedirs(os.path.join(cfg_dir, "demiarch"), exist_ok=True)
            with open(os.path.join(cfg_dir, "demiarch", "bar.json"), "w", encoding="utf-8") as fh:
                json.dump(bar_cfg, fh)

            comp = {"x": 100, "y": 100, "w": 440, "h": 100, "cls": "", "lua": None}
            orig_run = subprocess.run

            def fake_json(args, timeout=1.0, _mon=mon, _cursor=cursor, _comp=comp):
                if args == ["monitors"]:
                    return [_mon]
                if args == ["cursorpos"]:
                    return {"x": _cursor[0], "y": _cursor[1]}
                if args == ["getoption", "general:border_size"]:
                    return {"int": 3}
                if args == ["clients"]:
                    return [{
                        "pid": os.getpid(), "class": _comp["cls"],
                        "initialClass": _comp["cls"], "address": "0x4k",
                        "at": [int(round(_comp["x"])), int(round(_comp["y"]))],
                        "size": [int(round(_comp["w"])), int(round(_comp["h"]))],
                        "floating": True, "mapped": True,
                    }]
                return None

            def fake_dispatch(expr, timeout=1.0, _comp=comp):
                mr = re.search(r"window\.resize\(\{\s*x\s*=\s*(\d+),\s*y\s*=\s*(\d+)", expr)
                mm = re.search(r"window\.move\(\{\s*x\s*=\s*(-?\d+),\s*y\s*=\s*(-?\d+)", expr)
                if mr:
                    nw, nh = int(mr.group(1)), int(mr.group(2))
                    _comp["x"] = _comp["x"] - (nw - _comp["w"]) / 2.0
                    _comp["y"] = _comp["y"] - (nh - _comp["h"]) / 2.0
                    _comp["w"], _comp["h"] = nw, nh
                if mm:
                    _comp["x"], _comp["y"] = int(mm.group(1)), int(mm.group(2))
                return True

            def fake_run(cmd, *a, _comp=comp, _orig=orig_run, **kw):
                if isinstance(cmd, list) and cmd and cmd[0] == "hyprctl" and len(cmd) >= 3 and cmd[1] == "eval":
                    _comp["lua"] = cmd[2]
                    return subprocess.CompletedProcess(cmd, 0, "ok", "")
                return _orig(cmd, *a, **kw)

            with mock.patch.dict(os.environ, {
                    "XDG_CONFIG_HOME": cfg_dir,
                    "HYPRLAND_INSTANCE_SIGNATURE": f"test-{label}",
                 }),                  mock.patch.object(self.dg, "hyprctl_json", side_effect=fake_json),                  mock.patch.object(self.dg, "hyprctl_dispatch", side_effect=fake_dispatch),                  mock.patch.object(self.dg.subprocess, "run", side_effect=fake_run):

                # 1. Bluetooth with long async paired list
                comp.update({"cls": f"org.demiarch.panel.{anchor}", "lua": None})
                with mock.patch.object(self.bt.BluetoothWindow, "refresh", lambda _s, *a, **k: None):
                    bw = self.bt.BluetoothWindow(self.dg, Gtk, GLib, anchor=anchor)
                bw.win._placer.schedule = lambda initial=False: None
                bw.win.show_all()
                self.assertFalse(bw.win.get_mapped(), f"{label}: bluetooth mapped before content ready")
                bw.render(self._long_bt_state())
                bw.win.mark_content_ready()
                self._pump(6)
                iw, ih = bw.win.get_size()
                self.assertIsNotNone(comp["lua"], f"{label}: bluetooth missing window.open Lua")
                comp["x"], comp["y"], comp["w"], comp["h"] = self._run_lua_open(
                    comp["lua"], mon, (iw, ih), comp["cls"], os.getpid(), cursor,
                )
                gw, gh = bw.win.get_size()
                comp["w"], comp["h"] = gw, gh
                bw.win._placer.place_once()
                self.assertFalse(bw.win._placer._user_dragged, f"{label}: bluetooth falsely marked dragged")
                self.assertLessEqual(gh, bw.win.available_height(), f"{label}: bluetooth height exceeded avail")
                vadj = bw.scroll.get_vadjustment()
                self.assertGreater(vadj.get_upper(), vadj.get_page_size(),
                                   f"{label}: long bluetooth list did not scroll internally")
                self._assert_in_work_area_and_anchored(anchor, comp, mon)
                bw.win.destroy()

                # 2. Network with long async Wi-Fi + Saved Profiles list
                comp.update({"cls": f"org.demiarch.panel.{anchor}", "lua": None})
                with mock.patch.object(self.nm.NetworkManagerWindow, "refresh", lambda _s, *a, **k: None):
                    nw = self.nm.NetworkManagerWindow(self.dg, Gtk, Gdk, GLib, anchor=anchor)
                nw.win._placer.schedule = lambda initial=False: None
                nw.win.show_all()
                self.assertFalse(nw.win.get_mapped(), f"{label}: network mapped before content ready")
                nw.render(self._long_nm_state())
                nw.win.mark_content_ready()
                self._pump(6)
                iw, ih = nw.win.get_size()
                self.assertIsNotNone(comp["lua"], f"{label}: network missing window.open Lua")
                comp["x"], comp["y"], comp["w"], comp["h"] = self._run_lua_open(
                    comp["lua"], mon, (iw, ih), comp["cls"], os.getpid(), cursor,
                )
                gw, gh = nw.win.get_size()
                self.assertLessEqual(gw, 520, f"{label}: network popup grew too wide ({gw}px)")
                self.assertLessEqual(gh, nw.win.available_height(), f"{label}: network height exceeded avail")
                vadj = nw.scroll.get_vadjustment()
                self.assertGreater(vadj.get_upper(), vadj.get_page_size(),
                                   f"{label}: long network list did not scroll internally")
                nw.win._placer.place_once()
                self.assertFalse(nw.win._placer._user_dragged, f"{label}: network falsely marked dragged")
                self._assert_in_work_area_and_anchored(anchor, comp, mon)
                nw.win.destroy()

                # 3. Sound popup
                comp.update({"cls": f"org.demiarch.panel.{anchor}", "lua": None})
                with mock.patch.object(self.snd, "collect_state", return_value=self._sound_state()):
                    sw = self.snd.SoundWindow(self.dg, Gtk, Gdk, anchor=anchor)
                sw.win._placer.schedule = lambda initial=False: None
                sw.win.show_all()
                self._pump(4)
                iw, ih = sw.win.get_size()
                comp["x"], comp["y"], comp["w"], comp["h"] = self._run_lua_open(
                    comp["lua"], mon, (iw, ih), comp["cls"], os.getpid(), cursor,
                )
                sw.win._placer.place_once()
                self._assert_in_work_area_and_anchored(anchor, comp, mon)
                sw.win.destroy()

                # 4. Calendar popup
                comp.update({"cls": calendar_panel.APP_CLASS, "lua": None})
                cp = calendar_panel.CalendarPanel(self.dg, Gtk, GLib, Gdk)
                cp._placer.schedule = lambda initial=False: None
                cp.win.show_all()
                self._pump(4)
                iw, ih = cp.win.get_size()
                comp["x"], comp["y"], comp["w"], comp["h"] = self._run_lua_open(
                    comp["lua"], mon, (iw, ih), comp["cls"], os.getpid(), cursor,
                )
                cp._placer.place_once()
                self._assert_in_work_area_and_anchored("calendar", comp, mon)
                cp.win.destroy()

    def test_placement_registered_before_show_and_opacity_fallback_hides_until_placed(self):
        from unittest import mock
        import subprocess
        events = []

        def fake_run(cmd, *a, **kw):
            if isinstance(cmd, list) and cmd and cmd[0] == "hyprctl" and len(cmd) >= 3 and cmd[1] == "eval":
                events.append("hyprctl_eval")
                return subprocess.CompletedProcess(cmd, 0, "ok", "")
            return subprocess.CompletedProcess(cmd, 1, "", "")

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-order"}),              mock.patch.object(self.dg.subprocess, "run", side_effect=fake_run),              mock.patch.object(self.dg, "hyprctl_json", return_value={"int": 3}):
            win = self.dg.CornerPanelWindow("Order Test", width=440, height=320,
                                            anchor="southeast", app_id="bluetooth")
            orig_show = Gtk.Window.show_all

            def traced_show(w):
                events.append("show_all")
                return orig_show(w)

            with mock.patch.object(Gtk.Window, "show_all", traced_show):
                win.show_all()
                self.assertEqual(events, ["hyprctl_eval"])
                win.mark_content_ready()
            win.destroy()
        self.assertEqual(events[:2], ["hyprctl_eval", "show_all"])

        # Fallback: if hyprctl eval fails (_compositor_placed is False), window maps hidden
        # (opacity 0.0) and reveals (opacity 1.0) once placement completes.
        def failing_run(cmd, *a, **kw):
            return subprocess.CompletedProcess(cmd, 1, "", "err")

        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-fallback"}),              mock.patch.object(self.dg.subprocess, "run", side_effect=failing_run),              mock.patch.object(self.dg, "hyprctl_json", return_value={"int": 3}):
            win = self.dg.CornerPanelWindow("Fallback Test", width=440, height=320,
                                            anchor="southeast", app_id="bluetooth")
            win._placer.schedule = lambda initial=False: None
            self.assertFalse(win._placer._compositor_placed)
            win.show_all()
            self.assertFalse(win.get_mapped())
            win._map_after_content_timeout()
            self.assertEqual(win.get_opacity(), 0.0)
            win._placer._reveal_window(force=True)
            # Reveal may start the 140 ms opacity fade at 0 when animations are enabled.
            end = GLib.get_monotonic_time() + 220000
            while GLib.get_monotonic_time() < end:
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)
                GLib.usleep(1000)
            self.assertEqual(win.get_opacity(), 1.0)
            win.destroy()



class FirstVisibleFrameTests(unittest.TestCase):
    """The first visible frame must already be the final clamped placement."""

    @classmethod
    def setUpClass(cls):
        cls.dg = load("demiarch_gtk_first_frame", "demiarch_gtk.py")
        cls.dg.init()

    def _monitor(self, reserved):
        return {
            "name": "DP-1", "x": 0, "y": 0, "width": 3840, "height": 2160,
            "scale": 1.5, "transform": 0, "reserved": list(reserved),
        }

    def _simulate(self, anchor, wm_class, mon, frames, fitted, content_ready=True, app_id="panel"):
        """frames: list of (at, size) the compositor reports before each placement pass.
        Returns recorded (opacity, rect) samples, including after each pass.
        """
        state = {"i": 0, "at": list(frames[0][0]), "size": list(frames[0][1]), "opacity": 0.0}
        log = []

        def snapshot(tag):
            log.append({
                "tag": tag,
                "opacity": state["opacity"],
                "rect": [state["at"][0], state["at"][1], state["size"][0], state["size"][1]],
            })

        def fake_query(args):
            if args == ["cursorpos"]:
                return {"x": 2400, "y": 1400}
            if args == ["clients"]:
                return [{
                    "address": "0xabc", "class": wm_class, "pid": 91, "mapped": True,
                    "floating": True, "at": list(state["at"]), "size": list(state["size"]),
                }]
            if args == ["monitors"]:
                return [mon]
            if args == ["getoption", "general:border_size"]:
                return {"int": 3}
            return None

        def fake_dispatch(expr):
            mm = re.search(r"window\.move\(\{\s*x = (-?\d+),\s*y = (-?\d+)", expr)
            rr = re.search(r"window\.resize\(\{\s*x = (-?\d+),\s*y = (-?\d+)", expr)
            if rr:
                nw, nh = int(rr.group(1)), int(rr.group(2))
                state["at"][0] = int(round(state["at"][0] - (nw - state["size"][0]) / 2.0))
                state["at"][1] = int(round(state["at"][1] - (nh - state["size"][1]) / 2.0))
                state["size"] = [nw, nh]
            if mm:
                state["at"] = [int(mm.group(1)), int(mm.group(2))]
            snapshot("dispatch")
            return True

        win = self.dg.CornerPanelWindow("T", width=fitted[0], height=fitted[1], anchor=anchor if anchor != "calendar" else "southeast", app_id=app_id)
        placer = self.dg.FloatingPopupPlacer(
            win, anchor, wm_class, gap=8,
            hypr_query=fake_query, hypr_dispatch=fake_dispatch, pid=91,
            early_size=fitted,
        )
        placer._content_ready = content_ready
        placer._hidden_for_placement = True
        placer._fitted_size = tuple(fitted)
        placer._fit_pending = True
        win.set_opacity(0.0)
        state["opacity"] = float(win.get_opacity())
        snapshot("mapped-hidden")

        for idx, (at, size) in enumerate(frames):
            state["at"] = list(at)
            state["size"] = list(size)
            snapshot("compositor")
            placer._fit_pending = True
            placer._fitted_size = tuple(fitted)
            placer.place_once(poll=False)
            state["opacity"] = float(win.get_opacity())
            if placer._hidden_for_placement and placer._content_ready and placer._placement_confirmed():
                placer._reveal_window()
            state["opacity"] = float(win.get_opacity())
            snapshot("after-place")
        win.destroy()
        return log

    def _first_visible(self, log):
        for sample in log:
            if sample["opacity"] > 0.01:
                return sample
        return None

    def _assert_first_visible_final(self, log, mon, anchor, final_size):
        first = self._first_visible(log)
        self.assertIsNotNone(first, "popup never became visible: %r" % (log,))
        x, y, w, h = first["rect"]
        _, (wx, wy, ww, wh) = self.dg.monitor_logical_rect(mon)
        border = 0
        self.assertGreaterEqual(x, wx + border - 1, first)
        self.assertGreaterEqual(y, wy + border - 1, first)
        self.assertLessEqual(x + w, wx + ww - border + 1, first)
        self.assertLessEqual(y + h, wy + wh - border + 1, first)
        self.assertLessEqual(abs(w - final_size[0]), 4, first)
        self.assertLessEqual(abs(h - final_size[1]), 4, first)
        tx, ty = self.dg.compute_popup_position(anchor, w, h, self.dg.monitor_with_bar_reservation(mon), gap=8, border=border)
        self.assertLessEqual(abs(x - tx), 2, (first, (tx, ty)))
        self.assertLessEqual(abs(y - ty), 2, (first, (tx, ty)))

    def test_network_async_growth_bottom_bar_4k(self):
        mon = self._monitor([0, 44, 0, 44])
        # Live 4K@1.5 capture: first frames off-screen, then settle at [2085, 593, 464, 792].
        frames = [
            ([2089, 936], [464, 792]),
            ([2089, 931], [460, 449]),
            ([2087, 765], [464, 792]),
            ([2085, 593], [464, 792]),
        ]
        log = self._simulate("southeast", "org.demiarch.panel.southeast", mon, frames, (464, 792), content_ready=False, app_id="network-manager")
        self.assertIsNone(self._first_visible(log), log)
        # Content finishes, then placement is confirmed.
        log2 = self._simulate("southeast", "org.demiarch.panel.southeast", mon, [([2085, 593], [464, 792])], (464, 792), content_ready=True, app_id="network-manager")
        self._assert_first_visible_final(log2, mon, "southeast", (464, 792))

    def test_network_top_bar_and_both_bars(self):
        for reserved in ([0, 44, 0, 0], [0, 44, 0, 44]):
            mon = self._monitor(reserved)
            log = self._simulate("southeast", "org.demiarch.panel.southeast", mon, [([100, 100], [460, 449]), ([2085, 593], [464, 792])], (464, 792), content_ready=True)
            self._assert_first_visible_final(log, mon, "southeast", (464, 792))

    def test_bluetooth_twenty_devices_capped_before_reveal(self):
        mon = self._monitor([0, 44, 0, 44])
        frames = [
            ([2109, 1281], [440, 104]),
            ([2109, 668], [440, 1330]),
            ([2109, 55], [440, 1330]),
        ]
        hidden = self._simulate("southeast", "org.demiarch.panel.southeast", mon, frames[:2], (440, 1330), content_ready=False, app_id="bluetooth")
        self.assertIsNone(self._first_visible(hidden), hidden)
        log = self._simulate("southeast", "org.demiarch.panel.southeast", mon, frames, (440, 1330), content_ready=True, app_id="bluetooth")
        first = self._first_visible(log)
        self.assertIsNotNone(first, log)
        _, (wx, wy, ww, wh) = self.dg.monitor_logical_rect(mon)
        x, y, w, h = first["rect"]
        self.assertLessEqual(h, wh - 6, first)
        self.assertGreaterEqual(y, wy + 3 - 1, first)
        self.assertLessEqual(y + h, wy + wh - 3 + 1, first)

    def test_sound_calendar_and_no_adapter_bluetooth_stay_correct(self):
        mon = self._monitor([0, 44, 0, 44])
        cases = [
            ("southeast", "org.demiarch.panel.southeast", [2109, 845], (440, 540), "sound"),
            ("calendar", "org.demiarch.panel.calendar", [1126, 51], (308, 414), "calendar"),
            ("southeast", "org.demiarch.panel.southeast", [2109, 1281], (440, 104), "bluetooth"),
        ]
        for anchor, cls, at, size, app in cases:
            log = self._simulate(anchor, cls, mon, [(at, size)], size, content_ready=True, app_id=app)
            self._assert_first_visible_final(log, mon, anchor, size)

    def test_hidden_window_does_not_accept_focus(self):
        win = self.dg.CornerPanelWindow("Focus", width=440, height=320, anchor="southeast", app_id="sound")
        placer = win._placer
        placer._hidden_for_placement = True
        placer._set_input_passthrough(True)
        self.assertFalse(win.get_accept_focus())
        placer._content_ready = True
        placer._reveal_window(force=True)
        self.assertTrue(win.get_accept_focus())
        win.destroy()



    def test_network_1080p_bottom_bar_513_first_visible_frame(self):
        mon = {
            "name": "DP-1", "x": 0, "y": 0, "width": 1920, "height": 1080,
            "scale": 1.0, "transform": 0, "reserved": [0, 44, 0, 44],
        }
        frames = [
            ([1447, 544], [464, 513]),
            ([1445, 512], [464, 513]),
        ]
        hidden = self._simulate("southeast", "org.demiarch.panel.southeast", mon, frames[:1], (464, 513), content_ready=False, app_id="network-manager")
        self.assertIsNone(self._first_visible(hidden), hidden)
        log = self._simulate("southeast", "org.demiarch.panel.southeast", mon, frames, (464, 513), content_ready=True, app_id="network-manager")
        self._assert_first_visible_final(log, mon, "southeast", (464, 513))

    def test_no_refit_after_reveal(self):
        from unittest import mock
        with mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-norefit"}):
            win = self.dg.CornerPanelWindow("NoRefit", width=440, height=320, anchor="southeast", app_id="sound")
            win._placer.schedule = lambda initial=False: None
            win.show_all()
            win._placer._content_ready = True
            win._placer._reveal_window(force=True)
            self.assertFalse(win._placer._hidden_for_placement)
            win._fit_pending = False
            win._schedule_refit()
            self.assertFalse(win._fit_pending)
            win.destroy()

    def test_calendar_second_click_toggles_before_gtk_import(self):
        import tempfile
        from unittest import mock
        cp = load("calendar_panel_toggle_reg", "calendar-panel.py")
        with tempfile.TemporaryDirectory() as d:
            cp.record_focus_close(d)
            with mock.patch.object(cp, "state_dir", return_value=d), \
                 mock.patch.dict(sys.modules, {"demiarch_gtk": None, "gi": None}):
                rc = cp.run_panel()
            self.assertEqual(rc, 0)



    def test_calendar_second_launch_closes_open_instance_after_one_second(self):
        import subprocess, tempfile, time
        panel = Path(HYPR) / "calendar-panel.py"
        with tempfile.TemporaryDirectory() as rt:
            os.chmod(rt, 0o700)
            env = os.environ.copy()
            env["XDG_RUNTIME_DIR"] = rt
            first = subprocess.Popen([sys.executable, str(panel)], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 5
                pidfile = Path(rt) / "demiarch-calendar" / "panel.pid"
                while time.monotonic() < deadline and not pidfile.exists():
                    time.sleep(0.05)
                self.assertIsNone(first.poll(), "first calendar exited before the second launch")
                time.sleep(1.0)
                second = subprocess.Popen([sys.executable, str(panel)], env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                second.wait(timeout=5)
                self.assertEqual(second.returncode, 0)
                first.wait(timeout=3)
                self.assertIsNotNone(first.poll(), "second launch left the open calendar running")
            finally:
                if first.poll() is None:
                    first.kill()
                    first.wait()


    def test_calendar_quick_double_launch_cancels_before_map(self):
        import subprocess, tempfile, time
        panel = Path(HYPR) / "calendar-panel.py"
        for gap_s in (0.05, 0.15):
            with tempfile.TemporaryDirectory() as rt:
                os.chmod(rt, 0o700)
                env = os.environ.copy()
                env["XDG_RUNTIME_DIR"] = rt
                env["DEMIARCH_POPUP_DEBUG"] = "1"
                first = subprocess.Popen(
                    [sys.executable, str(panel)],
                    env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                try:
                    time.sleep(gap_s)
                    second = subprocess.Popen(
                        [sys.executable, str(panel)],
                        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    second.wait(timeout=5)
                    self.assertEqual(second.returncode, 0, f"gap={gap_s}s: second launch failed")
                    # First process must exit promptly (not linger for the 2-3 s watcher timeout).
                    first.wait(timeout=1.0)
                    self.assertIsNotNone(first.poll(), f"gap={gap_s}s: first launch stayed alive")
                    pidfile = Path(rt) / "demiarch-calendar" / "panel.pid"
                    self.assertFalse(pidfile.exists(), f"gap={gap_s}s: stale panel.pid left behind")
                    log_path = Path(rt) / "demiarch-popup.log"
                    if log_path.exists():
                        log_text = log_path.read_text(encoding="utf-8")
                        self.assertNotIn("trigger='show'", log_text, f"gap={gap_s}s: show path ran")
                finally:
                    if first.poll() is None:
                        first.kill()
                        first.wait()

    def test_calendar_startup_cancelled_before_show_never_maps(self):
        import tempfile
        from unittest import mock
        cp = load("calendar_panel_cancel_pre_show", "calendar-panel.py")
        shown = []
        main_entered = []
        orig_cls = cp.CalendarPanel

        class TracingPanel(orig_cls):
            def show(self):
                shown.append(True)
                super().show()

        with tempfile.TemporaryDirectory() as rt:
            os.chmod(rt, 0o700)
            cal_dir = os.path.join(rt, "demiarch-calendar")

            def cancel_during_init(dg, Gtk, GLib, Gdk, *a, **kw):
                p = TracingPanel(dg, Gtk, GLib, Gdk, *a, **kw)
                # Simulate a second click removing panel.pid while startup is in flight.
                os.unlink(os.path.join(cal_dir, "panel.pid"))
                return p

            with mock.patch.object(cp, "state_dir", return_value=cal_dir),                  mock.patch.object(cp, "CalendarPanel", side_effect=cancel_during_init),                  mock.patch.object(Gtk, "main", side_effect=lambda: main_entered.append(True)):
                rc = cp.run_panel()
            self.assertEqual(rc, 0)
            self.assertEqual(shown, [], "panel.show() ran despite startup cancellation")
            self.assertEqual(main_entered, [], "Gtk.main() ran despite startup cancellation")


    def test_calendar_single_launch_first_map_equals_final_and_rejects_y46(self):
        mon_4k = self._monitor([0, 44, 0, 44])
        # A shifted y=43 frame must never be revealed; only final y=52 (8px gap, border=0) reveals.
        hidden = self._simulate(
            "calendar", "org.demiarch.panel.calendar", mon_4k,
            [([1123, 43], [314, 420])], (314, 420), content_ready=True, app_id="calendar",
        )
        self._assert_first_visible_final(hidden, mon_4k, "calendar", (314, 420))
        first = self._first_visible(hidden)
        self.assertEqual(first["rect"], [1123, 52, 314, 420])

        mon_1080 = {
            "name": "DP-1", "x": 0, "y": 0, "width": 1920, "height": 1080,
            "scale": 1.0, "transform": 0, "reserved": [0, 44, 0, 44],
        }
        log_1080 = self._simulate(
            "calendar", "org.demiarch.panel.calendar", mon_1080,
            [([803, 52], [314, 420])], (314, 420), content_ready=True, app_id="calendar",
        )
        self._assert_first_visible_final(log_1080, mon_1080, "calendar", (314, 420))
        self.assertEqual(self._first_visible(log_1080)["rect"], [803, 52, 314, 420])

    def test_calendar_cancel_after_map_before_reveal_hides_and_exits_promptly(self):
        import signal, subprocess, tempfile, time
        cp = load("calendar_panel_cancel_post_map", "calendar-panel.py")
        # In-process check: shutdown() stops placer and hides window within 50 ms,
        # and a stopped placer can never reveal.
        panel = cp.CalendarPanel(self.dg, Gtk, GLib, Gdk)
        panel._placer.schedule = lambda initial=False: None
        panel._placer._hidden_for_placement = True
        panel.win.set_opacity(0.0)
        panel.show()
        t0 = time.monotonic()
        panel.shutdown()
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertLess(elapsed_ms, 50.0, f"shutdown took {elapsed_ms:.1f} ms")
        self.assertFalse(panel.win.get_visible())
        self.assertFalse(panel._placer._active)
        self.assertFalse(panel._placer._reveal_window(force=True))

        # Real-process check: SIGTERM right after map (before reveal) exits promptly.
        script = Path(HYPR) / "calendar-panel.py"
        with tempfile.TemporaryDirectory() as rt:
            os.chmod(rt, 0o700)
            env = os.environ.copy()
            env["XDG_RUNTIME_DIR"] = rt
            proc = subprocess.Popen(
                [sys.executable, str(script)],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                pidfile = Path(rt) / "demiarch-calendar" / "panel.pid"
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not pidfile.exists():
                    time.sleep(0.01)
                time.sleep(0.22)
                t_kill = time.monotonic()
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=0.5)
                exit_ms = (time.monotonic() - t_kill) * 1000.0
                self.assertLess(exit_ms, 500.0, f"process exit took {exit_ms:.1f} ms")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def test_list_corner_popups_cap_at_720_before_map(self):
        win = self.dg.CornerPanelWindow("Cap", width=440, height=320, anchor="southeast", app_id="bluetooth")
        win._available_height = 1330
        win._available_width = 2000
        # Fit uses available height, then the shared 720 cap for list panels.
        self.assertEqual(self.dg.PANEL_LIST_MAX_HEIGHT, 720)
        src = Path(self.dg.__file__).read_text(encoding="utf-8")
        self.assertIn("PANEL_LIST_MAX_HEIGHT", src)
        self.assertIn('self.app_id in ("network-manager", "bluetooth", "sound")', src)
        win.destroy()

class PopupAnimationRuleTests(unittest.TestCase):
    def test_corner_popups_disable_animation_and_wobble(self):
        src = (Path(HYPR) / "rules.lua").read_text(encoding="utf-8")
        start = src.index('name = "bar-corner-panel"')
        block = src[start:src.index("})", start)]
        self.assertIn("no_anim = true", block)
        self.assertIn("no_wobble = true", block)
        self.assertNotIn("no_blur = true", block)

    def test_sound_corner_panel_matches_no_anim_and_no_wobble_rule(self):
        dg = load("demiarch_gtk_sound_rule", "demiarch_gtk.py")
        cls = dg.panel_window_class("southeast")
        self.assertEqual(cls, "org.demiarch.panel.southeast")
        src = (Path(HYPR) / "rules.lua").read_text(encoding="utf-8")
        start = src.index('name = "bar-corner-panel"')
        block = src[start:src.index("})", start)]
        m = re.search(r'class\s*=\s*"([^"]+)"', block)
        self.assertIsNotNone(m)
        self.assertRegex(cls, m.group(1))
        self.assertIn("no_anim = true", block)
        self.assertIn("no_wobble = true", block)

if __name__ == "__main__":
    unittest.main(verbosity=2)


