#!/usr/bin/env python3
"""Wallpaper Manager drag-and-drop between folders, search, multi-select, and Add Wallpaper
opening Files (demiArch #458).

Uses a temporary HOME and mocked swaybg, mpvpaper, matugen, hyprctl and notify-send, so nothing
touches the host. The file manager is mocked through WALLPAPER_FILES_OPENER.
"""
import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")
DEFAULT_SRC = os.path.join(os.path.dirname(HERE), "desktops", "shared", "wallpapers",
                           "demiarch-default.jpg")

MOCK = "#!/usr/bin/env bash\nexit 0\n"
FILES_MOCK = "#!/usr/bin/env bash\nprintf '%s\\n' \"$*\" >> \"$MOCK_FILES_LOG\"\n"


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


class Wallpaper458(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, HYPR)
        import demiarch_gtk as dg
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gdk, GdkPixbuf, GLib, Gtk
        cls.dg, cls.Gtk, cls.Gdk = dg, Gtk, Gdk
        cls.GLib, cls.GdkPixbuf = GLib, GdkPixbuf
        dg.init()
        cls.wm = load_wm()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wp458-")
        self.home = os.path.join(self.tmp, "home")
        self.lib = os.path.join(self.home, "Pictures", "Wallpapers")
        self.bin = os.path.join(self.tmp, "bin")
        self.drop = os.path.join(self.tmp, "drop")
        self.files_log = os.path.join(self.tmp, "files.log")
        for d in (self.lib, os.path.join(self.lib, "enabled"), os.path.join(self.lib, "nature"),
                  os.path.join(self.home, ".config", "hypr", "wallpapers"), self.bin, self.drop):
            os.makedirs(d, exist_ok=True)
        shutil.copy(DEFAULT_SRC, os.path.join(self.home, ".config", "hypr",
                                              "wallpapers", "demiarch-default.jpg"))
        for name in ("swaybg", "mpvpaper", "matugen", "hyprctl", "notify-send"):
            write_exec(os.path.join(self.bin, name), MOCK)
        self.opener = os.path.join(self.bin, "mock-files")
        write_exec(self.opener, FILES_MOCK)
        self.saved_env = os.environ.copy()
        os.environ.update({
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "XDG_CACHE_HOME": os.path.join(self.home, ".cache"),
            "XDG_PICTURES_DIR": os.path.join(self.home, "Pictures"),
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
            "WALLPAPER_NO_SYSTEMD": "1",
            "WALLPAPER_FILES_OPENER": self.opener,
            "MOCK_FILES_LOG": self.files_log,
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        os.environ.pop("WALLPAPER_DIR", None)
        self.apps = []

    def tearDown(self):
        for app in self.apps:
            app.win.destroy()
        os.environ.clear()
        os.environ.update(self.saved_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers
    def put(self, rel, data="x"):
        path = os.path.join(self.lib, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(data)
        return path

    def gallery(self):
        app = self.wm.Gallery(self.dg, self.Gtk, self.GLib, self.GdkPixbuf, self.lib)
        app.show_all()
        self.apps.append(app)
        return app

    def flow(self, app):
        child = app.scroll.get_child()
        if isinstance(child, self.Gtk.Viewport):
            child = child.get_child()
        return child

    def cards(self, app):
        flow = self.flow(app)
        if not isinstance(flow, self.Gtk.FlowBox):
            return []
        return [fb.get_child() for fb in flow.get_children()]

    def names(self, app):
        return [os.path.basename(p) for p in app.visible]

    def labels(self, widget, out=None):
        out = [] if out is None else out
        if isinstance(widget, self.Gtk.Label):
            out.append(widget.get_text())
        if isinstance(widget, self.Gtk.Container):
            for c in widget.get_children():
                self.labels(c, out)
        return out

    def press(self, app, path, mod=0):
        return app.on_card_press(None, types.SimpleNamespace(button=1, state=mod), path)

    def status(self, app):
        return app.win.status.get_text()

    def mgr(self, *args):
        return subprocess.run(["bash", os.path.join(HYPR, "wallpaper-manager.sh"), *args],
                              env=os.environ.copy(), capture_output=True, text=True, timeout=60)

    # ------------------------------------------------------------ search
    def test_search_filters_case_insensitively_and_clearing_restores(self):
        self.put("alpha.png")
        self.put("Beta.jpg")
        self.put("nature/Blue Leaf.png")
        app = self.gallery()
        self.assertEqual(sorted(self.names(app)), ["Beta.jpg", "alpha.png"])
        app.search.set_text("BETA")
        self.assertEqual(self.names(app), ["Beta.jpg"])
        self.assertIn("1 matching", self.status(app))
        # Searching in the library looks into folders too.
        app.search.set_text("leaf")
        self.assertEqual(self.names(app), ["Blue Leaf.png"])
        app.search.set_text("nothing-here")
        self.assertEqual(self.names(app), [])
        self.assertIn('No wallpapers match "nothing-here".', self.labels(self.flow(app)))
        app.search.set_text("")
        self.assertEqual(sorted(self.names(app)), ["Beta.jpg", "alpha.png"])
        self.assertNotIn("matching", self.status(app))
        self.assertIn("nature", [t for c in self.cards(app) for t in self.labels(c)])

    def test_search_inside_folder_stays_in_that_folder(self):
        self.put("leaf-root.png")
        self.put("nature/leaf.png")
        self.put("nature/stone.png")
        app = self.gallery()
        app.open_folder("nature")
        app.search.set_text("leaf")
        self.assertEqual(self.names(app), ["leaf.png"])

    def test_search_keeps_selection_consistent(self):
        a = self.put("alpha.png")
        b = self.put("Beta.jpg")
        app = self.gallery()
        self.press(app, a, self.Gdk.ModifierType.CONTROL_MASK)
        self.press(app, b, self.Gdk.ModifierType.CONTROL_MASK)
        self.assertEqual(app.selected, {a, b})
        app.search.set_text("beta")
        self.assertEqual(app.selected, {a, b})
        self.assertTrue(app.sel_bar.get_visible())
        app.search.set_text("")
        selected = [c for c in self.cards(app)
                    if c.get_style_context().has_class("wallpaper-selected")]
        self.assertEqual(len(selected), 2)

    # ------------------------------------------------------------ multi-select
    def test_ctrl_and_shift_click_select(self):
        self.put("a.png")
        self.put("b.png")
        self.put("c.png")
        app = self.gallery()
        v = list(app.visible)
        self.assertEqual(len(v), 3)
        self.assertFalse(app.sel_bar.get_visible())
        self.assertFalse(self.press(app, v[0], 0))
        self.assertEqual(app.selected, set())
        self.assertTrue(self.press(app, v[0], self.Gdk.ModifierType.CONTROL_MASK))
        self.assertEqual(app.selected, {v[0]})
        self.assertTrue(app.sel_bar.get_visible())
        self.assertEqual(app.sel_label.get_text(), "1 selected")
        self.press(app, v[2], self.Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(app.selected, set(v))
        # Ctrl+Click again removes one card from the selection.
        self.press(app, v[1], self.Gdk.ModifierType.CONTROL_MASK)
        self.assertEqual(app.selected, {v[0], v[2]})
        card = [c for c in self.cards(app) if getattr(c, "wallpaper_path", None) == v[1]][0]
        self.assertFalse(card.get_style_context().has_class("wallpaper-selected"))
        app.on_select_all()
        self.assertEqual(app.selected, set(v))
        app.on_clear_selection()
        self.assertEqual(app.selected, set())
        self.assertFalse(app.sel_bar.get_visible())

    def test_bulk_rotation_toggle(self):
        a = self.put("a.png")
        b = self.put("b.png")
        app = self.gallery()
        app.selected = {a, b}
        app.on_bulk_rotation()
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "enabled", "a.png")))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "enabled", "b.png")))
        self.assertEqual(self.status(app), "Switched 2 wallpaper(s) in rotation")
        self.assertEqual(app.selected, set())
        app.selected = {os.path.join(self.lib, "enabled", "a.png"),
                        os.path.join(self.lib, "enabled", "b.png")}
        app.on_bulk_rotation()
        self.assertTrue(os.path.isfile(a))
        self.assertTrue(os.path.isfile(b))
        self.assertEqual(self.status(app), "Switched 2 wallpaper(s) out of rotation")
        # Mixed selection: everything selected ends up in rotation.
        self.mgr("enable", a)
        app.reload()
        app.selected = {os.path.join(self.lib, "enabled", "a.png"), b}
        app.on_bulk_rotation()
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "enabled", "a.png")))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "enabled", "b.png")))

    def test_bulk_move_to_folder_keeps_rotation(self):
        a = self.put("a.png")
        b = self.put("enabled/b.png")
        app = self.gallery()
        self.assertEqual(app.move_paths([a, b], "nature"), 2)
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", "a.png")))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", "b.png")))
        self.assertEqual(self.status(app), "Moved 2 wallpaper(s) to nature")
        listing = self.mgr("list-all").stdout
        rows = {line.split("\t")[3]: line.split("\t")[0] for line in listing.splitlines()}
        self.assertEqual(rows["a.png"], "disabled")
        self.assertEqual(rows["b.png"], "enabled")
        app.selected = {os.path.join(self.lib, "nature", "a.png")}
        self.assertEqual(app.move_paths(list(app.selected), "."), 1)
        self.assertTrue(os.path.isfile(a))

    def test_bulk_delete_confirms_and_removes_rotation_links(self):
        a = self.put("a.png")
        n = self.put("nature/n.png")
        keep = self.put("keep.png")
        self.mgr("enable", n)
        app = self.gallery()
        asked = []
        app.confirm_delete = lambda names: asked.append(list(names)) or False
        app.selected = {a, n}
        app.on_bulk_delete()
        self.assertEqual(len(asked), 1)
        self.assertTrue(os.path.isfile(a) and os.path.isfile(n))
        app.confirm_delete = lambda names: True
        app.on_bulk_delete()
        self.assertFalse(os.path.exists(a))
        self.assertFalse(os.path.exists(n))
        self.assertTrue(os.path.isfile(keep))
        self.assertEqual(os.listdir(os.path.join(self.lib, "enabled")), [])
        self.assertEqual(self.status(app), "Deleted 2 wallpaper(s)")
        self.assertEqual(app.selected, set())

    def test_delete_command_refuses_symlinks_and_outside_files(self):
        a = self.put("a.png")
        link = os.path.join(self.lib, "link.png")
        os.symlink(a, link)
        res = self.mgr("delete", link)
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(os.path.isfile(a) and os.path.islink(link))
        outside = os.path.join(self.tmp, "outside.png")
        with open(outside, "w") as fh:
            fh.write("o")
        res = self.mgr("delete", outside)
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(os.path.isfile(outside))
        res = self.mgr("delete", a, "--dry-run")
        self.assertEqual(res.returncode, 0)
        self.assertTrue(os.path.isfile(a))

    def mgr_outside(self, *args):
        """Run wallpaper-manager.sh from a working directory outside the library."""
        cwd = tempfile.mkdtemp(prefix="wp458-cwd-", dir="/tmp")
        try:
            return subprocess.run(["bash", os.path.join(HYPR, "wallpaper-manager.sh"), *args],
                                  env=os.environ.copy(), capture_output=True, text=True,
                                  timeout=60, cwd=cwd)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)

    def test_delete_root_symlink_by_bare_name_from_outside_is_refused(self):
        a = self.put("a.png")
        link = os.path.join(self.lib, "link.png")
        os.symlink(a, link)
        res = self.mgr_outside("delete", "link.png")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("refusing to delete a symlink", res.stderr)
        self.assertTrue(os.path.islink(link))
        self.assertTrue(os.path.isfile(a))

    def test_delete_subfolder_symlink_by_bare_name_from_outside_is_refused(self):
        n = self.put("nature/n.png")
        link = os.path.join(self.lib, "nature", "blink.png")
        os.symlink(n, link)
        res = self.mgr_outside("delete", "blink.png")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("refusing to delete a symlink", res.stderr)
        self.assertTrue(os.path.islink(link))
        self.assertTrue(os.path.isfile(n))
        res = self.mgr_outside("delete", "nature/blink.png")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("refusing to delete a symlink", res.stderr)
        self.assertTrue(os.path.islink(link))
        self.assertTrue(os.path.isfile(n))
        # An absolute path to the symlink is refused too.
        res = self.mgr_outside("delete", link)
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(os.path.islink(link) and os.path.isfile(n))

    def test_delete_dry_run_leaves_old_rotation_links_alone(self):
        root = self.put("same.png", "root")
        sub = self.put("nature/same.png", "sub")
        old = os.path.join(self.lib, "enabled", "same.png")
        os.symlink("../nature/same.png", old)
        before = sorted(os.listdir(os.path.join(self.lib, "enabled")))
        res = self.mgr_outside("delete", root, "--dry-run")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("dry-run: delete same.png", res.stdout)
        self.assertEqual(sorted(os.listdir(os.path.join(self.lib, "enabled"))), before)
        self.assertTrue(os.path.islink(old))
        self.assertEqual(os.readlink(old), "../nature/same.png")
        self.assertTrue(os.path.isfile(root) and os.path.isfile(sub))

    def test_delete_through_enabled_rotation_link_and_normal_files(self):
        sub = self.put("nature/n.png", "sub")
        other = self.put("other.png")
        self.assertEqual(self.mgr("enable", sub).returncode, 0)
        links = [f for f in os.listdir(os.path.join(self.lib, "enabled"))
                 if os.path.islink(os.path.join(self.lib, "enabled", f))]
        self.assertEqual(len(links), 1)
        res = self.mgr_outside("delete", os.path.join(self.lib, "enabled", links[0]))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(sub))
        self.assertEqual(os.listdir(os.path.join(self.lib, "enabled")), [])
        res = self.mgr_outside("delete", "other.png")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(other))
        sub2 = self.put("nature/m.png", "m")
        res = self.mgr_outside("delete", "m.png")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(sub2))

    def test_delete_active_wallpaper_shows_another(self):
        a = self.put("enabled/a.png", "a")
        self.put("enabled/b.png", "b")
        # The mocked swaybg exits at once, so record the active wallpaper directly.
        current = os.path.join(self.home, ".local", "state", "demiarch", "wallpaper-current")
        os.makedirs(os.path.dirname(current), exist_ok=True)
        with open(current, "w") as fh:
            fh.write(a + "\n")
        with open(current) as fh:
            self.assertEqual(fh.read().strip(), a)
        res = self.mgr("delete", a)
        self.assertEqual(res.returncode, 0, res.stderr)
        with open(current) as fh:
            now = fh.read().strip()
        self.assertNotEqual(now, a)
        self.assertTrue(os.path.isfile(now), now)

    # ------------------------------------------------------------ drag between folders
    def test_cards_are_drag_sources_and_folders_are_drop_targets(self):
        self.put("a.png")
        app = self.gallery()
        card = [c for c in self.cards(app) if getattr(c, "wallpaper_path", None)][0]
        targets = card.drag_source_get_target_list()
        self.assertIsNotNone(targets)
        found, _ = targets.find(self.Gdk.Atom.intern(self.wm.INTERNAL_DND_TARGET, False))
        self.assertTrue(found)
        inner = []

        def walk(w):
            if isinstance(w, self.Gtk.Button):
                inner.append(w)
            if isinstance(w, self.Gtk.Container):
                for c in w.get_children():
                    walk(c)
        walk(card)
        self.assertTrue(inner)
        for b in inner:
            self.assertIsNotNone(b.drag_source_get_target_list(), "card button not draggable")
        folder_card = [c for c in self.cards(app) if getattr(c, "wallpaper_path", None) is None][0]
        self.assertEqual(folder_card.folder_dest, "nature")
        bar = {b.get_label(): b for b in app.folder_bar.get_children()}
        self.assertEqual(bar["Library"].folder_dest, ".")
        self.assertEqual(bar["nature (0)"].folder_dest, "nature")
        # The window still accepts drops from the file manager (#198).
        found, _ = app.win.drag_dest_get_target_list().find(
            self.Gdk.Atom.intern("text/uri-list", False))
        self.assertTrue(found)

    def test_dragging_card_onto_folder_moves_it_and_selection(self):
        a = self.put("a.png")
        b = self.put("b.png")
        c = self.put("c.png")
        app = self.gallery()
        data = types.SimpleNamespace(get_data=lambda: (a + "\n" + b).encode(), get_uris=lambda: [])
        app.drag_paths = [a, b]
        got = types.SimpleNamespace()
        app.on_card_drag_data_get(None, None, types.SimpleNamespace(
            set=lambda atom, fmt, payload: setattr(got, "payload", payload)), 1, 0)
        self.assertEqual(got.payload.decode().split("\n"), [a, b])
        widget = types.SimpleNamespace(folder_dest="nature")
        finished = []
        self.Gtk.drag_finish = lambda *args: finished.append(args[1])
        try:
            app.on_folder_drop(widget, None, 0, 0, data, self.wm.DROP_TARGET_INTERNAL, 0)
        finally:
            del self.Gtk.drag_finish
        self.assertEqual(finished, [True])
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", "a.png")))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", "b.png")))
        self.assertTrue(os.path.isfile(c))
        self.assertEqual(self.status(app), "Moved 2 wallpaper(s) to nature")
        # Dragging a selected card carries the whole selection; an unselected one only itself.
        app.selected = {c}
        app.on_card_drag_begin(None, None, c)
        self.assertEqual(app.drag_paths, [c])

    def test_drop_from_files_onto_folder_imports_into_it(self):
        from urllib.parse import quote
        src = os.path.join(self.drop, "My Pic.png")
        with open(src, "w") as fh:
            fh.write("p")
        link = os.path.join(self.drop, "linked.png")
        os.symlink(src, link)
        app = self.gallery()
        widget = types.SimpleNamespace(folder_dest="nature")
        data = types.SimpleNamespace(get_uris=lambda: ["file://" + quote(src)],
                                     get_data=lambda: b"")
        self.Gtk.drag_finish = lambda *args: None
        try:
            app.on_folder_drop(widget, None, 0, 0, data, self.wm.DROP_TARGET_URI_LIST, 0)
            self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", "My Pic.png")))
            data = types.SimpleNamespace(get_uris=lambda: ["file://" + quote(link)],
                                         get_data=lambda: b"")
            app.on_folder_drop(widget, None, 0, 0, data, self.wm.DROP_TARGET_URI_LIST, 0)
        finally:
            del self.Gtk.drag_finish
        self.assertFalse(os.path.lexists(os.path.join(self.lib, "nature", "linked.png")))
        self.assertIn("linked.png: symlink, not imported", self.status(app))

    def test_window_drop_rejects_symlink_and_imports_spaced_name(self):
        from urllib.parse import quote
        src = os.path.join(self.drop, "Some Clip.mp4")
        with open(src, "w") as fh:
            fh.write("v")
        link = os.path.join(self.drop, "sym.png")
        os.symlink(src, link)
        app = self.gallery()
        self.assertTrue(app.import_dropped(["file://" + quote(src)]))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "Some Clip.mp4")))
        self.assertFalse(app.import_dropped(["file://" + quote(link), "https://example.com/x.png"]))
        self.assertFalse(os.path.lexists(os.path.join(self.lib, "sym.png")))
        status = self.status(app)
        self.assertIn("sym.png: symlink, not imported", status)
        self.assertIn("https://example.com/x.png: not a local file", status)

    # ------------------------------------------------------------ Add Wallpaper opens Files
    def test_add_wallpaper_opens_library_in_files(self):
        import time
        app = self.gallery()
        labels = []
        def walk(w):
            if isinstance(w, self.Gtk.Button) and w.get_label():
                labels.append(w.get_label())
            if isinstance(w, self.Gtk.Container):
                for c in w.get_children():
                    walk(c)
        walk(app.win)
        self.assertIn("Add Wallpaper", labels)
        app.on_add()
        deadline = time.time() + 5
        while time.time() < deadline and not os.path.exists(self.files_log):
            time.sleep(0.05)
        with open(self.files_log) as fh:
            self.assertEqual(fh.read().splitlines(), [self.lib])
        self.assertIn("in Files", self.status(app))
        with open(os.path.join(HYPR, "wallpaper-manager.py")) as fh:
            self.assertNotIn("FileChooserDialog", fh.read())

    def test_add_wallpaper_creates_missing_library_and_opens_viewed_folder(self):
        import time
        shutil.rmtree(self.lib)
        app = self.gallery()
        app.on_add()
        self.assertTrue(os.path.isdir(self.lib))
        os.makedirs(os.path.join(self.lib, "nature"))
        app.reload()
        app.open_folder("nature")
        app.on_add()
        want = os.path.join(self.lib, "nature")
        deadline = time.time() + 5
        lines = []
        while time.time() < deadline:
            if os.path.exists(self.files_log):
                with open(self.files_log) as fh:
                    lines = fh.read().splitlines()
                if want in lines:
                    break
            time.sleep(0.05)
        self.assertIn(want, lines)


if __name__ == "__main__":
    unittest.main(verbosity=2)
