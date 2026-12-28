#!/usr/bin/env python3
"""Tooltips match the chosen border settings (demiArch #493).

Covers demiarch-bar GTK tooltips and the taskbar hover preview, the shared demiarch_gtk
stylesheet used by the settings apps, and the updater. HOME and XDG_* are isolated in a
temporary directory. GTK checks need a display; without one the test re-runs itself under
xvfb-run when that is available.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")

if (
    not os.environ.get("DISPLAY")
    and not os.environ.get("WAYLAND_DISPLAY")
    and not os.environ.get("DEMIARCH_TEST_493_XVFB")
    and shutil.which("xvfb-run")
):
    os.environ["DEMIARCH_TEST_493_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])

_TMP = tempfile.mkdtemp(prefix="tooltip-borders-493-")
HOME = os.path.join(_TMP, "home")
for sub in ("", ".config", ".config/demiarch", ".config/hypr", ".config/waybar", ".local/state", ".cache"):
    os.makedirs(os.path.join(HOME, sub), exist_ok=True)
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["XDG_STATE_HOME"] = os.path.join(HOME, ".local", "state")
os.environ["XDG_CACHE_HOME"] = os.path.join(HOME, ".cache")
os.environ["XDG_DATA_HOME"] = os.path.join(HOME, ".local", "share")
os.environ["XDG_RUNTIME_DIR"] = os.path.join(_TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
sys.dont_write_bytecode = True

SETTINGS = os.path.join(HOME, ".config", "demiarch", "hyprland-settings.json")
VISUALS = os.path.join(HOME, ".config", "hypr", "visuals.lua")
sys.path.insert(0, HYPR)


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HYPR, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


import demiarch_gtk as dg  # noqa: E402

bar = load("demiarch_bar_493", "demiarch-bar.py")
updater = load("demiarch_updater_493", "demiarch-updater.py")


def write_settings(data):
    if data is None:
        if os.path.exists(SETTINGS):
            os.unlink(SETTINGS)
        return
    with open(SETTINGS, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


def rule(css, selector):
    """Declarations of the rule whose selector list contains selector, as one string."""
    blocks = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selectors = [s.strip() for s in match.group(1).strip().split(",")]
        if selector in selectors:
            blocks.append(match.group(2))
    return "\n".join(blocks)


def border_of(css, selector):
    body = rule(css, selector)
    m = re.search(r"border:\s*([0-9.]+)px solid ([^;]+);", body)
    r = re.search(r"border-radius:\s*([0-9.]+)px;", body)
    return (m.group(1), m.group(2).strip(), r.group(1)) if m and r else None


class Base(unittest.TestCase):
    def setUp(self):
        write_settings(None)
        if os.path.exists(VISUALS):
            os.unlink(VISUALS)

    tearDown = setUp


class TestBorderResolution(Base):
    def test_defaults(self):
        s = dg.tooltip_border_settings()
        self.assertEqual((s["border_size"], s["rounding"], s["color"]), (3.0, 7.0, None))

    def test_visuals_lua_values(self):
        shutil.copy(os.path.join(HYPR, "visuals.lua"), VISUALS)
        text = Path(VISUALS).read_text()
        text = re.sub(r"border_size = \d+", "border_size = 5", text, count=1)
        text = re.sub(r"rounding = \d+", "rounding = 12", text, count=1)
        Path(VISUALS).write_text(text)
        s = dg.tooltip_border_settings()
        self.assertEqual((s["border_size"], s["rounding"]), (5.0, 12.0))

    def test_saved_overrides(self):
        write_settings({"general:border_size": 6, "decoration:rounding": 14})
        s = dg.tooltip_border_settings()
        self.assertEqual((s["border_size"], s["rounding"]), (6.0, 14.0))

    def test_zero_width_and_radius(self):
        write_settings({"general:border_size": 0, "decoration:rounding": 0})
        s = dg.tooltip_border_settings()
        self.assertEqual((s["border_size"], s["rounding"]), (0.0, 0.0))
        css = dg.tooltip_border_css(s)
        self.assertIn("border: 0px solid @primary;", css)
        self.assertIn("border-radius: 0px;", css)

    def test_invalid_values_fall_back(self):
        write_settings({"general:border_size": "wide", "decoration:rounding": True})
        s = dg.tooltip_border_settings()
        self.assertEqual((s["border_size"], s["rounding"]), (3.0, 7.0))
        Path(SETTINGS).write_text("{not json")
        self.assertEqual(dg.tooltip_border_settings()["border_size"], 3.0)

    def test_custom_color(self):
        write_settings({"general:col.active_border": "rgba(ff8800ff)"})
        self.assertEqual(dg.tooltip_border_settings()["color"], "#ff8800")

    def test_gradient_first_color(self):
        write_settings({"general:col.active_border": "rgba(11aa22ff) rgba(334455ff) 45deg"})
        self.assertEqual(dg.tooltip_border_settings()["color"], "#11aa22")
        write_settings({"general:col.active_border": {"colors": ["#abcdef", "#000000"], "angle": 90}})
        self.assertEqual(dg.tooltip_border_settings()["color"], "#abcdef")

    def test_color_formats(self):
        self.assertEqual(dg.hyprland_color_to_css("rgb(010203)"), "#010203")
        self.assertEqual(dg.hyprland_color_to_css("#A0B0C0"), "#a0b0c0")
        self.assertEqual(dg.hyprland_color_to_css("0x80ff0000"), "rgba(255, 0, 0, 0.502)")
        self.assertEqual(dg.hyprland_color_to_css("rgba(ff000080)"), "rgba(255, 0, 0, 0.502)")
        self.assertIsNone(dg.hyprland_color_to_css("45deg"))
        self.assertIsNone(dg.active_border_css_color(""))


class TestSurfaces(Base):
    SURFACES = (
        ("bar tooltip", "tooltip"),
        ("bar tooltip background", "tooltip.background"),
        ("bar hover preview", "window.demiarch-preview-window"),
    )

    def bar_css(self, **cfg):
        base = {"border_size": 3.0, "rounding": 7.0}
        base.update(cfg)
        return bar.build_bar_css(bar.DEFAULT_PALETTE, base)

    def app_css(self):
        return dg.stylesheet()

    def updater_css(self):
        pal = dict(updater.DEFAULT_PALETTE)
        return updater.UPDATER_CSS.format(**pal) + updater._tooltip_border_css(pal)

    def check_all(self, expected_bar, expected_app):
        css = self.bar_css(**getattr(self, "_bar_cfg", {}))
        for label, selector in self.SURFACES:
            self.assertEqual(border_of(css, selector), expected_bar, label)
        for label, css in (("demiarch_gtk", self.app_css()), ("updater", self.updater_css())):
            for selector in ("tooltip", "tooltip.background"):
                self.assertEqual(border_of(css, selector), expected_app, label + " " + selector)

    def test_defaults(self):
        self.check_all(("3", "@primary", "7"), ("3", dg.palette()["primary"], "7"))

    def test_thick_rounded_custom_color(self):
        write_settings({
            "general:border_size": 5,
            "decoration:rounding": 12,
            "general:col.active_border": "rgba(ff8800ff) rgba(00ff00ff) 30deg",
        })
        self._bar_cfg = {"border_size": 5.0, "rounding": 12.0}
        self.check_all(("5", "#ff8800", "12"), ("5", "#ff8800", "12"))

    def test_zero_border_and_sharp_corners(self):
        write_settings({"general:border_size": 0, "decoration:rounding": 0})
        self._bar_cfg = {"border_size": 0.0, "rounding": 0.0}
        self.check_all(("0", "@primary", "0"), ("0", dg.palette()["primary"], "0"))

    def test_bar_follows_its_effective_border(self):
        # bar.json overrides (or the live Hyprland values) arrive through the bar config.
        css = self.bar_css(border_size=2.0, rounding=0.0)
        self.assertEqual(border_of(css, "tooltip"), ("2", "@primary", "0"))
        self.assertEqual(border_of(css, "window.demiarch-preview-window"), ("2", "@primary", "0"))

    def test_no_fixed_thin_border_left(self):
        css = self.bar_css()
        self.assertNotIn("border: 1px solid @primary;\n  border-radius: 8px;", css)
        self.assertNotIn("border: 1px solid alpha(@primary, 0.75);", css)


def have_gtk():
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return None
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
    except (ImportError, ValueError):
        return None
    return Gtk if Gtk.init_check()[0] else None


@unittest.skipIf(have_gtk() is None, "GTK3 display not available")
class TestGtkCss(Base):
    def load(self, css):
        from gi.repository import Gtk

        errors = []
        provider = Gtk.CssProvider()
        provider.connect("parsing-error", lambda _p, _s, err: errors.append(str(err)))
        provider.load_from_data(css.encode("utf-8"))
        return errors

    def cases(self, settings=None):
        pal = dict(updater.DEFAULT_PALETTE)
        settings = settings or {}
        bar_cfg = {
            "border_size": float(settings.get("general:border_size", 3)),
            "rounding": float(settings.get("decoration:rounding", 7)),
        }
        return {
            "bar": bar.build_bar_css(bar.DEFAULT_PALETTE, bar_cfg),
            "demiarch_gtk": dg.stylesheet(),
            "updater": updater.UPDATER_CSS.format(**pal) + updater._tooltip_border_css(pal),
        }

    def test_css_loads_without_parse_errors(self):
        write_settings({"general:col.active_border": "rgba(ff880080) rgba(000000ff) 45deg"})
        cases = self.cases()
        cases["bar zero"] = bar.build_bar_css(
            bar.DEFAULT_PALETTE, {"border_size": 0.0, "rounding": 0.0})
        for label, css in cases.items():
            self.assertEqual(self.load(css), [], label)

    def test_rendered_tooltip_border(self):
        if not shutil.which("xdotool"):
            self.skipTest("xdotool not available")
        script = os.path.join(_TMP, "render.py")
        Path(script).write_text(RENDER)
        for settings, expect in (
            (None, (3, (193, 193, 255))),
            ({"general:border_size": 6, "decoration:rounding": 0,
              "general:col.active_border": "rgba(ff0000ff)"}, (6, (255, 0, 0))),
            ({"general:border_size": 0}, (0, None)),
        ):
            write_settings(settings)
            for label, css in self.cases(settings).items():
                css_path = os.path.join(_TMP, "case.css")
                Path(css_path).write_text(css)
                cmd = [sys.executable, script, css_path] + (["inner"] if label == "bar" else [])
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                self.assertEqual(out.returncode, 0, out.stderr)
                width, color = json.loads(out.stdout.strip().splitlines()[-1])
                self.assertEqual(width, expect[0], label)
                if expect[1] is not None:
                    self.assertEqual(tuple(color), expect[1], label)


RENDER = r'''
import json, subprocess, sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib
prov = Gtk.CssProvider()
prov.load_from_data(open(sys.argv[1], "rb").read())
Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
win = Gtk.Window()
win.move(100, 100)
b = Gtk.Button(label="hover me please")
b.set_tooltip_text("tooltip text")
win.add(b)
win.show_all()
result = {}
def hover():
    subprocess.run(["xdotool", "mousemove", "5", "5"])
    subprocess.run(["xdotool", "mousemove", "120", "115"])
    GLib.timeout_add(1500, dump)
    return False
def dump():
    for w in Gtk.Window.list_toplevels():
        if type(w).__name__ != "GtkTooltipWindow" or not w.get_visible():
            continue
        width = w.get_style_context().get_border(Gtk.StateFlags.NORMAL).left
        W, H = w.get_size()
        pb = Gdk.pixbuf_get_from_window(w.get_window(), 0, 0, W, H)
        n = pb.get_n_channels(); px = pb.get_pixels(); rs = pb.get_rowstride()
        o = (H // 2) * rs
        # Bar tooltips draw the outer black ring as the window border (#582); the primary
        # border is then the next band, starting at x = ring width.
        i = int(round(width)) * n if len(sys.argv) > 2 and sys.argv[2] == "inner" else 0
        result["v"] = [width, list(px[o + i:o + i + 3])]
    print(json.dumps(result.get("v", [-1, [0, 0, 0]])))
    Gtk.main_quit()
    return False
GLib.timeout_add(400, hover)
Gtk.main()
'''


@unittest.skipIf(have_gtk() is None, "GTK3 display not available")
class TestLiveReload(Base):
    def test_settings_app_reloads_on_hyprland_settings_change(self):
        from gi.repository import GLib, Gtk

        provider = dg.init()
        loaded = []
        original = provider.load_from_data

        def spy(data, *args):
            loaded.append(bytes(data).decode("utf-8"))
            return original(data, *args)

        provider.load_from_data = spy
        loop = GLib.MainLoop()
        state = {"step": 0}

        def change():
            write_settings({"general:border_size": 6, "decoration:rounding": 2})
            GLib.timeout_add(1500, finish)
            return False

        def finish():
            loop.quit()
            return False

        GLib.timeout_add(300, change)
        GLib.timeout_add(5000, finish)
        loop.run()
        self.assertTrue(loaded, "stylesheet was not reloaded after hyprland-settings.json changed")
        self.assertEqual(border_of(loaded[-1], "tooltip"), ("6", dg.palette()["primary"], "2"))
        del state


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
