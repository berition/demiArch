#!/usr/bin/env python3
"""Wallpaper Manager global mode and folders (demiArch #415).

Uses a temporary HOME and mocked swaybg, matugen, hyprctl and notify-send, so nothing touches
the host. GTK checks need a display: xvfb-run -a python3 core/tests/test-wallpaper-415.py
"""
import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")
DEFAULT_SRC = os.path.join(os.path.dirname(HERE), "desktops", "shared", "wallpapers", "demiarch-default.jpg")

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


def write_exec(path, text):
    with open(path, "w") as fh:
        fh.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


class Wallpaper415(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wp415-")
        self.home = os.path.join(self.tmp, "home")
        self.lib = os.path.join(self.home, "Pictures", "wallpapers")
        self.state = os.path.join(self.home, ".local", "state", "demiarch")
        self.bin = os.path.join(self.tmp, "bin")
        self.log = os.path.join(self.tmp, "mock.log")
        os.makedirs(self.lib)
        os.makedirs(os.path.join(self.home, ".config", "hypr", "wallpapers"))
        os.makedirs(self.state)
        os.makedirs(self.bin)
        shutil.copy(DEFAULT_SRC, os.path.join(self.home, ".config", "hypr", "wallpapers", "demiarch-default.jpg"))
        self.default = os.path.join(self.home, ".config", "hypr", "wallpapers", "demiarch-default.jpg")
        for name, text in (("swaybg", SWAYBG), ("matugen", MATUGEN), ("hyprctl", HYPRCTL),
                           ("notify-send", NOTIFY), ("sleep", SLEEP)):
            write_exec(os.path.join(self.bin, name), text)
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
        self.wm = os.path.join(HYPR, "wallpaper-manager.sh")
        self.wp = os.path.join(HYPR, "wallpaper.sh")
        self.py = os.path.join(HYPR, "wallpaper-manager.py")

    def tearDown(self):
        subprocess.run(["pkill", "-u", str(os.getuid()), "-f", self.bin + "/swaybg"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cmd(self, args, check=False):
        res = subprocess.run(args, env=self.env, capture_output=True, text=True, timeout=60)
        if check and res.returncode != 0:
            self.fail(res.stderr or res.stdout)
        return res

    def mgr(self, *args):
        return self.run_cmd(["bash", self.wm, *args])

    def wall(self, *args):
        return self.run_cmd(["bash", self.wp, *args])

    def put(self, rel, data="x"):
        path = os.path.join(self.lib, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(data)
        return path

    def current(self):
        path = os.path.join(self.state, "wallpaper-current")
        if not os.path.isfile(path):
            return ""
        with open(path) as fh:
            return fh.read().strip()

    def mode_saved(self):
        path = os.path.join(self.state, "wallpaper-mode")
        if not os.path.isfile(path):
            return None
        with open(path) as fh:
            return fh.read().strip()

    def status(self):
        out = self.mgr("status").stdout
        return dict(line.split("\t", 1) for line in out.splitlines() if "\t" in line)

    def test_default_mode_is_custom_and_legacy_next_unchanged(self):
        self.put("a.png")
        self.put("enabled/b.png")
        self.assertEqual(self.mgr("mode").stdout.strip(), "custom")
        self.assertIsNone(self.mode_saved())
        self.wall("next")
        self.assertEqual(os.path.basename(self.current()), "b.png")

    def test_mode_on_rotates_library_and_folders(self):
        self.put("a.png", "a")
        self.put("enabled/b.png", "b")
        self.put("nature/n.png", "n")
        self.assertEqual(self.mgr("mode", "on").stdout.strip(), "on")
        self.assertEqual(self.mode_saved(), "on")
        seen = set()
        for _ in range(8):
            self.wall("next")
            seen.add(os.path.realpath(self.current()))
        self.assertEqual(seen, {
            os.path.realpath(os.path.join(self.lib, "a.png")),
            os.path.realpath(os.path.join(self.lib, "enabled", "b.png")),
            os.path.realpath(os.path.join(self.lib, "nature", "n.png")),
        })
        self.wall("start")
        self.assertIn(os.path.realpath(self.current()), seen)

    def test_mode_off_shows_default_and_persists(self):
        self.put("enabled/b.png")
        self.wall("set", os.path.join(self.lib, "enabled", "b.png"))
        self.assertEqual(self.mgr("mode", "off").stdout.strip(), "off")
        self.assertEqual(os.path.realpath(self.current()), os.path.realpath(self.default))
        self.wall("next")
        self.assertEqual(os.path.realpath(self.current()), os.path.realpath(self.default))
        self.wall("start")
        self.assertEqual(os.path.realpath(self.current()), os.path.realpath(self.default))
        self.assertEqual(self.status()["mode"], "off")
        self.assertEqual(self.status()["rotation"], "0")

    def test_mode_dry_run_and_invalid(self):
        self.put("a.png")
        res = self.mgr("mode", "off", "--dry-run")
        self.assertEqual(res.returncode, 0)
        self.assertIn("dry-run: mode custom -> off", res.stdout)
        self.assertIsNone(self.mode_saved())
        bad = self.mgr("mode", "maybe")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIsNone(self.mode_saved())

    def test_custom_after_on_keeps_enabled_selection(self):
        self.put("a.png")
        self.put("enabled/b.png")
        self.mgr("mode", "on")
        self.mgr("mode", "custom")
        self.assertEqual(self.mode_saved(), "custom")
        self.wall("next")
        self.assertEqual(os.path.basename(self.current()), "b.png")

    def test_toggle_while_on_switches_to_custom(self):
        self.put("a.png")
        self.put("b.png")
        self.put("nature/n.png")
        self.mgr("mode", "on")
        self.mgr("disable", "b.png")
        self.assertEqual(self.mode_saved(), "custom")
        listed = self.mgr("list-all").stdout
        rows = {line.split("\t")[3]: line.split("\t")[0] for line in listed.splitlines()}
        self.assertEqual(rows["b.png"], "disabled")
        self.assertEqual(rows["a.png"], "enabled")
        self.assertEqual(rows["n.png"], "enabled")
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", "n.png")))

    def test_toggle_while_off_switches_to_custom(self):
        self.put("a.png")
        self.put("b.png")
        self.mgr("mode", "off")
        self.mgr("enable", "a.png")
        self.assertEqual(self.mode_saved(), "custom")
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "enabled", "a.png")))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "b.png")))

    def test_folders_listed_without_enabled(self):
        self.put("nature/n.png")
        self.put("enabled/b.png")
        os.makedirs(os.path.join(self.lib, ".hidden"))
        out = self.mgr("folders").stdout.strip().splitlines()
        self.assertEqual(len(out), 1)
        name, count, path = out[0].split("\t")
        self.assertEqual((name, count), ("nature", "1"))
        self.assertEqual(path, os.path.join(self.lib, "nature"))

    def test_folder_create_rename_delete(self):
        self.put("a.png")
        self.assertEqual(self.mgr("folder-create", "skies", "--dry-run").returncode, 0)
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "skies")))
        self.mgr("folder-create", "skies")
        self.assertTrue(os.path.isdir(os.path.join(self.lib, "skies")))
        self.assertNotEqual(self.mgr("folder-create", "enabled").returncode, 0)
        self.assertNotEqual(self.mgr("folder-create", "../x").returncode, 0)
        self.mgr("move", "a.png", "skies")
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "skies", "a.png")))
        self.mgr("folder-rename", "skies", "sky")
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "sky", "a.png")))
        self.assertFalse(os.path.exists(os.path.join(self.lib, "skies")))
        self.mgr("folder-delete", "sky")
        self.assertFalse(os.path.exists(os.path.join(self.lib, "sky")))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "a.png")))
        self.assertIn("folder-delete sky", self.mgr("last").stdout)

    def test_move_keeps_rotation_state(self):
        self.put("enabled/a.png", "a")
        self.mgr("folder-create", "nature")
        self.mgr("move", os.path.join(self.lib, "enabled", "a.png"), "nature")
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", "a.png")))
        link = os.path.join(self.lib, "enabled", "folder--6--nature--a.png")
        self.assertTrue(os.path.islink(link))
        self.assertFalse(os.path.lexists(os.path.join(self.lib, "enabled", "a.png")))
        rows = self.mgr("list-all").stdout
        self.assertIn("enabled\timage", rows)
        self.mgr("move", os.path.join(self.lib, "nature", "a.png"), ".")
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "enabled", "a.png")))
        self.assertFalse(os.path.islink(os.path.join(self.lib, "enabled", "a.png")))

    def test_folder_wallpaper_enable_disable(self):
        path = self.put("nature/n.png")
        self.mgr("enable", path)
        self.assertTrue(os.path.isfile(path))
        link = os.path.join(self.lib, "enabled", "folder--6--nature--n.png")
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.path.realpath(link), os.path.realpath(path))
        self.mgr("disable", path)
        self.assertTrue(os.path.isfile(path))
        self.assertFalse(os.path.lexists(link))

    def test_delete_enabled_folder_wallpaper_keeps_name(self):
        path = self.put("nature/n.png")
        self.mgr("enable", path)
        self.mgr("folder-delete", "nature")
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "enabled", "n.png")))
        self.assertFalse(os.path.exists(os.path.join(self.lib, "enabled", "n (2).png")))

    def test_status_and_last(self):
        self.put("a.png")
        self.mgr("folder-create", "nature")
        st = self.status()
        self.assertEqual(st["mode"], "custom")
        self.assertEqual(st["library"], "1")
        self.assertEqual(st["folders"], "1")
        self.assertEqual(self.mgr("last").stdout.strip(), "folder-create nature")

    def test_dump_all_includes_folder(self):
        self.put("a.png")
        self.put("nature/n.png")
        out = self.run_cmd(["python3", self.py, "--dump-all", self.lib]).stdout
        folders = {line.split("\t")[3]: line.split("\t")[5] for line in out.splitlines()}
        self.assertEqual(folders["a.png"], ".")
        self.assertEqual(folders["n.png"], "nature")
        dump = self.run_cmd(["python3", self.py, "--dump", self.lib]).stdout.splitlines()
        self.assertEqual(len(dump), 1)

    def enabled_links(self):
        d = os.path.join(self.lib, "enabled")
        if not os.path.isdir(d):
            return {}
        return {n: os.path.realpath(os.path.join(d, n)) for n in os.listdir(d)
                if os.path.islink(os.path.join(d, n))}

    def rotation_targets(self):
        """Real paths of the wallpapers in enabled/, as wallpaper.sh rotation sees them."""
        d = os.path.join(self.lib, "enabled")
        found = set()
        for n in os.listdir(d) if os.path.isdir(d) else []:
            p = os.path.join(d, n)
            if os.path.isfile(p) and n.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                found.add(os.path.realpath(p))
        return found

    def statuses(self):
        rows = {}
        for line in self.mgr("list-all").stdout.splitlines():
            parts = line.split("	")
            rows[(parts[5], parts[3])] = parts[0]
        return rows

    def test_same_basename_in_root_and_subfolder(self):
        root = self.put("same.png", "root")
        sub = self.put("nature/same.png", "sub")
        # Subfolder first, so the old bare-basename link would take enabled/same.png.
        self.assertEqual(self.mgr("enable", sub).returncode, 0)
        res = self.mgr("enable", root)
        self.assertEqual(res.returncode, 0, res.stderr)
        link = os.path.join(self.lib, "enabled", "folder--6--nature--same.png")
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.path.realpath(link), os.path.realpath(sub))
        root_enabled = os.path.join(self.lib, "enabled", "same.png")
        self.assertTrue(os.path.isfile(root_enabled))
        self.assertFalse(os.path.islink(root_enabled))
        self.assertEqual(self.rotation_targets(), {os.path.realpath(root_enabled), os.path.realpath(sub)})
        st = self.statuses()
        self.assertEqual(st[(".", "same.png")], "enabled")
        self.assertEqual(st[("nature", "same.png")], "enabled")
        self.assertEqual(self.status()["rotation"], "2")
        # list names the symlink by the wallpaper's own name.
        names = sorted(line.split("	")[3] for line in self.mgr("list").stdout.splitlines())
        self.assertEqual(names, ["same.png", "same.png"])
        # Rotation reaches both.
        seen = set()
        for _ in range(6):
            self.wall("next")
            seen.add(os.path.realpath(self.current()))
        self.assertEqual(seen, {os.path.realpath(root_enabled), os.path.realpath(sub)})
        # Disabling the subfolder one removes only its link; the root one stays.
        self.assertEqual(self.mgr("disable", sub).returncode, 0)
        self.assertFalse(os.path.lexists(link))
        self.assertTrue(os.path.isfile(root_enabled))
        self.assertEqual(self.mgr("enable", sub).returncode, 0)
        self.assertTrue(os.path.islink(link))
        # Moving the subfolder one back to the library keeps it in rotation under its own name.
        self.mgr("disable", root_enabled)
        self.assertTrue(os.path.isfile(root))

    def test_same_basename_survives_leaving_on(self):
        root = self.put("same.png", "root")
        sub = self.put("nature/same.png", "sub")
        other = self.put("other.png", "other")
        self.mgr("enable", sub)
        self.mgr("enable", root)
        self.mgr("mode", "on")
        self.assertEqual(self.mgr("mode", "custom").returncode, 0)
        root_enabled = os.path.join(self.lib, "enabled", "same.png")
        self.assertEqual(self.rotation_targets(), {os.path.realpath(root_enabled), os.path.realpath(sub)})
        # Leaving on by switching one wallpaper off puts every other wallpaper in rotation.
        self.mgr("mode", "on")
        res = self.mgr("disable", other)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.mode_saved(), "custom")
        self.assertTrue(os.path.isfile(other))
        self.assertEqual(self.rotation_targets(), {os.path.realpath(root_enabled), os.path.realpath(sub)})
        st = self.statuses()
        self.assertEqual(st[(".", "same.png")], "enabled")
        self.assertEqual(st[("nature", "same.png")], "enabled")
        self.assertEqual(st[(".", "other.png")], "disabled")
        self.assertEqual(self.status()["rotation"], "2")

    def test_same_basename_two_subfolders_and_rename(self):
        a = self.put("nature/same.png", "a")
        b = self.put("city/same.png", "b")
        root = self.put("same.png", "root")
        for p in (a, b, root):
            self.assertEqual(self.mgr("enable", p).returncode, 0)
        links = self.enabled_links()
        self.assertEqual(sorted(links), ["folder--4--city--same.png", "folder--6--nature--same.png"])
        self.assertEqual(self.status()["rotation"], "3")
        self.assertEqual(self.mgr("folder-rename", "nature", "woods").returncode, 0)
        links = self.enabled_links()
        self.assertEqual(sorted(links), ["folder--4--city--same.png", "folder--5--woods--same.png"])
        self.assertEqual(links["folder--5--woods--same.png"],
                         os.path.realpath(os.path.join(self.lib, "woods", "same.png")))
        self.assertEqual(self.status()["rotation"], "3")
        self.assertEqual(self.mgr("folder-delete", "woods").returncode, 0)
        self.assertEqual(self.status()["rotation"], "3")
        self.assertEqual(sorted(self.enabled_links()), ["folder--4--city--same.png"])

    def test_old_bare_basename_link_is_renamed(self):
        root = self.put("same.png", "root")
        sub = self.put("nature/same.png", "sub")
        os.makedirs(os.path.join(self.lib, "enabled"))
        old = os.path.join(self.lib, "enabled", "same.png")
        os.symlink("../nature/same.png", old)
        res = self.mgr("enable", root)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isfile(old))
        self.assertFalse(os.path.islink(old))
        link = os.path.join(self.lib, "enabled", "folder--6--nature--same.png")
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.path.realpath(link), os.path.realpath(sub))
        self.assertEqual(self.status()["rotation"], "2")

    def test_gtk_mode_folders_and_adjacent_edges(self):
        self.put("a.png")
        self.put("nature/n.png")
        spec = importlib.util.spec_from_file_location("wm", self.py)
        wm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wm)
        import demiarch_gtk as dg
        from gi.repository import Gtk
        dg.init()
        # The window calls wallpaper-manager.sh in this process, so point HOME and the
        # XDG dirs at the temporary home for the duration of the GTK checks.
        saved_env = os.environ.copy()
        os.environ.update(self.env)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved_env)))
        app = wm.Gallery(dg, Gtk, __import__("gi").repository.GLib, __import__("gi").repository.GdkPixbuf, self.lib)
        app.show_all()
        while Gtk.events_pending():
            Gtk.main_iteration()
        self.assertEqual(set(app.mode_buttons), {"on", "custom", "off"})
        self.assertTrue(app.mode_buttons["custom"].get_active())
        labels = []
        for child in app.folder_bar.get_children():
            if isinstance(child, Gtk.Button):
                labels.append(child.get_label())
        self.assertIn("Library", labels)
        self.assertIn("nature (1)", labels)
        self.assertIn("New Folder", labels)
        # Folder tiles have no switch. Wallpaper cards keep In Rotation at the bottom.
        flow = app.scroll.get_child()
        if isinstance(flow, Gtk.Viewport):
            flow = flow.get_child()
        self.assertIsInstance(flow, Gtk.FlowBox)
        switches_on_folder = 0
        folder_tiles = 0
        wallpaper_cards = 0
        for child in flow.get_children():
            card = child.get_child() if isinstance(child, Gtk.FlowBoxChild) else child
            kinds = []
            def walk(w):
                if isinstance(w, Gtk.Switch):
                    kinds.append("switch")
                if isinstance(w, Gtk.Container):
                    for c in w.get_children():
                        walk(c)
            walk(card)
            text = []
            def labels_of(w):
                if isinstance(w, Gtk.Label):
                    text.append(w.get_text())
                if isinstance(w, Gtk.Container):
                    for c in w.get_children():
                        labels_of(c)
            labels_of(card)
            if "nature" in text and "In Rotation" not in text:
                folder_tiles += 1
                switches_on_folder += kinds.count("switch")
            if "In Rotation" in text:
                wallpaper_cards += 1
        self.assertEqual(folder_tiles, 1)
        self.assertEqual(switches_on_folder, 0)
        self.assertGreaterEqual(wallpaper_cards, 1)
        app.mode_buttons["off"].set_active(True)
        while Gtk.events_pending():
            Gtk.main_iteration()
        self.assertEqual(self.mode_saved(), "off")
        app.win.destroy()


if __name__ == "__main__":
    sys.path.insert(0, HYPR)
    unittest.main(verbosity=2)
