#!/usr/bin/env python3
"""Wallpaper Manager folder card thumbnail previews (demiArch #461).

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
import types
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")
DEFAULT_SRC = os.path.join(os.path.dirname(HERE), "desktops", "shared", "wallpapers",
                           "demiarch-default.jpg")
MOCK = "#!/usr/bin/env bash\nexit 0\n"
COLORS = {"red": 0xff0000ff, "green": 0x00ff00ff, "blue": 0x0000ffff,
          "yellow": 0xffff00ff, "magenta": 0xff00ffff, "cyan": 0x00ffffff}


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


class Wallpaper461(unittest.TestCase):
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
        self.tmp = tempfile.mkdtemp(prefix="wp461-")
        self.home = os.path.join(self.tmp, "home")
        self.lib = os.path.join(self.home, "Pictures", "Wallpapers")
        self.bin = os.path.join(self.tmp, "bin")
        self.drop = os.path.join(self.tmp, "drop")
        for d in (self.lib, os.path.join(self.lib, "enabled"), self.bin, self.drop,
                  os.path.join(self.home, ".config", "hypr", "wallpapers")):
            os.makedirs(d, exist_ok=True)
        shutil.copy(DEFAULT_SRC, os.path.join(self.home, ".config", "hypr",
                                              "wallpapers", "demiarch-default.jpg"))
        for name in ("swaybg", "mpvpaper", "matugen", "hyprctl", "notify-send"):
            write_exec(os.path.join(self.bin, name), MOCK)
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
        self.apps = []

    def tearDown(self):
        for app in self.apps:
            app.win.destroy()
        os.environ.clear()
        os.environ.update(self.saved_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers
    def folder(self, name):
        path = os.path.join(self.lib, name)
        os.makedirs(path, exist_ok=True)
        return path

    def color(self, rel, name, w=320, h=180):
        path = os.path.join(self.lib, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pb = self.GdkPixbuf.Pixbuf.new(self.GdkPixbuf.Colorspace.RGB, False, 8, w, h)
        pb.fill(COLORS[name])
        pb.savev(path, "png", [], [])
        return path

    def gallery(self):
        app = self.wm.Gallery(self.dg, self.Gtk, self.GLib, self.GdkPixbuf, self.lib)
        app.show_all()
        self.apps.append(app)
        return app

    def cards(self, app):
        child = app.scroll.get_child()
        if isinstance(child, self.Gtk.Viewport):
            child = child.get_child()
        if not isinstance(child, self.Gtk.FlowBox):
            return []
        return [fb.get_child() for fb in child.get_children()]

    def folder_card(self, app, name):
        found = [c for c in self.cards(app) if getattr(c, "folder_dest", None) == name
                 and getattr(c, "wallpaper_path", None) is None]
        self.assertEqual(len(found), 1, "folder card " + name)
        return found[0]

    def preview_image(self, card):
        button = card.get_children()[0]
        self.assertIsInstance(button, self.Gtk.Button)
        return button.get_child()

    def pixel(self, pb, x, y):
        data = pb.get_pixels()
        i = y * pb.get_rowstride() + x * pb.get_n_channels()
        return tuple(data[i:i + 3])

    def near(self, got, name, tol=24):
        want = tuple((COLORS[name] >> s) & 0xff for s in (24, 16, 8))
        return all(abs(a - b) <= tol for a, b in zip(got, want))

    def preview_pixbuf(self, app, name):
        img = self.preview_image(self.folder_card(app, name))
        self.assertEqual(img.get_storage_type(), self.Gtk.ImageType.PIXBUF)
        pb = img.get_pixbuf()
        self.assertEqual((pb.get_width(), pb.get_height()),
                         (self.wm.CARD_W, self.wm.CARD_H))
        return pb

    def labels(self, widget, out=None):
        out = [] if out is None else out
        if isinstance(widget, self.Gtk.Label):
            out.append(widget.get_text())
        if isinstance(widget, self.Gtk.Container):
            for c in widget.get_children():
                self.labels(c, out)
        return out

    # ------------------------------------------------------------ previews
    def test_empty_folder_keeps_folder_icon(self):
        self.folder("empty")
        app = self.gallery()
        card = self.folder_card(app, "empty")
        img = self.preview_image(card)
        self.assertEqual(img.get_storage_type(), self.Gtk.ImageType.ICON_NAME)
        self.assertEqual(img.get_icon_name()[0], "folder")
        self.assertEqual(card.folder_preview, [])
        self.assertIn("0 wallpaper(s)", self.labels(card))

    def test_one_wallpaper_fills_the_card(self):
        self.folder("one")
        self.color("one/a.png", "red")
        app = self.gallery()
        pb = self.preview_pixbuf(app, "one")
        for x, y in ((10, 10), (290, 10), (10, 160), (290, 160), (150, 85)):
            got = self.pixel(pb, x, y)
            self.assertTrue(self.near(got, "red"), (x, y, got))
        preview = self.folder_card(app, "one").folder_preview
        self.assertEqual([os.path.basename(p) for p in preview], ["a.png"])

    def test_two_wallpapers_side_by_side(self):
        self.folder("two")
        self.color("two/a.png", "red")
        self.color("two/b.png", "green")
        pb = self.preview_pixbuf(self.gallery(), "two")
        self.assertTrue(self.near(self.pixel(pb, 60, 85), "red"), self.pixel(pb, 60, 85))
        self.assertTrue(self.near(self.pixel(pb, 240, 85), "green"), self.pixel(pb, 240, 85))

    def quadrants(self, pb):
        return [self.pixel(pb, x, y) for x, y in ((70, 40), (230, 40), (70, 130), (230, 130))]

    def test_three_wallpapers_use_three_grid_cells(self):
        self.folder("three")
        for n, c in (("a", "red"), ("b", "green"), ("c", "blue")):
            self.color("three/" + n + ".png", c)
        pb = self.preview_pixbuf(self.gallery(), "three")
        q = self.quadrants(pb)
        for got, want in zip(q[:3], ("red", "green", "blue")):
            self.assertTrue(self.near(got, want), q)
        self.assertEqual(q[3][0:3], (0, 0, 0), q)  # the unused cell stays empty

    def test_four_or_more_wallpapers_show_first_four(self):
        self.folder("many")
        names = (("a", "red"), ("b", "green"), ("c", "blue"), ("d", "yellow"), ("e", "magenta"))
        for n, c in names:
            self.color("many/" + n + ".png", c)
        app = self.gallery()
        q = self.quadrants(self.preview_pixbuf(app, "many"))
        for got, want in zip(q, ("red", "green", "blue", "yellow")):
            self.assertTrue(self.near(got, want), q)
        card = self.folder_card(app, "many")
        self.assertEqual([os.path.basename(p) for p in card.folder_preview],
                         ["a.png", "b.png", "c.png", "d.png"])
        self.assertIn("5 wallpaper(s)", self.labels(card))

    def test_broken_file_shows_placeholder_and_video_uses_cached_frame(self):
        self.folder("mixed")
        with open(os.path.join(self.lib, "mixed", "a-broken.png"), "w") as fh:
            fh.write("not a picture")
        self.color("mixed/b.png", "green")
        clip = os.path.join(self.lib, "mixed", "c.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=c=blue:s=320x180:d=1", "-pix_fmt", "yuv420p", clip],
                       check=True, timeout=60)
        app = self.gallery()
        card = self.folder_card(app, "mixed")
        self.assertEqual(len(card.folder_preview), 3)
        q = self.quadrants(self.preview_pixbuf(app, "mixed"))
        self.assertFalse(self.near(q[0], "green"))
        self.assertTrue(self.near(q[1], "green"), q)
        self.assertTrue(self.near(q[2], "blue", tol=40), q)

    def test_symlinks_in_folder_are_not_previewed(self):
        self.folder("links")
        real = self.color("links/a.png", "red")
        outside = os.path.join(self.drop, "outside.png")
        pb = self.GdkPixbuf.Pixbuf.new(self.GdkPixbuf.Colorspace.RGB, False, 8, 32, 32)
        pb.fill(COLORS["blue"])
        pb.savev(outside, "png", [], [])
        os.symlink(outside, os.path.join(self.lib, "links", "b-link.png"))
        os.symlink(real, os.path.join(self.lib, "links", "c-link.png"))
        app = self.gallery()
        card = self.folder_card(app, "links")
        self.assertEqual([os.path.basename(p) for p in card.folder_preview], ["a.png"])
        pix = self.preview_pixbuf(app, "links")
        self.assertTrue(self.near(self.pixel(pix, 290, 160), "red"))

    # ------------------------------------------------------------ refresh
    def test_preview_refreshes_after_move_import_and_delete(self):
        self.folder("dest")
        a = self.color("a.png", "red")
        app = self.gallery()
        self.assertEqual(self.folder_card(app, "dest").folder_preview, [])
        # Internal drag of a card onto the folder card.
        data = types.SimpleNamespace(get_data=lambda: a.encode(), get_uris=lambda: [])
        self.Gtk.drag_finish = lambda *args: None
        try:
            app.on_folder_drop(self.folder_card(app, "dest"), None, 0, 0, data,
                               self.wm.DROP_TARGET_INTERNAL, 0)
        finally:
            del self.Gtk.drag_finish
        card = self.folder_card(app, "dest")
        self.assertEqual([os.path.basename(p) for p in card.folder_preview], ["a.png"])
        self.assertTrue(self.near(self.pixel(self.preview_pixbuf(app, "dest"), 150, 85), "red"))
        # External file drop onto the folder card.
        from urllib.parse import quote
        src = os.path.join(self.drop, "b.png")
        pb = self.GdkPixbuf.Pixbuf.new(self.GdkPixbuf.Colorspace.RGB, False, 8, 64, 64)
        pb.fill(COLORS["green"])
        pb.savev(src, "png", [], [])
        data = types.SimpleNamespace(get_uris=lambda: ["file://" + quote(src)],
                                     get_data=lambda: b"")
        self.Gtk.drag_finish = lambda *args: None
        try:
            app.on_folder_drop(self.folder_card(app, "dest"), None, 0, 0, data,
                               self.wm.DROP_TARGET_URI_LIST, 0)
        finally:
            del self.Gtk.drag_finish
        card = self.folder_card(app, "dest")
        self.assertEqual([os.path.basename(p) for p in card.folder_preview], ["a.png", "b.png"])
        pix = self.preview_pixbuf(app, "dest")
        self.assertTrue(self.near(self.pixel(pix, 60, 85), "red"))
        self.assertTrue(self.near(self.pixel(pix, 240, 85), "green"))
        # Deleting both brings the folder icon back.
        for n in ("a.png", "b.png"):
            res = subprocess.run(
                ["bash", os.path.join(HYPR, "wallpaper-manager.sh"), "delete",
                 os.path.join(self.lib, "dest", n)],
                env=os.environ.copy(), capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
        app.reload()
        card = self.folder_card(app, "dest")
        self.assertEqual(card.folder_preview, [])
        self.assertEqual(self.preview_image(card).get_icon_name()[0], "folder")

    def test_preview_follows_folder_rename(self):
        self.folder("old")
        self.color("old/a.png", "blue")
        app = self.gallery()
        res = subprocess.run(["bash", os.path.join(HYPR, "wallpaper-manager.sh"),
                              "folder-rename", "old", "new"],
                             env=os.environ.copy(), capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        app.reload()
        card = self.folder_card(app, "new")
        self.assertEqual([os.path.basename(p) for p in card.folder_preview], ["a.png"])

    # ------------------------------------------------------------ existing behavior
    def test_folder_card_click_opens_folder_and_keeps_drop_targets(self):
        self.folder("nature")
        self.color("nature/a.png", "red")
        self.color("root.png", "green")
        app = self.gallery()
        card = self.folder_card(app, "nature")
        button = card.get_children()[0]
        for w in (card, button):
            targets = w.drag_dest_get_target_list()
            self.assertIsNotNone(targets)
            found, _ = targets.find(self.Gdk.Atom.intern(self.wm.INTERNAL_DND_TARGET, False))
            self.assertTrue(found)
            found, _ = targets.find(self.Gdk.Atom.intern("text/uri-list", False))
            self.assertTrue(found)
            self.assertEqual(w.folder_dest, "nature")
        self.assertEqual(button.get_tooltip_text(), "Open nature")
        labels = self.labels(card)
        self.assertIn("nature", labels)
        self.assertIn("1 wallpaper(s)", labels)
        # No switch on the folder card (proximity rule with neighboring wallpaper cards).
        def switches(w):
            n = isinstance(w, self.Gtk.Switch)
            if isinstance(w, self.Gtk.Container):
                n += sum(switches(c) for c in w.get_children())
            return n
        self.assertEqual(switches(card), 0)
        button.clicked()
        self.assertEqual(app.view, "nature")
        self.assertEqual([os.path.basename(p) for p in app.visible], ["a.png"])

    def test_folder_cards_hidden_while_searching(self):
        self.folder("nature")
        self.color("nature/leaf.png", "red")
        app = self.gallery()
        self.folder_card(app, "nature")
        app.search.set_text("leaf")
        self.assertEqual([c for c in self.cards(app) if getattr(c, "folder_dest", None)], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
