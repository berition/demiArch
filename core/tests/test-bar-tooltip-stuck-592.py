#!/usr/bin/env python3
"""Stuck taskbar hover preview after its window closes or the screensaver starts (demiArch #592).

  python3 core/tests/test-bar-tooltip-stuck-592.py
"""
import ast
import importlib.util
import os
import shutil
import subprocess
import sys
import time
import types
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.realpath(__file__))
BAR_PY = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr", "demiarch-bar.py")


def load_bar_module():
    spec = importlib.util.spec_from_file_location("demiarch_bar", BAR_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bar = load_bar_module()


def client(address, cls="ghostty"):
    return {"address": address, "class": cls}


class StuckPreview592(unittest.TestCase):
    def test_keeps_preview_while_its_window_is_open(self):
        clients = [client("0x1"), client("0x2", "brave-browser")]
        self.assertFalse(bar.hover_preview_should_hide("0x2", clients))

    def test_hides_preview_when_its_window_closed(self):
        self.assertTrue(bar.hover_preview_should_hide("0x2", [client("0x1")]))
        self.assertTrue(bar.hover_preview_should_hide("0x2", []))

    def test_hides_preview_when_screensaver_opens(self):
        for cls in ("org.demiarch.screensaver", "demiarch-screensaver"):
            clients = [client("0x1"), client("0x9", cls)]
            self.assertTrue(bar.hover_preview_should_hide("0x1", clients), cls)

    def test_screensaver_initial_class_counts(self):
        clients = [client("0x1"), {"address": "0x9", "class": "", "initialClass": "org.demiarch.screensaver"}]
        self.assertTrue(bar.hover_preview_should_hide("0x1", clients))

    def test_no_preview_address_is_left_alone(self):
        self.assertFalse(bar.hover_preview_should_hide(None, []))

    def test_rebuild_dismisses_stale_preview(self):
        with open(BAR_PY, encoding="utf-8") as fh:
            src = fh.read()
        start = src.index("        def _rebuild_workspaces(self):")
        body = src[start:src.index("\n        def ", start + 10)]
        self.assertIn("self._dismiss_stale_hover_preview()", body)
        show = src.index("        def _show_hover_preview(")
        end = src.index("        def _schedule_hide_hover_preview(", show)
        self.assertIn("self._preview_address = ", src[show:end])


def gtk_modules():
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return None
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        import cairo
        from gi.repository import Gdk, GLib, Gtk
    except (ImportError, ValueError):
        return None
    if not Gtk.init_check()[0]:
        return None
    return types.SimpleNamespace(Gtk=Gtk, Gdk=Gdk, GLib=GLib, cairo=cairo)


def pump(seconds):
    from gi.repository import Gtk

    end = time.time() + seconds
    while time.time() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def extract_methods(g):
    """Load the real nested bar methods onto a small fake bar object."""
    names = {
        "_schedule_hide_hover_preview",
        "_hide_hover_preview",
        "_on_edge_pointer",
        "_on_bottom_bar_preview_leave",
        "_wire_bar_pointer",
        "_update_window_input_shape",
    }
    with open(BAR_PY, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    found = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    assert {node.name for node in found} == names
    cls = ast.ClassDef(name="FakeBar", bases=[], keywords=[], body=found, decorator_list=[])
    module = ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[]))
    ns = {
        "Gtk": g.Gtk,
        "Gdk": g.Gdk,
        "GLib": g.GLib,
        "AutoHideEdge": lambda: None,
        "compute_input_rects": bar.compute_input_rects,
    }
    exec(compile(module, BAR_PY, "exec"), ns)
    return ns["FakeBar"]


GTK = gtk_modules()


@unittest.skipUnless(GTK is not None and shutil.which("xdotool"), "needs GTK3, a display and xdotool")
class BottomBarLeave592(unittest.TestCase):
    def setUp(self):
        Gtk, Gdk = GTK.Gtk, GTK.Gdk
        self.fake = extract_methods(GTK)()
        self.fake._auto_hide_on = lambda: False
        self.win = Gtk.Window()
        self.win.set_decorated(False)
        self.win.set_default_size(800, 80)
        self.fixed = Gtk.Fixed()
        self.win.add(self.fixed)
        self.pill = Gtk.Box()
        self.pill.set_size_request(200, 60)
        self.fixed.put(self.pill, 100, 10)
        self.win._pills = (self.pill,)
        self.fake._wire_bar_pointer(self.win, "bottom")
        self.preview = Gtk.Window(type=Gtk.WindowType.POPUP)
        self.preview.set_default_size(100, 40)
        self.preview.move(100, 300)
        self.hidden_count = 0

        def on_hide(_w):
            self.hidden_count += 1

        self.preview.connect("hide", on_hide)
        self.fake._preview_win = self.preview
        self.fake._preview_hide_id = 0
        self.fake._preview_address = None
        self.fake._preview_bar = None
        self.Gdk = Gdk
        self.add_card()
        self.move(700, 450)
        self.win.move(0, 100)
        self.win.show_all()
        pump(0.2)
        self.fake._update_window_input_shape(self.win)

    def tearDown(self):
        if self.fake._preview_hide_id:
            GTK.GLib.source_remove(self.fake._preview_hide_id)
            self.fake._preview_hide_id = 0
        self.preview.destroy()
        self.win.destroy()
        pump(0.05)

    def add_card(self, with_leave=True):
        Gtk, Gdk = GTK.Gtk, GTK.Gdk
        card = Gtk.EventBox()
        card.add(Gtk.Label(label="card"))
        card.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)

        def enter(_w, _e):
            f = self.fake
            if f._preview_hide_id:
                GTK.GLib.source_remove(f._preview_hide_id)
                f._preview_hide_id = 0
            f._preview_bar = self.win
            f._preview_address = "0x1"
            self.preview.show_all()
            return False

        card.connect("enter-notify-event", enter)
        if with_leave:
            card.connect(
                "leave-notify-event",
                lambda _w, _e: (self.fake._schedule_hide_hover_preview(), False)[1],
            )
        self.pill.pack_start(card, True, True, 0)
        self.pill.show_all()

    def remove_cards(self):
        for child in list(self.pill.get_children()):
            self.pill.remove(child)

    def move(self, x, y):
        subprocess.run(["xdotool", "mousemove", str(x), str(y)], check=True)
        pump(0.3)

    def hover(self):
        self.move(150, 130)
        self.assertTrue(self.preview.get_visible())

    def test_leave_mask_is_enabled_and_independent_of_auto_hide(self):
        mask = self.Gdk.EventMask.LEAVE_NOTIFY_MASK
        self.assertTrue(self.win.get_events() & mask)
        self.assertTrue(self.win.get_window().get_events() & mask)
        self.hover()
        self.remove_cards()
        pump(0.1)
        # (360, 130) is inside the full-width window but outside the visible pill.
        self.move(360, 130)
        self.assertFalse(self.preview.get_visible())

    def test_leaving_upwards_after_card_removal_hides_preview(self):
        self.hover()
        self.remove_cards()
        pump(0.1)
        self.move(150, 50)
        self.assertFalse(self.preview.get_visible())

    def test_ordinary_rebuild_does_not_hide_or_flicker(self):
        self.hover()
        self.hidden_count = 0
        for _ in range(3):
            self.remove_cards()
            self.add_card()
            self.fake._update_window_input_shape(self.win)
            pump(0.3)
            self.assertTrue(self.preview.get_visible())
            self.assertEqual(self.fake._preview_hide_id, 0)
        self.assertEqual(self.hidden_count, 0)

    def test_fallback_ignores_inferior_and_other_windows(self):
        self.hover()
        inferior = types.SimpleNamespace(detail=self.Gdk.NotifyType.INFERIOR)
        normal = types.SimpleNamespace(detail=self.Gdk.NotifyType.NONLINEAR)
        self.assertFalse(self.fake._on_bottom_bar_preview_leave(self.win, inferior))
        self.assertEqual(self.fake._preview_hide_id, 0)
        other = GTK.Gtk.Window()
        try:
            self.fake._on_bottom_bar_preview_leave(other, normal)
            self.assertEqual(self.fake._preview_hide_id, 0)
            top = GTK.Gtk.Window()
            self.fake._wire_bar_pointer(top, "top")
            self.assertEqual(self.fake._preview_hide_id, 0)
            top.destroy()
        finally:
            other.destroy()
        self.assertTrue(self.preview.get_visible())
        self.fake._on_bottom_bar_preview_leave(self.win, normal)
        self.assertNotEqual(self.fake._preview_hide_id, 0)
        pump(0.25)
        self.assertFalse(self.preview.get_visible())

if __name__ == "__main__":
    if (
        not os.environ.get("DISPLAY")
        and not os.environ.get("WAYLAND_DISPLAY")
        and not os.environ.get("DEMIARCH_TEST_592_XVFB")
        and shutil.which("xvfb-run")
    ):
        os.environ["DEMIARCH_TEST_592_XVFB"] = "1"
        os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])
    unittest.main(verbosity=2)
