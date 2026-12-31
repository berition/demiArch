#!/usr/bin/env python3
"""Wallpaper Manager keeps its scroll position on in-place refreshes (demiArch #462).

Uses a temporary HOME with XDG_CONFIG_HOME, XDG_STATE_HOME and XDG_CACHE_HOME inside it, and
mocked swaybg, mpvpaper, matugen, hyprctl and notify-send, so nothing touches the host.
"""
import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")
DEFAULT_SRC = os.path.join(os.path.dirname(HERE), "desktops", "shared", "wallpapers",
                           "demiarch-default.jpg")
MOCK = "#!/usr/bin/env bash\nexit 0\n"
HYPRCTL_MOCK = "#!/usr/bin/env bash\nprintf 'Monitor DP-1 (ID 0):\\n'\n"


def write_exec(path, text):
    with open(path, "w") as fh:
        fh.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


def load_wm():
    spec = importlib.util.spec_from_file_location(
        "wm", os.path.join(HYPR, "wallpaper-manager.py"))
    wm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wm)
    return wm


class Wallpaper462(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, HYPR)
        import demiarch_gtk as dg
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import GdkPixbuf, GLib, Gtk
        cls.dg, cls.Gtk = dg, Gtk
        cls.GLib, cls.GdkPixbuf = GLib, GdkPixbuf
        dg.init()
        cls.wm = load_wm()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wp462-")
        self.home = os.path.join(self.tmp, "home")
        self.lib = os.path.join(self.home, "Pictures", "Wallpapers")
        self.bin = os.path.join(self.tmp, "bin")
        for d in (os.path.join(self.lib, "big"),
                  os.path.join(self.home, ".config", "hypr", "wallpapers"), self.bin):
            os.makedirs(d, exist_ok=True)
        shutil.copy(DEFAULT_SRC, os.path.join(self.home, ".config", "hypr",
                                              "wallpapers", "demiarch-default.jpg"))
        for name in ("swaybg", "mpvpaper", "matugen", "notify-send"):
            write_exec(os.path.join(self.bin, name), MOCK)
        write_exec(os.path.join(self.bin, "hyprctl"), HYPRCTL_MOCK)
        self.saved_env = os.environ.copy()
        os.environ.update({
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "XDG_CACHE_HOME": os.path.join(self.home, ".cache"),
            "XDG_PICTURES_DIR": os.path.join(self.home, "Pictures"),
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
            "WALLPAPER_NO_SYSTEMD": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        os.environ.pop("WALLPAPER_DIR", None)
        pb = self.GdkPixbuf.Pixbuf.new(self.GdkPixbuf.Colorspace.RGB, False, 8, 320, 180)
        pb.fill(0x336699ff)
        for i in range(40):
            pb.savev(os.path.join(self.lib, "big", "w%02d.png" % i), "png", [], [])
        for i in range(3):
            pb.savev(os.path.join(self.lib, "root%d.png" % i), "png", [], [])
        self.apps = []

    def tearDown(self):
        for app in self.apps:
            app.win.destroy()
        os.environ.clear()
        os.environ.update(self.saved_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers
    def pump(self, rounds=30):
        for _ in range(rounds):
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)

    def wait_until(self, predicate, timeout=15.0, interval=0.01):
        deadline = time.monotonic() + timeout
        while True:
            self.pump(4)
            if predicate():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(interval)

    def is_laid_out(self, app):
        child = app.scroll.get_child()
        if child is None or not child.get_mapped():
            return False
        inner = child.get_child() if isinstance(child, self.Gtk.Viewport) else child
        if inner is not None and inner.get_allocated_height() <= 1:
            return False
        return True

    def wait_restore(self, app, expected=None, timeout=15.0):
        def ready():
            if getattr(app, "busy", False) or app._scroll_restore is not None:
                return False
            if not self.is_laid_out(app):
                return False
            if expected is not None:
                return abs(self.adj(app).get_value() - expected) < 0.5
            return True
        self.wait_until(ready, timeout=timeout)
        self.pump(4)

    def gallery(self, view="big"):
        app = self.wm.Gallery(self.dg, self.Gtk, self.GLib, self.GdkPixbuf, self.lib)
        app.show_all()
        self.apps.append(app)
        app.open_folder(view)
        self.wait_until(
            lambda: self.is_laid_out(app)
            and app._scroll_restore is None
            and (view != "big" or self.max_scroll(app) > 400),
            timeout=15.0,
        )
        return app

    def adj(self, app):
        return app.scroll.get_vadjustment()

    def scroll_to(self, app, value):
        self.wait_until(lambda: self.is_laid_out(app) and self.max_scroll(app) >= value - 1,
                        timeout=15.0)
        self.adj(app).set_value(value)
        self.wait_until(lambda: abs(self.adj(app).get_value() - value) < 0.5, timeout=10.0)
        self.assertAlmostEqual(self.adj(app).get_value(), value, places=1)
        return value

    def max_scroll(self, app):
        adj = self.adj(app)
        return max(adj.get_lower(), adj.get_upper() - adj.get_page_size())

    def cards(self, app):
        child = app.scroll.get_child()
        if isinstance(child, self.Gtk.Viewport):
            child = child.get_child()
        if not isinstance(child, self.Gtk.FlowBox):
            return []
        return [fb.get_child() for fb in child.get_children()]

    def find(self, widget, kind):
        if isinstance(widget, kind):
            return widget
        if isinstance(widget, self.Gtk.Container):
            for c in widget.get_children():
                found = self.find(c, kind)
                if found is not None:
                    return found
        return None

    def card_for(self, app, name):
        for c in self.cards(app):
            if os.path.basename(getattr(c, "wallpaper_path", "") or "") == name:
                return c
        self.fail("no card " + name)

    def mgr(self, *args):
        return subprocess.run(["bash", os.path.join(HYPR, "wallpaper-manager.sh"), *args],
                              env=os.environ.copy(), capture_output=True, text=True, timeout=60)

    def assert_scrollable(self, app):
        self.assertGreater(self.max_scroll(app), 400, "grid should be scrollable")

    # ------------------------------------------------------------ tests
    def test_toggling_in_rotation_keeps_scroll_position(self):
        app = self.gallery()
        self.assert_scrollable(app)
        pos = self.scroll_to(app, 1200)
        switch = self.find(self.card_for(app, "w25.png"), self.Gtk.Switch)
        before = switch.get_active()
        switch.set_active(not before)
        self.wait_restore(app, pos)
        self.assertNotEqual(
            self.find(self.card_for(app, "w25.png"), self.Gtk.Switch).get_active(), before)
        self.assertAlmostEqual(self.adj(app).get_value(), pos, places=1)
        self.assertIsNone(app._scroll_restore)

    def test_toggling_back_keeps_scroll_position(self):
        app = self.gallery()
        pos = self.scroll_to(app, 800)
        for _ in range(2):
            switch = self.find(self.card_for(app, "w20.png"), self.Gtk.Switch)
            switch.set_active(not switch.get_active())
            self.wait_restore(app, pos)
            self.assertAlmostEqual(self.adj(app).get_value(), pos, places=1)

    def test_bulk_rotation_keeps_scroll_position(self):
        app = self.gallery()
        pos = self.scroll_to(app, 1500)
        app.selected = set(app.visible[25:28])
        app.on_bulk_rotation()
        self.wait_restore(app, pos)
        self.assertAlmostEqual(self.adj(app).get_value(), pos, places=1)

    def test_in_place_reload_apply_next_and_mode_keep_scroll_position(self):
        app = self.gallery()
        pos = self.scroll_to(app, 1000)
        app.reload()
        self.wait_restore(app, pos)
        self.assertAlmostEqual(self.adj(app).get_value(), pos, places=1)
        app.on_apply(app.visible[30])
        self.wait_restore(app, pos, timeout=30.0)
        self.assertAlmostEqual(self.adj(app).get_value(), pos, places=1)
        app.on_next()
        self.wait_restore(app, pos, timeout=30.0)
        self.assertAlmostEqual(self.adj(app).get_value(), pos, places=1)
        app.mode_buttons["on"].set_active(True)
        self.wait_restore(app, pos)
        self.assertEqual(app.mode, "on")
        self.assertAlmostEqual(self.adj(app).get_value(), pos, places=1)

    def test_moving_a_wallpaper_out_of_the_view_keeps_scroll_position(self):
        app = self.gallery()
        pos = self.scroll_to(app, 900)
        app.on_move(self.card_for(app, "w30.png").wallpaper_path, ".")
        self.wait_restore(app, pos)
        self.assertEqual(app.view, "big")
        self.assertNotIn("w30.png", [os.path.basename(p) for p in app.visible])
        self.assertAlmostEqual(self.adj(app).get_value(), pos, places=1)

    def test_opening_another_folder_or_the_library_resets_scroll(self):
        app = self.gallery()
        self.scroll_to(app, 1200)
        app.open_folder(".")
        self.wait_restore(app, 0)
        self.assertEqual(self.adj(app).get_value(), 0)
        self.assertIsNone(app._scroll_restore)
        app.open_folder("big")
        self.wait_restore(app, 0)
        self.assertEqual(self.adj(app).get_value(), 0)
        # Clicking a folder card in the library is navigation too.
        app.open_folder(".")
        self.wait_restore(app, 0)

    def test_search_change_resets_scroll(self):
        app = self.gallery()
        self.scroll_to(app, 1200)
        app.search.set_text("w1")
        self.wait_restore(app, 0)
        self.assertEqual(self.adj(app).get_value(), 0)
        app.search.set_text("")
        self.wait_restore(app, 0)
        self.assertEqual(self.adj(app).get_value(), 0)

    def test_shrinking_content_clamps_to_new_maximum(self):
        app = self.gallery()
        self.scroll_to(app, self.max_scroll(app))
        for name in ["w%02d.png" % i for i in range(12, 40)]:
            res = self.mgr("delete", os.path.join(self.lib, "big", name))
            self.assertEqual(res.returncode, 0, res.stderr)
        app.reload()
        self.wait_until(
            lambda: app._scroll_restore is None
            and self.is_laid_out(app)
            and 0 < self.max_scroll(app) < 1200
            and abs(self.adj(app).get_value() - self.max_scroll(app)) < 0.5,
            timeout=15.0,
        )
        self.assertEqual(len(app.visible), 12)
        top = self.max_scroll(app)
        # Still scrollable, but not as far as before.
        self.assertGreater(top, 0)
        self.assertLess(top, 1200)
        self.assertAlmostEqual(self.adj(app).get_value(), top, places=1)
        self.assertIsNone(app._scroll_restore)

    def test_user_scroll_after_refresh_is_not_overridden(self):
        app = self.gallery()
        self.scroll_to(app, 1000)
        app.reload()
        self.wait_restore(app, 1000)
        self.adj(app).set_value(300)
        self.wait_until(lambda: abs(self.adj(app).get_value() - 300) < 0.5, timeout=10.0)
        self.pump(100)
        self.assertAlmostEqual(self.adj(app).get_value(), 300, places=1)
        self.assertIsNone(app._scroll_restore)

    def test_navigation_while_restore_is_pending_goes_to_top(self):
        app = self.gallery()
        self.scroll_to(app, 1000)
        app.reload()
        self.assertIsNotNone(app._scroll_restore)
        app.open_folder(".")
        self.wait_restore(app, 0)
        self.assertEqual(app.view, ".")
        self.assertEqual(self.adj(app).get_value(), 0)
        self.assertIsNone(app._scroll_restore)

    def test_second_refresh_before_restore_lands_keeps_position(self):
        app = self.gallery()
        pos = self.scroll_to(app, 1000)
        app.reload()
        app.reload()
        self.wait_restore(app, pos)
        self.assertAlmostEqual(self.adj(app).get_value(), pos, places=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
