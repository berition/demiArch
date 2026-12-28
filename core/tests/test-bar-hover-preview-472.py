#!/usr/bin/env python3
"""Bar hover preview shows the full window title, wrapped instead of ellipsized (demiArch #472).

GTK checks need a display. Without DISPLAY or WAYLAND_DISPLAY the test re-runs itself under
xvfb-run when that is available, so core/tests/run-all.sh exercises the GTK checks too.
"""
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
BAR_PY = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr", "demiarch-bar.py")

if (
    not os.environ.get("DISPLAY")
    and not os.environ.get("WAYLAND_DISPLAY")
    and not os.environ.get("DEMIARCH_TEST_472_XVFB")
    and shutil.which("xvfb-run")
):
    os.environ["DEMIARCH_TEST_472_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])


def load_bar_module():
    spec = importlib.util.spec_from_file_location("demiarch_bar", BAR_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bar = load_bar_module()

SHORT = "Terminal"
MID = "A moderately long window title here"
LONG_60 = "Inbox (3) - someone@example.com - Brave Browser and more text"
LONG_110 = (
    "Quarterly planning document - Google Docs - Brave and then some more words to push past "
    "eighty characters easily"
)
LONG_URL = "https://example.com/" + "averyveryverylongpathsegment" * 6
WIDE_TOKEN = "W" * 90


def have_gtk():
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return None
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
    except (ImportError, ValueError):
        return None
    if not Gtk.init_check()[0]:
        return None
    return Gtk


class TestPreviewTitleSource(unittest.TestCase):
    def test_preview_title_no_longer_ellipsizes_at_44_chars(self):
        src = Path(BAR_PY).read_text(encoding="utf-8")
        start = src.index("        def _show_hover_preview(")
        end = src.index("        def _schedule_hide_hover_preview(")
        body = src[start:end]
        self.assertNotIn("set_max_width_chars(44)", body)
        self.assertNotIn("set_ellipsize(3)", body)
        self.assertIn("fit_preview_title_label(", body)

    def test_every_taskbar_card_uses_the_same_hover_preview(self):
        # Cards inside workspace groups are built by one loop, so grouped cards share the fix.
        src = Path(BAR_PY).read_text(encoding="utf-8")
        self.assertEqual(src.count("self._show_hover_preview(c, bw, cw)"), 1)
        self.assertEqual(src.count("def _show_hover_preview("), 1)


class TestPreviewWidthCap(unittest.TestCase):
    def test_cap_matches_widest_card_on_normal_monitors(self):
        self.assertEqual(bar.preview_title_width_cap(1920), int(bar.TASKBAR_CARD_MAX_OUTER_PX))
        self.assertEqual(bar.preview_title_width_cap(1366), int(bar.TASKBAR_CARD_MAX_OUTER_PX))

    def test_cap_shrinks_to_stay_inside_narrow_monitors(self):
        cap = bar.preview_title_width_cap(300)
        self.assertLess(cap, int(bar.TASKBAR_CARD_MAX_OUTER_PX))
        self.assertLessEqual(cap + bar.PREVIEW_BOX_CHROME_PX + 2 * bar.PREVIEW_EDGE_MARGIN_PX, 300)
        self.assertGreaterEqual(bar.preview_title_width_cap(10), 1)


class TestPreviewOriginClamp(unittest.TestCase):
    def test_centered_preview_away_from_edges(self):
        px, py = bar.clamp_preview_origin(900, 1036, 200, 300, 60, 0, 0, 1920)
        self.assertEqual(px, 850)
        self.assertEqual(py, 1036 - 60 - 8)

    def test_left_edge_clamps(self):
        px, _py = bar.clamp_preview_origin(0, 1036, 80, 346, 60, 0, 0, 1920)
        self.assertEqual(px, bar.PREVIEW_EDGE_MARGIN_PX)
        px, _py = bar.clamp_preview_origin(1920, 1036, 80, 346, 60, 1920, 0, 1920)
        self.assertEqual(px, 1920 + bar.PREVIEW_EDGE_MARGIN_PX)

    def test_right_edge_clamps(self):
        px, _py = bar.clamp_preview_origin(1860, 1036, 60, 346, 60, 0, 0, 1920)
        self.assertEqual(px + 346, 1920 - bar.PREVIEW_EDGE_MARGIN_PX)
        px, _py = bar.clamp_preview_origin(3780, 1036, 60, 346, 60, 1920, 0, 1920)
        self.assertEqual(px + 346, 3840 - bar.PREVIEW_EDGE_MARGIN_PX)

    def test_multiline_height_grows_upward_and_stops_at_top_edge(self):
        _px, short_py = bar.clamp_preview_origin(900, 1036, 200, 300, 60, 0, 0, 1920)
        _px, tall_py = bar.clamp_preview_origin(900, 1036, 200, 346, 160, 0, 0, 1920)
        self.assertEqual(short_py - tall_py, 100)
        self.assertEqual(tall_py + 160 + 8, 1036)
        _px, huge_py = bar.clamp_preview_origin(900, 700, 200, 346, 900, 0, 120, 1920)
        self.assertEqual(huge_py, 120)

    def test_preview_wider_than_monitor_pins_to_left_margin(self):
        px, _py = bar.clamp_preview_origin(100, 500, 80, 400, 60, 0, 0, 320)
        self.assertEqual(px, bar.PREVIEW_EDGE_MARGIN_PX)

    def test_layer_shell_position_still_clamps_wrapped_width(self):
        self.assertEqual(bar.compute_preview_position(0, 40, 346, 1920, 44, gap=8), (4, 52))
        self.assertEqual(bar.compute_preview_position(1850, 60, 346, 1920, 44, gap=8), (1570, 52))


@unittest.skipUnless(have_gtk() is not None, "needs GTK3 and a display (or xvfb-run)")
class TestPreviewTitleLabel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gdk, GLib, Gtk, Pango

        cls.Gtk, cls.Gdk, cls.GLib, cls.Pango = Gtk, Gdk, GLib, Pango
        css = b".demiarch-preview-title { font-weight: 700; } .demiarch-preview-box { padding: 8px 12px; }"
        provider = Gtk.CssProvider()
        provider.load_from_data(css)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def pump(self):
        loop = self.GLib.MainLoop()
        self.GLib.timeout_add(60, loop.quit)
        loop.run()

    def make_preview(self):
        Gtk = self.Gtk
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_decorated(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.get_style_context().add_class("demiarch-preview-box")
        title = Gtk.Label(xalign=0.0)
        title.get_style_context().add_class("demiarch-preview-title")
        meta = Gtk.Label(label="brave-browser · workspace 2", xalign=0.0)
        box.pack_start(title, False, False, 0)
        box.pack_start(meta, False, False, 0)
        win.add(box)
        win.show_all()
        self.pump()
        return win, title

    def show_title(self, win, title, text, monitor_w=1920):
        bar.fit_preview_title_label(title, text, bar.preview_title_width_cap(monitor_w))
        win.resize(1, 1)
        win.show_all()
        self.pump()
        _min, pref = win.get_preferred_size()
        return {
            "size": tuple(win.get_size()),
            "pref": (pref.width, pref.height),
            "label_w": title.get_allocation().width,
            "lines": title.get_layout().get_line_count(),
            "ellipsized": title.get_layout().is_ellipsized(),
        }

    def test_long_titles_keep_full_text_and_wrap(self):
        Pango = self.Pango
        win, title = self.make_preview()
        try:
            cap = bar.preview_title_width_cap(1920)
            for text in (LONG_60, LONG_110, LONG_URL, WIDE_TOKEN):
                with self.subTest(title=text[:30]):
                    self.assertGreater(len(text), 44)
                    info = self.show_title(win, title, text)
                    self.assertEqual(title.get_text(), text)
                    self.assertFalse(info["ellipsized"])
                    self.assertEqual(title.get_ellipsize(), Pango.EllipsizeMode.NONE)
                    self.assertTrue(title.get_line_wrap())
                    self.assertEqual(title.get_line_wrap_mode(), Pango.WrapMode.WORD_CHAR)
                    self.assertGreater(info["lines"], 1)
                    self.assertLessEqual(info["label_w"], cap)
                    self.assertLessEqual(info["pref"][0], cap + bar.PREVIEW_BOX_CHROME_PX)
                    self.assertEqual(info["size"][0], info["pref"][0])
                    self.assertEqual(info["size"][1], info["pref"][1])
            self.assertGreater(len(LONG_110), 80)
        finally:
            win.destroy()

    def test_wrapped_title_height_grows_with_lines(self):
        win, title = self.make_preview()
        try:
            short = self.show_title(win, title, SHORT)
            long_ = self.show_title(win, title, LONG_110)
            url = self.show_title(win, title, LONG_URL)
            self.assertGreater(long_["size"][1], short["size"][1])
            self.assertGreater(url["size"][1], long_["size"][1])
        finally:
            win.destroy()

    def test_short_titles_stay_compact_on_one_line(self):
        win, title = self.make_preview()
        try:
            for text in (SHORT, MID):
                with self.subTest(title=text):
                    info = self.show_title(win, title, text)
                    self.assertEqual(info["lines"], 1)
                    self.assertEqual(title.get_text(), text)
                    self.assertFalse(info["ellipsized"])
            short = self.show_title(win, title, SHORT)
            self.show_title(win, title, LONG_URL)
            again = self.show_title(win, title, SHORT)
            # The reused popup shrinks back after a long, wrapped title.
            self.assertEqual(again["size"], short["size"])
            mid = self.show_title(win, title, MID)
            self.assertEqual(mid["lines"], 1)
            self.assertEqual(mid["size"][1], short["size"][1])
        finally:
            win.destroy()

    def test_narrow_monitor_keeps_popup_inside_edges(self):
        win, title = self.make_preview()
        try:
            monitor_w = 300
            info = self.show_title(win, title, LONG_URL, monitor_w=monitor_w)
            self.assertEqual(title.get_text(), LONG_URL)
            self.assertFalse(info["ellipsized"])
            self.assertLessEqual(info["pref"][0] + 2 * bar.PREVIEW_EDGE_MARGIN_PX, monitor_w)
            px, _py = bar.clamp_preview_origin(
                250, 560, 40, info["pref"][0], info["pref"][1], 0, 0, monitor_w
            )
            self.assertGreaterEqual(px, 0)
            self.assertLessEqual(px + info["pref"][0], monitor_w)
        finally:
            win.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
