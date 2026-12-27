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

    def test_launch_paths_match_settings_hub(self):
        entries = {e["label"]: e["command"] for e in dcm.menu_entries()}
        settings = os.path.join(HYPR, "settings.sh")
        self.assertEqual(entries["Wallpaper"], ["bash", settings, "launch", "wallpaper-manager"])
        self.assertEqual(entries["Displays"], ["bash", settings, "launch", "display-settings"])
        self.assertEqual(entries["Settings"], ["bash", settings])
        self.assertEqual(entries["Advanced"], ["bash", settings, "launch", "hyprland"])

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
        self.assertEqual(cmd[-2:], ["launch", "wallpaper-manager"])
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
        self.assertIn(".demiarch-desktop-menu-list row:hover", css)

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
        self.assertNotIn("demiarch-desktop-menu-catcher", text)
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
