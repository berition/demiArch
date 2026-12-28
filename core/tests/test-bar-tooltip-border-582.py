#!/usr/bin/env python3
"""Bar tooltips get the bar's secondary outer black border (demiArch #582).

The outer ring is the border of the tooltip window (tooltip / tooltip.background) and the
primary border moves to the tooltip's child box (tooltip > box). Checks the generated CSS
and, under a display, the rendered GtkTooltipWindow on first show and after hide/re-show.
HOME and XDG_* are isolated in a temporary directory. Without a display the test re-runs
itself under xvfb-run when that is available.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")

# Always use a fresh Xvfb display when available: on some shared X displays the synthetic
# pointer hover never opens the tooltip.
if not os.environ.get("DEMIARCH_TEST_582_XVFB") and shutil.which("xvfb-run"):
    os.environ["DEMIARCH_TEST_582_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])

_TMP = tempfile.mkdtemp(prefix="bar-tooltip-border-582-")
HOME = os.path.join(_TMP, "home")
for sub in ("", ".config", ".config/demiarch", ".config/hypr", ".config/waybar", ".local/state", ".cache"):
    os.makedirs(os.path.join(HOME, sub), exist_ok=True)
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["XDG_STATE_HOME"] = os.path.join(HOME, ".local", "state")
os.environ["XDG_CACHE_HOME"] = os.path.join(HOME, ".cache")
os.environ["XDG_DATA_HOME"] = os.path.join(HOME, ".local", "share")
sys.path.insert(0, HYPR)


def load_bar():
    spec = importlib.util.spec_from_file_location(
        "demiarch_bar_582", os.path.join(HYPR, "demiarch-bar.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bar = load_bar()

RING = "rgba(0, 0, 0, 0.933)"


def blocks(css):
    """List of (selector list, declarations) in source order."""
    out = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selectors = [s.strip() for s in match.group(1).strip().split(",")]
        out.append((selectors, match.group(2)))
    return out


def declarations(css, selector):
    return "\n".join(body for sels, body in blocks(css) if selector in sels)


def last_border(css, selector):
    body = declarations(css, selector)
    found = re.findall(r"border:\s*([0-9.]+)px solid ([^;]+);", body)
    radius = re.findall(r"border-radius:\s*([0-9.]+)px;", body)
    if not found:
        return None
    return (found[-1][0], found[-1][1].strip(), radius[-1] if radius else None)


class TestTooltipRingCss(unittest.TestCase):
    def css(self, **cfg):
        base = {"border_size": 3.0, "rounding": 7.0}
        base.update(cfg)
        return bar.build_bar_css(bar.DEFAULT_PALETTE, base)

    def test_outer_ring_on_tooltip_window(self):
        css = self.css()
        for selector in ("tooltip", "tooltip.background"):
            self.assertEqual(last_border(css, selector), ("3", RING, "10"), selector)
        body = declarations(css, "tooltip")
        self.assertIn("background-color: transparent;", body)
        self.assertIn("padding: 0;", body)

    def test_primary_border_moves_to_child_box(self):
        css = self.css()
        for selector in ("tooltip > box", "tooltip.background > box"):
            self.assertEqual(last_border(css, selector), ("3", "@primary", "7"), selector)
            body = declarations(css, selector)
            self.assertIn("background-color: @container;", body)
            self.assertIn("margin: -3px;", body)

    def test_ring_follows_border_size(self):
        css = self.css(border_size=5.0, rounding=12.0)
        self.assertEqual(last_border(css, "tooltip"), ("5", RING, "17"))
        self.assertEqual(last_border(css, "tooltip > box"), ("5", "@primary", "12"))
        self.assertIn("margin: -1px;", declarations(css, "tooltip > box"))

    def test_square_corners_stay_square(self):
        css = self.css(rounding=0.0)
        self.assertEqual(last_border(css, "tooltip"), ("3", RING, "0"))

    def test_ring_off_keeps_single_primary_border(self):
        css = self.css(outer_border_ring=False)
        self.assertEqual(last_border(css, "tooltip"), ("3", "@primary", "7"))
        self.assertNotIn(RING, css)
        self.assertEqual(declarations(css, "tooltip > box"), "")

    def test_zero_border_has_no_ring(self):
        css = self.css(border_size=0.0)
        self.assertNotIn(RING, css)
        self.assertEqual(declarations(css, "tooltip > box"), "")

    def test_hover_preview_keeps_primary_border_only(self):
        css = self.css()
        self.assertEqual(last_border(css, "window.demiarch-preview-window"), ("3", "@primary", "7"))

    def test_custom_primary_color_kept_on_inner_border(self):
        settings = dict(bar.bar_tooltip_border_settings({"border_size": 3.0, "rounding": 7.0}))
        settings["color"] = "#ff8800"
        css = bar.bar_tooltip_outer_ring_css({"border_size": 3.0}, settings)
        self.assertEqual(last_border(css, "tooltip > box"), ("3", "#ff8800", "7"))


def have_gtk():
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return False
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
    except (ImportError, ValueError):
        return False
    return bool(Gtk.init_check()[0])


RENDER = r'''
import json, subprocess, sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib
prov = Gtk.CssProvider()
errors = []
prov.connect("parsing-error", lambda _p, _s, err: errors.append(str(err)))
prov.load_from_data(open(sys.argv[1], "rb").read())
Gtk.StyleContext.add_provider_for_screen(
    Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
win = Gtk.Window()
win.move(100, 100)
b = Gtk.Button(label="hover me please")
b.set_tooltip_text("tooltip text")
win.add(b)
win.show_all()
shots = []
def hover():
    subprocess.run(["xdotool", "mousemove", "5", "5"])
    subprocess.run(["xdotool", "mousemove", "120", "115"])
    return False
def bands(seq):
    runs = []
    for p in seq:
        if runs and runs[-1][0] == p:
            runs[-1][1] += 1
        else:
            runs.append([p, 1])
    return runs
def dump():
    for w in Gtk.Window.list_toplevels():
        if type(w).__name__ != "GtkTooltipWindow" or not w.get_visible():
            continue
        W, H = w.get_size()
        pb = Gdk.pixbuf_get_from_window(w.get_window(), 0, 0, W, H)
        n = pb.get_n_channels(); px = pb.get_pixels(); rs = pb.get_rowstride()
        row = [list(px[(H // 2) * rs + x * n:(H // 2) * rs + x * n + 3]) for x in range(W)]
        col = [list(px[y * rs + (W // 2) * n: y * rs + (W // 2) * n + 3]) for y in range(H)]
        shots.append({"size": [W, H], "row": bands(row), "col": bands(col)})
    subprocess.run(["xdotool", "mousemove", "5", "5"])
    return False
def finish():
    print(json.dumps({"errors": errors, "shots": shots}))
    Gtk.main_quit()
    return False
GLib.timeout_add(400, hover)
GLib.timeout_add(2000, dump)
GLib.timeout_add(2700, hover)
GLib.timeout_add(4300, dump)
GLib.timeout_add(4600, finish)
Gtk.main()
'''


@unittest.skipUnless(have_gtk(), "GTK3 display not available")
@unittest.skipUnless(shutil.which("xdotool"), "xdotool not available")
class TestRenderedTooltip(unittest.TestCase):
    def render(self, css):
        import json

        css_path = os.path.join(_TMP, "case.css")
        with open(css_path, "w", encoding="utf-8") as fh:
            fh.write(css)
        script = os.path.join(_TMP, "render.py")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(RENDER)
        out = subprocess.run(
            [sys.executable, script, css_path], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(data["errors"], [])
        self.assertEqual(len(data["shots"]), 2, "tooltip missing on first show or re-show")
        return data["shots"]

    def edge_bands(self, runs):
        """Widths and colors from the left/top edge up to the content background."""
        result = []
        for color, count in runs:
            if tuple(color) == (31, 31, 37):
                break
            result.append((tuple(color), count))
        return result

    def test_both_rings_on_first_show_and_reshow(self):
        for border in (3, 5):
            css = bar.build_bar_css(
                bar.DEFAULT_PALETTE, {"border_size": float(border), "rounding": 7.0})
            for index, shot in enumerate(self.render(css)):
                for axis in ("row", "col"):
                    edge = self.edge_bands(shot[axis])
                    self.assertEqual(
                        edge,
                        [((0, 0, 0), border), ((193, 193, 255), border)],
                        "border %d shot %d %s: %s" % (border, index, axis, shot[axis]),
                    )
                    tail = list(reversed(shot[axis]))
                    self.assertEqual(
                        self.edge_bands(tail),
                        [((0, 0, 0), border), ((193, 193, 255), border)],
                        "border %d shot %d %s far edge" % (border, index, axis),
                    )

    def test_ring_off_renders_primary_border_only(self):
        css = bar.build_bar_css(
            bar.DEFAULT_PALETTE,
            {"border_size": 3.0, "rounding": 7.0, "outer_border_ring": False},
        )
        for shot in self.render(css):
            self.assertEqual(self.edge_bands(shot["row"]), [((193, 193, 255), 3)])


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
