#!/usr/bin/env python3
"""Bar settings panel (#550): bar.sh persistence, Settings Hub wiring, and 1280x800 layout."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HYPR = os.path.join(REPO, "desktops", "shared", "hypr")


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def isolated_env(tmp):
    env = os.environ.copy()
    for name, sub in (
        ("HOME", ""),
        ("XDG_CONFIG_HOME", ".config"),
        ("XDG_STATE_HOME", ".local/state"),
        ("XDG_DATA_HOME", ".local/share"),
        ("XDG_CACHE_HOME", ".cache"),
        ("XDG_RUNTIME_DIR", "run"),
    ):
        path = os.path.join(tmp, sub) if sub else tmp
        os.makedirs(path, mode=0o700, exist_ok=True)
        env[name] = path
    bindir = os.path.join(tmp, "bin")
    os.makedirs(bindir, exist_ok=True)
    mock = os.path.join(bindir, "hyprctl")
    with open(mock, "w", encoding="utf-8") as fh:
        fh.write(
            "#!/usr/bin/env bash\n"
            "# Optional live values: HYPR_ROUNDING, HYPR_ROUNDING_POWER, HYPR_BORDER_SIZE.\n"
            "for arg in \"$@\"; do\n"
            "  case $arg in\n"
            "    decoration:rounding) [[ -n ${HYPR_ROUNDING:-} ]] && printf '{\"int\": %s}\\n' \"$HYPR_ROUNDING\" ;;\n"
            "    decoration:rounding_power) [[ -n ${HYPR_ROUNDING_POWER:-} ]] && printf '{\"float\": %s}\\n' \"$HYPR_ROUNDING_POWER\" ;;\n"
            "    general:border_size) [[ -n ${HYPR_BORDER_SIZE:-} ]] && printf '{\"int\": %s}\\n' \"$HYPR_BORDER_SIZE\" ;;\n"
            "  esac\n"
            "done\n"
            "exit 0\n"
        )
    os.chmod(mock, 0o755)
    env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GDK_BACKEND"] = "x11"
    for name in ("HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DEMIARCH_ROFI_ANCHOR"):
        env.pop(name, None)
    return env


class BarSettings550Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-550-")
        self.env = isolated_env(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cmd(self, *args):
        return subprocess.run(
            list(args), env=self.env, capture_output=True, text=True, timeout=30, check=True
        ).stdout

    def bar(self, *args):
        return self.run_cmd("bash", os.path.join(HYPR, "bar.sh"), *args)

    def test_dump_reads_saved_values_without_writing(self):
        config = os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch", "bar.json")
        initial = json.loads(self.bar("settings", "--dump"))
        self.assertFalse(initial["auto_hide"])
        self.assertFalse(os.path.exists(config))
        self.bar("set", "follow_dragged_window", "empty")
        self.bar("set", "bar_height", "52")
        data = json.loads(self.run_cmd(sys.executable, os.path.join(HYPR, "bar-settings.py"), "--dump"))
        self.assertEqual(data["follow_dragged_window"], "empty")
        self.assertEqual(data["bar_height"], 52)
        windows = json.loads(self.run_cmd("bash", os.path.join(HYPR, "windows.sh"), "settings", "--dump"))
        self.assertNotIn("follow_dragged_window", windows)
        self.assertNotIn("follow-dragged-window", windows["defaults"])
        menu = self.bar("settings", "--dump")
        self.assertEqual(json.loads(menu), data)


    def test_get_reports_effective_hyprland_border_and_rounding(self):
        config = os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch", "bar.json")
        self.env["HYPR_ROUNDING"] = "12"
        self.env["HYPR_ROUNDING_POWER"] = "4"
        self.env["HYPR_BORDER_SIZE"] = "5"
        data = json.loads(self.bar("get", "--json"))
        self.assertEqual(data["rounding"], 12.0)
        self.assertEqual(data["rounding_power"], 4.0)
        self.assertEqual(data["border_size"], 5.0)
        self.assertEqual(json.loads(self.bar("settings", "--dump"))["rounding"], 12.0)
        self.assertEqual(self.bar("get", "rounding").strip(), "12.0")
        self.assertFalse(os.path.exists(config), "reading settings must not write bar.json")

        # Another setting change must not persist the resolved Hyprland values as overrides.
        self.bar("set", "bar_height", "52")
        with open(config, encoding="utf-8") as fh:
            saved = json.load(fh)
        for key in ("rounding", "rounding_power", "border_size",
                    "rounding_explicit", "rounding_power_explicit", "border_size_explicit"):
            self.assertNotIn(key, saved)
        again = json.loads(self.bar("get", "--json"))
        self.assertEqual(
            (again["rounding"], again["rounding_power"], again["border_size"]),
            (12.0, 4.0, 5.0),
        )
        self.assertEqual(again["bar_height"], 52)

        # An explicit override still wins over Hyprland.
        self.bar("set", "rounding", "3")
        self.assertEqual(self.bar("get", "rounding").strip(), "3.0")

        # Other callers of get keep working.
        self.assertEqual(self.bar("get", "follow_dragged_window").strip(), "never")
        follow = subprocess.run(
            ["bash", os.path.join(HYPR, "windows.sh"), "get", "follow-dragged-window"],
            env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(follow.returncode, 0, follow.stderr)
        self.assertEqual(follow.stdout.strip(), "never")

    def test_reload_applies_bar_height_including_shrinking(self):
        import textwrap
        import types

        bar_py = os.path.join(HYPR, "demiarch-bar.py")
        bar = load("demiarch_bar_550", "demiarch-bar.py")
        src = Path(bar_py).read_text(encoding="utf-8")
        start = src.index("        def _on_reload_signal(self):")
        end = src.index("        def _on_updates_signal(self):")
        ns = dict(vars(bar))
        ns["GLib"] = types.SimpleNamespace(SOURCE_CONTINUE=True)
        exec(textwrap.dedent(src[start:end]), ns)

        class Win:
            def __init__(self, height):
                self.request = height
                self.size = height

            def set_size_request(self, _w, h):
                # A lower minimum does not shrink a window that is already taller.
                self.request = h
                self.size = max(self.size, h)

            def get_allocated_width(self):
                return 1280

            def resize(self, _w, h):
                self.size = max(h, self.request)

            def queue_resize(self):
                pass

        top, bottom = Win(60), Win(60)
        app = types.SimpleNamespace()
        app.cfg = {"bar_height": 60}
        app.hidden = False
        app.palette = {}
        app.windows_by_monitor = types.SimpleNamespace(pairs=lambda: [(top, bottom)])
        app.hypr = types.SimpleNamespace(workspace_count=1)
        height = {"value": 36}

        def load_config(resolve_hyprland=False):
            return {"bar_height": height["value"], "auto_hide": False}

        ns["load_config"] = load_config
        ns["apply_reduced_effects"] = lambda cfg: cfg
        ns["load_palette"] = lambda: {}
        ns["load_workspace_count"] = lambda: 1
        ns["record_last_action"] = lambda *a, **k: None
        ns["compute_bar_visibility"] = lambda hidden, cfg: (True, True)
        for name in (
            "_apply_css", "_set_bar_window_visible", "_rebuild_workspaces", "_refresh_top_left",
            "_refresh_pill_margins", "_replan_taskbar_card_widths", "_ensure_anim_timer",
            "_queue_redraw_all", "_sync_auto_hide_mode",
        ):
            setattr(app, name, lambda *a, **k: None)
        app._on_reload_signal = types.MethodType(ns["_on_reload_signal"], app)

        app._on_reload_signal()
        self.assertEqual((top.request, top.size), (36, 36))
        self.assertEqual((bottom.request, bottom.size), (36, 36))
        self.assertEqual(bar.compute_bar_exclusive_zone(app.cfg), 36)

        height["value"] = 64
        app._on_reload_signal()
        self.assertEqual((top.request, top.size), (64, 64))
        self.assertEqual((bottom.request, bottom.size), (64, 64))

    def test_settings_hub_and_profiles(self):
        listing = self.run_cmd("bash", os.path.join(HYPR, "settings.sh"), "list").splitlines()
        entries = [line.split("\t") for line in listing if line.startswith("bar\t")]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][1], "Bar")
        with open(os.path.join(REPO, "desktops", "shared", "settings-apps", "demiarch-bar.desktop"),
                  encoding="utf-8") as fh:
            self.assertIn("X-demiArch-Action=bar.sh settings\n", fh.read())
        with open(os.path.join(REPO, "desktops", "shared", "settings-apps", "demiarch-windows.desktop"),
                  encoding="utf-8") as fh:
            self.assertNotIn("dragged", fh.read())
        panel = os.path.join(HYPR, "bar-settings.py")
        self.assertTrue(os.access(panel, os.X_OK))
        for mode in ("floating", "tiling"):
            with open(os.path.join(REPO, "desktops", mode, "profile.conf"), encoding="utf-8") as fh:
                self.assertIn("shared/hypr/bar-settings.py:hypr/bar-settings.py", fh.read().split())

    def test_xvfb_controls_and_1280x800(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24", sys.executable,
             os.path.abspath(__file__), "--gui-child"],
            env=self.env, capture_output=True, text=True, timeout=80,
        )
        self.assertEqual(res.returncode, 0, res.stdout + "\n" + res.stderr)
        self.assertIn("BAR_SETTINGS_OK", res.stdout)
        print(res.stdout.strip())



    def bar_raw(self, *args):
        return subprocess.run(
            ["bash", os.path.join(HYPR, "bar.sh"), *args],
            env=self.env, capture_output=True, text=True, timeout=30,
        )

    def write_bar_json(self, data):
        config = os.path.join(self.env["XDG_CONFIG_HOME"], "demiarch", "bar.json")
        os.makedirs(os.path.dirname(config), exist_ok=True)
        with open(config, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        return config

    def test_bar_height_floor_top_and_bottom(self):
        bar = load("demiarch_bar_620", "demiarch-bar.py")
        self.assertEqual(bar.BAR_BUTTON_MIN_HEIGHT_PX, 22)
        self.assertEqual(bar.min_bar_height("top", {}), 36)
        self.assertEqual(bar.min_bar_height("bottom", {}), 40)
        self.assertEqual(bar.bar_height_floor({}), 40)
        # Flush edges off: every pill edge is bordered (10 + 10).
        self.assertEqual(bar.min_bar_height("top", {"edge_flush": False}), 42)
        self.assertEqual(bar.min_bar_height("bottom", {"edge_flush": False}), 46)
        # No border or ring: 4px gaps on both sides.
        plain = {"border_size": 0, "outer_border_ring": False}
        self.assertEqual(bar.min_bar_height("top", plain), 30)
        self.assertEqual(bar.min_bar_height("bottom", plain), 34)
        css = bar.build_bar_css({}, {})
        self.assertIn(f"min-height: {bar.BAR_BUTTON_MIN_HEIGHT_PX}px;", css)
        self.assertNotIn("BAR_BUTTON_MIN_HEIGHT_PX", css)

    def test_set_bar_height_raises_values_below_the_floor(self):
        res = self.bar_raw("set", "bar_height", "28")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("below the 40px minimum", res.stderr)
        self.assertEqual(res.stdout.strip(), "set bar_height = 40")
        self.assertEqual(self.bar("get", "bar_height").strip(), "40")
        dry = self.bar_raw("set", "bar_height", "30", "--dry-run")
        self.assertEqual(dry.stdout.strip(), "dry-run: set bar_height = 40")
        ok = self.bar_raw("set", "bar_height", "44")
        self.assertEqual(ok.stdout.strip(), "set bar_height = 44")
        self.assertEqual(ok.stderr.strip(), "")

    def test_status_reports_effective_bar_height(self):
        config = self.write_bar_json({"bar_height": 28})
        self.assertIn("height: 40px", self.bar("status"))
        self.assertEqual(json.loads(self.bar("status", "--json"))["bar_height"], 40)
        with open(config, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["bar_height"], 28, "status must not rewrite bar.json")
        self.write_bar_json({"bar_height": 52})
        self.assertIn("height: 52px", self.bar("status"))

    def test_xvfb_panel_height_floor_and_external_refresh(self):
        if not shutil.which("xvfb-run"):
            self.skipTest("xvfb-run not available")
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24", sys.executable,
             os.path.abspath(__file__), "--floor-child"],
            env=self.env, capture_output=True, text=True, timeout=80,
        )
        self.assertEqual(res.returncode, 0, res.stdout + chr(10) + res.stderr)
        self.assertIn("BAR_FLOOR_OK", res.stdout)


def floor_child():
    sys.path.insert(0, HYPR)
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    import demiarch_gtk as dg

    dg.init()
    panel = load("bar_settings_620", "bar-settings.py")
    bar_sh = os.path.join(HYPR, "bar.sh")

    def pump(seconds=0.3):
        end = time.monotonic() + seconds
        while True:
            while Gtk.events_pending():
                Gtk.main_iteration()
            if time.monotonic() >= end:
                break
            time.sleep(0.01)

    app = panel.BarSettings(dg, Gtk)
    app.win.show_all()
    pump()
    spin = app.controls["bar_height"]
    assert spin.get_adjustment().get_lower() == 40, spin.get_adjustment().get_lower()
    assert app.config_monitor is not None, "panel should watch bar.json"

    # An external bar.sh set updates the height field without reopening the panel.
    subprocess.run(["bash", bar_sh, "set", "bar_height", "56"], check=True, capture_output=True)
    pump(1.0)
    assert spin.get_value_as_int() == 56, spin.get_value_as_int()
    subprocess.run(["bash", bar_sh, "set", "bar_height", "28"], check=True, capture_output=True)
    pump(1.0)
    assert spin.get_value_as_int() == 40, spin.get_value_as_int()

    # Changing the height in the panel itself still writes once and shows the saved value.
    spin.set_value(48)
    pump(1.2)
    assert panel.read_settings()["bar_height"] == 48
    assert spin.get_value_as_int() == 48
    app.win.destroy()
    pump(0.2)
    print("BAR_FLOOR_OK")



def gui_child():
    sys.path.insert(0, HYPR)
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk
    import demiarch_gtk as dg

    dg.init()
    bar = load("bar_settings_550", "bar-settings.py")
    windows = load("windows_settings_550", "windows-settings.py")
    calls = []
    real_run = bar.run_script

    def record(args):
        calls.append(list(args))
        if args[0] in ("show", "hide", "reload", "restart"):
            return subprocess.CompletedProcess(args, 0, "", "")
        return real_run(args)

    bar.run_script = record

    def pump(seconds=0.15):
        end = time.monotonic() + seconds
        while True:
            while Gtk.events_pending():
                Gtk.main_iteration()
            if time.monotonic() >= end:
                break
            time.sleep(0.01)

    def walk(widget):
        yield widget
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                yield from walk(child)

    def labels(win):
        return [w.get_text() for w in walk(win) if isinstance(w, Gtk.Label)]

    def kinds(widget):
        found = set()
        for w in walk(widget):
            if isinstance(w, Gtk.Switch):
                found.add("switch")
            elif isinstance(w, Gtk.RadioButton):
                found.add("radio")
            elif isinstance(w, Gtk.SpinButton):
                found.add("spin")
            elif isinstance(w, Gtk.ComboBox):
                found.add("combo")
        return found

    saved_path = os.path.join(os.environ["XDG_CONFIG_HOME"], "demiarch", "bar.json")
    app = bar.BarSettings(dg, Gtk)
    app.win.show_all()
    pump()
    assert isinstance(app.win, dg.SettingsWindow)
    assert not os.path.exists(saved_path), "opening the panel must not save settings"
    initial = bar.read_settings()
    writes = lambda: [c for c in calls if c[0] in ("set", "auto-hide", "reset")]
    assert not writes()

    changed = {}
    for key, spec in bar.SPECS.items():
        control = app.controls[key]
        kind = spec[3]
        if kind == "bool":
            value = not initial[key]
            control.set_active(value)
        elif kind == "choice":
            value = "always"
            control.set_active_id(value)
        else:
            step = 0.05 if key == "popup_dim_opacity" else 1
            value = initial[key] + step if initial[key] + step <= spec[4][1] else initial[key] - step
            if key == "popup_dim_opacity":
                value = round(value, 2)
            if kind == "int":
                value = int(value)
            control.set_value(value)
            pump(0.7)
        pump()
        actual = bar.read_settings()[key]
        assert actual == value, (key, value, actual, app.win.status.get_text())
        changed[key] = value
    assert ["auto-hide", "on"] in calls
    with open(saved_path, encoding="utf-8") as fh:
        saved = json.load(fh)
    for key, value in changed.items():
        assert saved[key] == value, (key, saved.get(key), value)

    for value, _label in bar.FOLLOW_CHOICES:
        app.controls["follow_dragged_window"].set_active_id(value)
        assert bar.read_settings()["follow_dragged_window"] == value
    app.controls["follow_dragged_window"].set_active_id("empty")

    wa = windows.WindowsSettings(dg, Gtk)
    wa.win.show_all()
    pump()
    assert labels(app.win).count("Follow dragged window") == 1
    assert "Flush edges" in labels(app.win)
    assert "Align to screen edges" not in labels(app.win)
    borders = None
    for card in app.right.get_children():
        texts = [w.get_text() for w in walk(card) if isinstance(w, Gtk.Label)]
        if "Borders and corners" in texts:
            borders = texts
    assert borders is not None and "Flush edges" in borders, borders
    assert "Follow dragged window" not in labels(wa.win)
    wa.on_reset()
    assert bar.read_settings()["follow_dragged_window"] == "empty"
    wa.win.destroy()

    # A failed save reports the error and restores the displayed value.
    def fail_write(args):
        if args[0] in ("set", "auto-hide"):
            return subprocess.CompletedProcess(args, 1, "", "write failed")
        return record(args)

    bar.run_script = fail_write
    before = bar.read_settings()["auto_hide"]
    app.controls["auto_hide"].set_active(not before)
    pump()
    assert app.controls["auto_hide"].get_active() == before
    assert app.win.status.get_text() == "write failed", app.win.status.get_text()
    bar.run_script = record

    for action, button in app.action_buttons.items():
        button.clicked()
        assert [action] in calls

    # Spin buttons debounce: several quick steps write once, after they settle.
    calls.clear()
    spin = app.controls["bar_height"]
    start_h = int(app.state["bar_height"])
    for step in (1, 2, 3):
        spin.set_value(start_h + step)
    pump(0.1)
    assert not [c for c in calls if c[0] == "set"], calls
    assert int(spin.get_value()) == start_h + 3
    pump(0.8)
    sets = [c for c in calls if c[0] == "set"]
    assert sets == [["set", "bar_height", str(start_h + 3)]], sets
    reads = [c for c in calls if c[0] in ("get", "status")]
    assert len(reads) <= 2, calls
    assert bar.read_settings()["bar_height"] == start_h + 3

    # Closing the window writes a change that is still waiting.
    spin.set_value(start_h + 5)
    pump(0.05)
    assert bar.read_settings()["bar_height"] == start_h + 3
    app.win.destroy()
    pump(0.1)
    assert bar.read_settings()["bar_height"] == start_h + 5

    app = bar.BarSettings(dg, Gtk)
    app.win.show_all()
    pump()
    app.on_reset()
    pump()
    assert not os.path.exists(saved_path)
    assert bar.read_settings() == initial
    assert app.win.status.get_text() == "Bar settings restored to defaults"

    for column in (app.left, app.right):
        cards = column.get_children()
        for upper, lower in zip(cards, cards[1:]):
            bottom = kinds(upper.get_children()[-1])
            top = kinds(lower.get_children()[0])
            # The title is the first row; also compare against the first control row.
            first = kinds(lower.get_children()[1]) if len(lower.get_children()) > 1 else set()
            assert not (bottom & (top | first)), (bottom, top, first)

    app.win.resize(940, 640)
    pump()
    width, height = app.win.get_size()
    minimum, natural = app.win.get_preferred_size()
    screen = Gdk.Screen.get_default()
    print(
        f"Measured: screen {screen.get_width()}x{screen.get_height()}, "
        f"window {width}x{height}, minimum {minimum.width}x{minimum.height}, "
        f"natural {natural.width}x{natural.height}"
    )
    assert (screen.get_width(), screen.get_height()) == (1280, 800)
    assert width <= 1280 and height <= 800, (width, height)
    assert minimum.width <= 1280 and minimum.height <= 800
    adjustment = app.scroll.get_hadjustment()
    assert adjustment.get_upper() <= adjustment.get_page_size() + 1
    for key, control in app.controls.items():
        assert control.get_mapped(), key

    screenshot = os.environ.get("BAR_SETTINGS_SCREENSHOT")
    if screenshot:
        gdk_window = app.win.get_window()
        pixbuf = Gdk.pixbuf_get_from_window(gdk_window, 0, 0, gdk_window.get_width(), gdk_window.get_height())
        if pixbuf:
            pixbuf.savev(screenshot, "png", [], [])

    app.win.destroy()
    print("BAR_SETTINGS_OK")

if __name__ == "__main__":
    if "--gui-child" in sys.argv:
        gui_child()
    elif "--floor-child" in sys.argv:
        floor_child()
    else:
        unittest.main()
