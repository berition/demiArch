#!/usr/bin/env python3
"""Pointer cursor on clickable controls in demiarch-bar and demiArch GTK apps (demiArch #533).

Checks the shared pointer-cursor tracking in demiarch_gtk.py:
- sensitive buttons, toggles, switches, combo boxes, menu items, activatable or selectable
  ListBoxRows and widgets marked with set_pointer_cursor() resolve to the pointer cursor;
- text entries, spin buttons and text views resolve to text, and insensitive controls,
  plain empty space and click-outside backdrops resolve to the default cursor;
- moving the real pointer (xdotool, under Xvfb) over a settings window switches the
  toplevel cursor to pointer over controls and back to default elsewhere;
- demiarch-bar buttons, taskbar cards and tray items, and the Displays MonitorCanvas.

  xvfb-run -a python3 core/tests/test-pointer-cursor-533.py
"""
import gc
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")
BAR_PY = os.path.join(HYPR, "demiarch-bar.py")

if (
    not os.environ.get("DISPLAY")
    and not os.environ.get("WAYLAND_DISPLAY")
    and not os.environ.get("DEMIARCH_TEST_533_XVFB")
    and shutil.which("xvfb-run")
):
    os.environ["DEMIARCH_TEST_533_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])

_TMP = tempfile.mkdtemp(prefix="demiarch-test-533-")
for _key in ("HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
    os.environ[_key] = _TMP

sys.path.insert(0, HYPR)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def have_gtk():
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return None
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gtk
    except (ImportError, ValueError):
        return None
    if not Gtk.init_check()[0]:
        return None
    return Gtk


GTK = have_gtk()
HAVE_XDOTOOL = shutil.which("xdotool") is not None


def pump(seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        while GTK.events_pending():
            GTK.main_iteration_do(False)
        time.sleep(0.01)


@unittest.skipIf(GTK is None, "GTK display not available")
class PointerCursorResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gi.repository import Gdk
        import demiarch_gtk as dg
        dg.init()
        cls.Gdk = Gdk
        cls.dg = dg

    def setUp(self):
        Gtk = GTK
        self.win = self.dg.SettingsWindow("Pointer", 420, 520)
        self.widgets = {}
        w = self.widgets
        w["button"] = Gtk.Button(label="Button")
        w["toggle"] = Gtk.ToggleButton(label="Toggle")
        w["check"] = Gtk.CheckButton(label="Check")
        w["switch"] = Gtk.Switch()
        combo = Gtk.ComboBoxText()
        combo.append_text("One")
        combo.set_active(0)
        w["combo"] = combo
        w["menuitem"] = Gtk.MenuItem(label="Menu item")
        w["entry"] = Gtk.Entry()
        w["spin"] = Gtk.SpinButton.new_with_range(0, 10, 1)
        w["textview"] = Gtk.TextView()
        w["disabled"] = Gtk.Button(label="Disabled")
        w["disabled"].set_sensitive(False)
        w["disabled_switch"] = Gtk.Switch()
        w["disabled_switch"].set_sensitive(False)
        w["label"] = Gtk.Label(label="Plain label")
        custom = Gtk.EventBox()
        custom.add(Gtk.Label(label="Custom card"))
        self.dg.set_pointer_cursor(custom)
        w["custom"] = custom
        unmarked = Gtk.EventBox()
        unmarked.add(Gtk.Label(label="Backdrop"))
        unmarked.connect("button-press-event", lambda *_a: True)
        w["backdrop"] = unmarked
        for widget in w.values():
            self.win.content.pack_start(widget, False, False, 0)

        self.listbox = Gtk.ListBox()
        row = Gtk.ListBoxRow()
        row.add(Gtk.Label(label="Row"))
        self.listbox.add(row)
        sep = Gtk.ListBoxRow()
        sep.set_selectable(False)
        sep.set_activatable(False)
        sep.add(Gtk.Separator())
        self.listbox.add(sep)
        self.win.content.pack_start(self.listbox, False, False, 0)
        w["row"] = row
        w["sep_row"] = sep
        self.win.show_all()
        pump(0.3)

    def tearDown(self):
        # SettingsWindow quits the GTK main loop on destroy; drop that before closing.
        self.win.disconnect_by_func(GTK.main_quit)
        self.win.destroy()
        pump(0.05)

    def resolve(self, widget):
        child = widget.get_child() if isinstance(widget, GTK.Bin) else None
        target = child if child is not None else widget
        return self.dg.pointer_cursor_target(target)

    def test_clickable_controls_resolve_to_pointer(self):
        for name in ("button", "toggle", "check", "switch", "combo", "menuitem", "custom", "row"):
            with self.subTest(name):
                self.assertEqual(self.resolve(self.widgets[name]), "pointer")

    def test_button_label_child_resolves_to_pointer(self):
        label = self.widgets["button"].get_child()
        self.assertIsInstance(label, GTK.Label)
        self.assertEqual(self.dg.pointer_cursor_target(label), "pointer")

    def test_text_widgets_keep_text_cursor(self):
        for name in ("entry", "spin", "textview"):
            with self.subTest(name):
                self.assertEqual(self.dg.pointer_cursor_target(self.widgets[name]), "text")

    def test_insensitive_plain_and_backdrop_keep_default(self):
        for name in ("disabled", "disabled_switch", "label", "backdrop", "sep_row"):
            with self.subTest(name):
                self.assertIsNone(self.resolve(self.widgets[name]))
        self.assertIsNone(self.dg.pointer_cursor_target(self.win.content))

    def test_entry_inside_clickable_row_keeps_text(self):
        row = GTK.ListBoxRow()
        entry = GTK.Entry()
        row.add(entry)
        box = GTK.ListBox()
        box.add(row)
        self.win.content.pack_start(box, False, False, 0)
        self.win.show_all()
        pump(0.1)
        self.assertEqual(self.dg.pointer_cursor_target(entry), "text")
        self.assertEqual(self.dg.pointer_cursor_target(row), "pointer")

    def test_custom_mark_can_be_removed(self):
        custom = self.widgets["custom"]
        self.dg.set_pointer_cursor(custom, False)
        self.assertIsNone(self.dg.pointer_cursor_target(custom.get_child()))
        self.dg.set_pointer_cursor(custom, True)
        self.assertEqual(self.dg.pointer_cursor_target(custom.get_child()), "pointer")

    def test_windows_get_pointer_tracking(self):
        self.assertTrue(getattr(self.win, "_demiarch_pointer_cursor_installed", False))
        corner = self.dg.CornerPanelWindow("Panel", anchor="southeast", app_id="test-533")
        corner.show_all()
        pump(0.1)
        self.assertTrue(getattr(corner, "_demiarch_pointer_cursor_installed", False))
        corner.hide()
        plain = GTK.Window()
        plain.add(GTK.Button(label="x"))
        plain.show_all()
        pump(0.1)
        self.assertTrue(getattr(plain, "_demiarch_pointer_cursor_installed", False))
        plain.destroy()

    def test_widget_at_point_finds_controls(self):
        button = self.widgets["button"]
        tx, ty = button.translate_coordinates(self.win, 0, 0)
        alloc = button.get_allocation()
        hit = self.dg.widget_at_point(self.win, tx + alloc.width / 2, ty + alloc.height / 2)
        self.assertEqual(self.dg.pointer_cursor_target(hit), "pointer")
        entry = self.widgets["entry"]
        tx, ty = entry.translate_coordinates(self.win, 0, 0)
        alloc = entry.get_allocation()
        hit = self.dg.widget_at_point(self.win, tx + alloc.width / 2, ty + alloc.height / 2)
        self.assertEqual(self.dg.pointer_cursor_target(hit), "text")


@unittest.skipIf(GTK is None, "GTK display not available")
@unittest.skipIf(not HAVE_XDOTOOL, "xdotool not available")
class PointerCursorLiveTests(unittest.TestCase):
    """Move the real X pointer and read back the toplevel GdkWindow cursor."""

    @classmethod
    def setUpClass(cls):
        from gi.repository import Gdk
        import demiarch_gtk as dg
        dg.init()
        cls.Gdk = Gdk
        cls.dg = dg

    def setUp(self):
        Gtk = GTK
        self.win = self.dg.SettingsWindow("Pointer live", 360, 420)
        self.button = Gtk.Button(label="Click me")
        self.switch = Gtk.Switch()
        self.entry = Gtk.Entry()
        self.disabled = Gtk.Button(label="Disabled")
        self.disabled.set_sensitive(False)
        self.spacer = Gtk.Box()
        self.spacer.set_size_request(-1, 60)
        for widget in (self.button, self.switch, self.entry, self.disabled, self.spacer):
            self.win.content.pack_start(widget, False, False, 0)
        self.win.show_all()
        pump(0.4)
        self.pointer = self.dg._pointer_cursor(self.win.get_display(), "pointer")

    def tearDown(self):
        # SettingsWindow quits the GTK main loop on destroy; drop that before closing.
        self.win.disconnect_by_func(GTK.main_quit)
        self.win.destroy()
        pump(0.05)

    def is_pointer(self):
        return self.win.get_window().get_cursor() == self.pointer

    def hover(self, widget, dx=0):
        tx, ty = widget.translate_coordinates(self.win, 0, 0)
        alloc = widget.get_allocation()
        px, py = self.win.get_position()
        x = int(px + tx + alloc.width / 2 + dx)
        y = int(py + ty + alloc.height / 2)
        subprocess.run(["xdotool", "mousemove", str(x), str(y)], check=False)
        pump(0.2)
        subprocess.run(["xdotool", "mousemove", str(x + 1), str(y)], check=False)
        pump(0.25)

    def test_settings_window_cursor_follows_controls(self):
        self.hover(self.button)
        self.assertTrue(self.is_pointer(), "button should show the pointer cursor")
        self.hover(self.entry)
        self.assertFalse(self.is_pointer(), "text entry should not show the pointer cursor")
        self.hover(self.switch)
        self.assertTrue(self.is_pointer(), "switch should show the pointer cursor")
        self.hover(self.disabled)
        self.assertFalse(self.is_pointer(), "insensitive button should keep the default cursor")
        self.hover(self.button)
        self.assertTrue(self.is_pointer(), "button should show the pointer cursor again")
        self.hover(self.spacer)
        self.assertFalse(self.is_pointer(), "empty space should keep the default cursor")

    def test_entry_text_window_keeps_its_own_cursor(self):
        self.hover(self.entry)
        text_cursors = []

        def walk(window):
            for child in window.get_children():
                cursor = child.get_cursor()
                if cursor is not None:
                    text_cursors.append(cursor)
                walk(child)

        walk(self.win.get_window())
        self.assertTrue(text_cursors, "entry should have a text window cursor")
        self.assertFalse(any(c == self.pointer for c in text_cursors),
                         "entry windows must not be given the pointer cursor")


def bar_source():
    return Path(BAR_PY).read_text(encoding="utf-8")


class BarAndDisplaysSourceTests(unittest.TestCase):
    def test_bar_cards_and_tray_items_opt_in(self):
        src = bar_source()
        card = src.index("card_ev = Gtk.EventBox()")
        self.assertIn("set_pointer_cursor(card_ev)", src[card:card + 400])
        tray = src.index('ev.get_style_context().add_class("demiarch-tray-item")')
        self.assertIn("set_pointer_cursor(ev)", src[tray:tray + 400])

    def test_displays_canvas_opts_in(self):
        src = Path(HYPR, "displays.py").read_text(encoding="utf-8")
        start = src.index("class MonitorCanvas(Gtk.DrawingArea):")
        end = src.index("def _compute_rects", start)
        self.assertIn("dg.set_pointer_cursor(self)", src[start:end])


@unittest.skipIf(GTK is None, "GTK display not available")
class BarPointerCursorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import demiarch_gtk as dg
        cls.dg = dg
        cls.bar = load_module("demiarch_bar_533", BAR_PY)
        GTK.main = lambda: None
        cls.bar.record_last_action = lambda *a, **k: None
        cls.bar.run_bar_daemon()
        apps = [o for o in gc.get_objects() if type(o).__name__ == "DemiArchBarApp"]
        assert apps, "bar app was not created"
        cls.app = apps[0]
        cls.top_w, cls.bot_w = next(iter(cls.app.windows_by_monitor.pairs()))
        # Under Xvfb the layer-shell bars fall back to plain windows stacked at 0,0.
        cls.bot_w.move(0, 300)
        pump(0.3)

    def marked(self, widget):
        return widget.get_style_context().has_class(self.dg.POINTER_CURSOR_CLASS)

    def test_bar_windows_tracked_and_buttons_are_pointer(self):
        for win in (self.top_w, self.bot_w):
            self.assertTrue(getattr(win, "_demiarch_pointer_cursor_installed", False))
        top = self.top_w._widgets
        bot = self.bot_w._widgets
        for button in (top["settings"], top["date"], top["time"], bot["apps_btn"], bot["mode"],
                       bot["audio"], bot["network"], bot["bluetooth"], bot["notifications"]):
            child = button.get_child() or button
            self.assertEqual(self.dg.pointer_cursor_target(child), "pointer")

    def test_bar_title_card_keeps_default(self):
        title = self.top_w._widgets["title"]
        self.assertIsNone(self.dg.pointer_cursor_target(title))

    def test_taskbar_cards_opt_in(self):
        app = self.app
        app.hypr.clients = [
            {"address": "0x533a", "at": [10, 60], "size": [400, 300], "workspace": {"id": 1},
             "class": "kitty", "title": "kitty", "mapped": True, "monitor": 0},
        ]
        app._rebuild_workspaces()
        pump(0.3)
        cards = getattr(self.bot_w, "_card_widgets", {})
        self.assertTrue(cards, "no taskbar card was built")
        for _ws, card in cards.values():
            self.assertTrue(self.marked(card))
            self.assertEqual(self.dg.pointer_cursor_target(card), "pointer")
        for group in getattr(self.bot_w, "_ws_widgets", {}).values():
            for child in group.inner.get_children():
                if isinstance(child, GTK.Button):
                    self.assertEqual(self.dg.pointer_cursor_target(child), "pointer")

    def test_tray_items_opt_in(self):
        app = self.app
        items = getattr(app, "sni_items", None)
        if items is None:
            self.skipTest("bar has no sni_items store")
        items["item533"] = {"id": "item533", "title": "Tray", "tooltip": "Tray",
                            "status": "Active", "icon_name": "dialog-information"}
        app._rebuild_tray()
        pump(0.3)
        tray_box = self.bot_w._widgets["tray_box"]
        tray_items = [c for c in tray_box.get_children()
                      if c.get_style_context().has_class("demiarch-tray-item")]
        self.assertTrue(tray_items, "no tray item was built")
        for item in tray_items:
            self.assertTrue(self.marked(item))
            self.assertEqual(self.dg.pointer_cursor_target(item), "pointer")

    @unittest.skipIf(not HAVE_XDOTOOL, "xdotool not available")
    def test_live_bar_button_shows_pointer(self):
        button = self.bot_w._widgets["mode"]
        pointer = self.dg._pointer_cursor(self.bot_w.get_display(), "pointer")
        tx, ty = button.translate_coordinates(self.bot_w, 0, 0)
        alloc = button.get_allocation()
        px, py = self.bot_w.get_position()
        x = int(px + tx + alloc.width / 2)
        y = int(py + ty + alloc.height / 2)
        subprocess.run(["xdotool", "mousemove", str(x), str(y)], check=False)
        pump(0.2)
        subprocess.run(["xdotool", "mousemove", str(x + 1), str(y)], check=False)
        pump(0.25)
        self.assertEqual(self.bot_w.get_window().get_cursor(), pointer)
        # Gap between the left pill and the center workspace pills is not a control.
        subprocess.run(["xdotool", "mousemove", str(px + self.bot_w.get_size()[0] - 1),
                        str(py + 2)], check=False)
        pump(0.25)


if __name__ == "__main__":
    unittest.main(verbosity=2)
