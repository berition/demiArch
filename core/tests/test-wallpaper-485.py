#!/usr/bin/env python3
"""Wallpaper Manager Ctrl/Shift multi-select works anywhere on any card (#485).

Clicks and drags are sent as real pointer events with xdotool under Xvfb, so the checks
follow the same event routing a user gets: the Active card's thumbnail and "Showing"
button, every card's filename and "In Rotation" labels, and the card padding.

Uses a temporary HOME and mocked swaybg, mpvpaper, matugen, hyprctl and notify-send, so
nothing touches the host.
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


class Wallpaper485(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("xdotool"):
            raise unittest.SkipTest("xdotool is needed to send real pointer events")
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
        from PIL import Image
        self.tmp = tempfile.mkdtemp(prefix="wp485-")
        self.home = os.path.join(self.tmp, "home")
        self.lib = os.path.join(self.home, "Pictures", "Wallpapers")
        self.bin = os.path.join(self.tmp, "bin")
        state = os.path.join(self.home, ".local", "state", "demiarch")
        for d in (self.lib, state, self.bin,
                  os.path.join(self.home, ".config", "hypr", "wallpapers")):
            os.makedirs(d, exist_ok=True)
        shutil.copy(DEFAULT_SRC, os.path.join(self.home, ".config", "hypr",
                                              "wallpapers", "demiarch-default.jpg"))
        for name in ("a.png", "b.png", "c.png", "d.png", "e.png", "f.png"):
            Image.new("RGB", (64, 36), (100, 50, 20)).save(os.path.join(self.lib, name))
        with open(os.path.join(state, "wallpaper-current"), "w") as fh:
            fh.write(os.path.join(self.lib, "a.png") + "\n")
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
    def pump(self, seconds=0.3):
        end = time.time() + seconds
        while time.time() < end:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def gallery(self):
        app = self.wm.Gallery(self.dg, self.Gtk, self.GLib, self.GdkPixbuf, self.lib)
        # Tall enough that every card is on screen, so pointer events can reach it.
        app.win.resize(1100, 1000)
        app.show_all()
        self.apps.append(app)
        self.pump(0.6)
        return app

    def flow(self, app):
        child = app.scroll.get_child()
        if isinstance(child, self.Gtk.Viewport):
            child = child.get_child()
        return child

    def cards(self, app):
        return [fb.get_child() for fb in self.flow(app).get_children()]

    def card(self, app, name):
        for c in self.cards(app):
            if os.path.basename(getattr(c, "wallpaper_path", "") or "") == name:
                return c
        self.fail(f"no card for {name}")

    def folder_card(self, app, name):
        for c in self.cards(app):
            if getattr(c, "wallpaper_path", None) is None and name in self.texts(c):
                return c
        self.fail(f"no folder card for {name}")

    def walk(self, widget, out=None):
        out = [] if out is None else out
        out.append(widget)
        if isinstance(widget, self.Gtk.Container):
            for c in widget.get_children():
                self.walk(c, out)
        return out

    def texts(self, widget):
        return [w.get_text() for w in self.walk(widget) if isinstance(w, self.Gtk.Label)]

    def find(self, card, cls, text=None):
        Gtk = self.Gtk
        for w in self.walk(card):
            if not isinstance(w, cls):
                continue
            if text is None:
                return w
            if isinstance(w, Gtk.Label) and w.get_text() == text:
                return w
            if isinstance(w, Gtk.Button) and w.get_label() == text:
                return w
        self.fail(f"no {cls.__name__} {text!r} in card")

    def spot(self, app, name, where):
        """Root coordinates of a place on the card for wallpaper NAME."""
        Gtk = self.Gtk
        card = self.card(app, name)
        if where == "padding-left":
            widget, fx, fy = card, 0.004, 0.5
        elif where == "padding-bottom":
            widget, fx, fy = card, 0.5, 0.995
        elif where == "thumbnail":
            widget, fx, fy = self.find(card, Gtk.Image), 0.5, 0.5
        elif where == "name":
            widget, fx, fy = self.find(card, Gtk.Label, name), 0.1, 0.5
        elif where == "rotation-label":
            widget, fx, fy = self.find(card, Gtk.Label, "In Rotation"), 0.5, 0.5
        elif where == "action":
            label = "Showing" if name == "a.png" else "Set Now"
            widget, fx, fy = self.find(card, Gtk.Button, label), 0.5, 0.5
        elif where == "switch":
            widget, fx, fy = self.find(card, Gtk.Switch), 0.5, 0.5
        elif where == "badge":
            widget, fx, fy = self.find(card, Gtk.Label, "Active"), 0.5, 0.5
        else:
            raise ValueError(where)
        alloc = widget.get_allocation()
        top = widget.get_toplevel()
        x, y = widget.translate_coordinates(top, int(alloc.width * fx), int(alloc.height * fy))
        origin = top.get_window().get_root_origin()
        rx, ry = origin[-2] + x, origin[-1] + y
        self.assertTrue(0 <= ry < top.get_window().get_height(),
                        f"{where} on {name} is outside the visible window")
        return rx, ry

    def xdo(self, *args):
        subprocess.run(["xdotool", *map(str, args)], check=True, timeout=10)

    def click(self, xy, mods=(), button=1):
        for m in mods:
            self.xdo("keydown", m)
        self.xdo("mousemove", xy[0], xy[1], "click", button)
        for m in mods:
            self.xdo("keyup", m)
        self.pump(0.5)

    def drag(self, start, end):
        self.xdo("mousemove", start[0], start[1], "mousedown", 1)
        self.pump(0.2)
        for i in range(1, 13):
            self.xdo("mousemove", int(start[0] + (end[0] - start[0]) * i / 12),
                     int(start[1] + (end[1] - start[1]) * i / 12))
            self.pump(0.05)
        self.pump(0.3)
        self.xdo("mouseup", 1)
        self.pump(1.0)

    def selected(self, app):
        return sorted(os.path.basename(p) for p in app.selected)

    def clear(self, app):
        app.selected.clear()
        app.anchor = None
        app.refresh_selection()

    def status(self, app):
        return app.win.status.get_text()

    def active(self, app):
        return sorted(os.path.basename(it["path"]) for it in app.items if it["active"])

    # ------------------------------------------------------------ dead zones
    def test_ctrl_and_shift_click_anywhere_on_active_card_selects(self):
        app = self.gallery()
        self.assertEqual(self.active(app), ["a.png"])
        for where in ("thumbnail", "action", "badge", "name", "rotation-label",
                      "padding-left", "padding-bottom", "switch"):
            for mod in ("ctrl", "shift"):
                self.clear(app)
                self.click(self.spot(app, "a.png", where), (mod,))
                self.assertEqual(self.selected(app), ["a.png"],
                                 f"{mod}+click on {where} of the Active card")
        self.assertEqual(self.active(app), ["a.png"])

    def test_ctrl_and_shift_click_on_labels_and_padding_of_other_cards_selects(self):
        app = self.gallery()
        for name in ("b.png", "c.png"):
            for where in ("name", "rotation-label", "padding-left", "padding-bottom",
                          "thumbnail", "action", "switch"):
                for mod in ("ctrl", "shift"):
                    self.clear(app)
                    self.click(self.spot(app, name, where), (mod,))
                    self.assertEqual(self.selected(app), [name],
                                     f"{mod}+click on {where} of {name}")

    def test_ctrl_click_on_label_toggles_and_shift_click_on_padding_extends(self):
        app = self.gallery()
        self.click(self.spot(app, "b.png", "name"), ("ctrl",))
        self.assertEqual(self.selected(app), ["b.png"])
        self.click(self.spot(app, "d.png", "padding-left"), ("shift",))
        self.assertEqual(self.selected(app), ["b.png", "c.png", "d.png"])
        self.click(self.spot(app, "c.png", "rotation-label"), ("ctrl",))
        self.assertEqual(self.selected(app), ["b.png", "d.png"])
        highlighted = [os.path.basename(c.wallpaper_path) for c in self.cards(app)
                       if getattr(c, "wallpaper_path", None)
                       and c.get_style_context().has_class("wallpaper-selected")]
        self.assertEqual(sorted(highlighted), ["b.png", "d.png"])

    def test_right_click_and_plain_click_on_labels_do_not_select(self):
        app = self.gallery()
        self.click(self.spot(app, "b.png", "name"), ("ctrl",), button=3)
        self.assertEqual(self.selected(app), [])
        self.click(self.spot(app, "b.png", "name"))
        self.click(self.spot(app, "b.png", "padding-left"))
        self.assertEqual(self.selected(app), [])
        self.assertEqual(self.active(app), ["a.png"])

    def test_ctrl_click_in_gap_between_cards_selects_nothing(self):
        app = self.gallery()
        flow = self.flow(app)
        children = flow.get_children()
        first, second = children[0].get_allocation(), children[1].get_allocation()
        self.assertEqual(os.path.basename(children[0].get_child().wallpaper_path), "a.png")
        gap_x = (first.x + first.width + second.x) // 2
        self.assertIsNone(flow.get_child_at_pos(gap_x, first.y + first.height // 2))
        top = flow.get_toplevel()
        x, y = flow.translate_coordinates(top, gap_x, first.y + first.height // 2)
        origin = top.get_window().get_root_origin()
        self.click((origin[-2] + x, origin[-1] + y), ("ctrl",))
        self.assertEqual(self.selected(app), [])
        rows = sorted({c.get_allocation().y for c in children})
        self.assertGreater(len(rows), 1)
        gap_y = (first.y + first.height + rows[1]) // 2
        self.assertIsNone(flow.get_child_at_pos(first.x + first.width // 2, gap_y))
        x, y = flow.translate_coordinates(top, first.x + first.width // 2, gap_y)
        self.click((origin[-2] + x, origin[-1] + y), ("ctrl",))
        self.assertEqual(self.selected(app), [])

    # ------------------------------------------------------------ plain clicks unchanged
    def test_plain_click_on_active_card_does_not_apply_or_select(self):
        app = self.gallery()
        self.add_nature(app)
        for where in ("thumbnail", "action"):
            self.click(self.spot(app, "a.png", where))
            self.pump(0.8)
            self.assertNotIn("Setting", self.status(app), f"plain click on active {where}")
            self.assertEqual(self.selected(app), [])
            self.assertEqual(self.active(app), ["a.png"])
        card = self.card(app, "a.png")
        self.assertTrue(card.get_style_context().has_class("active"))
        self.assertIn("Active", self.texts(card))

    def test_active_card_thumbnail_keeps_its_dimmed_look(self):
        app = self.gallery()
        image = self.find(self.card(app, "a.png"), self.Gtk.Image)
        other = self.find(self.card(app, "b.png"), self.Gtk.Image)
        self.assertFalse(image.is_sensitive(), "active thumbnail should look dimmed")
        self.assertTrue(other.is_sensitive())

    def test_plain_click_on_inactive_thumbnail_and_set_now_applies(self):
        app = self.gallery()
        self.click(self.spot(app, "b.png", "thumbnail"))
        self.pump(1.0)
        self.assertTrue(self.status(app).startswith(("Setting b.png", "Showing b.png",
                                                     "Could not set b.png")),
                        self.status(app))
        self.assertEqual(self.selected(app), [])
        app2 = self.gallery()
        self.click(self.spot(app2, "c.png", "action"))
        self.pump(1.0)
        self.assertTrue(self.status(app2).startswith(("Setting c.png", "Showing c.png",
                                                      "Could not set c.png")),
                        self.status(app2))

    def test_plain_click_on_rotation_switch_toggles_and_ctrl_click_only_selects(self):
        app = self.gallery()

        def in_rotation(name):
            return [it["status"] for it in app.items
                    if os.path.basename(it["path"]) == name][0] == "enabled"
        before = in_rotation("b.png")
        self.click(self.spot(app, "b.png", "switch"), ("ctrl",))
        self.pump(0.5)
        self.assertEqual(self.selected(app), ["b.png"])
        self.assertEqual(in_rotation("b.png"), before)
        self.clear(app)
        self.click(self.spot(app, "b.png", "switch"))
        self.pump(0.8)
        self.assertEqual(in_rotation("b.png"), not before)
        self.assertEqual(self.selected(app), [])

    # ------------------------------------------------------------ drag and drop
    def add_nature(self, app):
        """Add the nature folder before working out drag start coordinates, since its
        folder card shifts the wallpaper cards."""
        os.makedirs(os.path.join(self.lib, "nature"), exist_ok=True)
        app.reload()
        self.pump(0.6)

    def drag_to_nature(self, app, start):
        target = self.folder_card(app, "nature")
        alloc = target.get_allocation()
        top = target.get_toplevel()
        x, y = target.translate_coordinates(top, alloc.width // 2, alloc.height // 2)
        origin = top.get_window().get_root_origin()
        self.drag(start, (origin[-2] + x, origin[-1] + y))

    def test_drag_active_card_onto_folder_moves_it(self):
        app = self.gallery()
        self.add_nature(app)
        for where in ("thumbnail", "action"):
            if not os.path.exists(os.path.join(self.lib, "a.png")):
                break
            self.drag_to_nature(app, self.spot(app, "a.png", where))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", "a.png")),
                        "dragging the Active card did not move it")

    def test_drag_selected_card_moves_whole_selection(self):
        app = self.gallery()
        self.add_nature(app)
        self.click(self.spot(app, "b.png", "name"), ("ctrl",))
        self.click(self.spot(app, "c.png", "padding-bottom"), ("ctrl",))
        self.assertEqual(self.selected(app), ["b.png", "c.png"])
        self.drag_to_nature(app, self.spot(app, "b.png", "thumbnail"))
        for name in ("b.png", "c.png"):
            self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", name)), name)
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "d.png")))

    def test_drag_inactive_card_onto_folder_moves_it(self):
        app = self.gallery()
        self.add_nature(app)
        self.drag_to_nature(app, self.spot(app, "d.png", "thumbnail"))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "nature", "d.png")))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "e.png")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
