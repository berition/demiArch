#!/usr/bin/env python3
"""Tests for the shared panel sort button (panel_sort.py, demiArch #603).

Covers the saved per-panel choice, usage recording, the three orders, and, under a
display, the sort button in the app launcher and the Settings Hub menu.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
HYPR_DIR = os.path.join(REPO_ROOT, "core", "desktops", "shared", "hypr")


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HYPR_DIR, filename))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ps = _load("panel_sort", "panel_sort.py")


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "state", "panel-sort.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_is_alphabetical(self):
        self.assertEqual(ps.load_sort("launcher", self.path), "alphabetical")

    def test_choice_is_saved_per_panel(self):
        ps.save_sort("launcher", "most-used", self.path)
        ps.save_sort("settings", "most-recent", self.path)
        self.assertEqual(ps.load_sort("launcher", self.path), "most-used")
        self.assertEqual(ps.load_sort("settings", self.path), "most-recent")
        ps.save_sort("launcher", "alphabetical", self.path)
        self.assertEqual(ps.load_sort("settings", self.path), "most-recent")

    def test_unknown_saved_mode_falls_back(self):
        ps.save_sort("launcher", "bogus", self.path)
        self.assertEqual(ps.load_sort("launcher", self.path), "alphabetical")

    def test_corrupt_state_is_ignored(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        self.assertEqual(ps.load_sort("launcher", self.path), "alphabetical")
        self.assertTrue(ps.record_use("launcher", "a.desktop", self.path))
        self.assertEqual(ps.load_usage("launcher", self.path)["a.desktop"]["count"], 1)

    def test_usage_is_counted_per_panel(self):
        ps.record_use("launcher", "a.desktop", self.path, now=10)
        ps.record_use("launcher", "a.desktop", self.path, now=20)
        ps.record_use("settings", "a.desktop", self.path, now=30)
        launcher = ps.load_usage("launcher", self.path)
        self.assertEqual(launcher["a.desktop"], {"count": 2, "last": 20.0})
        self.assertEqual(ps.load_usage("settings", self.path)["a.desktop"]["count"], 1)

    def test_state_path_follows_xdg_state_home(self):
        old = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = "/tmp/example-state"
        try:
            self.assertEqual(ps.state_path(), "/tmp/example-state/demiarch/panel-sort.json")
        finally:
            if old is None:
                del os.environ["XDG_STATE_HOME"]
            else:
                os.environ["XDG_STATE_HOME"] = old


class OrderTests(unittest.TestCase):
    items = [("b", "Beta"), ("a", "alpha"), ("c", "Gamma"), ("d", "Delta")]
    usage = {
        "c": {"count": 5, "last": 100.0},
        "a": {"count": 2, "last": 300.0},
        "b": {"count": 2, "last": 200.0},
    }

    def order(self, mode):
        out = ps.sort_items(self.items, mode, self.usage, lambda it: it[0], lambda it: it[1])
        return [it[0] for it in out]

    def test_alphabetical_ignores_case(self):
        self.assertEqual(self.order("alphabetical"), ["a", "b", "d", "c"])

    def test_most_used_then_name(self):
        # Gamma 5, alpha and Beta 2 (name order), Delta never used.
        self.assertEqual(self.order("most-used"), ["c", "a", "b", "d"])

    def test_most_recent_then_name(self):
        self.assertEqual(self.order("most-recent"), ["a", "b", "c", "d"])


class ProfileLinkTests(unittest.TestCase):
    def test_both_profiles_link_panel_sort(self):
        for profile in ("floating", "tiling"):
            conf = os.path.join(REPO_ROOT, "core", "desktops", profile, "profile.conf")
            with open(conf, encoding="utf-8") as fh:
                self.assertIn("shared/hypr/panel_sort.py:hypr/panel_sort.py", fh.read(), profile)


def _have_display():
    if not os.environ.get("DISPLAY"):
        return False
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return Gtk.init_check()[0]
    except Exception:
        return False


@unittest.skipUnless(_have_display(), "needs a display and GTK3")
class WidgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_state = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self.tmp.name
        if HYPR_DIR not in sys.path:
            sys.path.insert(0, HYPR_DIR)

    def tearDown(self):
        if self.old_state is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = self.old_state
        self.tmp.cleanup()

    def test_button_offers_three_options_and_saves_choice(self):
        changes = []
        btn = ps.make_sort_button("launcher", changes.append)
        self.assertEqual(list(btn.sort_radios), ["alphabetical", "most-used", "most-recent"])
        self.assertTrue(btn.sort_radios["alphabetical"].get_active())
        btn.sort_radios["most-used"].set_active(True)
        self.assertEqual(changes, ["most-used"])
        self.assertEqual(ps.load_sort("launcher"), "most-used")
        self.assertEqual(ps.load_sort("settings"), "alphabetical")

    def _hub_items(self):
        return [
            {"id": "zeta", "label": "Zeta"},
            {"id": "alpha", "label": "Alpha"},
            {"id": "mid", "label": "Middle"},
        ]

    def _labels(self, win):
        return [it["label"] for it in win.visible_items]

    def test_settings_hub_sorts_full_list_and_typed_search(self):
        menu = _load("demiarch_menu_sort_test", "demiarch_menu.py")
        cache = menu._ensure_gtk()
        MenuWindow = cache["MenuWindow"]
        ps.record_use("settings", "mid")
        ps.save_sort("settings", "most-used")
        win = MenuWindow(items=self._hub_items(), title="Settings", searchable=True, menu_id="settings")
        try:
            self.assertIsNotNone(win.sort_button)
            self.assertEqual(self._labels(win), ["Middle", "Alpha", "Zeta"])
            win.sort_button.sort_radios["alphabetical"].set_active(True)
            self.assertEqual(self._labels(win), ["Alpha", "Middle", "Zeta"])
            win.sort_button.sort_radios["most-recent"].set_active(True)
            self.assertEqual(self._labels(win), ["Middle", "Alpha", "Zeta"])
            # The hub filters without ranking, so a typed search keeps the chosen sort.
            ps.record_use("settings", "zeta")
            win.search_entry.set_text("e")
            self.assertEqual(self._labels(win), ["Zeta", "Middle"])
            win.sort_button.sort_radios["alphabetical"].set_active(True)
            self.assertEqual(self._labels(win), ["Middle", "Zeta"])
            win.sort_button.sort_radios["most-used"].set_active(True)
            self.assertEqual(self._labels(win), ["Middle", "Zeta"])
            for mode, expected in (
                ("alphabetical", ["Alpha", "Zeta"]),
                ("most-used", ["Zeta", "Alpha"]),
                ("most-recent", ["Zeta", "Alpha"]),
            ):
                win.search_entry.set_text("")
                win.sort_button.sort_radios[mode].set_active(True)
                win.search_entry.set_text("a")
                self.assertEqual(self._labels(win), expected)
        finally:
            win.destroy()
        # The choice is remembered the next time the hub opens.
        win = MenuWindow(items=self._hub_items(), title="Settings", searchable=True, menu_id="settings")
        try:
            self.assertEqual(win.sort_button.sort_mode, "most-recent")
        finally:
            win.destroy()

    def test_other_menus_have_no_sort_button(self):
        menu = _load("demiarch_menu_sort_test", "demiarch_menu.py")
        MenuWindow = menu._ensure_gtk()["MenuWindow"]
        win = MenuWindow(items=self._hub_items(), title="Power", searchable=True, menu_id="power")
        try:
            self.assertIsNone(win.sort_button)
            self.assertEqual(self._labels(win), ["Zeta", "Alpha", "Middle"])
            win.search_entry.set_text("a")
            self.assertEqual(self._labels(win), ["Zeta", "Alpha"])
        finally:
            win.destroy()

    def test_launcher_sorts_full_list_but_ranks_typed_search(self):
        launcher = _load("app_launcher_sort_test", "app-launcher.py")
        apps = [
            launcher.DesktopApp(desktop_id="zeta.desktop", name="Zeta Editor", exec_raw="zeta"),
            launcher.DesktopApp(desktop_id="alpha.desktop", name="Alpha", exec_raw="alpha"),
            launcher.DesktopApp(desktop_id="code.desktop", name="Code", exec_raw="code"),
            launcher.DesktopApp(desktop_id="barcode.desktop", name="Barcode", exec_raw="barcode"),
        ]
        ps.record_use("launcher", "zeta.desktop")
        ps.save_sort("launcher", "most-used")
        win = launcher.create_launcher_window(anchor="center", apps=apps)
        try:
            self.assertIsNotNone(win.sort_button)
            win._populate("")
            self.assertEqual([a.name for a in win.filtered_apps], ["Zeta Editor", "Alpha", "Barcode", "Code"])
            win.sort_button.sort_radios["alphabetical"].set_active(True)
            self.assertEqual([a.name for a in win.filtered_apps], ["Alpha", "Barcode", "Code", "Zeta Editor"])
            win.sort_button.sort_radios["most-used"].set_active(True)
            win.entry.set_text("code")
            # Prefix match on the name ranks first even though Zeta Editor was used more.
            self.assertEqual([a.name for a in win.filtered_apps][0], "Code")
            self.assertEqual(sorted(a.name for a in win.filtered_apps), ["Barcode", "Code"])
        finally:
            win.destroy()

    def _pump(self, seconds=0.08):
        from gi.repository import Gtk
        end = time.monotonic() + seconds
        while True:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            if time.monotonic() >= end:
                break
            time.sleep(0.005)

    def _wait_closed(self, popover):
        end = time.monotonic() + 2
        while popover.get_visible() and time.monotonic() < end:
            self._pump(0.01)
        self._pump(0.02)

    def _launcher(self):
        launcher = _load("app_launcher_sort_test", "app-launcher.py")
        launcher.write_pidfile = lambda *a, **k: None
        launcher.clear_pidfile = lambda *a, **k: None
        apps = [
            launcher.DesktopApp(desktop_id="zeta.desktop", name="Zeta", exec_raw="zeta"),
            launcher.DesktopApp(desktop_id="alpha.desktop", name="Alpha", exec_raw="alpha"),
            launcher.DesktopApp(desktop_id="mid.desktop", name="Middle", exec_raw="mid"),
        ]
        return launcher.create_launcher_window(anchor="center", daemon_mode=True, apps=apps)

    def test_popover_keyboard_and_focus_in_both_panels(self):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gdk, Gtk

        class Event:
            def __init__(self, keyval):
                self.keyval = keyval

        for panel in ("launcher", "settings"):
            ps.save_sort(panel, "alphabetical")
            if panel == "launcher":
                win = self._launcher()
                search = win.entry
                win.present_at("center")
            else:
                menu = _load("demiarch_menu_sort_test", "demiarch_menu.py")
                win = menu._ensure_gtk()["MenuWindow"](
                    items=self._hub_items(), title="Settings", searchable=True, menu_id="settings"
                )
                search = win.search_entry
                win.show_all()
            try:
                self._pump()
                activated = []
                destroyed = []
                win.connect("destroy", lambda *_: destroyed.append(True))
                if panel == "launcher":
                    win._launch_selected = lambda: activated.append(True)
                else:
                    win.activate_selected = lambda: activated.append(True)
                button = win.sort_button
                popover = button.get_popover()
                radios = button.sort_radios

                def open_popover():
                    button.clicked()
                    self._pump(0.15)
                    self.assertTrue(popover.get_visible())
                    self.assertTrue(radios[button.sort_mode].is_focus())

                def press(name, route):
                    key = Gdk.keyval_from_name(name)
                    if route == "window":
                        self.assertTrue(win._on_key_press(win, Event(key)))
                    elif route == "x11":
                        proc = subprocess.Popen(["xdotool", "key", name])
                        while proc.poll() is None:
                            self._pump(0.01)
                        self.assertEqual(proc.returncode, 0)
                    else:
                        ev = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
                        ev.keyval = key
                        self.assertTrue(popover.emit("key-press-event", ev))
                    self._pump(0.02)
                    if name in ("Escape", "Return", "KP_Enter"):
                        self._wait_closed(popover)

                routes = ["window", "popover"]
                if shutil.which("xdotool") and os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
                    routes.append("x11")
                for route in routes:
                    with self.subTest(panel=panel, route=route):
                        ps.save_sort(panel, "alphabetical")
                        button.refresh_sort()
                        open_popover()
                        # Escape closes only the popover and leaves the saved choice alone.
                        press("Down", route)
                        self.assertTrue(radios["most-used"].is_focus())
                        self.assertEqual(ps.load_sort(panel), "alphabetical")
                        press("Escape", route)
                        self.assertFalse(popover.get_visible())
                        self.assertTrue(win.get_visible())
                        self.assertEqual(destroyed, [])
                        self.assertTrue(search.is_focus())
                        self.assertEqual(ps.load_sort(panel), "alphabetical")

                        open_popover()
                        press("Down", route)
                        press("Down", route)
                        self.assertTrue(radios["most-recent"].is_focus())
                        press("Up", route)
                        self.assertTrue(radios["most-used"].is_focus())
                        self.assertEqual(ps.load_sort(panel), "alphabetical")
                        press("Return", route)
                        self.assertFalse(popover.get_visible())
                        self.assertEqual(ps.load_sort(panel), "most-used")
                        self.assertTrue(win.get_visible())
                        self.assertEqual(activated, [])
                        self.assertEqual(destroyed, [])
                        self.assertTrue(search.is_focus())

                        # Enter on the current choice closes without launching anything.
                        open_popover()
                        press("KP_Enter", route)
                        self.assertFalse(popover.get_visible())
                        self.assertEqual(ps.load_sort(panel), "most-used")
                        self.assertEqual(activated, [])
                        self.assertTrue(search.is_focus())

                # Dismissing the popover another way, such as clicking outside, also restores search.
                open_popover()
                popover.popdown()
                self._wait_closed(popover)
                self.assertFalse(popover.get_visible())
                self.assertTrue(search.is_focus())

                # Mouse selection restores search as well.
                open_popover()
                radios["most-recent"].set_active(True)
                self._wait_closed(popover)
                self.assertFalse(popover.get_visible())
                self.assertEqual(ps.load_sort(panel), "most-recent")
                self.assertTrue(search.is_focus())

                # Once the popover is closed, Enter acts on the panel again.
                win._on_key_press(win, Event(Gdk.KEY_Return))
                self.assertEqual(activated, [True])
            finally:
                win.destroy()
                self._pump(0.01)

    def test_launcher_reopen_rebuilds_only_when_sort_or_usage_changes(self):
        win = self._launcher()
        try:
            calls = []
            populate = win._populate

            def counted(query):
                calls.append(query)
                populate(query)

            win._populate = counted

            def names():
                return [a.name for a in win.filtered_apps]

            def reopen():
                win.dismiss()
                self._pump(0.03)
                win.present_at("center")
                self._pump(0.03)

            rows = win.listbox.get_children()
            win.present_at("center")
            self.assertEqual(calls, [])
            self.assertEqual(win.listbox.get_children(), rows)
            # Alphabetical order ignores launch history, and other panels do not affect it.
            ps.record_use("launcher", "zeta.desktop")
            ps.save_sort("settings", "most-recent")
            reopen()
            self.assertEqual(calls, [])
            self.assertEqual(win.listbox.get_children(), rows)
            self.assertEqual(names(), ["Alpha", "Middle", "Zeta"])

            ps.save_sort("launcher", "most-used")
            reopen()
            self.assertEqual(calls, [""])
            self.assertEqual(names(), ["Zeta", "Alpha", "Middle"])
            self.assertEqual(win.sort_button.sort_mode, "most-used")

            calls.clear()
            ps.record_use("settings", "alpha.desktop")
            reopen()
            self.assertEqual(calls, [])

            ps.record_use("launcher", "mid.desktop", now=100)
            ps.record_use("launcher", "mid.desktop", now=200)
            reopen()
            self.assertEqual(calls, [""])
            self.assertEqual(names(), ["Middle", "Zeta", "Alpha"])

            ps.save_sort("launcher", "most-recent")
            reopen()
            calls.clear()
            # Zeta was recorded at the current time, later than Middle.
            ps.record_use("launcher", "alpha.desktop", now=100)
            reopen()
            self.assertEqual(calls, [""])
            self.assertEqual(names(), ["Zeta", "Middle", "Alpha"])

            # Clearing a search rebuilds the full list; reopening afterwards can reuse it.
            win.entry.set_text("alpha")
            ps.save_sort("launcher", "alphabetical")
            reopen()
            self.assertEqual(names(), ["Alpha", "Middle", "Zeta"])
            calls.clear()
            reopen()
            self.assertEqual(calls, [])
        finally:
            win.destroy()


if __name__ == "__main__":
    unittest.main()
