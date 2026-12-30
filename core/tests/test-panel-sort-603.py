#!/usr/bin/env python3
"""Tests for the shared panel sort button (panel_sort.py, demiArch #603).

Covers the saved per-panel choice, usage recording, the three orders, and, under a
display, the sort button in the app launcher and the Settings Hub menu.
"""

import importlib.util
import os
import sys
import tempfile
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

    def test_settings_hub_sorts_full_list_but_not_typed_search(self):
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
            # A typed search keeps the menu's own order whatever the sort choice.
            win.search_entry.set_text("a")
            self.assertEqual(self._labels(win), ["Zeta", "Alpha"])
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


if __name__ == "__main__":
    unittest.main()
