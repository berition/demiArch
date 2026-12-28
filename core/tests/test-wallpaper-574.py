#!/usr/bin/env python3
"""Wallpaper Manager color scheme selector (demiArch #574).

Uses a temporary HOME and mocked swaybg, matugen, hyprctl and notify-send, so nothing touches
the host. GTK checks need a display: xvfb-run -a python3 core/tests/test-wallpaper-574.py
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

SWAYBG = '''#!/usr/bin/env bash
printf 'swaybg %s\\n' "$*" >> "$MOCK_LOG"
while :; do /bin/sleep 60; done
'''
MATUGEN = '''#!/usr/bin/env bash
printf 'matugen %s\\n' "$*" >> "$MOCK_LOG"
'''
HYPRCTL = '''#!/usr/bin/env bash
printf 'Monitor DP-1 (ID 0):\\n'
'''
NOTIFY = '''#!/usr/bin/env bash
exit 0
'''
SLEEP = '''#!/usr/bin/env bash
exit 0
'''

SCHEMES = [
    ("scheme-fruit-salad", "Fruit Salad"),
    ("scheme-tonal-spot", "Tonal Spot"),
    ("scheme-vibrant", "Vibrant"),
    ("scheme-expressive", "Expressive"),
    ("scheme-rainbow", "Rainbow"),
    ("scheme-fidelity", "Fidelity"),
    ("scheme-content", "Content"),
    ("scheme-neutral", "Neutral"),
    ("scheme-monochrome", "Monochrome"),
]


def write_exec(path, text):
    with open(path, "w") as fh:
        fh.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


class Wallpaper574(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wp574-")
        self.home = os.path.join(self.tmp, "home")
        self.lib = os.path.join(self.home, "Pictures", "Wallpapers")
        self.state = os.path.join(self.home, ".local", "state", "demiarch")
        self.bin = os.path.join(self.tmp, "bin")
        self.log = os.path.join(self.tmp, "mock.log")
        os.makedirs(self.lib)
        os.makedirs(os.path.join(self.home, ".config", "hypr", "wallpapers"))
        os.makedirs(self.state)
        os.makedirs(self.bin)
        shutil.copy(DEFAULT_SRC, os.path.join(self.home, ".config", "hypr", "wallpapers",
                                              "demiarch-default.jpg"))
        for i in range(24):
            shutil.copy(DEFAULT_SRC, os.path.join(self.lib, f"wall-{i:02d}.jpg"))
        for name, text in (("swaybg", SWAYBG), ("matugen", MATUGEN), ("hyprctl", HYPRCTL),
                           ("notify-send", NOTIFY), ("sleep", SLEEP)):
            write_exec(os.path.join(self.bin, name), text)
        open(self.log, "w").close()
        self.env = os.environ.copy()
        self.env.update({
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "XDG_CACHE_HOME": os.path.join(self.home, ".cache"),
            "XDG_PICTURES_DIR": os.path.join(self.home, "Pictures"),
            "XDG_RUNTIME_DIR": os.path.join(self.tmp, "run"),
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
            "WALLPAPER_NO_SYSTEMD": "1",
            "MOCK_LOG": self.log,
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        os.makedirs(self.env["XDG_RUNTIME_DIR"])
        self.wp = os.path.join(HYPR, "wallpaper.sh")
        self.py = os.path.join(HYPR, "wallpaper-manager.py")
        self.active = os.path.join(self.lib, "wall-00.jpg")
        with open(os.path.join(self.state, "wallpaper-current"), "w") as fh:
            fh.write(self.active + "\n")

    def tearDown(self):
        subprocess.run(["pkill", "-u", str(os.getuid()), "-f", self.bin + "/swaybg"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def saved(self):
        try:
            with open(os.path.join(self.state, "color-scheme")) as fh:
                return fh.read().strip()
        except OSError:
            return None

    def matugen_calls(self):
        with open(self.log) as fh:
            return [line.strip() for line in fh if line.startswith("matugen ")]

    def load_manager(self):
        spec = importlib.util.spec_from_file_location("wm574", self.py)
        wm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wm)
        return wm

    def open_gallery(self):
        wm = self.load_manager()
        import demiarch_gtk as dg
        from gi.repository import GdkPixbuf, GLib, Gtk
        dg.init()
        saved_env = os.environ.copy()
        os.environ.update(self.env)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved_env)))
        app = wm.Gallery(dg, Gtk, GLib, GdkPixbuf, self.lib)
        app.show_all()
        self.pump(Gtk)
        return app, Gtk

    def pump(self, Gtk, until=None, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            while Gtk.events_pending():
                Gtk.main_iteration()
            if until is None or until():
                if until is None:
                    return
                # Let any follow-up idle handlers run.
                while Gtk.events_pending():
                    Gtk.main_iteration()
                return
            time.sleep(0.05)
        if until is not None:
            self.fail("timed out waiting for the Wallpaper Manager")

    def combo_labels(self, combo, Gtk):
        model = combo.get_model()
        return [row[0] for row in model]

    def test_dropdown_lists_friendly_names_and_defaults_to_fruit_salad(self):
        app, Gtk = self.open_gallery()
        self.assertIsInstance(app.scheme_combo, Gtk.ComboBoxText)
        self.assertEqual(self.combo_labels(app.scheme_combo, Gtk), [label for _, label in SCHEMES])
        self.assertEqual(app.scheme_combo.get_active_id(), "scheme-fruit-salad")
        self.assertEqual(app.scheme_combo.get_active_text(), "Fruit Salad")
        labels = []

        def walk(w):
            if isinstance(w, Gtk.Label):
                labels.append(w.get_text())
            if isinstance(w, Gtk.Container):
                for c in w.get_children():
                    walk(c)
        walk(app.scheme_bar)
        self.assertIn("Color Scheme", labels)
        # The selector sits in its own row between the folder bar and the search entry,
        # above the grid, so it is never beside the In Rotation switches on the cards.
        children = app.win.content.get_children()
        self.assertLess(children.index(app.folder_bar), children.index(app.scheme_bar))
        self.assertLess(children.index(app.scheme_bar), children.index(app.search))
        self.assertLess(children.index(app.scheme_bar), children.index(app.scroll))
        app.win.destroy()

    def test_dropdown_shows_the_saved_scheme_and_ignores_an_invalid_one(self):
        with open(os.path.join(self.state, "color-scheme"), "w") as fh:
            fh.write("scheme-monochrome\n")
        app, Gtk = self.open_gallery()
        self.assertEqual(app.scheme_combo.get_active_id(), "scheme-monochrome")
        self.assertEqual(app.scheme_combo.get_active_text(), "Monochrome")
        app.win.destroy()
        with open(os.path.join(self.state, "color-scheme"), "w") as fh:
            fh.write("scheme-bogus\n")
        app, Gtk = self.open_gallery()
        self.assertEqual(app.scheme_combo.get_active_id(), "scheme-fruit-salad")
        app.win.destroy()

    def test_choosing_a_scheme_saves_and_rethemes_without_moving_the_scroll(self):
        app, Gtk = self.open_gallery()
        adj = app.scroll.get_vadjustment()
        self.pump(Gtk)
        self.assertGreater(adj.get_upper(), adj.get_page_size(), "grid should scroll")
        adj.set_value(120)
        self.pump(Gtk)
        before = adj.get_value()
        self.assertGreater(before, 0)
        app.scheme_combo.set_active_id("scheme-vibrant")
        self.pump(Gtk, until=lambda: not app.busy and self.saved() == "scheme-vibrant"
                  and any("-t scheme-vibrant" in c for c in self.matugen_calls()))
        self.assertEqual(self.saved(), "scheme-vibrant")
        self.assertIn(f"matugen image {self.active} --source-color-index 0 -t scheme-vibrant",
                      self.matugen_calls())
        self.assertEqual(app.scheme_combo.get_active_id(), "scheme-vibrant")
        self.pump(Gtk)
        self.assertEqual(app.scroll.get_vadjustment().get_value(), before)
        # Choosing another scheme re-themes again with that scheme.
        app.scheme_combo.set_active_id("scheme-neutral")
        self.pump(Gtk, until=lambda: not app.busy and self.saved() == "scheme-neutral")
        self.assertIn(f"matugen image {self.active} --source-color-index 0 -t scheme-neutral",
                      self.matugen_calls())
        self.assertEqual(app.scroll.get_vadjustment().get_value(), before)
        app.win.destroy()


if __name__ == "__main__":
    sys.path.insert(0, HYPR)
    unittest.main(verbosity=2)
