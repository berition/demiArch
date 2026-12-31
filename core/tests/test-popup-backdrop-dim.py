#!/usr/bin/env python3
"""Popup background dim: monitor selection, lifetime, settings, and click dismissal."""
import atexit
import importlib.machinery
import importlib.util
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

TESTS = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.normpath(os.path.join(TESTS, "..", "desktops", "shared", "hypr"))
sys.path.insert(0, HYPR)
sys.dont_write_bytecode = True

if "--child" not in sys.argv:
    _tmp = tempfile.mkdtemp(prefix="demiarch-popup-dim-")
    atexit.register(shutil.rmtree, _tmp, ignore_errors=True)
    HOME = _tmp
else:
    HOME = os.environ["HOME"]

for key, sub in (("HOME", ""), ("XDG_CONFIG_HOME", ".config"),
                 ("XDG_STATE_HOME", ".local/state"), ("XDG_CACHE_HOME", ".cache"),
                 ("XDG_DATA_HOME", ".local/share"), ("XDG_RUNTIME_DIR", "run")):
    path = os.path.join(HOME, sub) if sub else HOME
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.environ[key] = path
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
os.environ.pop("WAYLAND_DISPLAY", None)
os.environ["GDK_BACKEND"] = "x11"

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk
import demiarch_gtk as dg

GTK = bool(Gtk.init_check()[0])


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


class LayerShell:
    class Layer:
        TOP = "top"
        BOTTOM = "bottom"
        OVERLAY = "overlay"

    class KeyboardMode:
        NONE = "none"
        EXCLUSIVE = "exclusive"

    class Edge:
        TOP = "top"
        BOTTOM = "bottom"
        LEFT = "left"
        RIGHT = "right"

    def __init__(self):
        self.monitors = {}

    def is_supported(self):
        return True

    def set_monitor(self, window, monitor):
        self.monitors[id(window)] = monitor

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


BAR_CONFIG = os.path.join(HOME, ".config", "demiarch", "bar.json")
COLORS = os.path.join(HOME, ".config", "waybar", "colors.css")


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


def pump():
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)


def monitor(x):
    return SimpleNamespace(get_geometry=lambda: SimpleNamespace(x=x, y=0, width=1920, height=1080))


class Surface:
    def __init__(self, *args, **kwargs):
        self.signals = {}
        self.child = None
        self.visible = False
        self.destroyed = False

    def __getattr__(self, name):
        return lambda *args, **kwargs: None

    def get_screen(self):
        return self

    def get_rgba_visual(self):
        return None

    def add(self, child):
        self.child = child

    def add_events(self, *_):
        pass

    def connect(self, name, callback, *args):
        self.signals[name] = callback

    def show_all(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def destroy(self):
        self.visible = False
        self.destroyed = True


class Recorder:
    def __init__(self):
        self.color = None

    def set_operator(self, *_):
        pass

    def set_source_rgba(self, *color):
        self.color = color

    def paint(self):
        pass


def painted(window):
    handler = window.child.signals.get("draw")
    if handler is None:
        return (0.0, 0.0, 0.0, 0.0)
    cr = Recorder()
    handler(window.child, cr)
    return cr.color


def xid(window):
    # GdkX11 is needed to obtain the X server window id.
    gi.require_version("GdkX11", "3.0")
    from gi.repository import GdkX11  # noqa: F401
    return window.get_window().get_xid()


def x_exists(number):
    proc = subprocess.run(["xwininfo", "-id", str(number)], capture_output=True, text=True)
    return proc.returncode == 0


@unittest.skipUnless(GTK, "GTK3 display required")
class PopupDimTests(unittest.TestCase):
    def setUp(self):
        for path in (BAR_CONFIG, COLORS):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
        os.makedirs(os.path.dirname(COLORS), exist_ok=True)
        with open(COLORS, "w", encoding="utf-8") as fh:
            fh.write("@define-color surface #204060;\n")
        self.left, self.right = monitor(0), monitor(1920)
        self.display = mock.Mock()
        self.display.get_n_monitors.return_value = 2
        self.display.get_monitor.side_effect = lambda i: [self.left, self.right][i]
        self.gdk = mock.Mock()
        self.gdk.Display.get_default.return_value = self.display
        self.gtk = mock.Mock()
        self.gtk.Window.side_effect = Surface
        self.gtk.DrawingArea.side_effect = Surface
        self.hypr = [
            {"name": "DP-1", "x": 0, "y": 0, "width": 1920, "height": 1080,
             "scale": 1, "focused": True, "reserved": [0, 0, 0, 0]},
            {"name": "DP-2", "x": 1920, "y": 0, "width": 2880, "height": 1620,
             "scale": 1.5, "focused": False, "reserved": [0, 0, 0, 0]},
        ]
        self.queries = []

    def query(self, args, **kwargs):
        self.queries.append(args)
        if args == ["monitors"]:
            return self.hypr
        if args == ["cursorpos"]:
            return {"x": 2100, "y": 300}
        return None

    def fake_two(self):
        from contextlib import ExitStack
        stack = ExitStack()
        self.ls = LayerShell()
        stack.enter_context(mock.patch.object(dg, "_layer_shell", return_value=self.ls))
        stack.enter_context(mock.patch.object(dg, "Gtk", self.gtk))
        stack.enter_context(mock.patch.object(dg, "Gdk", self.gdk))
        stack.enter_context(mock.patch.object(dg, "hyprctl_json", side_effect=self.query))
        stack.enter_context(mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test"}))
        return stack

    def bar(self, *args, check=True):
        return subprocess.run(["bash", os.path.join(HYPR, "bar.sh"), *args],
                              env=os.environ.copy(), capture_output=True, text=True,
                              timeout=30, check=check)

    def test_only_popup_monitor_is_dimmed(self):
        clicks = []
        with self.fake_two():
            bd = dg._PanelBackdrop(lambda: clicks.append(True), floating=True)
            bd.show()
            first, second = bd.windows
            self.assertEqual(painted(first), (0, 0, 0, 0))
            color = painted(second)
            expected = (32 / 255 * 0.5, 64 / 255 * 0.5, 96 / 255 * 0.5, 0.20)
            for actual, want in zip(color, expected):
                self.assertAlmostEqual(actual, want)

            # The monitor cached by the popup avoids additional compositor queries.
            self.queries.clear()
            cached = dg._PanelBackdrop(lambda: None, floating=True, source=self.hypr[0])
            self.assertGreater(painted(cached.windows[0])[3], 0)
            self.assertEqual(painted(cached.windows[1])[3], 0)
            self.assertEqual(self.queries, [])

            # Clicking the transparent backdrop on the other monitor still dismisses.
            first.signals["button-press-event"](first, None)
            self.assertEqual(clicks, [True])

            # Power/Settings/Updates menus already get dim_around from rules.lua (menu-backdrop-dim),
            # so _MenuBackdrop stays transparent to avoid double-dimming (#691).
            menu = load("demiarch_menu_dim_test", "demiarch_menu.py")
            fake_menu_gtk = self.gtk
            MenuBackdrop = menu._define_menu_backdrop(dg, self.gdk, fake_menu_gtk)
            md = MenuBackdrop(lambda: None, monitor=self.right)
            self.assertTrue(all(painted(w)[3] == 0 for w in md.windows))

            # The app launcher keeps its own existing backdrop behavior.
            launcher = dg._PanelBackdrop(lambda: None)
            self.assertTrue(all(painted(w)[3] == 0 for w in launcher.windows))
            for item in (bd, cached, md, launcher):
                item.destroy()

    def test_setting_round_trip_and_disabled_click_outside(self):
        self.assertEqual(self.bar("get", "popup_dim").stdout.strip(), "True")
        self.assertEqual(float(self.bar("get", "popup_dim_opacity").stdout), 0.20)
        self.bar("set", "popup_dim_opacity", "0.25")
        self.assertEqual(float(self.bar("get", "popup_dim_opacity").stdout), 0.25)
        self.assertAlmostEqual(dg.popup_dim_color()[3], 0.25)

        bad = self.bar("set", "popup_dim_opacity", "1.5", check=False)
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(float(self.bar("get", "popup_dim_opacity").stdout), 0.25)

        self.bar("set", "popup_dim", "off")
        self.assertEqual(json.loads(self.bar("get", "popup_dim", "--json").stdout), {"popup_dim": False})
        clicks = []
        with self.fake_two():
            bd = dg._PanelBackdrop(lambda: clicks.append("closed"), floating=True)
            bd.show()
            self.assertEqual(len(bd.windows), 2)
            for window in bd.windows:
                self.assertTrue(window.visible)
                self.assertEqual(painted(window)[3], 0)
            window = bd.windows[0]
            window.signals["button-press-event"](window, None)
            self.assertEqual(clicks, ["closed"])
            menu = load("demiarch_menu_dim_off_test", "demiarch_menu.py")
            md = menu._define_menu_backdrop(dg, self.gdk, self.gtk)(lambda: clicks.append("menu"))
            self.assertTrue(all(painted(w)[3] == 0 for w in md.windows))
            md.windows[0].signals["button-press-event"]()
            self.assertEqual(clicks, ["closed", "menu"])

        self.bar("set", "popup_dim", "on")
        self.assertEqual(self.bar("get", "popup_dim").stdout.strip(), "True")
        self.assertAlmostEqual(dg.popup_dim_color()[3], 0.25)

    def test_closing_popup_removes_backdrop(self):
        dg.init()
        with mock.patch.object(dg, "_layer_shell", return_value=LayerShell()), \
             mock.patch.object(Gtk, "main_quit"):
            win = dg.CornerPanelWindow("Dim close test", width=440, height=320,
                                       anchor="southeast", app_id="bluetooth")
            win.show_all()
            pump()
            backdrop = win._backdrop
            self.assertIsNotNone(backdrop)
            surfaces = list(backdrop.windows)
            self.assertTrue(surfaces)
            self.assertTrue(all(w.get_visible() for w in surfaces))
            ids = [xid(w) for w in surfaces]
            self.assertTrue(all(x_exists(i) for i in ids))
            win.destroy()
            pump()
            self.assertIsNone(win._backdrop)
            self.assertEqual(backdrop.windows, [])
            self.assertFalse(any(x_exists(i) for i in ids))

    def test_killed_popup_process_removes_backdrop(self):
        child = subprocess.Popen([sys.executable, os.path.realpath(__file__), "--child"],
                                 env=os.environ.copy(), stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        pidfd = None
        try:
            pidfd = os.pidfd_open(child.pid)
            ready, _, _ = select.select([child.stdout], [], [], 15)
            self.assertTrue(ready, "popup process did not report its backdrop")
            line = child.stdout.readline()
            self.assertTrue(line.startswith("DIM "), line)
            ids = json.loads(line[4:])
            self.assertTrue(ids)
            self.assertTrue(all(x_exists(i) for i in ids))
            os.kill(child.pid, signal.SIGKILL)
            ready, _, _ = select.select([pidfd], [], [], 5)
            self.assertTrue(ready, "popup process did not exit after SIGKILL")
            self.assertEqual(child.wait(timeout=5), -signal.SIGKILL)
            # The display server removes the surfaces when it sees the closed connection.
            deadline = time.monotonic() + 5
            while any(x_exists(i) for i in ids) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(any(x_exists(i) for i in ids))
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            if pidfd is not None:
                os.close(pidfd)
            child.stdout.close()
            child.stderr.close()


    def test_backdrop_waits_for_reveal_and_is_removed_on_cancel(self):
        dg.init()
        cp = load("calendar_panel_dim_reveal", "calendar-panel.py")
        with mock.patch.object(dg, "_layer_shell", return_value=LayerShell()),              mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-dim"}):
            # Corner popup: backdrop is pre-mapped at opacity 0 (invisible & non-interactive)
            # during placement so both surfaces reveal in the same frame (#691).
            win = dg.CornerPanelWindow("Dim reveal", width=440, height=320,
                                       anchor="southeast", app_id="sound")
            placer = win._placer
            self.assertIsNotNone(placer)
            placer.schedule = lambda initial=False: None
            placer._active = True
            placer._hidden_for_placement = True
            win.set_opacity(0.0)
            win.show_all()
            pump()
            self.assertIsNotNone(win._backdrop, "corner backdrop must pre-map hidden before reveal")
            self.assertTrue(win._backdrop._hidden)
            self.assertTrue(all(w.get_opacity() == 0.0 for w in win._backdrop.windows))
            self.assertFalse(win._backdrop._clicked())
            self.assertTrue(placer._reveal_window(force=True) is False)
            pump()
            self.assertFalse(win._backdrop._hidden)
            self.assertTrue(all(w.get_visible() for w in win._backdrop.windows))
            win.destroy()
            pump()
            self.assertIsNone(win._backdrop)

            # Corner popup cancelled before reveal: hidden backdrop is destroyed cleanly.
            win = dg.CornerPanelWindow("Dim cancel", width=440, height=320,
                                       anchor="southeast", app_id="sound")
            placer = win._placer
            placer.schedule = lambda initial=False: None
            placer._active = True
            placer._hidden_for_placement = True
            win.set_opacity(0.0)
            win.show_all()
            pump()
            backdrop = win._backdrop
            self.assertIsNotNone(backdrop)
            self.assertTrue(all(w.get_opacity() == 0.0 for w in backdrop.windows))
            win.destroy()
            pump()
            self.assertIsNone(win._backdrop)
            self.assertEqual(backdrop.windows, [])
            self.assertFalse(placer._active)
            placer._reveal_window(force=True)
            pump()
            self.assertIsNone(win._backdrop, "cancelled corner popup showed a backdrop")

            # Calendar: same pre-map at opacity 0, and shutdown() before reveal cleans up.
            panel = cp.CalendarPanel(dg, Gtk, __import__("gi").repository.GLib, Gdk)
            placer = panel._placer
            placer.schedule = lambda initial=False: None
            placer._active = True
            placer._hidden_for_placement = True
            panel.win.set_opacity(0.0)
            panel.show()
            pump()
            self.assertIsNotNone(panel._backdrop, "calendar backdrop must pre-map hidden before reveal")
            self.assertTrue(panel._backdrop._hidden)
            self.assertTrue(all(w.get_opacity() == 0.0 for w in panel._backdrop.windows))
            placer._reveal_window(force=True)
            pump()
            self.assertFalse(panel._backdrop._hidden)
            self.assertTrue(all(w.get_visible() for w in panel._backdrop.windows))
            backdrop = panel._backdrop
            panel.shutdown()
            pump()
            self.assertIsNone(panel._backdrop)
            self.assertEqual(backdrop.windows, [])

            panel = cp.CalendarPanel(dg, Gtk, __import__("gi").repository.GLib, Gdk)
            placer = panel._placer
            placer.schedule = lambda initial=False: None
            placer._active = True
            placer._hidden_for_placement = True
            panel.win.set_opacity(0.0)
            panel.show()
            pump()
            backdrop = panel._backdrop
            self.assertIsNotNone(backdrop)
            self.assertTrue(all(w.get_opacity() == 0.0 for w in backdrop.windows))
            panel.shutdown()
            pump()
            self.assertIsNone(panel._backdrop)
            self.assertEqual(backdrop.windows, [])
            placer._reveal_window(force=True)
            pump()
            self.assertIsNone(panel._backdrop, "cancelled calendar showed a backdrop")

    def test_dim_follows_popup_open_and_close_animation(self):
        from contextlib import ExitStack
        dg.init()
        cp = load("calendar_panel_dim_fade", "calendar-panel.py")
        for kind in ("corner", "calendar"):
            for enabled in (True, False):
                with self.subTest(kind=kind, popup_anim=enabled), ExitStack() as stack:
                    stack.enter_context(mock.patch.object(dg, "_layer_shell", return_value=LayerShell()))
                    stack.enter_context(mock.patch.object(Gtk, "main_quit"))
                    stack.enter_context(mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "test-dim"}))
                    stack.enter_context(mock.patch.object(dg, "_popup_anim_enabled_cache", enabled))
                    write_json(BAR_CONFIG, {"popup_anim": enabled})
                    if kind == "corner":
                        panel = dg.CornerPanelWindow("Dim fade", width=440, height=320,
                                                     anchor="southeast", app_id="sound")
                        win = panel
                    else:
                        panel = cp.CalendarPanel(dg, Gtk, __import__("gi").repository.GLib, Gdk)
                        win = panel.win
                    destroyed = []
                    win.connect("destroy", lambda *_: destroyed.append(True))
                    try:
                        placer = panel._placer
                        placer.schedule = lambda initial=False: None
                        placer._active = True
                        placer._hidden_for_placement = True
                        panel.show_all() if kind == "corner" else panel.show()
                        placer._reveal_window(force=True)
                        backdrop = panel._backdrop
                        self.assertIsNotNone(backdrop)
                        if not enabled:
                            self.assertIsNone(getattr(win, "_popup_opacity_anim", None))
                            self.assertTrue(all(w.get_opacity() == 1.0 for w in backdrop.windows))
                            self.assertEqual(win.get_opacity(), 1.0)
                            self.assertFalse(panel._on_delete_event())
                            win.destroy()
                            self.assertEqual(backdrop.windows, [])
                            continue

                        dim = win._popup_dim_window
                        self.assertIn(dim, backdrop.windows)
                        opening = win._popup_opacity_anim
                        self.assertEqual(opening.targets, [win, dim])
                        self.assertEqual(dim.get_opacity(), 0.0)
                        opening._apply(0.4)
                        self.assertAlmostEqual(win.get_opacity(), 0.4, places=2)
                        self.assertAlmostEqual(dim.get_opacity(), 0.4, places=2)

                        # Closing midway starts both surfaces at the same opacity.
                        self.assertTrue(panel._on_delete_event())
                        closing = win._popup_opacity_anim
                        self.assertIsNot(closing, opening)
                        self.assertEqual(closing.targets, [win, dim])
                        self.assertAlmostEqual(dim.get_opacity(), 0.4, places=2)
                        closing._apply(0.2)
                        self.assertAlmostEqual(win.get_opacity(), 0.2, places=2)
                        self.assertAlmostEqual(dim.get_opacity(), 0.2, places=2)
                        self.assertTrue(all(w.get_visible() for w in backdrop.windows))
                        closing._started_at -= 1.0
                        closing._tick()
                        self.assertTrue(destroyed)
                        self.assertEqual(backdrop.windows, [])
                        self.assertNotIn(dim, closing.targets)
                    finally:
                        if not destroyed:
                            if kind == "calendar":
                                panel.shutdown()
                            else:
                                win.destroy()
                        pump()

    def test_tray_backdrop_uses_same_tint_and_setting(self):
        import ast
        bar = load("demiarch_bar_dim_test", "demiarch-bar.py")
        with open(os.path.join(HYPR, "demiarch-bar.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        node = next(n for n in ast.walk(tree)
                    if isinstance(n, ast.ClassDef) and n.name == "TrayMenuBackdrop")
        clicks = []
        layer = LayerShell()
        layer.is_supported = lambda: False
        host = SimpleNamespace(close_tray_menu=lambda: clicks.append(True))
        scope = dict(vars(bar))
        scope.update(Gtk=Gtk, Gdk=Gdk, GtkLayerShell=layer)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])),
                     "demiarch-bar.py", "exec"), scope)
        Tray = scope["TrayMenuBackdrop"]
        for enabled in (True, False):
            write_json(BAR_CONFIG, {"popup_dim": enabled, "popup_dim_opacity": 0.15})
            tray = Tray(host, None)
            cr = Recorder()
            tray._on_draw(tray, cr)
            if enabled:
                self.assertAlmostEqual(cr.color[3], 0.15)
            else:
                self.assertEqual(cr.color[3], 0)
            tray._on_click()
            tray.destroy()
        self.assertEqual(len(clicks), 2)

    def test_placement_waits_for_premapped_backdrop(self):
        fake_win = SimpleNamespace(get_mapped=lambda: True, connect=lambda *_: None)
        fake_dim = SimpleNamespace(get_mapped=lambda: False)
        fake_win._popup_dim_window = fake_dim
        placer = dg.FloatingPopupPlacer(fake_win, "southeast", "org.demiarch.panel.southeast")
        placer._content_ready = True
        self.assertFalse(placer._placement_confirmed())

    def test_swaync_control_center_dim_and_settings(self):
        swaync_css_path = os.path.normpath(os.path.join(HYPR, "..", "swaync", "style.css"))
        with open(swaync_css_path, encoding="utf-8") as fh:
            css = fh.read()
        self.assertIn("blankwindow,", css)
        self.assertIn(".blank-window", css)
        self.assertIn("alpha(shade(@surface, 0.5), 0.20)", css)
        # Toast notifications remain transparent.
        notif_block = css[css.index("notificationwindow"):css.index("}", css.index("notificationwindow")) + 1]
        self.assertIn("background: transparent;", notif_block)
        self.assertNotIn("blankwindow", notif_block)
        # Verify GTK3 CSS parser accepts the dim expression.
        provider = Gtk.CssProvider()
        provider.load_from_data(
            b"@define-color surface #131318; blankwindow, .blank-window { background: alpha(shade(@surface, 0.5), 0.20); }"
        )
        # Verify notification-clearance.py reflects bar.json popup_dim settings.
        nc = load("notification_clearance_dim_test", "notification-clearance.py")
        write_json(BAR_CONFIG, {"popup_dim": True, "popup_dim_opacity": 0.20})
        self.assertEqual(nc.popup_dim_css(), "")
        write_json(BAR_CONFIG, {"popup_dim": False, "popup_dim_opacity": 0.20})
        self.assertIn("background: transparent;", nc.popup_dim_css())
        write_json(BAR_CONFIG, {"popup_dim": True, "popup_dim_opacity": 0.35})
        self.assertIn("0.3500", nc.popup_dim_css())
        # bar.sh set updates demiarch-panel-offset.css for swaync.
        offset_file = os.path.join(HOME, ".config", "swaync", "demiarch-panel-offset.css")
        self.bar("set", "popup_dim", "off")
        with open(offset_file, encoding="utf-8") as fh:
            self.assertIn("background: transparent;", fh.read())
        self.bar("set", "popup_dim", "on")
        self.bar("set", "popup_dim_opacity", "0.20")

    def test_updates_menu_right_click_toggles_closed(self):
        dg.init()
        menu = load("demiarch_menu_rclick_test", "demiarch_menu.py")
        cache = menu._ensure_gtk()
        MenuWindow = cache["MenuWindow"]
        items = [{"id": "releases", "label": "Releases"}, {"id": "channel", "label": "Update channel"}]
        with mock.patch.object(dg, "_layer_shell", return_value=LayerShell()):
            # Non-search menu (like Updates) closes on right-click (button 3).
            win = MenuWindow(items, menu_id="updates", title="Updates", anchor="southeast",
                             width=260, searchable=False, on_finish=lambda *_: None)
            try:
                self.assertFalse(win._on_button_press(win, SimpleNamespace(button=1)))
                self.assertFalse(win.cancelled)
                self.assertTrue(win._on_button_press(win, SimpleNamespace(button=3)))
                self.assertTrue(win.cancelled)
            finally:
                win.destroy()
                pump()
            # Search-enabled menu (like Settings) does not swallow right-click.
            win2 = MenuWindow(items, menu_id="settings", title="Settings", anchor="northwest",
                              width=420, searchable=True, on_finish=lambda *_: None)
            try:
                self.assertFalse(win2._on_button_press(win2, SimpleNamespace(button=3)))
                self.assertFalse(win2.cancelled)
            finally:
                win2.destroy()
                pump()

    def test_power_settings_menu_single_dim_level(self):
        rules_path = os.path.join(HYPR, "rules.lua")
        with open(rules_path, encoding="utf-8") as fh:
            rules = fh.read()
        self.assertIn('name = "menu-backdrop-dim"', rules)
        self.assertIn('namespace = "^demiarch-menu-backdrop$"', rules)
        self.assertIn('namespace = "^demiarch-tray-menu-backdrop$"', rules)
        self.assertNotIn("demiarch-(tray-menu|menu)-backdrop", rules)
        with self.fake_two():
            menu = load("demiarch_menu_single_dim_test", "demiarch_menu.py")
            md = menu._define_menu_backdrop(dg, self.gdk, self.gtk)(lambda: None, monitor=self.right)
            self.assertTrue(all(painted(w)[3] == 0 for w in md.windows))
            md.destroy()


def child():
    dg.init()
    layer = LayerShell()
    with mock.patch.object(dg, "_layer_shell", return_value=layer):
        win = dg.CornerPanelWindow("Dim crash test", width=440, height=320,
                                   anchor="southeast", app_id="bluetooth")
        win.show_all()
        pump()
        ids = [xid(w) for w in win._backdrop.windows]
        Gdk.flush() if hasattr(Gdk, "flush") else None
        win.get_display().sync()
        print("DIM " + json.dumps(ids), flush=True)
        Gtk.main()


if __name__ == "__main__":
    if "--child" in sys.argv:
        child()
    else:
        unittest.main(verbosity=2)
