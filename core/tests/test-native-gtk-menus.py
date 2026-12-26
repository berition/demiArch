#!/usr/bin/env python3
"""Unit and headless Xvfb GTK3 render tests for native demiArch menus (demiarch_menu.py)."""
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
        self.assertIn("^demiarch-app-launcher$", rules)

        with open(os.path.join(HYPR, "screensaver.sh"), encoding="utf-8") as fh:
            ss = fh.read()
        self.assertIn("demiarch_menu.py", ss)
        self.assertIn("demiarch-menu", ss)
        self.assertIn("demiarch-app-launcher", ss)

        with open(os.path.join(HYPR, "launcher.sh"), encoding="utf-8") as fh:
            launcher = fh.read()
        self.assertIn('python3 "$here/demiarch_menu.py" close', launcher)

    def test_autostart_prewarms_menu_daemon(self):
        with open(os.path.join(HYPR, "autostart.lua"), encoding="utf-8") as fh:
            text = fh.read()
        launcher_line = 'hl.exec_cmd(home .. "/.config/hypr/launcher.sh --daemon")'
        menu_line = 'hl.exec_cmd("python3 " .. home .. "/.config/hypr/demiarch_menu.py daemon")'
        self.assertIn(launcher_line, text)
        self.assertIn(menu_line, text)
        # Started at login, right alongside the app launcher pre-warm.
        self.assertLess(text.index(launcher_line), text.index(menu_line))
        self.assertIn('hl.on("hyprland.start"', text[: text.index(menu_line)])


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



def _css_rules(css):
    """Yield (selector, body) pairs from a flat GTK CSS string."""
    import re
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    # MENU_CSS is a str.format template, so literal braces are doubled.
    css = css.replace("{{", "{").replace("}}", "}")
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        yield " ".join(m.group(1).split()), m.group(2)


def _paints_highlight(body):
    """True if a rule body draws a visible background, gradient, or border."""
    import re
    for prop, value in re.findall(r"([\w-]+)\s*:\s*([^;]+);", body):
        value = value.strip()
        if prop in ("background-color", "background", "border-color", "border"):
            if value not in ("transparent", "none"):
                return True
        if prop == "background-image" and value != "none":
            return True
    return False


class TestSingleHighlightCss(unittest.TestCase):
    def test_menu_hover_never_paints_an_unselected_row(self):
        hover_rules = [
            (sel, body) for sel, body in _css_rules(dm.MENU_CSS)
            if "row" in sel and ":hover" in sel and "sep-row" not in sel
        ]
        self.assertTrue(hover_rules, "expected row hover rules in MENU_CSS")
        for sel, body in hover_rules:
            for part in sel.split(","):
                part = part.strip()
                if ":hover" not in part:
                    continue
                self.assertIn(
                    ":selected", part,
                    f"hover rule {part!r} styles rows that are not selected, which can draw a second highlight",
                )
        # The explicit guard keeps unselected hovered rows plain even if the theme adds prelight styling.
        guard = [body for sel, body in hover_rules if ":hover:not(:selected)" in sel]
        self.assertTrue(guard)
        for body in guard:
            self.assertFalse(_paints_highlight(body))

    def test_separator_rows_are_never_highlighted(self):
        rules = [(sel, body) for sel, body in _css_rules(dm.MENU_CSS) if "sep-row" in sel]
        self.assertTrue(rules)
        for _sel, body in rules:
            self.assertFalse(_paints_highlight(body))


class TestHeadlessHighlightAndSeparators(unittest.TestCase):
    def test_single_highlight_equal_row_heights_and_keyboard_around_dividers(self):
        xvfb = shutil.which("xvfb-run")
        if not xvfb:
            self.skipTest("xvfb-run not installed")

        probe = r'''
import os, sys
sys.path.insert(0, os.environ["HYPR_DIR"])
import demiarch_menu as dm
from gi.repository import Gdk, Gtk, GLib

dm.install_menu_css()
items = [
    {"id": "lock", "label": "Lock", "icon": "system-lock-screen"},
    {"id": "logout", "label": "Log out", "icon": "system-log-out"},
    {"id": "reboot", "label": "Restart", "icon": "system-reboot", "style": "accent", "separator_before": True},
    {"id": "poweroff", "label": "Shut down", "icon": "system-shutdown", "style": "destructive"},
]
win = dm.MenuWindow(items=items, title="Power", anchor="top-right", width=260, searchable=False)
win.show_all()

class FakeEvent:
    def __init__(self, keyval):
        self.keyval = keyval

class FakePointer:
    def __init__(self, x, y):
        self.x_root = x
        self.y_root = y

def children():
    return win.listbox.get_children()

def sample():
    w, h = win.get_allocation().width, win.get_allocation().height
    img = Gdk.pixbuf_get_from_window(win.get_window(), 0, 0, w, h)
    px = img.get_pixels(); rs = img.get_rowstride(); nc = img.get_n_channels()
    out = []
    for r in children():
        tx, ty = r.translate_coordinates(win, 0, 0)
        a = r.get_allocation()
        o = (ty + a.height // 2) * rs + (tx + a.width - 6) * nc
        out.append(tuple(px[o:o + 3]))
    return out

def highlighted():
    colors = sample()
    plain = colors[0] if win.current_index() != 0 else colors[1]
    return [i for i, c in enumerate(colors) if c != plain]

results = {}

def check_structure():
    kids = children()
    # Lock, Log out, separator row, Restart, Shut down
    assert len(kids) == 5, f"expected 5 list rows including one divider, got {len(kids)}"
    sep = kids[2]
    assert not hasattr(sep, "_menu_item"), "divider should be its own row"
    assert not sep.get_selectable() and not sep.get_activatable(), "divider row must not be selectable"
    assert len(win._rows) == 4
    assert all(k.get_child().__class__.__name__ != "Separator" for k in win._rows), "divider must not sit inside an item row"
    heights = [r.get_allocation().height for r in win._rows]
    assert len(set(heights)) == 1 and heights[0] > 0, f"item rows differ in highlight height: {heights}"
    results["heights"] = heights

def step_hover_other_row():
    check_structure()
    # Log out selected, Restart (and Shut down) prelight/hovered: only Log out may be highlighted.
    win.listbox.select_row(win._rows[1])
    for r in (win._rows[2], win._rows[3]):
        r.set_state_flags(r.get_state_flags() | Gtk.StateFlags.PRELIGHT, False)
    GLib.timeout_add(250, step_check_hover)

def step_check_hover():
    kids = children()
    lit = highlighted()
    assert lit == [kids.index(win._rows[1])], f"expected only Log out highlighted, highlighted rows: {lit}"
    # Pointer resting on Log out, then keyboard moves to Restart: still one highlight, on Restart.
    win._last_pointer_root = (500, 500)
    win._on_key_press(win, FakeEvent(Gdk.KEY_Down))
    assert win.current_index() == 2, "Down should skip the divider and land on Restart"
    # A crossing event with unchanged pointer coordinates must not pull selection back.
    win._on_row_pointer(win._rows[1], FakePointer(500, 500), win._rows[1])
    assert win.current_index() == 2, "stale pointer event undid keyboard navigation"
    GLib.timeout_add(250, step_check_keyboard)

def step_check_keyboard():
    kids = children()
    lit = highlighted()
    assert lit == [kids.index(win._rows[2])], f"expected only Restart highlighted, highlighted rows: {lit}"
    win._on_key_press(win, FakeEvent(Gdk.KEY_Up))
    assert win.current_index() == 1, "Up should skip the divider and land on Log out"
    # Real pointer motion onto Shut down selects it.
    win._on_row_pointer(win._rows[3], FakePointer(500, 540), win._rows[3])
    assert win.current_index() == 3
    win._on_key_press(win, FakeEvent(Gdk.KEY_Up))
    assert win.current_index() == 2
    win._on_key_press(win, FakeEvent(Gdk.KEY_Return))
    assert win.selected_item is not None and win.selected_item["id"] == "reboot", win.selected_item
    print("HIGHLIGHT_SEPARATOR_OK", results["heights"])
    Gtk.main_quit()

GLib.timeout_add(400, lambda: (step_hover_other_row(), False)[1])
GLib.timeout_add(8000, Gtk.main_quit)
Gtk.main()
'''
        env = os.environ.copy()
        env["HYPR_DIR"] = HYPR
        env["DEMIARCH_MENU_NO_FOCUS_CLOSE"] = "1"
        res = subprocess.run(
            [xvfb, "-a", sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("HIGHLIGHT_SEPARATOR_OK", res.stdout)




class TestAppLauncherDaemonDismissal(unittest.TestCase):
    def test_idle_daemon_is_skipped_and_open_daemon_dismissed_via_socket(self):
        import socket
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            old_rt = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = tmp
            uid = os.getuid()
            sock_path = os.path.join(tmp, f"demiarch-app-launcher.{uid}.sock")
            pidfile = os.path.join(tmp, f"demiarch-app-launcher.{uid}.pid")

            # Fake resident daemon process with app-launcher.py --daemon in cmdline.
            fake_script = os.path.join(tmp, "app-launcher.py")
            with open(fake_script, "w", encoding="utf-8") as fh:
                fh.write("import time; time.sleep(30)\n")

            daemon_proc = subprocess.Popen([sys.executable, fake_script, "--daemon"])
            received = []
            stop_evt = threading.Event()
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(sock_path)
            srv.listen(4)
            srv.settimeout(0.1)

            def serve():
                while not stop_evt.is_set():
                    try:
                        conn, _ = srv.accept()
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    with conn:
                        msg = conn.recv(256).decode("utf-8", "replace").strip()
                        received.append(msg)
                        if msg == "dismiss":
                            try:
                                os.remove(pidfile)
                            except OSError:
                                pass
                            conn.sendall(b"closed\n")

            t = threading.Thread(target=serve, daemon=True)
            t.start()
            try:
                # 1. Idle daemon (no open pidfile): skipped by _app_launcher_pids and left alive.
                self.assertNotIn(daemon_proc.pid, dm._app_launcher_pids())
                self.assertFalse(dm.close_app_launcher())
                self.assertIsNone(daemon_proc.poll())
                self.assertEqual(received, [])

                # 2. Open daemon (pidfile present): dismissed over socket and kept alive.
                with open(pidfile, "w", encoding="utf-8") as fh:
                    fh.write(f"{daemon_proc.pid}\n")
                self.assertEqual(dm._app_launcher_pids(), [daemon_proc.pid])
                self.assertTrue(dm.close_app_launcher())
                self.assertEqual(received, ["dismiss"])
                self.assertFalse(os.path.exists(pidfile))
                self.assertIsNone(daemon_proc.poll())
            finally:
                stop_evt.set()
                srv.close()
                t.join(timeout=1.0)
                if daemon_proc.poll() is None:
                    daemon_proc.terminate()
                    daemon_proc.wait(timeout=2.0)
                if old_rt is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = old_rt

    def test_oneshot_non_daemon_app_launcher_is_terminated(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_rt = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = tmp
            fake_script = os.path.join(tmp, "app-launcher.py")
            with open(fake_script, "w", encoding="utf-8") as fh:
                fh.write("import time; time.sleep(30)\n")

            oneshot_proc = subprocess.Popen([sys.executable, fake_script, "--anchor", "center"])
            try:
                # Wait briefly for process to exec python3 with its argv.
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and oneshot_proc.pid not in dm._app_launcher_pids():
                    time.sleep(0.02)
                self.assertIn(oneshot_proc.pid, dm._app_launcher_pids())
                self.assertTrue(dm.close_app_launcher())
                oneshot_proc.wait(timeout=2.0)
                self.assertIsNotNone(oneshot_proc.poll())
            finally:
                if oneshot_proc.poll() is None:
                    oneshot_proc.kill()
                    oneshot_proc.wait()
                if old_rt is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = old_rt




class TestBarOutwardsJitterAndDaemon(unittest.TestCase):
    def test_settings_list_fast_pure_bash(self):
        settings_sh = os.path.join(HYPR, "settings.sh")
        t0 = time.monotonic()
        res = subprocess.run(["bash", settings_sh, "list"], capture_output=True, text=True, check=True)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
        self.assertGreaterEqual(len(lines), 5)
        for ln in lines:
            self.assertEqual(len(ln.split("\t")), 5)
        # Pure-bash parser eliminates the ~200ms awk fork storm.
        self.assertLess(elapsed_ms, 100.0, f"settings.sh list took {elapsed_ms:.1f}ms")

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_bar_outwards_layout_and_zero_filter_jitter(self):
        probe = r'''
import os, sys
sys.path.insert(0, os.environ["HYPR_DIR"])
import demiarch_menu as dm
from gi.repository import Gdk, GLib, Gtk

dm.install_menu_css()

items = [
    {"id": f"s{i}", "label": lbl, "subtitle": sub, "icon": "preferences-system"}
    for i, (lbl, sub) in enumerate([
        ("Appearance", "Wallpaper and colors"),
        ("Bluetooth", "Wireless devices"),
        ("Display", "Resolution and scaling"),
        ("Keyboard", "Shortcuts"),
        ("Network", "Wi-Fi and Ethernet"),
        ("Notifications", "Do not disturb"),
        ("Power", "Sleep and battery"),
        ("Sound", "Volume and speakers"),
        ("Startup", "Autostart apps"),
        ("Title Bars", "Window chrome"),
        ("Updates", "Update channel"),
    ])
]

def pump(ms=120):
    done = [False]
    GLib.timeout_add(ms, lambda: (done.__setitem__(0, True), False)[1])
    while not done[0]:
        Gtk.main_iteration_do(True)

# Bottom-bar anchor (southwest): header & search at bottom, items populate bottom-up, zero jitter on filter.
win = dm.MenuWindow(items=items, title="Settings", anchor="southwest", width=420, searchable=True)
win.show_all()
pump(150)

assert win.bottom_up is True
assert win._rows[-1]._menu_item["id"] == "s0"
assert win.listbox.get_selected_row() is win._rows[-1]

# Header & search sit below the scroll list (closest to bottom bar).
_, scroll_y = win.scroll.translate_coordinates(win, 0, 0)
_, search_y = win.search_entry.translate_coordinates(win, 0, 0)
_, header_y = win.header_box.translate_coordinates(win, 0, 0)
assert scroll_y < search_y < header_y, f"unexpected vertical order: scroll={scroll_y}, search={search_y}, header={header_y}"

a0 = win.get_allocation()
p0 = win.get_position()

# Filter down to 1 item: zero window resize or position jump, and item hugs bottom.
win.search_entry.set_text("Ethernet")
pump(120)
a1 = win.get_allocation()
p1 = win.get_position()
assert (a0.width, a0.height) == (a1.width, a1.height), f"size jitter on filter: {a0.width}x{a0.height} -> {a1.width}x{a1.height}"
assert p0 == p1, f"pos jitter on filter: {p0} -> {p1}"
assert len(win._rows) == 1 and win._rows[0]._menu_item["id"] == "s4"
_, only_y = win._rows[0].translate_coordinates(win, 0, 0)
assert only_y + win._rows[0].get_allocation().height > search_y - 30, f"filtered item did not hug bottom: only_y={only_y}, search_y={search_y}"

# Filter down to 0 items: still zero resize!
win.search_entry.set_text("zzzzzzzz")
pump(120)
a2 = win.get_allocation()
assert (a0.width, a0.height) == (a2.width, a2.height), f"size jitter on empty filter: {a0.width}x{a0.height} -> {a2.width}x{a2.height}"

# Clear filter: still zero resize and back to primary selection at bottom.
win.search_entry.set_text("")
pump(120)
a3 = win.get_allocation()
assert (a0.width, a0.height) == (a3.width, a3.height), f"size jitter on clear: {a0.width}x{a0.height} -> {a3.width}x{a3.height}"
assert win.listbox.get_selected_row() is win._rows[-1]
win.destroy()

# Top-bar anchor (northwest): header & search at top, items populate top-down.
win_nw = dm.MenuWindow(items=items, title="Settings", anchor="northwest", width=420, searchable=True)
win_nw.show_all()
pump(120)
assert win_nw.bottom_up is False
assert win_nw._rows[0]._menu_item["id"] == "s0"
assert win_nw.listbox.get_selected_row() is win_nw._rows[0]
_, nw_header_y = win_nw.header_box.translate_coordinates(win_nw, 0, 0)
_, nw_search_y = win_nw.search_entry.translate_coordinates(win_nw, 0, 0)
_, nw_scroll_y = win_nw.scroll.translate_coordinates(win_nw, 0, 0)
assert nw_header_y < nw_search_y < nw_scroll_y
win_nw.destroy()
print("MENU_LAYOUT_JITTER_OK")
'''
        env = os.environ.copy()
        env["HYPR_DIR"] = HYPR
        env["DEMIARCH_MENU_NO_FOCUS_CLOSE"] = "1"
        res = subprocess.run(
            ["xvfb-run", "-a", sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("MENU_LAYOUT_JITTER_OK", res.stdout)

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_resident_menu_daemon_open_toggle_replace_and_close_preserves_daemon(self):
        probe = r'''
import json, os, subprocess, sys, tempfile, time

menu_py = os.environ["MENU_PY"]
settings_sh = os.environ["SETTINGS_SH"]
power_sh = os.environ["POWER_SH"]
tmp_rt = tempfile.mkdtemp(prefix="menu-daemon-test-")
env = dict(os.environ, XDG_RUNTIME_DIR=tmp_rt, DEMIARCH_MENU_NO_FOCUS_CLOSE="1")
sock_path = os.path.join(tmp_rt, f"demiarch-menu-{os.getuid()}", "menu.sock")
active_path = os.path.join(tmp_rt, f"demiarch-menu-{os.getuid()}", "active.json")

daemon = subprocess.Popen([sys.executable, menu_py, "daemon"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not os.path.exists(sock_path):
        time.sleep(0.02)
    assert os.path.exists(sock_path), "daemon socket did not appear"

    # 1. Open Settings Hub via warm daemon
    t0 = time.perf_counter()
    p_set = subprocess.Popen(["bash", settings_sh, "--anchor", "southwest"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    while not os.path.exists(active_path):
        assert p_set.poll() is None, "settings exited early"
        time.sleep(0.002)
    open_ms = (time.perf_counter() - t0) * 1000.0
    with open(active_path, encoding="utf-8") as fh:
        act = json.load(fh)
    assert act["menu_id"] == "settings" and act["daemon"] is True

    # 2. Same menu toggles off cleanly while keeping daemon alive
    r_tog = subprocess.run(["bash", settings_sh, "--anchor", "southwest"], env=env, capture_output=True, text=True, timeout=5)
    assert r_tog.returncode == 0
    p_set.wait(timeout=3)
    assert not os.path.exists(active_path)
    assert daemon.poll() is None, "daemon died on toggle"

    # 3. Open Power then close via CLI: daemon stays alive
    p_pow = subprocess.Popen(["bash", power_sh, "--anchor", "northeast"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    while not os.path.exists(active_path):
        time.sleep(0.002)
    r_close = subprocess.run([sys.executable, menu_py, "close", "--json"], env=env, capture_output=True, text=True, check=True)
    assert json.loads(r_close.stdout)["closed"] is True
    p_pow.wait(timeout=3)
    assert daemon.poll() is None, "daemon died on close"
    print(f"MENU_DAEMON_OK open_ms={open_ms:.1f}")
finally:
    daemon.terminate()
    daemon.wait(timeout=3)
'''
        env = os.environ.copy()
        env["MENU_PY"] = MENU_PY
        env["SETTINGS_SH"] = os.path.join(HYPR, "settings.sh")
        env["POWER_SH"] = os.path.join(HYPR, "power.sh")
        res = subprocess.run(
            ["xvfb-run", "-a", sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("MENU_DAEMON_OK", res.stdout)


    @unittest.skipUnless(
        shutil.which("xvfb-run") and shutil.which("xdotool"),
        "xvfb-run and xdotool required",
    )
    def test_real_pointer_motion_tracks_hovered_row_without_snapping_to_row_zero(self):
        probe = r'''
import os, subprocess, sys, time
sys.path.insert(0, os.environ["HYPR_DIR"])
os.environ["DEMIARCH_NO_LAYER_SHELL"] = "1"
os.environ["DEMIARCH_MENU_NO_FOCUS_CLOSE"] = "1"
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
import demiarch_menu as dm

def flush(sec=0.08):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

dm.install_menu_css(force_reload=True)
items = [
    {"id": f"i{i}", "label": f"Item {i}"} for i in range(5)
]
win = dm.MenuWindow(items, title="Hover Test", anchor="southwest", width=360, searchable=True)
win.show_all()
win.move(60, 60)
flush(0.2)
ox, oy = win.get_window().get_origin()[1:]
rows = win.listbox.get_children()
for idx, r in enumerate(rows):
    alloc = r.get_allocation()
    tx, ty = r.translate_coordinates(win, alloc.width // 2, alloc.height // 2)
    for dx in (0, 4, 8):
        subprocess.run(["xdotool", "mousemove", str(ox + tx + dx), str(oy + ty)], check=True)
        flush(0.05)
        sel = win.listbox.get_selected_row()
        assert sel is r, f"row {idx} dx={dx}: expected {idx}, got {rows.index(sel) if sel in rows else -1}"
win.destroy()
print("REAL_POINTER_HOVER_OK")
'''
        env = dict(os.environ, HYPR_DIR=HYPR)
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24", sys.executable, "-c", probe],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("REAL_POINTER_HOVER_OK", res.stdout)



_FAKE_LAYER_SHELL = '''
class _E:
    TOP, BOTTOM, LEFT, RIGHT = "top", "bottom", "left", "right"


class _L:
    OVERLAY, TOP = "overlay", "top"


class _K:
    EXCLUSIVE, NONE, ON_DEMAND = "exclusive", "none", "on-demand"


class FakeLayerShell:
    """Records layer-shell calls per window; reports layer-shell as supported."""

    Edge, Layer, KeyboardMode = _E, _L, _K

    def __init__(self):
        self.calls = []  # [(window, call)]; windows are kept referenced so ids are not reused

    def is_supported(self):
        return True

    def __getattr__(self, name):
        def record(win, *args):
            self.calls.append((win, (name,) + args))
        return record

    def of(self, win, name):
        return [c[1:] for w, c in self.calls if w is win and c[0] == name]
'''


class TestFlushCornerPlacement(unittest.TestCase):
    """Corner anchors sit flush in the screen corner, over the bar (exclusive zone -1)."""

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run not installed")
    def test_every_anchor_uses_overlay_layer_and_exclusive_zone_minus_one(self):
        probe = """
import os, sys
sys.path.insert(0, os.environ['HYPR_DIR'])
import demiarch_menu as dm
from gi.repository import Gtk
def pump():
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
""" + _FAKE_LAYER_SHELL + """
fake = FakeLayerShell()
dm.dg._layer_shell = lambda: fake
items = [{'id': 'lock', 'label': 'Lock'}]
anchors = ('center', 'top-left', 'top-right', 'bottom-left', 'bottom-right',
           'northwest', 'northeast', 'southwest', 'southeast', 'north', 'south', 'west', 'east')
for anchor in anchors:
    win = dm.MenuWindow(items=items, title='Power', anchor=anchor, width=260)
    win.show_all()
    pump()
    assert fake.of(win, 'set_layer') == [('overlay',)], (anchor, fake.of(win, 'set_layer'))
    assert fake.of(win, 'set_exclusive_zone') == [(-1,)], (anchor, fake.of(win, 'set_exclusive_zone'))
    margins = fake.of(win, 'set_margin')
    assert all(v == 0 for _edge, v in margins), (anchor, margins)
    backdrop = win._backdrop
    assert backdrop is not None and backdrop.windows, anchor
    for bwin in backdrop.windows:
        assert fake.of(bwin, 'set_layer') == [('top',)], (anchor, fake.of(bwin, 'set_layer'))
        assert fake.of(bwin, 'set_exclusive_zone') == [(-1,)], (anchor, fake.of(bwin, 'set_exclusive_zone'))
    win.destroy()
print('MENU_LAYER_FLUSH_OK')
"""
        res = subprocess.run(
            ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24", sys.executable, "-c", probe],
            env=dict(os.environ, HYPR_DIR=HYPR),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("MENU_LAYER_FLUSH_OK", res.stdout)

class TestBarButtonOverlayRecord(unittest.TestCase):
    """Clicked bar button kept visible over corner menus (#354)."""

    def setUp(self):
        import demiarch_gtk

        self.dg = demiarch_gtk
        self.tmp = tempfile.TemporaryDirectory()
        self.rt = self.tmp.name
        self.dir = os.path.join(self.rt, "demiarch-bar")
        os.makedirs(self.dir)
        self.path = os.path.join(self.dir, "menu-source.json")
        with open(os.path.join(self.dir, "menu-source.png"), "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, anchor="northwest", written_at=None, **extra):
        record = {
            "button": "settings",
            "anchor": anchor,
            "x": 1920,
            "y": 40,
            "width": 59,
            "height": 44,
            "monitor_x": 1920,
            "monitor_y": 40,
            "scale": 1,
            "image": "menu-source.png",
            "written_at": time.time() if written_at is None else written_at,
        }
        record.update(extra)
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(record, fh)

    def env(self, from_bar=False):
        env = {"XDG_RUNTIME_DIR": self.rt}
        if from_bar:
            env[self.dg.BAR_MENU_SOURCE_ENV] = self.path
        return env

    def test_bar_started_corner_menu_reads_record(self):
        self.write(written_at=time.time() - 600)  # old, but the bar passed the path
        rec = self.dg.read_bar_menu_source("northwest", environ=self.env(from_bar=True))
        self.assertIsNotNone(rec)
        self.assertEqual((rec["x"], rec["y"], rec["width"], rec["height"]), (1920, 40, 59, 44))
        self.assertEqual(rec["image"], os.path.join(self.dir, "menu-source.png"))

    def test_overlay_margins_are_relative_to_monitor_origin(self):
        self.write()
        rec = self.dg.read_bar_menu_source("northwest", environ=self.env(from_bar=True))
        self.assertEqual(self.dg.bar_button_overlay_margins(rec), (0, 0))
        self.assertEqual(
            self.dg.bar_button_overlay_margins(
                {"x": 3700, "y": 1496, "monitor_x": 1920, "monitor_y": 100}
            ),
            (1396, 1780),
        )

    def test_centered_keybind_menu_never_shows_button(self):
        self.write(anchor="northwest")
        for anchor in ("center", "", None, "north", "south"):
            self.assertIsNone(
                self.dg.read_bar_menu_source(anchor, environ=self.env(from_bar=True))
            )

    def test_record_for_another_corner_is_ignored(self):
        self.write(anchor="northwest")
        self.assertIsNone(self.dg.read_bar_menu_source("southeast", environ=self.env(True)))
        self.assertIsNone(self.dg.read_bar_menu_source("northeast", environ=self.env()))

    def test_fallback_without_env_uses_five_second_window(self):
        now = time.time()
        self.write(anchor="southwest", written_at=now - 2.0)
        self.assertIsNotNone(
            self.dg.read_bar_menu_source("southwest", environ=self.env(), now=now)
        )
        self.write(anchor="southwest", written_at=now - 5.5)
        self.assertIsNone(self.dg.read_bar_menu_source("southwest", environ=self.env(), now=now))
        self.assertEqual(self.dg.BAR_MENU_SOURCE_MAX_AGE, 5.0)

    def test_calendar_record_matches_calendar_panel(self):
        self.write(anchor="calendar")
        self.assertIsNotNone(self.dg.read_bar_menu_source("calendar", environ=self.env(True)))
        self.assertIsNone(self.dg.read_bar_menu_source("northwest", environ=self.env(True)))

    def test_missing_malformed_or_pictureless_record(self):
        self.assertIsNone(self.dg.read_bar_menu_source("northwest", environ=self.env(True)))
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        self.assertIsNone(self.dg.read_bar_menu_source("northwest", environ=self.env(True)))
        self.write(width=0)
        self.assertIsNone(self.dg.read_bar_menu_source("northwest", environ=self.env(True)))
        self.write()
        os.unlink(os.path.join(self.dir, "menu-source.png"))
        self.assertIsNone(self.dg.read_bar_menu_source("northwest", environ=self.env(True)))

    def test_overlay_click_dismisses_menu(self):
        calls = []
        overlay = self.dg.BarButtonOverlay("northwest", lambda: calls.append("close"))
        self.assertTrue(overlay._clicked(None, None))
        self.assertEqual(calls, ["close"])
        overlay.hide()
        self.assertIsNone(overlay.window)

    def test_menus_panels_launcher_updater_and_calendar_hook_overlay(self):
        for name, show, hide in (
            ("demiarch_menu.py", "dg.show_bar_button_overlay(self, self.anchor, self.cancel)",
             "dg.hide_bar_button_overlay(self)"),
            ("demiarch_gtk.py", "show_bar_button_overlay(self, self.anchor, self.close)",
             "hide_bar_button_overlay(self)"),
            ("app-launcher.py", "dg.show_bar_button_overlay(self, self.anchor, self.dismiss)",
             "dg.hide_bar_button_overlay(self)"),
            ("demiarch-updater.py",
             "dg.show_bar_button_overlay(self, self.anchor, self.request_close)",
             "_hide_bar_button_overlay(self)"),
            ("calendar-panel.py", 'show_bar_button_overlay(self, "calendar", self.win.close)' ,
             "hide_bar_button_overlay(self)"),
        ):
            text = Path(os.path.join(HYPR, name)).read_text(encoding="utf-8")
            self.assertIn(show, text, name)
            self.assertIn(hide, text, name)
        updater = Path(os.path.join(HYPR, "demiarch-updater.py")).read_text(encoding="utf-8")
        self.assertIn(
            'if self.anchor != "center" and self._using_layer_shell:\n' 
            "            # Keep the clicked updates button",
            updater,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
