#!/usr/bin/env python3
"""Scroll position stays put across GTK3 settings updates (demiArch #549).

Checks the shared helpers in demiarch_gtk.py:
- install_scroll_guard / install_window_scroll_guards stop a programmatic grab_focus()
  from scrolling the view, while Tab still scrolls the focused widget into view.
- preserve_scroll keeps the saved position when a scrolled container is emptied,
  laid out, and filled again.

  xvfb-run -a python3 core/tests/test-gtk-scroll-preserve-549.py
"""
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")


def pump(Gtk, seconds=0.25):
    end = time.time() + seconds
    while time.time() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


class ScrollPreserveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gtk
        if not Gtk.init_check()[0]:
            raise unittest.SkipTest("no display")
        sys.path.insert(0, HYPR)
        import demiarch_gtk as dg
        dg.init()
        cls.Gtk = Gtk
        cls.Gdk = Gdk
        cls.dg = dg

    def make_window(self, rows=24):
        Gtk = self.Gtk
        win = self.dg.SettingsWindow("Scroll", 420, 320)
        scroll, body = self.dg.scrolled_card_list(win)
        buttons = []
        for n in range(rows):
            button = Gtk.Button(label="row %d" % n)
            button.set_size_request(-1, 36)
            body.pack_start(button, False, False, 0)
            buttons.append(button)
        win.show_all()
        pump(Gtk, 0.3)
        return win, scroll, body, buttons

    def tearDown(self):
        for win in list(self.Gtk.Window.list_toplevels()):
            win.destroy()
        pump(self.Gtk, 0.05)

    def test_window_installs_scroll_guard(self):
        win, scroll, _body, _buttons = self.make_window()
        self.assertTrue(getattr(scroll, "_demiarch_scroll_guard", False))
        viewport = scroll.get_child()
        self.assertIsInstance(viewport, self.Gtk.Viewport)
        self.assertIs(viewport.get_focus_vadjustment(), scroll._demiarch_dummy_vadj)

    def test_programmatic_focus_does_not_jump(self):
        win, scroll, _body, buttons = self.make_window()
        adj = scroll.get_vadjustment()
        adj.set_value(0)
        pump(self.Gtk, 0.15)
        buttons[-1].grab_focus()
        pump(self.Gtk, 0.25)
        self.assertEqual(adj.get_value(), 0.0)
        self.assertIs(win.get_focus(), buttons[-1])

    def test_tab_scrolls_focused_widget_into_view(self):
        win, scroll, _body, buttons = self.make_window()
        adj = scroll.get_vadjustment()
        buttons[0].grab_focus()
        adj.set_value(0)
        pump(self.Gtk, 0.15)
        # Drive Tab the way GTK does: the key press arms the keyboard follow, then focus moves.
        event = self.Gdk.Event.new(self.Gdk.EventType.KEY_PRESS)
        event.keyval = self.Gdk.KEY_Tab
        win.emit("key-press-event", event)
        for button in buttons[1:]:
            button.grab_focus()
            pump(self.Gtk, 0.05)
            if button is not buttons[-1]:
                win.emit("key-press-event", event)
        pump(self.Gtk, 0.2)
        self.assertIs(win.get_focus(), buttons[-1])
        self.assertGreater(adj.get_value(), 100)

    def test_preserve_scroll_across_empty_rebuild(self):
        Gtk = self.Gtk
        _win, scroll, body, _buttons = self.make_window()
        adj = scroll.get_vadjustment()
        target = min(300.0, adj.get_upper() - adj.get_page_size())
        adj.set_value(target)
        pump(Gtk, 0.15)
        before = adj.get_value()
        self.assertGreater(before, 100)
        with self.dg.preserve_scroll(scroll):
            for child in list(body.get_children()):
                body.remove(child)
                child.destroy()
            pump(Gtk, 0.05)
            for n in range(24):
                button = Gtk.Button(label="new %d" % n)
                button.set_size_request(-1, 36)
                body.pack_start(button, False, False, 0)
            body.show_all()
        pump(Gtk, 0.3)
        self.assertAlmostEqual(adj.get_value(), before, delta=2.0)

    def test_preserve_scroll_clamps_when_content_shrinks(self):
        Gtk = self.Gtk
        _win, scroll, body, _buttons = self.make_window()
        adj = scroll.get_vadjustment()
        adj.set_value(adj.get_upper() - adj.get_page_size())
        pump(Gtk, 0.15)
        with self.dg.preserve_scroll(scroll):
            children = list(body.get_children())
            for child in children[6:]:
                body.remove(child)
                child.destroy()
        pump(Gtk, 0.3)
        maximum = max(adj.get_lower(), adj.get_upper() - adj.get_page_size())
        self.assertLessEqual(adj.get_value(), maximum + 0.5)
        self.assertGreaterEqual(adj.get_value(), adj.get_lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
