#!/usr/bin/env python3
"""Desktop right-click context menu (demiArch #502).

Covers the menu entries and their Settings Hub launch paths, the pointer-button filter,
menu placement and clamping, outside-click and Escape dismissal, the menu CSS (matugen
colors and the chosen border settings), the single-instance lock and CLI status, and the
wiring in autostart.lua, rules.lua, the profile links, the session daemon table and
run-all.sh. HOME and XDG_* are isolated in a temporary directory. GTK checks run under
xvfb-run (X11), where gtk-layer-shell is not supported, so layer placement itself is not
exercised; nothing here runs in a live Hyprland session.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.realpath(__file__))
CORE = os.path.dirname(HERE)
HYPR = os.path.join(CORE, "desktops", "shared", "hypr")
SCRIPT = os.path.join(HYPR, "desktop-context-menu.py")

if (
    not os.environ.get("DISPLAY")
    and not os.environ.get("WAYLAND_DISPLAY")
    and not os.environ.get("DEMIARCH_TEST_502_XVFB")
    and shutil.which("xvfb-run")
):
    os.environ["DEMIARCH_TEST_502_XVFB"] = "1"
    os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, os.path.realpath(__file__)] + sys.argv[1:])

_TMP = tempfile.mkdtemp(prefix="desktop-context-menu-502-")
HOME = os.path.join(_TMP, "home")
for sub in ("", ".config", ".config/demiarch", ".config/hypr", ".config/waybar", ".local/state", ".cache"):
    os.makedirs(os.path.join(HOME, sub), exist_ok=True)
RUN = os.path.join(_TMP, "run")
os.makedirs(RUN, mode=0o700, exist_ok=True)
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["XDG_STATE_HOME"] = os.path.join(HOME, ".local", "state")
os.environ["XDG_CACHE_HOME"] = os.path.join(HOME, ".cache")
os.environ["XDG_DATA_HOME"] = os.path.join(HOME, ".local", "share")
os.environ["XDG_RUNTIME_DIR"] = RUN
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
sys.path.insert(0, HYPR)


def load():
    spec = importlib.util.spec_from_file_location("desktop_context_menu", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dcm = load()


def cli(*args, env=None):
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True,
                          env=env, timeout=30)


def read(path):
    return Path(path).read_text(encoding="utf-8")


class Entries(unittest.TestCase):
    def test_labels_and_order(self):
        self.assertEqual([e["label"] for e in dcm.menu_entries()],
                         ["Wallpaper", "Displays", "Settings", "Advanced"])

    def test_launch_paths_open_settings_window(self):
        entries = {e["label"]: e["command"] for e in dcm.menu_entries()}
        settings = os.path.join(HYPR, "settings.sh")
        self.assertEqual(entries["Wallpaper"], ["bash", settings, "window", "wallpaper-manager"])
        self.assertEqual(entries["Displays"], ["bash", settings, "window", "display-settings"])
        self.assertEqual(entries["Settings"], ["bash", settings, "window"])
        self.assertEqual(entries["Advanced"], ["bash", settings, "window", "hyprland"])

    def test_registry_ids_exist_and_names_match(self):
        registry = os.path.join(CORE, "desktops", "shared", "settings-apps")
        want = {"wallpaper-manager": "Wallpaper Manager", "display-settings": "Displays",
                "hyprland": "Advanced"}
        for app_id, name in want.items():
            text = read(os.path.join(registry, f"demiarch-{app_id}.desktop"))
            self.assertIn(f"Name={name}\n", text)
            self.assertRegex(text, r"(?m)^X-demiArch-Action=")

    def test_icons(self):
        for e in dcm.menu_entries():
            self.assertRegex(e["icon"], r"^[a-z0-9-]+$")

    def test_launch_is_detached_without_shell(self):
        calls = []

        def fake_popen(cmd, **kw):
            calls.append((cmd, kw))

        self.assertTrue(dcm.launch_entry(dcm.menu_entries()[0], popen=fake_popen))
        cmd, kw = calls[0]
        self.assertEqual(cmd[-2:], ["window", "wallpaper-manager"])
        self.assertIs(kw["shell"], False)
        self.assertIs(kw["start_new_session"], True)

    def test_launch_failure_is_reported(self):
        def bad_popen(*_a, **_k):
            raise OSError("nope")
        self.assertFalse(dcm.launch_entry(dcm.menu_entries()[1], popen=bad_popen))

    def test_entries_cli_json(self):
        res = cli("entries", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([e["label"] for e in json.loads(res.stdout)],
                         ["Wallpaper", "Displays", "Settings", "Advanced"])


class Buttons(unittest.TestCase):
    def test_only_right_button_opens(self):
        self.assertTrue(dcm.should_open(3))
        for b in (1, 2, 8, 9):
            self.assertFalse(dcm.should_open(b))

    def test_escape(self):
        self.assertTrue(dcm.is_escape(0xFF1B))
        self.assertFalse(dcm.is_escape(0xFF0D))


class Placement(unittest.TestCase):
    W, H = 220, 150

    def test_opens_down_right_of_pointer(self):
        self.assertEqual(dcm.clamp_menu_position(300, 200, self.W, self.H, 1920, 1080), (300, 200))

    def test_flips_left_near_right_edge(self):
        x, y = dcm.clamp_menu_position(1900, 200, self.W, self.H, 1920, 1080)
        self.assertEqual((x, y), (1680, 200))
        self.assertLessEqual(x + self.W, 1920 - dcm.EDGE_GAP)

    def test_flips_up_near_bottom_edge(self):
        x, y = dcm.clamp_menu_position(300, 1070, self.W, self.H, 1920, 1080)
        self.assertEqual((x, y), (300, 920))
        self.assertLessEqual(y + self.H, 1080 - dcm.EDGE_GAP)

    def test_bottom_right_corner(self):
        x, y = dcm.clamp_menu_position(1919, 1079, self.W, self.H, 1920, 1080)
        self.assertGreaterEqual(x, dcm.EDGE_GAP)
        self.assertGreaterEqual(y, dcm.EDGE_GAP)
        self.assertLessEqual(x + self.W, 1920 - dcm.EDGE_GAP)
        self.assertLessEqual(y + self.H, 1080 - dcm.EDGE_GAP)

    def test_negative_is_clamped(self):
        self.assertEqual(dcm.clamp_menu_position(-20, -20, self.W, self.H, 1920, 1080),
                         (dcm.EDGE_GAP, dcm.EDGE_GAP))

    def test_menu_larger_than_monitor(self):
        self.assertEqual(dcm.clamp_menu_position(50, 50, self.W, self.H, 100, 80),
                         (dcm.EDGE_GAP, dcm.EDGE_GAP))

    def test_second_monitor_local_coordinates(self):
        # A monitor placed to the right of the primary one, starting at x = 1920.
        geom = (1920, 0, 2560, 1440)
        lx, ly = dcm.monitor_local(4400, 1400, geom)
        self.assertEqual((lx, ly), (2480, 1400))
        x, y = dcm.clamp_menu_position(lx, ly, self.W, self.H, geom[2], geom[3])
        self.assertLessEqual(x + self.W, geom[2] - dcm.EDGE_GAP)
        self.assertLessEqual(y + self.H, geom[3] - dcm.EDGE_GAP)

    def test_monitor_above_local_coordinates(self):
        self.assertEqual(dcm.monitor_local(100, -900, (0, -1080, 1920, 1080)), (100, 180))


class Styling(unittest.TestCase):
    def setUp(self):
        self.colors = os.path.join(HOME, ".config", "waybar", "colors.css")
        self.settings = os.path.join(HOME, ".config", "demiarch", "hyprland-settings.json")
        for p in (self.colors, self.settings):
            if os.path.exists(p):
                os.remove(p)

    def test_default_css(self):
        css = dcm.build_css()
        self.assertIn(".demiarch-desktop-menu-frame {", css)
        self.assertRegex(css, r"\.demiarch-desktop-menu-frame \{\n  border: \d+px solid ")
        self.assertIn("border-radius:", css)
        self.assertIn(".demiarch-desktop-menu-list:not(.kb-nav) row:hover", css)

    def test_matugen_colors(self):
        Path(self.colors).write_text(
            "@define-color surface #101010;\n@define-color primary #ff8800;\n", encoding="utf-8")
        css = dcm.build_css()
        self.assertIn("background-color: alpha(#101010, 0.88);", css)
        self.assertNotIn("background-color: #101010;", css)
        self.assertIn("solid #ff8800;", css)

    def test_border_settings(self):
        Path(self.settings).write_text(json.dumps({
            "general:border_size": 5,
            "decoration:rounding": 14,
            "general:col.active_border": "rgba(11aa33ff)",
        }), encoding="utf-8")
        css = dcm.build_css()
        self.assertIn("border: 5px solid #11aa33;", css)
        self.assertIn("border-radius: 14px;", css)

    def test_catcher_and_backdrop_transparent(self):
        css = dcm.build_css()
        block = css.split(".demiarch-desktop-menu-catcher, .demiarch-desktop-menu-backdrop {")[1]
        self.assertIn("background-color: transparent;", block.split("}")[0])

    def test_css_parses_in_gtk(self):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        provider = Gtk.CssProvider()
        # GTK3 returns None on success and raises GLib.Error on a parse error.
        provider.load_from_data(dcm.build_css().encode("utf-8"))


class RuntimeAndCli(unittest.TestCase):
    def test_runtime_paths_in_xdg_runtime_dir(self):
        for p in (dcm.lock_path(), dcm.socket_path(), dcm.pid_path()):
            self.assertEqual(os.path.dirname(p), RUN)

    def test_status_stopped(self):
        res = cli("status", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        info = json.loads(res.stdout)
        self.assertFalse(info["running"])
        self.assertIsNone(info["pid"])
        self.assertEqual(len(info["entries"]), 4)
        res = cli("status")
        self.assertIn("desktop context menu: stopped", res.stdout)

    def test_show_without_daemon_fails_cleanly(self):
        res = cli("show")
        self.assertEqual(res.returncode, 1)
        self.assertIn("not running", res.stderr)

    def test_unknown_command(self):
        res = cli("bogus")
        self.assertEqual(res.returncode, 2)
        self.assertIn("usage:", res.stderr)
        self.assertEqual(cli().returncode, 2)

    def test_single_instance_lock(self):
        self.assertFalse(dcm.daemon_running())
        lock = dcm.acquire_lock()
        self.assertIsNotNone(lock)
        try:
            self.assertTrue(dcm.daemon_running())
            self.assertIsNone(dcm.acquire_lock())
        finally:
            lock.close()
        self.assertFalse(dcm.daemon_running())

    def test_daemon_without_layer_shell_exits_and_releases_lock(self):
        # Under xvfb (X11) gtk-layer-shell is not supported: the daemon says so and exits.
        res = cli("daemon")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("gtk-layer-shell", res.stderr)
        self.assertFalse(dcm.daemon_running())
        self.assertFalse(os.path.exists(dcm.socket_path()))

    def test_fallback_runtime_dir_is_private(self):
        env = dict(os.environ)
        env.pop("XDG_RUNTIME_DIR", None)
        path = dcm.secure_runtime_dir(env)
        st = os.lstat(path)
        self.assertEqual(st.st_uid, os.getuid())
        self.assertEqual(st.st_mode & 0o777, 0o700)


@unittest.skipUnless(os.environ.get("DISPLAY"), "needs a display")
class GtkMenu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gtk
        cls.Gdk, cls.Gtk = Gdk, Gtk
        cls.app = dcm.DesktopMenu()

    def setUp(self):
        self.app.close_menu()
        self.launched = []
        self._orig = dcm.launch_entry
        dcm.launch_entry = lambda entry, popen=None: self.launched.append(entry["label"]) or True
        display = self.Gdk.Display.get_default()
        self.monitor = display.get_monitor(0)

    def tearDown(self):
        dcm.launch_entry = self._orig
        self.app.close_menu()

    def labels(self, win):
        frame = win.get_child()
        box = frame.get_children()[0]
        out = []
        for row in box.get_children():
            line = row.get_child()
            out.append([c for c in line.get_children() if isinstance(c, self.Gtk.Label)][0].get_text())
        return box, out

    def key(self, win, keyval):
        ev = self.Gdk.Event.new(self.Gdk.EventType.KEY_PRESS)
        ev.keyval = keyval
        return win.emit("key-press-event", ev)

    def test_menu_rows(self):
        win = self.app.open_menu(self.monitor, 50, 50)
        _box, labels = self.labels(win)
        self.assertEqual(labels, ["Wallpaper", "Displays", "Settings", "Advanced"])
        self.assertIn("demiarch-desktop-menu-frame",
                      win.get_child().get_style_context().list_classes())
        self.assertEqual(len(self.app.backdrops),
                         self.Gdk.Display.get_default().get_n_monitors())

    def test_row_activation_launches_and_closes(self):
        win = self.app.open_menu(self.monitor, 50, 50)
        box, _ = self.labels(win)
        box.emit("row-activated", box.get_children()[3])
        self.assertEqual(self.launched, ["Advanced"])
        self.assertIsNone(self.app.menu)
        self.assertEqual(self.app.backdrops, [])

    def test_escape_closes_without_launching(self):
        win = self.app.open_menu(self.monitor, 50, 50)
        self.assertTrue(self.key(win, self.Gdk.KEY_Escape))
        self.assertIsNone(self.app.menu)
        self.assertEqual(self.app.backdrops, [])
        self.assertEqual(self.launched, [])

    def test_other_key_keeps_menu_open(self):
        win = self.app.open_menu(self.monitor, 50, 50)
        self.key(win, self.Gdk.KEY_a)
        self.assertIsNotNone(self.app.menu)

    def test_outside_click_closes(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.assertTrue(self.app.backdrops)
        self.app.backdrops[0].emit("button-press-event",
                                   self.Gdk.Event.new(self.Gdk.EventType.BUTTON_PRESS))
        self.assertIsNone(self.app.menu)
        self.assertEqual(self.app.backdrops, [])
        self.assertEqual(self.launched, [])

    def test_reopen_replaces_menu(self):
        first = self.app.open_menu(self.monitor, 10, 10)
        n = self.Gdk.Display.get_default().get_n_monitors()
        self.app.open_menu(self.monitor, 80, 80)
        self.assertIsNot(self.app.menu, first)
        self.assertEqual(len(self.app.backdrops), n)

    def test_catcher_right_click_opens_left_click_does_not(self):
        catcher = self.app._make_catcher(self.monitor)
        try:
            ev = self.Gdk.Event.new(self.Gdk.EventType.BUTTON_PRESS)
            ev.button = 1
            catcher.emit("button-press-event", ev)
            self.assertIsNone(self.app.menu)
            ev = self.Gdk.Event.new(self.Gdk.EventType.BUTTON_PRESS)
            ev.button = 3
            ev.x, ev.y = 40, 60
            catcher.emit("button-press-event", ev)
            self.assertIsNotNone(self.app.menu)
        finally:
            catcher.destroy()

    def test_handle_commands(self):
        self.assertEqual(self.app.handle("close"), "ok")
        self.assertEqual(self.app.handle("nope"), "error unknown command")
        info = json.loads(self.app.handle("status"))
        self.assertFalse(info["menu_open"])


class Wiring(unittest.TestCase):
    def test_autostart(self):
        text = read(os.path.join(HYPR, "autostart.lua"))
        self.assertIn('hl.exec_cmd("python3 " .. home .. "/.config/hypr/desktop-context-menu.py daemon")', text)

    def test_layer_rules(self):
        text = read(os.path.join(HYPR, "rules.lua"))
        self.assertRegex(text, r'layer_rule\(\{ name = "desktop-menu-blur", match = \{ namespace = "\^demiarch-desktop-menu\$" \}, blur = true')
        self.assertNotIn("demiarch-desktop-menu-backdrop", text)

    def test_profile_links(self):
        for mode in ("floating", "tiling"):
            text = read(os.path.join(CORE, "desktops", mode, "profile.conf"))
            self.assertIn("shared/hypr/desktop-context-menu.py:hypr/desktop-context-menu.py", text)

    def test_session_daemon_table(self):
        text = read(os.path.join(CORE, "lib", "session-daemons.sh"))
        self.assertIn("desktop context menu|script|desktop-context-menu.py|daemon|"
                      "hypr/desktop-context-menu.py hypr/demiarch_gtk.py|"
                      "python3 hypr/desktop-context-menu.py daemon", text)

    def test_registered_in_run_all(self):
        self.assertIn("test-desktop-context-menu-502", read(os.path.join(HERE, "run-all.sh")))

    def test_layers_and_namespaces(self):
        src = read(SCRIPT)
        self.assertIn("ls.Layer.BOTTOM, ls.KeyboardMode.NONE", src)
        self.assertIn("ls.Layer.OVERLAY, ls.KeyboardMode.EXCLUSIVE", src)
        self.assertIn("ls.Layer.TOP, ls.KeyboardMode.NONE", src)
        self.assertEqual(dcm.CATCHER_NAMESPACE, "demiarch-desktop-menu-catcher")
        self.assertEqual(dcm.MENU_NAMESPACE, "demiarch-desktop-menu")
        self.assertEqual(dcm.BACKDROP_NAMESPACE, "demiarch-desktop-menu-backdrop")

    def test_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        self.assertTrue(read(SCRIPT).startswith("#!/usr/bin/env python3"))


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)



def _child_states():
    """{pid: state} for direct children of this process, from /proc."""
    states = {}
    me = os.getpid()
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            stat = Path(f"/proc/{name}/stat").read_text()
        except OSError:
            continue
        rest = stat[stat.rfind(")") + 2:].split()
        if int(rest[1]) == me:
            states[int(name)] = rest[0]
    return states


class Polish(unittest.TestCase):
    def setUp(self):
        self.colors = os.path.join(HOME, ".config", "waybar", "colors.css")
        if os.path.exists(self.colors):
            os.remove(self.colors)

    def test_menu_background_is_semi_transparent_surface(self):
        css = dcm.build_css()
        frame = css.split(".demiarch-desktop-menu-frame {")[1].split("}")[0]
        m = re.search(r"background-color: alpha\((#[0-9a-fA-F]{6}), ([0-9.]+)\);", frame)
        self.assertIsNotNone(m, frame)
        alpha = float(m.group(2))
        # Above the desktop-menu-blur ignore_alpha (0.3) so the blur applies, below 1 so it shows.
        self.assertGreater(alpha, 0.3)
        self.assertLess(alpha, 1.0)
        self.assertEqual(alpha, dcm.MENU_SURFACE_ALPHA)
        rules = read(os.path.join(HYPR, "rules.lua"))
        self.assertRegex(rules, r'name = "desktop-menu-blur"[^\n]*ignore_alpha = 0\.3')
        # Rows and the window itself stay transparent so only the frame paints the background.
        window = css.split("window.demiarch-desktop-menu {")[1].split("}")[0]
        self.assertIn("background-color: transparent;", window)

    def test_launch_leaves_no_zombie_children(self):
        before = set(_child_states())
        for _ in range(3):
            entry = {"label": "Short", "command": [sys.executable, "-c", "pass"]}
            self.assertTrue(dcm.launch_entry(entry))
        deadline = time.time() + 10
        while time.time() < deadline:
            left = {pid: st for pid, st in _child_states().items() if pid not in before}
            if not left:
                break
            time.sleep(0.05)
        left = {pid: st for pid, st in _child_states().items() if pid not in before}
        self.assertEqual(left, {}, f"launched children left behind: {left}")
        # SIGCHLD is untouched, so subprocess.run still reaps its own child.
        res = subprocess.run([sys.executable, "-c", "print('ok')"], capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout.strip(), "ok")

    def test_displays_icon_uses_symbolic_variant(self):
        icons = {e["label"]: e["icon"] for e in dcm.menu_entries()}
        self.assertEqual(icons["Displays"], "preferences-desktop-display")
        self.assertEqual(
            dcm.menu_icon_name(icons["Displays"], has_icon=lambda _n: True),
            "preferences-desktop-display-symbolic",
        )
        # Falls back to the plain icon when the theme has no symbolic variant.
        self.assertEqual(
            dcm.menu_icon_name(icons["Displays"], has_icon=lambda _n: False),
            "preferences-desktop-display",
        )
        for label in ("Wallpaper", "Settings", "Advanced"):
            self.assertEqual(dcm.menu_icon_name(icons[label], has_icon=lambda _n: True), icons[label])
        src = read(SCRIPT)
        self.assertIn("menu_icon_name(entry[\"icon\"])", src)

    def test_menu_images_use_text_color(self):
        Path(self.colors).write_text("@define-color text #eeeeee;\n", encoding="utf-8")
        css = dcm.build_css()
        block = css.split(".demiarch-desktop-menu-list row image {")[1].split("}")[0]
        self.assertIn("color: #eeeeee;", block)
        label = css.split(".demiarch-desktop-menu-list row label {")[1].split("}")[0]
        self.assertIn("color: #eeeeee;", label)


# ─────────────────────────────────────────────── #547 highlight, #548 trigger ──

LUA_TRIGGER = os.path.join(HYPR, "desktop-context-menu-trigger.lua")

LUA_HARNESS = r'''
local dir = assert(os.getenv("DCM_HYPR"))
_G.DEMIARCH_DESKTOP_MENU_NO_BIND = true
local M = dofile(dir .. "/desktop-context-menu-trigger.lua")
local fails, count = 0, 0
local function check(name, got, want)
  count = count + 1
  if got ~= want then
    fails = fails + 1
    print("FAIL " .. name .. ": got " .. tostring(got) .. ", want " .. tostring(want))
  else
    print("ok " .. name)
  end
end

local mon1 = { name = "DP-1", x = 0, y = 0, width = 3840, height = 2160,
               active_workspace = { id = 1, name = "1" } }
local function win(t)
  local w = { mapped = true, hidden = false, pinned = false, fullscreen = 0,
              monitor = { name = "DP-1" }, workspace = { id = 1, name = "1" }, tags = {} }
  for k, v in pairs(t) do w[k] = v end
  return w
end
local function snap(x, y, windows, layers, extra)
  local s = { cursor = { x = x, y = y }, monitor = mon1, windows = windows or {},
              layers = layers or {}, border_size = 3, hyprbars = true }
  for k, v in pairs(extra or {}) do s[k] = v end
  return s
end

check("empty workspace opens", M.decide(snap(1900, 1000)), "open")

local tiled = win({ at = { x = 1160, y = 60 }, size = { x = 1520, y = 2080 } })
check("4:3 left margin opens", M.decide(snap(400, 1000, { tiled })), "open")
check("4:3 right margin opens", M.decide(snap(3400, 1000, { tiled })), "open")
check("inside tiled window passes", M.decide(snap(1900, 1000, { tiled })), "pass")
check("inside 28px titlebar passes", M.decide(snap(1900, 60 - 3 - 14, { tiled })), "pass")
check("just above titlebar opens", M.decide(snap(1900, 60 - 3 - 28 - 1, { tiled })), "open")
check("border beside window passes", M.decide(snap(1160 - 2, 1000, { tiled })), "pass")
check("outside border opens", M.decide(snap(1160 - 4, 1000, { tiled })), "open")
check("titlebar strip without hyprbars opens",
      M.decide(snap(1900, 60 - 3 - 14, { tiled }, nil, { hyprbars = false })), "open")

local float = win({ at = { x = 300, y = 300 }, size = { x = 900, y = 600 } })
check("floating empty space beside opens", M.decide(snap(2000, 600, { float })), "open")
check("floating empty space below opens", M.decide(snap(700, 1500, { float })), "open")
check("inside floating window passes", M.decide(snap(700, 600, { float })), "pass")
check("floating titlebar passes", M.decide(snap(700, 300 - 20, { float })), "pass")

local other_ws = win({ at = { x = 0, y = 0 }, size = { x = 3840, y = 2160 },
                       workspace = { id = 2, name = "2" } })
check("window on another workspace ignored", M.decide(snap(1900, 1000, { other_ws })), "open")
local minimized = win({ at = { x = 0, y = 0 }, size = { x = 3840, y = 2160 },
                        tags = { "demiarch-minimized*" } })
check("minimized window ignored", M.decide(snap(1900, 1000, { minimized })), "open")

local mon2 = { name = "DP-2", x = 3840, y = 0, width = 1920, height = 1080,
               active_workspace = { id = 3, name = "3" } }
local on_mon1 = win({ at = { x = 0, y = 0 }, size = { x = 3840, y = 2160 } })
local s = snap(4000, 500, { on_mon1 })
s.monitor = mon2
check("second monitor empty opens (global coords)", M.decide(s), "open")
local on_mon2 = win({ at = { x = 4200, y = 200 }, size = { x = 800, y = 600 },
                      monitor = { name = "DP-2" }, workspace = { id = 3, name = "3" } })
s = snap(4500, 500, { on_mon1, on_mon2 })
s.monitor = mon2
check("second monitor inside window passes", M.decide(s), "pass")
s = snap(5300, 500, { on_mon1, on_mon2 })
s.monitor = mon2
check("second monitor beside window opens", M.decide(s), "open")
local mon_above = { name = "DP-3", x = 0, y = -1080, width = 1920, height = 1080,
                    active_workspace = { id = 4, name = "4" } }
s = snap(100, -900, {})
s.monitor = mon_above
check("monitor above opens (negative y)", M.decide(s), "open")

local top = { namespace = "some-panel", layer = 2, x = 100, y = 100, w = 400, h = 300,
              monitor = { name = "DP-1" } }
check("TOP layer passes", M.decide(snap(200, 200, {}, { top })), "pass")
check("outside TOP layer opens", M.decide(snap(900, 200, {}, { top })), "open")
local overlay = { namespace = "launcher", layer = 3, x = 0, y = 0, w = 3840, h = 2160,
                  monitor = { name = "DP-1" } }
check("OVERLAY layer passes", M.decide(snap(200, 200, {}, { overlay })), "pass")
local d_ov, r_ov = M.decide_reason(snap(200, 200, {}, { overlay }))
check("OVERLAY reason names layer", d_ov .. ":" .. tostring(r_ov), "pass:layer:launcher")
local trails = { namespace = "demiarch-cursor-trails", layer = 3, x = 0, y = 0, w = 3840, h = 2160,
                 monitor = { name = "DP-1" } }
local lamp = { namespace = "demiarch-magic-lamp", layer = 3, x = 0, y = 0, w = 3840, h = 2160,
               monitor = { name = "DP-1" } }
check("click-through cursor trails overlay does not block", M.decide(snap(200, 200, {}, { trails })), "open")
check("click-through magic lamp overlay does not block", M.decide(snap(200, 200, {}, { lamp })), "open")
local bar = { namespace = "demiarch-bar-top", layer = 1, x = 20, y = 8, w = 300, h = 36,
              monitor = { name = "DP-1" } }
check("bar pill passes", M.decide(snap(100, 20, {}, { bar })), "pass")
local wallpaper = { namespace = "mpvpaper", layer = 0, x = 0, y = 0, w = 3840, h = 2160,
                    monitor = { name = "DP-1" } }
local catcher = { namespace = "demiarch-desktop-menu-catcher", layer = 1, x = 0, y = 0,
                  w = 3840, h = 2160, monitor = { name = "DP-1" } }
check("wallpaper and catcher do not block", M.decide(snap(100, 900, {}, { wallpaper, catcher })), "open")
local other_top = { namespace = "some-panel", layer = 2, x = 0, y = 0, w = 1920, h = 1080,
                    monitor = { name = "DP-2" } }
check("TOP layer on another monitor ignored", M.decide(snap(100, 900, {}, { other_top })), "open")

local fs = win({ at = { x = 0, y = 0 }, size = { x = 3840, y = 2160 }, fullscreen = 2 })
check("fullscreen passes", M.decide(snap(10, 10, { fs })), "pass")

local backdrop = { namespace = "demiarch-desktop-menu-backdrop", layer = 2, x = 0, y = 0,
                   w = 3840, h = 2160, monitor = { name = "DP-1" } }
check("menu already open passes", M.decide(snap(400, 1000, { tiled }, { backdrop })), "pass")

check("missing cursor passes", M.decide({ monitor = mon1 }), "pass")

-- Hyprland 0.57.2 object shapes: monitors, windows, workspaces and layer surfaces are
-- userdata with an __index metamethod (objects/LuaMonitor.cpp, LuaWindow.cpp,
-- LuaWorkspace.cpp, LuaLayerSurface.cpp); lists, win.at, win.size and the cursor
-- position are plain tables.
local function ud(fields)
  local u = io.tmpfile()
  debug.setmetatable(u, { __index = fields })
  return u
end
local umon1 = ud({ name = "DP-1", x = 0, y = 0, width = 3840, height = 2160,
                   scale = 1, active_workspace = ud({ id = 1, name = "1" }) })
local function uwin(t)
  local w = { mapped = true, hidden = false, pinned = false, fullscreen = 0,
              monitor = ud({ name = "DP-1" }), workspace = ud({ id = 1, name = "1" }),
              tags = {}, title = "", xwayland = false }
  for k, v in pairs(t) do w[k] = v end
  return ud(w)
end
local function usnap(x, y, windows, layers, extra)
  local s = { cursor = { x = x, y = y }, monitor = umon1, windows = windows or {},
              layers = layers or {}, border_size = 3, hyprbars = true }
  for k, v in pairs(extra or {}) do s[k] = v end
  return s
end
check("userdata monitor is an object", M.is_object(umon1), true)
check("userdata: empty workspace opens", M.decide(usnap(1900, 1000)), "open")
local utiled = uwin({ at = { x = 1160, y = 60 }, size = { x = 1520, y = 2080 } })
check("userdata: 4:3 left margin opens", M.decide(usnap(400, 1000, { utiled })), "open")
check("userdata: 4:3 right margin opens", M.decide(usnap(3400, 1000, { utiled })), "open")
check("userdata: inside tiled window passes", M.decide(usnap(1900, 1000, { utiled })), "pass")
check("userdata: titlebar passes", M.decide(usnap(1900, 60 - 3 - 14, { utiled })), "pass")
local umin = uwin({ at = { x = 0, y = 0 }, size = { x = 3840, y = 2160 },
                    tags = { "demiarch-minimized*" } })
check("userdata: minimized window ignored", M.decide(usnap(1900, 1000, { umin })), "open")
local uother = uwin({ at = { x = 0, y = 0 }, size = { x = 3840, y = 2160 },
                      workspace = ud({ id = 2, name = "2" }) })
check("userdata: other workspace ignored", M.decide(usnap(1900, 1000, { uother })), "open")
local umon2 = ud({ name = "DP-2", x = 3840, y = 0, width = 1920, height = 1080,
                   active_workspace = ud({ id = 3, name = "3" }) })
local us = usnap(5300, 500, { utiled, uwin({ at = { x = 4200, y = 200 }, size = { x = 800, y = 600 },
                                             monitor = ud({ name = "DP-2" }),
                                             workspace = ud({ id = 3, name = "3" }) }) })
us.monitor = umon2
check("userdata: second monitor beside window opens", M.decide(us), "open")
local ubar = ud({ namespace = "demiarch-bar-top", layer = 1, x = 20, y = 8, w = 300, h = 36,
                  mapped = true, monitor = ud({ name = "DP-1" }) })
check("userdata: bar pill passes", M.decide(usnap(100, 20, {}, { ubar })), "pass")
local utop = ud({ namespace = "some-panel", layer = 2, x = 100, y = 100, w = 400, h = 300,
                  mapped = true, monitor = ud({ name = "DP-1" }) })
check("userdata: TOP layer passes", M.decide(usnap(200, 200, {}, { utop })), "pass")
check("userdata: outside TOP layer opens", M.decide(usnap(900, 200, {}, { utop })), "open")

local rt = assert(os.getenv("XDG_RUNTIME_DIR"))
local uid
do
  local f = io.open("/proc/self/status")
  uid = f:read("*a"):match("\nUid:%s*(%d+)")
  f:close()
end
check("no daemon pid file: not sent", tostring(M.request_open(1, 2, "DP-1")), "false")
-- Ignore SIGUSR1 so the stand-in daemon survives the first signal.
local child = io.popen([[sh -c 'trap "" USR1; sleep 30 & echo $!; wait' &]])
local pid = tonumber(child:read("*l"))
child:close()
local pf = io.open(string.format("%s/demiarch-desktop-menu.%s.pid", rt, uid), "w")
pf:write(pid .. "\n")
pf:close()
check("request_open signals daemon", tostring(M.request_open(4400.4, 1399.6, "DP-2")), "true")
local of = io.open(string.format("%s/demiarch-desktop-menu.%s.open", rt, uid))
local content = of and of:read("*a") or ""
if of then of:close() end
check("coordinate file content", content, "4400 1400 DP-2\n")

-- Live path: snapshot() through hl.* returning Hyprland 0.57.2 shapes, then the bind
-- callback. hl.get_config accepts "general:border_size" and "general.border_size"
-- (LuaBindingsConfigRules.cpp hlGetConfig replaces ':' with '.').
local config_keys = {}
_G.hl = {
  get_cursor_pos = function() return { x = 400, y = 1000 } end,
  get_monitor_at_cursor = function() return umon1 end,
  get_windows = function() return { utiled } end,
  get_layers = function() return { ubar } end,
  get_config = function(key)
    config_keys[#config_keys + 1] = key
    if key == "general:border_size" or key == "general.border_size" then return 3 end
    return nil, "unknown config key"
  end,
}
local snap_ok, live = pcall(function() return M.decide(M.snapshot()) end)
check("live snapshot with userdata decides", snap_ok and live, "open")
local click = M.on_right_click()
check("live right-click beside 4:3 window signals daemon", tostring(click.pass_event), "false")
local of2 = io.open(string.format("%s/demiarch-desktop-menu.%s.open", rt, uid))
local content2 = of2 and of2:read("*a") or ""
if of2 then of2:close() end
check("live right-click writes pointer position", content2, "400 1000 DP-1\n")
hl.get_cursor_pos = function() return { x = 1900, y = 1000 } end
local click_in = M.on_right_click()
check("live right-click inside window passes", tostring(click_in.pass_event), "true")
hl.get_cursor_pos = function() return { x = 100, y = 20 } end
local click_bar = M.on_right_click()
check("live right-click on bar pill passes", tostring(click_bar.pass_event), "true")
os.execute("kill " .. pid .. " 2>/dev/null")

print(string.format("LUA %d checks, %d failed", count, fails))
os.exit(fails == 0 and 0 or 1)
'''


class TriggerLua548(unittest.TestCase):
    def test_lua_decisions(self):
        lua = shutil.which("lua") or shutil.which("lua5.4")
        if not lua:
            self.skipTest("lua not installed")
        script = os.path.join(_TMP, "trigger-test.lua")
        Path(script).write_text(LUA_HARNESS, encoding="utf-8")
        env = dict(os.environ, DCM_HYPR=HYPR)
        res = subprocess.run([lua, script], capture_output=True, text=True, env=env, timeout=60)
        print(res.stdout.strip())
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertRegex(res.stdout, r"LUA \d+ checks, 0 failed")

    def test_trigger_binds_plain_right_click(self):
        text = read(LUA_TRIGGER)
        self.assertIn('M.RIGHT_BUTTON = "mouse:273"', text)
        self.assertIn("auto_consuming = true", text)
        self.assertIn("DEMIARCH_DESKTOP_MENU_NO_BIND", text)
        self.assertIn("kill -USR1", text)
        self.assertIn("demiarch-desktop-menu.%s.open", text)
        self.assertIn("demiarch-desktop-menu.%s.pid", text)


class Highlight547(unittest.TestCase):
    def test_css_drops_selected_highlight(self):
        css = dcm.build_css()
        self.assertNotRegex(css, r"row:hover,s*.demiarch-desktop-menu-list row:selected")
        self.assertIn(".demiarch-desktop-menu-list:not(.kb-nav) row:hover {", css)
        self.assertIn(".demiarch-desktop-menu-list.kb-nav row.kb-focus {", css)
        selected = css.split(".demiarch-desktop-menu-list row:selected,")[1].split("}")[0]
        self.assertIn("background-color: transparent;", selected)
        self.assertIn("outline-style: none;", selected)


@unittest.skipUnless(os.environ.get("DISPLAY"), "needs a display")
class GtkHighlight547(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gtk
        cls.Gdk, cls.Gtk = Gdk, Gtk
        cls.app = dcm.DesktopMenu()
        cls.app.install_css()

    def setUp(self):
        self.app.close_menu()
        self.launched = []
        self._orig = dcm.launch_entry
        dcm.launch_entry = lambda entry, popen=None: self.launched.append(entry["label"]) or True
        self.monitor = self.Gdk.Display.get_default().get_monitor(0)

    def tearDown(self):
        dcm.launch_entry = self._orig
        self.app.close_menu()

    def pump(self):
        while self.Gtk.events_pending():
            self.Gtk.main_iteration_do(False)

    def rows(self):
        return list(self.app.menu_box.get_children())

    def state(self):
        box = self.app.menu_box
        kb = "kb-nav" in box.get_style_context().list_classes()
        focus = [i for i, r in enumerate(self.rows())
                 if "kb-focus" in r.get_style_context().list_classes()]
        selected = list(box.get_selected_rows())
        return kb, focus, len(selected)

    def key(self, keyval, shift=False):
        ev = self.Gdk.Event.new(self.Gdk.EventType.KEY_PRESS)
        ev.keyval = keyval
        if shift:
            ev.state = self.Gdk.ModifierType.SHIFT_MASK
        handled = self.app.menu.emit("key-press-event", ev)
        self.pump()
        return handled

    def hover(self, index, motion=True, target=None):
        # Real pointer events go to the GdkWindow under the pointer. Gtk.ListBoxRow has
        # none (GTK3 NO_WINDOW), so deliver them to the ListBox, as GTK does.
        if target is None:
            target = self.app.menu_box
        kind = self.Gdk.EventType.MOTION_NOTIFY if motion else self.Gdk.EventType.ENTER_NOTIFY
        ev = self.Gdk.Event.new(kind)
        alloc = self.rows()[index].get_allocation()
        ev.x, ev.y = alloc.x + alloc.width / 2, alloc.y + alloc.height / 2
        self._seq = getattr(self, "_seq", 0) + 1
        ev.x_root, ev.y_root = 100 + self._seq * 7, 200 + self._seq * 5
        target.emit("motion-notify-event" if motion else "enter-notify-event", ev)
        self.pump()
        return ev

    def test_initial_open_has_no_highlight(self):
        win = self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.assertEqual(self.state(), (False, [], 0))
        self.assertEqual(self.app.menu_box.get_selection_mode(), self.Gtk.SelectionMode.NONE)
        focus = win.get_focus()
        self.assertNotIn(focus, self.rows())
        self.assertIsNot(focus, self.app.menu_box)

    def test_hover_highlights_only_hovered_row(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.hover(2, motion=False)
        self.assertEqual(self.state(), (False, [], 0))

    def test_keyboard_nav_marks_one_row(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.assertTrue(self.key(self.Gdk.KEY_Down))
        self.assertEqual(self.state(), (True, [0], 0))
        self.key(self.Gdk.KEY_Down)
        self.assertEqual(self.state(), (True, [1], 0))
        self.key(self.Gdk.KEY_Tab)
        self.assertEqual(self.state(), (True, [2], 0))
        self.key(self.Gdk.KEY_Up)
        self.assertEqual(self.state(), (True, [1], 0))
        self.key(self.Gdk.KEY_Tab, shift=True)
        self.assertEqual(self.state(), (True, [0], 0))
        self.key(self.Gdk.KEY_Up)
        self.assertEqual(self.state(), (True, [3], 0))
        self.key(self.Gdk.KEY_Down)
        self.assertEqual(self.state(), (True, [0], 0))

    def test_up_first_goes_to_last_row(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.key(self.Gdk.KEY_Up)
        self.assertEqual(self.state(), (True, [3], 0))

    def test_pointer_hover_clears_keyboard_highlight(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.key(self.Gdk.KEY_Down)
        self.key(self.Gdk.KEY_Down)
        self.assertEqual(self.state(), (True, [1], 0))
        self.hover(3)
        self.assertEqual(self.state(), (False, [], 0))
        self.key(self.Gdk.KEY_Down)
        self.assertEqual(self.state(), (True, [0], 0))

    def test_enter_activates_focused_row(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.key(self.Gdk.KEY_Return)
        self.assertIsNotNone(self.app.menu)
        self.assertEqual(self.launched, [])
        self.key(self.Gdk.KEY_Down)
        self.key(self.Gdk.KEY_Down)
        self.assertTrue(self.key(self.Gdk.KEY_Return))
        self.assertEqual(self.launched, ["Displays"])
        self.assertIsNone(self.app.menu)

    def test_space_activates_focused_row(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.key(self.Gdk.KEY_Up)
        self.key(self.Gdk.KEY_space)
        self.assertEqual(self.launched, ["Advanced"])
        self.assertIsNone(self.app.menu)

    def test_escape_closes_after_keyboard_nav(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.key(self.Gdk.KEY_Down)
        self.assertTrue(self.key(self.Gdk.KEY_Escape))
        self.assertIsNone(self.app.menu)
        self.assertEqual(self.launched, [])

    def test_click_activates_row(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        box = self.app.menu_box
        self.assertTrue(box.get_activate_on_single_click())
        box.emit("row-activated", self.rows()[0])
        self.assertEqual(self.launched, ["Wallpaper"])
        self.assertIsNone(self.app.menu)

    def test_pointer_events_reach_windowed_widgets_not_rows(self):
        win = self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.assertFalse(self.rows()[0].get_has_window(), "Gtk.ListBoxRow is NO_WINDOW")
        self.assertTrue(self.app.menu_box.get_has_window())
        self.assertTrue(win.get_has_window())
        for target in (self.app.menu_box, win):
            mask = target.get_events()
            self.assertTrue(mask & self.Gdk.EventMask.POINTER_MOTION_MASK)
            self.assertTrue(mask & self.Gdk.EventMask.ENTER_NOTIFY_MASK)

    def test_list_motion_after_keyboard_nav_returns_to_hover(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.key(self.Gdk.KEY_Down)
        self.assertEqual(self.state(), (True, [0], 0))
        self.hover(2, target=self.app.menu_box)
        self.assertEqual(self.state(), (False, [], 0))

    def test_list_enter_after_keyboard_nav_returns_to_hover(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.key(self.Gdk.KEY_Down)
        self.key(self.Gdk.KEY_Down)
        self.assertEqual(self.state(), (True, [1], 0))
        self.hover(3, motion=False, target=self.app.menu_box)
        self.assertEqual(self.state(), (False, [], 0))

    def test_window_motion_after_keyboard_nav_returns_to_hover(self):
        win = self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.key(self.Gdk.KEY_Up)
        self.assertEqual(self.state(), (True, [3], 0))
        self.hover(0, target=win)
        self.assertEqual(self.state(), (False, [], 0))
        # Keyboard navigation still works afterwards.
        self.key(self.Gdk.KEY_Down)
        self.assertEqual(self.state(), (True, [0], 0))

    def test_motion_at_unchanged_position_keeps_keyboard_highlight(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        ev = self.hover(1)
        self.key(self.Gdk.KEY_Down)
        self.assertEqual(self.state(), (True, [0], 0))
        again = self.Gdk.Event.new(self.Gdk.EventType.MOTION_NOTIFY)
        again.x_root, again.y_root = ev.x_root, ev.y_root
        self.app.menu_box.emit("motion-notify-event", again)
        self.pump()
        self.assertEqual(self.state(), (True, [0], 0))

    def test_reopen_resets_highlight(self):
        self.app.open_menu(self.monitor, 50, 50)
        self.pump()
        self.key(self.Gdk.KEY_Down)
        self.app.open_menu(self.monitor, 60, 60)
        self.pump()
        self.assertEqual(self.state(), (False, [], 0))


class Coordinates548(unittest.TestCase):
    def test_parse_open_request(self):
        self.assertEqual(dcm.parse_open_request("4400 1400 DP-2\n"), (4400.0, 1400.0, "DP-2"))
        self.assertEqual(dcm.parse_open_request("10 20"), (10.0, 20.0, None))
        for bad in ("", "10", "a b", "1 2 3 4", "nan 1", "inf 2"):
            self.assertIsNone(dcm.parse_open_request(bad), bad)

    def test_request_file_is_read_and_removed(self):
        path = dcm.open_request_path()
        self.assertEqual(os.path.dirname(path), RUN)
        self.assertIsNone(dcm.read_open_request())
        Path(path).write_text("4400 1400 DP-2\n", encoding="utf-8")
        self.assertEqual(dcm.read_open_request(), (4400.0, 1400.0, "DP-2"))
        self.assertFalse(os.path.exists(path))
        Path(path).write_text("garbage\n", encoding="utf-8")
        self.assertIsNone(dcm.read_open_request())
        self.assertFalse(os.path.exists(path))

    def test_pick_monitor(self):
        geoms = [(0, 0, 1920, 1080), (1920, 0, 2560, 1440), (0, -1080, 1920, 1080)]
        self.assertEqual(dcm.pick_monitor_index(geoms, 100, 100), 0)
        self.assertEqual(dcm.pick_monitor_index(geoms, 4400, 1400), 1)
        self.assertEqual(dcm.pick_monitor_index(geoms, 100, -900), 2)
        self.assertEqual(dcm.pick_monitor_index(geoms, 1919, 0), 0)
        self.assertEqual(dcm.pick_monitor_index(geoms, 1920, 0), 1)
        self.assertIsNone(dcm.pick_monitor_index([], 0, 0))
        self.assertEqual(dcm.pick_monitor_index(geoms, 9000, 5000, "B", ["A", "B", "C"]), 1)
        self.assertEqual(dcm.pick_monitor_index(geoms, -50, 500), 0)

    def test_global_to_monitor_local_and_clamping(self):
        geom = (1920, 0, 2560, 1440)
        lx, ly = dcm.monitor_local(4400, 1400, geom)
        self.assertEqual((lx, ly), (2480, 1400))
        self.assertEqual(dcm.clamp_menu_position(lx, ly, 220, 150, geom[2], geom[3]), (2260, 1250))
        lx, ly = dcm.monitor_local(2000, 100, geom)
        self.assertEqual(dcm.clamp_menu_position(lx, ly, 220, 150, geom[2], geom[3]), (80, 100))

    def test_cli_open_without_daemon_fails_cleanly(self):
        for args in (("--open", "100", "200"), ("show", "100", "200", "DP-1")):
            res = cli(*args)
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("not running", res.stderr)
        for args in (("--open",), ("--open", "x", "2"), ("show", "1")):
            res = cli(*args)
            self.assertEqual(res.returncode, 2, (args, res.stderr))

    def test_daemon_handles_sigusr1(self):
        src = read(SCRIPT)
        self.assertIn("signal.SIGUSR1, on_usr1", src)
        self.assertIn("app.open_from_request_file()", src)


@unittest.skipUnless(os.environ.get("DISPLAY"), "needs a display")
class GtkCoordinates548(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk
        cls.Gdk = Gdk
        cls.app = dcm.DesktopMenu()

    def setUp(self):
        self.app.close_menu()
        self.opened = []
        self._orig = self.app.open_menu

        def spy(monitor, x, y):
            g = monitor.get_geometry()
            self.opened.append(((g.x, g.y, g.width, g.height), x, y))
            return self._orig(monitor, x, y)

        self.app.open_menu = spy

    def tearDown(self):
        self.app.open_menu = self._orig
        self.app.close_menu()

    def test_open_at_global_uses_monitor_local_coordinates(self):
        g = self.Gdk.Display.get_default().get_monitor(0).get_geometry()
        self.assertEqual(self.app.handle(f"show {g.x + 120} {g.y + 80}"), "ok")
        self.assertEqual(self.opened[-1][1:], (120, 80))
        self.assertIsNotNone(self.app.menu)

    def test_sigusr1_request_file_opens_menu(self):
        g = self.Gdk.Display.get_default().get_monitor(0).get_geometry()
        Path(dcm.open_request_path()).write_text(f"{g.x + 300:.0f} {g.y + 200:.0f} \n", encoding="utf-8")
        self.assertTrue(self.app.open_from_request_file())
        self.assertEqual(self.opened[-1][1:], (300, 200))
        self.assertFalse(os.path.exists(dcm.open_request_path()))
        self.app.close_menu()
        self.assertFalse(self.app.open_from_request_file())
        self.assertIsNone(self.app.menu)

    def test_bad_show_arguments(self):
        self.assertEqual(self.app.handle("show a b"), "error bad coordinates")
        self.assertIsNone(self.app.menu)


class Wiring548(unittest.TestCase):
    def test_autostart_loads_trigger(self):
        text = read(os.path.join(HYPR, "autostart.lua"))
        self.assertIn('pcall(require, "desktop-context-menu-trigger")', text)
        self.assertLess(text.index('require, "desktop-context-menu-trigger"'),
                        text.index('hl.on("hyprland.start"'))

    def test_main_config_puts_hypr_dir_on_package_path(self):
        # Hyprland 0.57.2 resolves require("name") against package.path, which starts
        # with <main config dir>/?.lua (ConfigManager.cpp reinitLuaState). hyprland.lua
        # also adds ~/.config/hypr/?.lua itself before it requires autostart.
        text = read(os.path.join(HYPR, "hyprland.lua"))
        self.assertIn('package.path = home .. "/.config/hypr/?.lua;" .. package.path', text)
        self.assertLess(text.index("package.path ="), text.index('require("autostart")'))

    def test_trigger_accepts_userdata_objects(self):
        lua = read(LUA_TRIGGER)
        self.assertNotIn('type(mon) ~= "table"', lua)
        self.assertIn('return t == "table" or t == "userdata"', lua)

    def test_profiles_link_trigger(self):
        for mode in ("floating", "tiling"):
            text = read(os.path.join(CORE, "desktops", mode, "profile.conf"))
            self.assertIn("shared/hypr/desktop-context-menu-trigger.lua:"
                          "hypr/desktop-context-menu-trigger.lua", text)


class CatcherBelowBar555(unittest.TestCase):
    """#555: the catcher must never stack above demiarch-bar on the shared BOTTOM layer."""

    def rules(self):
        return read(os.path.join(HYPR, "rules.lua"))

    def test_catcher_order_rule_puts_it_below_default_order(self):
        text = self.rules()
        m = re.search(
            r'hl\.layer_rule\(\{\s*name = "desktop-menu-catcher-below-bar",\s*'
            r'match = \{ namespace = "\^demiarch-desktop-menu-catcher\$" \},\s*'
            r'order = (-?\d+),\s*\}\)',
            text,
        )
        self.assertIsNotNone(m, "catcher order layer rule missing")
        # Hyprland stable-sorts a layer by order, highest first, and hit-tests from the end,
        # so an order above the default 0 keeps the catcher below the bar in any map order.
        self.assertGreater(int(m.group(1)), 0)

    def test_bar_keeps_default_order_and_bottom_layer(self):
        text = self.rules()
        for rule in re.findall(r"hl\.layer_rule\(\{(.*?)\}\)", text, re.S):
            if "demiarch-bar" in rule and "catcher" not in rule:
                self.assertNotRegex(rule, r"\border\s*=")
        bar = read(os.path.join(HYPR, "demiarch-bar.py"))
        self.assertIn("GtkLayerShell.set_layer(win, GtkLayerShell.Layer.BOTTOM)", bar)

    def test_catcher_stays_on_bottom_with_full_monitor_extent(self):
        src = read(SCRIPT)
        self.assertIn(
            "self._layer(win, CATCHER_NAMESPACE, ls.Layer.BOTTOM,"
            " ls.KeyboardMode.NONE, monitor)",
            src,
        )
        self.assertNotIn("ls.Layer.BACKGROUND", src)
        # exclusive zone -1 keeps the catcher over the whole monitor
        # (bar strip gaps, auto-hide).
        self.assertIn("ls.set_exclusive_zone(win, -1)", src)

    def test_trigger_still_ignores_catcher_and_passes_bar(self):
        lua = read(os.path.join(HYPR, "desktop-context-menu-trigger.lua"))
        self.assertIn('["demiarch-bar-top"] = true', lua)
        self.assertIn('["demiarch-bar-bottom"] = true', lua)
        block = lua.split("M.BOTTOM_INPUT_NAMESPACES = {")[1].split("}")[0]
        self.assertNotIn("catcher", block)



# ───────────────────────────────────────────── SIGUSR1 delivery (#565) ──

DAEMON_CHILD = textwrap.dedent(
    """
    import importlib.util, json, os, sys
    hypr, log = sys.argv[1], sys.argv[2]
    sys.path.insert(0, hypr)
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk
    if os.environ.get("DCM_HIDE_UNIX_SIGNAL_ADD") == "1":
        # Behave like a PyGObject/GLib combination without GLib.unix_signal_add.
        import builtins
        real_hasattr = hasattr
        builtins.hasattr = lambda o, n: (
            False if (n == "unix_signal_add" and o is GLib) else real_hasattr(o, n)
        )
    spec = importlib.util.spec_from_file_location(
        "dcm", os.path.join(hypr, "desktop-context-menu.py"))
    dcm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dcm)
    import demiarch_gtk as dg
    # gtk-layer-shell is not supported on X11/Xvfb; let the daemon run anyway.
    ls = dg._layer_shell()
    ls.is_supported = lambda: True
    for name in ("init_for_window", "set_layer", "set_anchor", "set_exclusive_zone",
                 "set_keyboard_mode", "set_namespace", "set_monitor"):
        if hasattr(ls, name):
            setattr(ls, name, lambda *a, **k: None)
    orig_open = dcm.DesktopMenu.open_menu

    def spy(self, monitor, x, y):
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps([x, y]) + chr(10))
        return orig_open(self, monitor, x, y)

    dcm.DesktopMenu.open_menu = spy
    sys.exit(dcm.run_daemon())
    """
)

HELPER_CHILD = textwrap.dedent(
    """
    import os, signal, sys
    sys.path.insert(0, sys.argv[1])
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk
    import demiarch_gtk as dg
    hits = []

    def on_usr2():
        hits.append(1)
        print("hit", len(hits), flush=True)
        return True  # a GLib-style return value must not reschedule the callback

    dg.install_shutdown_signals(quit_loop=True)
    print("watch", dg.install_glib_signal(signal.SIGUSR2, on_usr2), flush=True)
    Gtk.main()
    """
)


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def catches_sigusr1(pid):
    """True once pid has a handler installed for SIGUSR1 (SigCgt bit)."""
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return False
    for line in status.splitlines():
        if line.startswith("SigCgt:"):
            return bool(int(line.split()[1], 16) & (1 << (signal.SIGUSR1 - 1)))
    return False


@unittest.skipUnless(os.environ.get("DISPLAY"), "needs a display")
class Sigusr1Delivery565(unittest.TestCase):
    def run_daemon(self, hide_unix_signal_add):
        log = os.path.join(_TMP, f"opens-{int(hide_unix_signal_add)}.log")
        env = dict(os.environ)
        env["DCM_HIDE_UNIX_SIGNAL_ADD"] = "1" if hide_unix_signal_add else "0"
        proc = subprocess.Popen(
            [sys.executable, "-c", DAEMON_CHILD, HYPR, log], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self.stop, proc)
        self.assertTrue(wait_until(dcm.daemon_running), "daemon did not start")
        # The lock is taken before SIGUSR1 is registered; wait until the daemon catches it.
        self.assertTrue(wait_until(lambda: catches_sigusr1(proc.pid)), "SIGUSR1 not registered")
        return proc, log

    def stop(self, proc):
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    def check_repeated_sigusr1(self, hide_unix_signal_add):
        proc, log = self.run_daemon(hide_unix_signal_add)
        request = dcm.open_request_path()
        for i in range(3):
            Path(request).write_text(f"{100 + i} {200 + i}\n", encoding="utf-8")
            os.kill(proc.pid, signal.SIGUSR1)
            self.assertTrue(
                wait_until(lambda: not os.path.exists(request)),
                f"SIGUSR1 #{i + 1}: open-request file was not consumed",
            )
            self.assertTrue(
                wait_until(
                    lambda: os.path.exists(log)
                    and len(Path(log).read_text().splitlines()) == i + 1
                ),
                f"SIGUSR1 #{i + 1}: menu was not opened",
            )
        time.sleep(0.5)
        opens = [json.loads(line) for line in Path(log).read_text().splitlines()]
        self.assertEqual(opens, [[100.0, 200.0], [101.0, 201.0], [102.0, 202.0]])
        self.assertIsNone(proc.poll(), "daemon exited")

    def test_repeated_sigusr1_opens_menu_at_requested_position(self):
        self.check_repeated_sigusr1(False)

    def test_repeated_sigusr1_without_glib_unix_signal_add(self):
        self.check_repeated_sigusr1(True)

    def test_daemon_registers_sigusr1_without_glib_signal_apis(self):
        src = read(SCRIPT)
        self.assertIn("dg.install_glib_signal(signal.SIGUSR1, on_usr1)", src)
        code = "\n".join(
            line for line in src.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertNotIn("unix_signal_add", code)
        self.assertNotIn("GLibUnix", code)

    def test_shared_helper_delivers_repeated_signals_once_each(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", HELPER_CHILD, HYPR],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
        self.addCleanup(self.stop, proc)
        self.assertEqual(proc.stdout.readline().strip().split()[0], "watch")
        for i in range(3):
            proc.send_signal(signal.SIGUSR2)
            self.assertEqual(proc.stdout.readline().strip(), f"hit {i + 1}")
        time.sleep(0.4)
        self.assertIsNone(proc.poll())
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)
        rest = proc.stdout.read()
        proc.stdout.close()
        self.assertNotIn("hit 4", rest)

if __name__ == "__main__":
    unittest.main(verbosity=2)
