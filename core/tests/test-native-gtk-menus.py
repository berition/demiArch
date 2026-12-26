#!/usr/bin/env python3
"""Unit and headless Xvfb GTK3 render tests for native demiArch menus (demiarch_menu.py)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HYPR = os.path.join(REPO, "desktops", "shared", "hypr")
WAYBAR = os.path.join(REPO, "desktops", "shared", "waybar")
MENU_PY = os.path.join(HYPR, "demiarch_menu.py")

if HYPR not in sys.path:
    sys.path.insert(0, HYPR)

import demiarch_menu as dm  # noqa: E402


class TestPlacementAndParsing(unittest.TestCase):
    def test_normalize_anchor_aliases(self):
        cases = {
            None: "center",
            "": "center",
            "center": "center",
            "centre": "center",
            "top-left": "northwest",
            "top-right": "northeast",
            "bottom-left": "southwest",
            "bottom-right": "southeast",
            "top": "north",
            "bottom": "south",
            "left": "west",
            "right": "east",
            "northwest": "northwest",
            "northeast": "northeast",
            "southwest": "southwest",
            "southeast": "southeast",
        }
        for raw, expected in cases.items():
            self.assertEqual(dm.normalize_anchor(raw), expected)
        with self.assertRaises(ValueError):
            dm.normalize_anchor("middle-ish")

    def test_compute_placement_all_corners(self):
        geom = (100, 50, 1920, 1080)
        p_center = dm.compute_placement("center", 320, 200, bar_height=44, monitor_geom=geom)
        self.assertEqual(p_center["edges"], [])
        self.assertEqual(p_center["fallback_x"], 100 + (1920 - 320) // 2)
        self.assertEqual(p_center["fallback_y"], 50 + (1080 - 200) // 2)
        self.assertEqual(p_center["max_height"], 1080 - 44)

        p_tl = dm.compute_placement("top-left", 420, 300, monitor_geom=geom)
        self.assertEqual(p_tl["anchor"], "northwest")
        self.assertEqual(p_tl["edges"], ["top", "left"])
        self.assertEqual((p_tl["fallback_x"], p_tl["fallback_y"]), (100, 50))

        p_tr = dm.compute_placement("top-right", 260, 220, monitor_geom=geom)
        self.assertEqual(p_tr["anchor"], "northeast")
        self.assertEqual(p_tr["edges"], ["top", "right"])
        self.assertEqual((p_tr["fallback_x"], p_tr["fallback_y"]), (100 + 1920 - 260, 50))

        p_bl = dm.compute_placement("bottom-left", 300, 200, monitor_geom=geom)
        self.assertEqual(p_bl["anchor"], "southwest")
        self.assertEqual(p_bl["edges"], ["bottom", "left"])
        self.assertEqual((p_bl["fallback_x"], p_bl["fallback_y"]), (100, 50 + 1080 - 200))

        p_br = dm.compute_placement("bottom-right", 260, 140, monitor_geom=geom)
        self.assertEqual(p_br["anchor"], "southeast")
        self.assertEqual(p_br["edges"], ["bottom", "right"])
        self.assertEqual((p_br["fallback_x"], p_br["fallback_y"]), (100 + 1920 - 260, 50 + 1080 - 140))

    def test_parse_stdin_json_tsv_and_lines(self):
        meta, items = dm.parse_stdin_items(json.dumps({
            "menu_id": "power",
            "title": "Power",
            "items": [
                {"id": "lock", "label": "Lock", "icon": "system-lock-screen"},
                {"id": "off", "label": "Shut down", "style": "destructive"},
            ],
        }))
        self.assertEqual(meta["menu_id"], "power")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[1]["style"], "destructive")

        _, tsv_items = dm.parse_stdin_items(
            "main\tmain\tlatest stable release\tsystem-software-update\tstable\tcurrent\n"
            "staging\tstaging\tstaging branch\tsystem-software-update\tbeta\t\n",
            fmt="tsv",
        )
        self.assertEqual(len(tsv_items), 2)
        self.assertEqual(tsv_items[0]["badge"], "current")
        self.assertEqual(tsv_items[1]["subtitle"], "staging branch")

        _, line_items = dm.parse_stdin_items("Alpha\nBeta\n", fmt="lines")
        self.assertEqual([i["label"] for i in line_items], ["Alpha", "Beta"])

    def test_filter_items_matches_keywords_and_subtitles(self):
        items = dm.normalize_items([
            {"id": "sound", "label": "Sound", "subtitle": "Volume and speakers", "keywords": "audio pipewire"},
            {"id": "bt", "label": "Bluetooth", "subtitle": "Pair wireless devices", "keywords": "wireless"},
        ])
        self.assertEqual([i["id"] for i in dm.filter_items(items, "pipewire")], ["sound"])
        self.assertEqual([i["id"] for i in dm.filter_items(items, "wireless pair")], ["bt"])
        self.assertEqual(dm.filter_items(items, "nonexistent"), [])


class TestMenuCLIAndSingleInstance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-menu-test-")
        self.env = os.environ.copy()
        self.env["XDG_RUNTIME_DIR"] = self.tmp

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_cli(self, args, stdin_text=None):
        return subprocess.run(
            [sys.executable, MENU_PY] + args,
            input=stdin_text,
            text=True,
            capture_output=True,
            env=self.env,
            timeout=10,
        )

    def test_dry_run_status_and_last(self):
        spec = json.dumps([
            {"id": "a", "label": "Alpha"},
            {"id": "b", "label": "Beta", "style": "destructive"},
        ])
        res = self._run_cli(
            ["run", "--menu-id", "demo", "--title", "Demo", "--corner", "top-right", "--dry-run", "--json"],
            stdin_text=spec,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["anchor"], "northeast")
        self.assertEqual(data["item_count"], 2)

        st = self._run_cli(["status", "--json"])
        self.assertEqual(st.returncode, 0, st.stderr)
        st_data = json.loads(st.stdout)
        self.assertFalse(st_data["open"])
        self.assertEqual(st_data["last"]["outcome"], "dry_run")

        last = self._run_cli(["last", "--json"])
        self.assertEqual(last.returncode, 0, last.stderr)
        self.assertEqual(json.loads(last.stdout)["menu_id"], "demo")

    def test_toggle_on_repress_and_switch_menu(self):
        # Hold a live dummy process as the active "power" menu, then invoke acquire_menu_slot
        # for the same menu_id ("power") -> should terminate it and return "toggled_off".
        old_runtime = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = self.tmp
        try:
            sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            try:
                dm._write_json(dm.active_file(), {
                    "menu_id": "power",
                    "pid": sleeper.pid,
                    "title": "Power",
                    "anchor": "northeast",
                    "started_at": dm._now_iso(),
                })
                result = dm.acquire_menu_slot("power", "Power", "northeast", toggle=True)
                self.assertEqual(result, "toggled_off")
                sleeper.wait(timeout=3)
                self.assertIsNone(dm.get_active_menu())
                last = dm._read_json(dm.last_file())
                self.assertEqual(last["outcome"], "toggled_off")
            finally:
                if sleeper.poll() is None:
                    sleeper.kill()
                    sleeper.wait(timeout=2)

            # Now test switching: "power" is active, opening "settings" closes "power" and proceeds.
            sleeper2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            try:
                dm._write_json(dm.active_file(), {
                    "menu_id": "power",
                    "pid": sleeper2.pid,
                    "title": "Power",
                    "anchor": "northeast",
                    "started_at": dm._now_iso(),
                })
                result2 = dm.acquire_menu_slot("settings", "Settings", "northwest", toggle=True)
                self.assertEqual(result2, "proceed")
                sleeper2.wait(timeout=3)
                active = dm.get_active_menu()
                self.assertIsNotNone(active)
                self.assertEqual(active["menu_id"], "settings")
                self.assertEqual(active["pid"], os.getpid())
                dm.release_menu_slot()
                self.assertIsNone(dm.get_active_menu())
            finally:
                if sleeper2.poll() is None:
                    sleeper2.kill()
                    sleeper2.wait(timeout=2)
        finally:
            if old_runtime is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old_runtime


    def _fake_launcher(self, runtime, name="app-launcher.py"):
        script = os.path.join(runtime, name)
        with open(script, "w", encoding="utf-8") as fh:
            fh.write("import time\ntime.sleep(30)\n")
        proc = subprocess.Popen([sys.executable, script])
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not dm._is_app_launcher(proc.pid):
            time.sleep(0.02)
        return proc

    def test_acquire_menu_slot_dismisses_open_app_launcher(self):
        old_runtime = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = self.tmp
        launcher = None
        try:
            launcher = self._fake_launcher(self.tmp)
            pidfile = dm.app_launcher_pidfile()
            self.assertEqual(os.path.basename(pidfile), f"demiarch-app-launcher.{os.getuid()}.pid")
            with open(pidfile, "w", encoding="utf-8") as fh:
                fh.write(f"{launcher.pid}\n")
            result = dm.acquire_menu_slot("power", "Power", "northeast", toggle=True)
            self.assertEqual(result, "proceed")
            launcher.wait(timeout=3)
            self.assertFalse(os.path.exists(pidfile))
            self.assertEqual(dm.get_active_menu()["menu_id"], "power")
            dm.release_menu_slot()
        finally:
            if launcher is not None and launcher.poll() is None:
                launcher.kill()
                launcher.wait(timeout=2)
            if old_runtime is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old_runtime

    def test_stale_app_launcher_pidfile_is_removed_without_killing(self):
        old_runtime = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = self.tmp
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            pidfile = dm.app_launcher_pidfile()
            # A reused pid that is alive but is not app-launcher.py must not be signalled.
            with open(pidfile, "w", encoding="utf-8") as fh:
                fh.write(f"{other.pid}\n")
            self.assertFalse(dm.close_app_launcher())
            self.assertIsNone(other.poll())
            self.assertFalse(os.path.exists(pidfile))
            # Garbage and dead pids are stale too.
            with open(pidfile, "w", encoding="utf-8") as fh:
                fh.write("not-a-pid\n")
            self.assertEqual(dm._app_launcher_pids(), [])
            self.assertFalse(os.path.exists(pidfile))
        finally:
            if other.poll() is None:
                other.kill()
                other.wait(timeout=2)
            if old_runtime is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old_runtime


class TestScriptEntryPointsAndWiring(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="demiarch-menu-scripts-")
        self.env = os.environ.copy()
        self.env["XDG_RUNTIME_DIR"] = self.tmp

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all_seven_scripts_dry_run(self):
        scripts = [
            ([os.path.join(HYPR, "power.sh"), "--dry-run", "--json", "--corner", "top-right"], "power", "northeast", 5),
            ([os.path.join(HYPR, "settings.sh"), "--dry-run", "--json", "--corner", "top-left"], "settings", "northwest", 11),
            ([os.path.join(HYPR, "channel.sh"), "--dry-run", "--json", "--anchor", "northwest"], "channel", "northwest", 2),
            ([os.path.join(HYPR, "titlebars.sh"), "--dry-run", "--json", "--anchor", "center"], "titlebars", "center", 4),
            ([os.path.join(HYPR, "windows.sh"), "--dry-run", "--json", "--corner", "top-left"], "windows", "northwest", 2),
            ([os.path.join(HYPR, "windows.sh"), "title-bars", "--dry-run", "--json", "--anchor", "northwest"], "windows-title-bars", "northwest", 4),
            ([os.path.join(HYPR, "notifications.sh"), "--dry-run", "--json", "--anchor", "northwest"], "notifications", "northwest", 6),
            ([os.path.join(WAYBAR, "updates.sh"), "menu", "--dry-run", "--json", "--corner", "bottom-right"], "updates", "southeast", 2),
        ]
        for cmd, expected_id, expected_anchor, min_items in scripts:
            res = subprocess.run(["bash"] + cmd, capture_output=True, text=True, env=self.env, timeout=10)
            self.assertEqual(res.returncode, 0, f"{cmd}: {res.stderr}")
            data = json.loads(res.stdout)
            self.assertEqual(data["menu_id"], expected_id, cmd)
            self.assertEqual(data["anchor"], expected_anchor, cmd)
            self.assertGreaterEqual(data["item_count"], min_items, cmd)

    def test_profiles_rules_and_screensaver_wiring(self):
        for prof in ("floating", "tiling"):
            pfile = os.path.join(REPO, "desktops", prof, "profile.conf")
            with open(pfile, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("shared/hypr/demiarch_menu.py:hypr/demiarch_menu.py", text)
            for script in ("power.sh", "settings.sh", "windows.sh", "titlebars.sh", "notifications.sh"):
                self.assertIn(f"shared/hypr/{script}:hypr/{script}", text)
            self.assertIn("shared/waybar/updates.sh:waybar/updates.sh", text)

        with open(os.path.join(HYPR, "rules.lua"), encoding="utf-8") as fh:
            rules = fh.read()
        self.assertIn("^demiarch-menu$", rules)
        self.assertIn("^demiarch-menu-backdrop$", rules)

        with open(os.path.join(HYPR, "screensaver.sh"), encoding="utf-8") as fh:
            ss = fh.read()
        self.assertIn("demiarch_menu.py", ss)
        self.assertIn("demiarch-menu", ss)
        self.assertIn("demiarch-app-launcher", ss)

        with open(os.path.join(HYPR, "launcher.sh"), encoding="utf-8") as fh:
            launcher = fh.read()
        self.assertIn('python3 "$here/demiarch_menu.py" close', launcher)


class TestHeadlessXvfbRender(unittest.TestCase):
    def test_gtk_menu_window_render_and_keyboard_navigation(self):
        xvfb = shutil.which("xvfb-run")
        if not xvfb:
            self.skipTest("xvfb-run not installed")

        # Run a real GTK3 MenuWindow under Xvfb, verifying CSS loading, realize/show,
        # keyboard navigation (Down/Up/Home/End/Enter/Esc), and search filtering.
        probe = r'''
import os, sys
sys.path.insert(0, os.environ["HYPR_DIR"])
import demiarch_menu as dm
from gi.repository import Gdk, Gtk

dm.install_menu_css()

items = [
    {"id": "lock", "label": "Lock", "icon": "system-lock-screen"},
    {"id": "logout", "label": "Log out", "icon": "system-log-out"},
    {"id": "reboot", "label": "Restart", "icon": "system-reboot", "style": "accent", "separator_before": True},
    {"id": "poweroff", "label": "Shut down", "icon": "system-shutdown", "style": "destructive"},
]

win = dm.MenuWindow(items=items, title="Power", anchor="top-right", width=260, searchable=False)
win.show_all()
while Gtk.events_pending():
    Gtk.main_iteration_do(False)

assert win.get_realized(), "MenuWindow did not realize under Xvfb"
alloc = win.get_allocation()
assert alloc.width >= 200 and alloc.height >= 80, f"Unexpected allocation: {alloc.width}x{alloc.height}"
assert win.current_index() == 0

# Simulate Down, Down, Up, End, Home, Down, Enter
class FakeEvent:
    def __init__(self, keyval):
        self.keyval = keyval

win._on_key_press(win, FakeEvent(Gdk.KEY_Down))
assert win.current_index() == 1
win._on_key_press(win, FakeEvent(Gdk.KEY_End))
assert win.current_index() == 3
win._on_key_press(win, FakeEvent(Gdk.KEY_Home))
assert win.current_index() == 0
win._on_key_press(win, FakeEvent(Gdk.KEY_j))
assert win.current_index() == 1
win._on_key_press(win, FakeEvent(Gdk.KEY_Return))
assert win.selected_item is not None and win.selected_item["id"] == "logout"
win.destroy()

# Test searchable menu + Esc cancel
win2 = dm.MenuWindow(
    items=[
        {"id": "sound", "label": "Sound", "subtitle": "Audio volume", "keywords": "pipewire"},
        {"id": "bt", "label": "Bluetooth", "subtitle": "Wireless", "keywords": "devices"},
    ],
    title="Settings",
    anchor="top-left",
    width=420,
    searchable=True,
    placeholder="Search settings",
)
win2.show_all()
while Gtk.events_pending():
    Gtk.main_iteration_do(False)
win2.search_entry.set_text("pipewire")
while Gtk.events_pending():
    Gtk.main_iteration_do(False)
assert len(win2.visible_items) == 1 and win2.visible_items[0]["id"] == "sound"
win2._on_key_press(win2, FakeEvent(Gdk.KEY_Escape))
assert win2.cancelled and win2.selected_item is None
win2.destroy()
print("XVFB_RENDER_OK")
'''
        env = os.environ.copy()
        env["HYPR_DIR"] = HYPR
        env["DEMIARCH_MENU_NO_FOCUS_CLOSE"] = "1"
        res = subprocess.run(
            [xvfb, "-a", sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("XVFB_RENDER_OK", res.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
