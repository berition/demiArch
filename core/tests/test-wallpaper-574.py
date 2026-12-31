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

    def test_dropdown_lists_friendly_names_and_defaults_to_expressive(self):
        app, Gtk = self.open_gallery()
        self.assertIsInstance(app.scheme_combo, Gtk.ComboBoxText)
        self.assertEqual(self.combo_labels(app.scheme_combo, Gtk), [label for _, label in SCHEMES])
        self.assertEqual(app.scheme_combo.get_active_id(), "scheme-expressive")
        self.assertEqual(app.scheme_combo.get_active_text(), "Expressive")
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
        scheme_card = app.scheme_modified.get_parent()
        self.assertIs(app.scheme_bar.get_parent().get_parent(), scheme_card)
        self.assertLess(children.index(app.folder_bar), children.index(scheme_card))
        self.assertLess(children.index(scheme_card), children.index(app.search))
        self.assertLess(children.index(scheme_card), children.index(app.scroll))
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
        self.assertEqual(app.scheme_combo.get_active_id(), "scheme-expressive")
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


    def run_wallpaper(self, *args, env=None):
        e = dict(env or self.env)
        e.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        e.pop("WALLPAPER_DIR", None)
        e.pop("DEMIARCH_DRY_RUN", None)
        result = subprocess.run(["bash", self.wp, *args], env=e, capture_output=True,
                                text=True, timeout=20, stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def save_scheme(self, value):
        with open(os.path.join(self.state, "color-scheme"), "w") as fh:
            fh.write(value)

    def run_rebuild_colors(self):
        """Run the Colors step at the end of demiarch update / rebuild, as the current user."""
        rebuild = os.path.join(os.path.dirname(HERE), "tools", "rebuild")
        with open(rebuild) as fh:
            source = fh.read()
        function = source[source.index("retheme() {"):source.index("\nmain() {")]
        installed = os.path.join(self.home, ".config", "hypr", "wallpaper.sh")
        shutil.copy(self.wp, installed)
        os.chmod(installed, 0o755)
        stubs = r'''set -euo pipefail
state_get() { id -un; }
config_home() { echo "$HOME"; }
log() { :; }
warn() { echo "$*" >&2; }
''' + "\n"
        e = dict(self.env)
        e.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        e.pop("WALLPAPER_DIR", None)
        e.pop("DEMIARCH_DRY_RUN", None)
        e["DEMIARCH_ROOT"] = os.path.dirname(HERE)
        e["DEMIARCH_RUN_USER_ROOT"] = os.path.join(self.tmp, "no-run-user")
        result = subprocess.run(["bash", "-c", stubs + function + "\nretheme"],
                                env=e, capture_output=True, text=True, timeout=30,
                                stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")

    def test_fresh_first_login_uses_expressive(self):
        os.remove(os.path.join(self.state, "wallpaper-current"))
        shutil.rmtree(self.lib)
        os.makedirs(self.lib)
        self.run_wallpaper("start")
        default = os.path.join(self.home, ".config", "hypr", "wallpapers", "demiarch-default.jpg")
        self.assertEqual(self.run_wallpaper("scheme"), "scheme-expressive")
        self.assertEqual(self.matugen_calls(), [
            f"matugen image {default} --source-color-index 0 -t scheme-expressive"])
        self.assertIsNone(self.saved())
        self.save_scheme("")
        self.run_wallpaper("theme")
        self.assertEqual(self.run_wallpaper("scheme"), "scheme-expressive")
        self.assertTrue(self.matugen_calls()[-1].endswith(" -t scheme-expressive"))

    def test_update_migration_runs_once_and_regenerates_theme(self):
        self.save_scheme("scheme-tonal-spot" + "\n")
        marker = os.path.join(self.state, "color-scheme-expressive-migrated")
        # Record the saved scheme and marker at the moment matugen regenerates the palette.
        write_exec(os.path.join(self.bin, "matugen"), r'''#!/usr/bin/env bash
printf 'matugen %s\n' "$*" >> "$MOCK_LOG"
state=$XDG_STATE_HOME/demiarch
test -f "$state/color-scheme-expressive-migrated" && echo "marker present" >> "$MOCK_LOG"
echo "saved $(cat "$state/color-scheme")" >> "$MOCK_LOG"
''')
        if os.geteuid() == 0:
            self.run_wallpaper("migrate-color-scheme")
        else:
            self.run_rebuild_colors()
        self.assertEqual(self.saved(), "scheme-expressive")
        self.assertTrue(os.path.isfile(marker))
        self.assertEqual(self.matugen_calls(), [
            f"matugen image {self.active} --source-color-index 0 -t scheme-expressive"])
        with open(self.log) as fh:
            log = fh.read()
        self.assertIn("marker present", log)
        self.assertIn("saved scheme-expressive", log)

        self.run_wallpaper("scheme", "scheme-tonal-spot")
        self.assertTrue(os.path.isfile(marker))
        if os.geteuid() != 0:
            self.run_rebuild_colors()
        self.assertEqual(self.saved(), "scheme-tonal-spot")

    def test_migration_with_marker_does_nothing(self):
        self.save_scheme("scheme-fruit-salad" + "\n")
        marker = os.path.join(self.state, "color-scheme-expressive-migrated")
        with open(marker, "w") as fh:
            fh.write("scheme-expressive" + "\n")
        scheme = os.path.join(self.state, "color-scheme")
        before = [(os.stat(f).st_mtime_ns, os.stat(f).st_ino) for f in (scheme, marker)]
        self.run_wallpaper("migrate-color-scheme")
        self.assertEqual(self.saved(), "scheme-fruit-salad")
        self.assertEqual(self.matugen_calls(), [])
        self.assertEqual([(os.stat(f).st_mtime_ns, os.stat(f).st_ino) for f in (scheme, marker)], before)

    def test_modified_is_shown_only_for_non_expressive_schemes(self):
        app, Gtk = self.open_gallery()
        self.assertFalse(app.scheme_modified.get_visible())
        self.assertFalse(app.scheme_reset.get_visible())
        self.assertEqual(type(app.scheme_modified).__name__, "ModifiedIndicator")
        self.assertEqual(type(app.scheme_reset.get_parent()).__name__, "ResetSlot")
        self.assertEqual(type(app.scheme_modified.get_parent()).__name__, "SettingsCard")
        for scheme, _label in SCHEMES:
            with self.subTest(scheme=scheme):
                self.save_scheme(scheme + "\n")
                app.sync_color_scheme()
                app.show_all()
                self.pump(Gtk)
                self.assertEqual(app.scheme_modified.get_visible(), scheme != "scheme-expressive")
                self.assertEqual(app.scheme_reset.get_visible(), scheme != "scheme-expressive")
        app.win.destroy()

    def test_reset_changes_color_scheme_to_expressive(self):
        self.save_scheme("scheme-vibrant" + "\n")
        app, Gtk = self.open_gallery()
        self.assertTrue(app.scheme_reset.get_visible())
        app.scheme_reset.clicked()
        self.pump(Gtk, until=lambda: not app.busy and self.saved() == "scheme-expressive"
                  and app.color_scheme == "scheme-expressive")
        self.assertEqual(self.saved(), "scheme-expressive")
        self.assertEqual(app.scheme_combo.get_active_id(), "scheme-expressive")
        self.assertIn(f"matugen image {self.active} --source-color-index 0 -t scheme-expressive",
                      self.matugen_calls())
        self.assertFalse(app.scheme_modified.get_visible())
        self.assertFalse(app.scheme_reset.get_visible())
        app.win.destroy()

if __name__ == "__main__":
    sys.path.insert(0, HYPR)
    unittest.main(verbosity=2)
